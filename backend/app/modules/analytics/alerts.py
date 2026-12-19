"""KPI alerts (Phase 7c). A rule compares one KPI at a location with a threshold, either for each closed business
day or live (today so far, every few minutes). A breach fires **once**: while its event is open the rule stays
quiet at that location; the event resolves when the value is back within the threshold, and a later breach fires
again. Alerts show in the app (Today and the Alerts page) and, when the rule says so, are emailed to the chosen
employees through the message outbox."""
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import AlertEvent, AlertRule, Employee, Location, Notification
from app.models.enums import AlertCondition, AlertScope, NotificationChannel, NotificationStatus
from app.modules.analytics import kpis


def fmt(v: float | Decimal | None, unit: str) -> str:
    if v is None:
        return "—"
    v = float(v)
    if unit == "cents":
        return f"-${-v / 100:,.2f}" if v < 0 else f"${v / 100:,.2f}"
    if unit == "percent":
        return f"{v:.1f}%"
    if unit == "minutes":
        return f"{v:.1f} min"
    if unit == "hours":
        return f"{v:.1f} h"
    return f"{v:,.0f}"


def breached(rule: AlertRule, value: float | None) -> bool | None:
    """True / False, or None when there is no value to judge (no data: the rule neither fires nor resolves)."""
    if value is None:
        return None
    t = float(rule.threshold)
    return value < t if rule.condition == AlertCondition.BELOW else value > t


def rules_for(db: Session, loc: Location, scope: AlertScope) -> list[AlertRule]:
    return [r for r in db.scalars(select(AlertRule).where(AlertRule.is_active.is_(True), AlertRule.scope == scope))
            if r.location_id in (None, loc.id) and r.kpi_key in kpis.KPIS]


def evaluate(db: Session, rule: AlertRule, loc: Location, day: date, value: float | None,
             now: datetime) -> AlertEvent | None:
    """Apply one value to a rule at a location. Returns the event when this call fired it."""
    hit = breached(rule, value)
    if hit is None:
        return None
    open_ev = db.scalar(select(AlertEvent).where(AlertEvent.rule_id == rule.id, AlertEvent.location_id == loc.id,
                                                 AlertEvent.resolved_at.is_(None)).with_for_update())
    if open_ev is not None:
        open_ev.last_value = value
        if not hit:
            open_ev.resolved_at = now
        db.flush()  # the session does not autoflush: the next check must see this
        return None
    if not hit:
        return None
    k = kpis.KPIS[rule.kpi_key]
    when = "so far today" if rule.scope == AlertScope.LIVE else f"on {day:%a %b %-d}"
    word = "below" if rule.condition == AlertCondition.BELOW else "above"
    msg = (f"{loc.name}: {k.label} was {fmt(value, k.unit)} {when}, {word} the alert level of "
           f"{fmt(rule.threshold, k.unit)} ({rule.name})")
    ev = AlertEvent(rule_id=rule.id, location_id=loc.id, business_day=day, kpi_key=rule.kpi_key, value=value,
                    last_value=value, threshold=rule.threshold, severity=rule.severity, message=msg[:300],
                    fired_at=now)
    db.add(ev)
    db.flush()
    if rule.email:
        for e in recipients(db, rule.recipient_ids, [k.permission] if k.permission else [], [loc.id]):
            queue_email(db, loc.id, e.email, f"Alert: {k.label} at {loc.name}",
                        f"{msg}.\n\nSeverity: {rule.severity.value}. Open Tablyx → Alerts to acknowledge it.",
                        kind="kpi_alert")
    return ev


def resolve_stale_live(db: Session, loc: Location, today: date, now: datetime) -> None:
    """Live alerts belong to one business day: when a new day starts they close."""
    for ev in db.scalars(select(AlertEvent).join(AlertRule, AlertRule.id == AlertEvent.rule_id).where(
            AlertEvent.location_id == loc.id, AlertEvent.resolved_at.is_(None), AlertEvent.business_day < today,
            AlertRule.scope == AlertScope.LIVE)):
        ev.resolved_at = now


def recipients(db: Session, ids: list[str], perms: list[str], location_ids: list[uuid.UUID]) -> list[Employee]:
    """The listed employees who may still see this: active, with an email address, analytics.view and the KPI's
    own permission, and access to every location concerned."""
    out = []
    for raw in ids or []:
        try:
            e = db.get(Employee, uuid.UUID(str(raw)))
        except ValueError:
            continue
        if e is None or not e.is_active or not e.email:
            continue
        have = set(e.role.permissions or [])
        if "analytics.view" not in have or any(p not in have for p in perms):
            continue
        if not e.role.all_locations and any(lid not in e.location_ids for lid in location_ids):
            continue
        out.append(e)
    return out


def queue_email(db: Session, location_id: uuid.UUID, to: str, subject: str, body: str, *, kind: str,
                attachment: tuple[str, str, bytes] | None = None) -> Notification:
    """Put an email in the outbox; the background worker sends it. Without SMTP on the server it is recorded as
    skipped (nothing is simulated)."""
    ok = get_settings().email_configured
    n = Notification(location_id=location_id, channel=NotificationChannel.EMAIL, kind=kind, to_address=to,
                     subject=subject[:200], body=body,
                     status=NotificationStatus.QUEUED if ok else NotificationStatus.SKIPPED,
                     error=None if ok else "email is not configured on this server")
    if attachment:
        n.attachment_name, n.attachment_type, n.attachment = attachment
    db.add(n)
    return n
