"""Receipts for sales made offline.

The offline tablet makes a random receipt code for each cash sale and shows the customer a QR code. The QR code holds
a link to ``/r/<code>`` with the receipt itself in the link's fragment, so the customer's phone can show it with no
help from the tablet or from Tablyx. Once the sale uploads, the same link also finds the receipt in Tablyx (the order
keeps only the code's SHA-256). An email address taken at the till goes up as its own event after the sale, and the
receipt is queued in the customer messages outbox; it is sent when email is set up on the server, and recorded as
skipped otherwise (nothing is simulated)."""
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import set_tenant
from app.core.errors import NotFound
from app.core.security import sha256_hex
from app.models import Device, Location, Notification, Order
from app.models.enums import NotificationChannel, NotificationStatus
from app.modules.offline.schemas import ReceiptEmailEvent, SyncResult


def receipt_hash(token: str) -> str:
    return sha256_hex(token)


def receipt_url(token: str) -> str:
    return f"{get_settings().public_app_url.rstrip('/')}/r/{token}"


def _money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    return f"{sign}${abs(cents) / 100:,.2f}"


def receipt_text(r: dict, tz: str, url: str | None) -> str:
    """A plain-text receipt for email."""
    b = r["business"]
    o = r["order"]
    when = o["closed_at"] or o["opened_at"]
    lines = [b["name"], *b["address"]]
    if b.get("phone"):
        lines.append(b["phone"])
    lines += ["", f"Order #{o['number']}" + (f" · {o['customer_name']}" if o.get("customer_name") else ""),
              when.astimezone(ZoneInfo(tz)).strftime("%a %b %-d, %Y %-I:%M %p") if when else "", ""]
    for i in r["items"]:
        name = i["name"] + (f" ({i['variant_name']})" if i.get("variant_name") else "")
        lines.append(f"{i['quantity']} x {name}  {_money(i['line_total_cents'])}")
        lines += [f"    {m}" for m in i["modifiers"]]
    lines += ["", f"Subtotal  {_money(r['subtotal_cents'])}"]
    if r["discount_cents"]:
        lines.append(f"Discount  -{_money(r['discount_cents'])}")
    lines += [f"{t['name']} ({t['rate_percent']}%)  {_money(t['amount_cents'])}" for t in r["taxes"]]
    lines.append(f"Total  {_money(r['total_cents'])}")
    for p in r["payments"]:
        if p["method"] == "cash":
            if p["rounding_cents"]:
                lines.append(f"Cash rounding  {_money(p['rounding_cents'])}")
            lines.append(f"Cash  {_money(p['tendered_cents'] or p['cash_cents'])}")
            lines.append(f"Change  {_money(p['change_cents'] or 0)}")
        else:
            lines.append(f"{p['method'].replace('_', ' ').title()}  {_money(p['amount_cents'])}")
    if b.get("gst_hst_number"):
        lines += ["", f"GST/HST {b['gst_hst_number']}"]
    if b.get("qst_number"):
        lines.append(f"QST {b['qst_number']}")
    if r.get("footer"):
        lines += ["", r["footer"]]
    if url:
        lines += ["", f"View this receipt online: {url}"]
    return "\n".join(lines)


def email_receipt(db: Session, device: Device, loc: Location, ev: ReceiptEmailEvent, now: datetime) -> SyncResult:
    """Queue the receipt of a sale that has uploaded for the email address taken at the till."""
    from app.modules.payments.service import receipt

    res = dict(id=ev.id, type="receipt_email")
    order = db.scalar(select(Order).where(Order.client_order_id == ev.order_id))
    if order is None or order.location_id != loc.id:
        return SyncResult(**res, status="rejected", code="order_not_found",
                          message="The sale for this receipt was not uploaded")
    email = str(ev.email).lower()
    sent = db.scalar(select(Notification.id).where(Notification.order_id == order.id, Notification.kind == "receipt",
                                                   Notification.to_address == email).limit(1))
    if sent is not None:
        return SyncResult(**res, status="duplicate", order_id=order.id, order_number=order.order_number)
    order.customer_email = order.customer_email or email
    url = None
    if ev.receipt_token and order.receipt_hash == receipt_hash(ev.receipt_token):
        url = receipt_url(ev.receipt_token)
    r = receipt(db, order)
    configured = get_settings().email_configured
    db.add(Notification(
        location_id=loc.id, order_id=order.id, channel=NotificationChannel.EMAIL, kind="receipt", to_address=email,
        subject=f"{r['business']['name']}: receipt for order #{order.order_number}",
        body=receipt_text(r, loc.timezone, url),
        status=NotificationStatus.QUEUED if configured else NotificationStatus.SKIPPED,
        error=None if configured else "email is not configured on this server"))
    return SyncResult(**res, status="saved", order_id=order.id, order_number=order.order_number,
                      note=None if configured else "email is not set up yet: the receipt was not sent")


def public_receipt(db: Session, token: str) -> dict:
    """The receipt behind a QR code, for anyone holding the code (128 random bits). No ids, card details or staff."""
    from app.modules.payments.service import receipt

    h = receipt_hash(token[:64])
    tid = db.execute(text("SELECT order_receipt_resolve(:h)"), {"h": h}).scalar()
    if tid is None:
        raise NotFound("Receipt not found", code="receipt_not_found")
    set_tenant(db, tid)
    order = db.scalar(select(Order).where(Order.receipt_hash == h))
    if order is None:
        raise NotFound("Receipt not found", code="receipt_not_found")
    r = receipt(db, order)
    o = r["order"]
    return {
        "business": {k: r["business"][k] for k in ("name", "legal_name", "gst_hst_number", "qst_number", "phone",
                                                   "address")},
        "header": r["header"], "footer": r["footer"],
        "order": {"number": o["number"], "opened_at": o["opened_at"], "closed_at": o["closed_at"],
                  "customer_name": o["customer_name"], "dine_option": o["dine_option"]},
        "items": r["items"], "subtotal_cents": r["subtotal_cents"], "discount_cents": r["discount_cents"],
        "taxes": r["taxes"], "total_cents": r["total_cents"], "tip_cents": r["tip_cents"],
        "paid_cents": r["paid_cents"], "refunded_cents": r["refunded_cents"],
        "payments": [{k: p[k] for k in ("method", "amount_cents", "tendered_cents", "change_cents", "rounding_cents",
                                        "cash_cents", "refunded_cents")} for p in r["payments"]],
        "timezone": db.get(Location, order.location_id).timezone,
    }
