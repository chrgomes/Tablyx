"""Customer messages about their order, by email (SMTP) and text message (Twilio).

Messages are written to the ``notifications`` outbox in the same transaction as the order change, and sent
afterwards by the background worker (``send_due``), so a slow or failing provider never blocks an order.
A channel that is not configured on the server records the message as ``skipped``: nothing is simulated."""
import logging
import smtplib
from datetime import timedelta
from email.message import EmailMessage
from email.utils import make_msgid

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import utcnow
from app.models import Location, Notification, Order, Restaurant, Storefront
from app.models.enums import FulfillmentType, NotificationChannel, NotificationStatus
from app.modules.online.tokens import tracking_url

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 5
TIMEOUT = httpx.Timeout(15.0)


def _when(order: Order, tz_name: str) -> str:
    from zoneinfo import ZoneInfo

    t = order.scheduled_for or order.promised_at
    if t is None:
        return ""
    return t.astimezone(ZoneInfo(tz_name)).strftime("%a %b %-d, %-I:%M %p")


def _texts(kind: str, order: Order, name: str, url: str, when: str, extra: str | None) -> tuple[str, str] | None:
    """(subject, body) for a message kind, or None when the kind does not apply to this order."""
    n = f"#{order.order_number}"
    pickup = order.fulfillment_type == FulfillmentType.PICKUP
    if kind == "confirmed":
        how = "pickup" if pickup else "delivery"
        at = f" for {how} {when}" if order.scheduled_for else (f", estimated {when}" if when else "")
        return (f"{name}: order {n} received",
                f"Thanks! {name} has your order {n}{at}.\nTrack it here: {url}")
    if kind == "accepted":
        return (f"{name}: order {n} accepted", f"{name} accepted your order {n}. Track it: {url}")
    if kind == "ready":
        if not pickup:
            return None
        return (f"{name}: order {n} is ready", f"Your order {n} is ready for pickup at {name}. {url}")
    if kind == "out_for_delivery":
        return (f"{name}: order {n} is on its way", f"Your order {n} from {name} is on its way. Track it: {url}")
    if kind == "delivered":
        return (f"{name}: order {n} delivered", f"Your order {n} from {name} was delivered. Enjoy!")
    if kind == "rejected":
        why = f" ({extra})" if extra else ""
        refund = " Any online payment is refunded to your card." if order.paid_cents or order.refunded_cents else ""
        return (f"{name}: order {n} could not be accepted",
                f"Sorry, {name} could not accept your order {n}{why}.{refund}")
    if kind == "canceled":
        return (f"{name}: order {n} cancelled", f"Your order {n} at {name} was cancelled.")
    return None


def enqueue(db: Session, order: Order, kind: str, *, extra: str | None = None) -> None:
    """Queue the messages for an order event, by every channel the restaurant uses and the customer gave."""
    if order.online_state is None:
        return  # not a customer order
    sf = db.get(Storefront, order.location_id)
    if sf is None:
        return
    loc = db.get(Location, order.location_id)
    name = sf.display_name or db.get(Restaurant, loc.restaurant_id).name
    texts = _texts(kind, order, name, tracking_url(sf.slug, order.id), _when(order, loc.timezone), extra)
    if texts is None:
        return
    subject, body = texts
    s = get_settings()
    targets = []
    if sf.notify_email and order.customer_email:
        targets.append((NotificationChannel.EMAIL, order.customer_email, s.email_configured))
    if order.customer_phone and order.sms_updates and sf.notify_sms:
        targets.append((NotificationChannel.SMS, order.customer_phone, s.sms_configured))
    for channel, to, configured in targets:
        db.add(Notification(
            location_id=order.location_id, order_id=order.id, channel=channel, kind=kind, to_address=to,
            subject=subject if channel == NotificationChannel.EMAIL else None,
            body=body if channel == NotificationChannel.EMAIL else body[:600],
            status=NotificationStatus.QUEUED if configured else NotificationStatus.SKIPPED,
            error=None if configured else f"{channel.value} is not configured on this server"))


# ---------- sending ----------
class SendError(Exception):
    def __init__(self, message: str, *, permanent: bool = False):
        super().__init__(message)
        self.permanent = permanent


