"""Analytics background work (Phase 7c), run by the same worker loop as online ordering: close business days and
store their KPI values, check alert rules, and send scheduled reports. Tenants are found through one narrow
database function; each is then handled under its own row-level security. Emails go into the message outbox and
are sent by the outbox step that follows."""
import logging
import time

from sqlalchemy import text

from app.core.db import SessionLocal, set_tenant
from app.modules.analytics import closing, scheduled

log = logging.getLogger(__name__)
EVERY_SECONDS = 60
_last = 0.0


def due() -> bool:
    return time.monotonic() - _last >= EVERY_SECONDS or _last == 0.0


def run_once(force: bool = False) -> dict[str, int]:
    """One pass over every tenant (about once a minute). Returns what was done."""
    global _last
    totals = {"days_closed": 0, "live_alerts": 0, "reports": 0, "tenants": 0}
    if not force and not due():
        return totals
    _last = time.monotonic()
    with SessionLocal() as db:
        tenants = [r[0] for r in db.execute(text("SELECT * FROM analytics_tenants()"))]
        db.rollback()
    for tid in tenants:
        totals["tenants"] += 1
        for name, fn in (("closing", closing.run), ("reports", scheduled.run_due)):
            with SessionLocal() as db:
                set_tenant(db, tid)
                try:
                    res = fn(db)
                    if isinstance(res, dict):
                        for k, v in res.items():
                            totals[k] += v
                    else:
                        totals[name] += res
                    db.commit()
                except Exception:  # noqa: BLE001 - one tenant's failure must not stop the others
                    db.rollback()
                    log.exception("analytics job %s failed for tenant %s", name, tid)
    return totals
