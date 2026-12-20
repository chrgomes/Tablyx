"""Background work for online ordering, run in the API process: send scheduled orders to the kitchen,
cancel unpaid ones whose payment window lapsed, request and follow couriers, and send customer messages.
Each tenant with due work is found through one narrow database function, then handled under its own
row-level security like a request. Safe with several API processes: rows are claimed with SKIP LOCKED."""
import asyncio
import logging

from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import SessionLocal, set_tenant
from app.modules.catering import service as catering
from app.modules.online import deliveries, lifecycle, notify

log = logging.getLogger(__name__)


def run_once() -> dict[str, int]:
    totals = {"fired": 0, "expired": 0, "deliveries": 0, "catering_fired": 0, "quotes_expired": 0, "reminders": 0,
              "messages": 0}
    with SessionLocal() as db:
        online = {r[0] for r in db.execute(text("SELECT * FROM online_due_tenants()"))}
        cater = {r[0] for r in db.execute(text("SELECT * FROM catering_due_tenants()"))}
        db.rollback()
    for tid in online | cater:
        steps = [("fired", lifecycle.release_due), ("expired", lifecycle.expire_unpaid), ("deliveries", deliveries.due)]
        if tid in cater:  # catering: production time, lapsed quotes, balance reminders (their emails go out below)
            steps += [("catering_fired", catering.release_due), ("quotes_expired", catering.expire_quotes),
                      ("reminders", catering.send_reminders)]
        steps.append(("messages", notify.send_due))
        for key, fn in steps:
            with SessionLocal() as db:
                set_tenant(db, tid)
                try:
                    totals[key] += fn(db)
                    db.commit()
                except Exception:  # noqa: BLE001 - one tenant's failure must not stop the others
                    db.rollback()
                    log.exception("online job %s failed for tenant %s", key, tid)
    return totals


_billing_last = 0.0


def billing_due() -> dict[str, int] | None:
    """The billing pass, about once a minute (state changes are worked out on every request anyway)."""
    global _billing_last
    import time

    from app.modules.platform import billing

    if time.monotonic() - _billing_last < 60 and _billing_last:
        return None
    _billing_last = time.monotonic()
    return billing.run_all()


async def loop() -> None:
    interval = max(5, get_settings().jobs_interval_seconds)
    from app.modules.analytics import jobs as analytics_jobs

    while True:
        try:  # day close, alerts and scheduled reports (Phase 7c, about once a minute); emails queue in the outbox
            await asyncio.to_thread(analytics_jobs.run_once)
        except Exception:  # noqa: BLE001
            log.exception("analytics jobs")
        try:
            await asyncio.to_thread(run_once)
        except Exception:  # noqa: BLE001
            log.exception("online jobs")
        try:  # trials and billing (8b): trial and grace ends, reminders; emails queue in the outbox
            await asyncio.to_thread(billing_due)
        except Exception:  # noqa: BLE001
            log.exception("billing jobs")
        try:  # nightly usage counts per tenant (8c): yesterday's row, once it has ended
            from app.modules.platform import usage

            await asyncio.to_thread(usage.due)
        except Exception:  # noqa: BLE001
            log.exception("usage snapshot")
        await asyncio.sleep(interval)


def enabled() -> bool:
    s = get_settings()
    return s.jobs_enabled and s.environment != "test"