def send_sms(to: str, body: str) -> str:
    s = get_settings()
    data = {"To": to, "Body": body}
    if s.twilio_messaging_service_sid:
        data["MessagingServiceSid"] = s.twilio_messaging_service_sid
    else:
        data["From"] = s.twilio_from_number
    try:
        r = httpx.post(f"https://api.twilio.com/2010-04-01/Accounts/{s.twilio_account_sid}/Messages.json",
                       data=data, auth=(s.twilio_account_sid, s.twilio_auth_token), timeout=TIMEOUT)
    except httpx.HTTPError as e:
        raise SendError(f"Twilio unreachable: {e.__class__.__name__}") from e
    if r.status_code >= 400:
        try:
            err = r.json()
            msg = f"Twilio {err.get('code')}: {err.get('message')}"
        except ValueError:
            msg = f"Twilio HTTP {r.status_code}"
        raise SendError(msg[:300], permanent=400 <= r.status_code < 500 and r.status_code != 429)
    return r.json().get("sid", "")


def send_email(to: str, subject: str, body: str, attachment: tuple[str, str, bytes] | None = None) -> str:
    """Send one email; attachment is (file name, MIME type, bytes)."""
    s = get_settings()
    msg = EmailMessage()
    msg["From"] = s.smtp_from
    msg["To"] = to
    msg["Subject"] = subject
    msg_id = make_msgid(domain=(s.smtp_from or "").rsplit("@", 1)[-1].strip("> ") or None)
    msg["Message-ID"] = msg_id
    msg.set_content(body)
    if attachment:
        name, mime, data = attachment
        main, _, sub = (mime or "application/octet-stream").partition("/")
        msg.add_attachment(data, maintype=main, subtype=sub or "octet-stream", filename=name)
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as smtp:
            if s.smtp_starttls:
                smtp.starttls()
            if s.smtp_username:
                smtp.login(s.smtp_username, s.smtp_password or "")
            refused = smtp.send_message(msg)
    except smtplib.SMTPRecipientsRefused as e:
        raise SendError("The email address was refused", permanent=True) from e
    except (smtplib.SMTPException, OSError) as e:
        raise SendError(f"SMTP: {e.__class__.__name__}: {e}"[:300]) from e
    if refused:
        raise SendError("The email address was refused", permanent=True)
    return msg_id


def send_one(n: Notification) -> None:
    if n.channel == NotificationChannel.SMS:
        n.provider_ref = send_sms(n.to_address, n.body)
    else:
        if n.attachment_name:
            ref = send_email(n.to_address, n.subject or "", n.body,
                             (n.attachment_name, n.attachment_type or "application/octet-stream", n.attachment or b""))
        else:
            ref = send_email(n.to_address, n.subject or "", n.body)
        n.provider_ref = ref[:100]


def send_due(db: Session, limit: int = 50) -> int:
    """Send queued messages for the session's tenant. Returns how many were sent."""
    s = get_settings()
    rows = db.scalars(select(Notification).where(Notification.status == NotificationStatus.QUEUED,
                                                 Notification.send_after <= utcnow())
                      .order_by(Notification.created_at).limit(limit).with_for_update(skip_locked=True)).all()
    sent = 0
    for n in rows:
        configured = s.sms_configured if n.channel == NotificationChannel.SMS else s.email_configured
        if not configured:
            n.status, n.error = NotificationStatus.SKIPPED, f"{n.channel.value} is not configured on this server"
            continue
        n.attempts += 1
        try:
            send_one(n)
            n.status, n.sent_at, n.error = NotificationStatus.SENT, utcnow(), None
            sent += 1
        except SendError as e:
            n.error = str(e)[:300]
            if e.permanent or n.attempts >= MAX_ATTEMPTS:
                n.status = NotificationStatus.FAILED
            else:  # back off: 1, 2, 4, 8 minutes
                n.send_after = utcnow() + timedelta(minutes=2 ** (n.attempts - 1))
        except Exception as e:  # noqa: BLE001 - never let one message stop the others
            log.exception("notification %s failed", n.id)
            n.error = f"{e.__class__.__name__}"[:300]
            n.send_after = utcnow() + timedelta(minutes=5)
            if n.attempts >= MAX_ATTEMPTS:
                n.status = NotificationStatus.FAILED
    return sent

