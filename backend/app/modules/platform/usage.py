"""Nightly usage counts per tenant (Phase 8c): locations, active devices, staff, orders and closed sales on the day
and in the 30 days to it, last order and last staff sign-in. platform_snapshot_usage(day) writes one row per tenant
(counts only, never the restaurant's records); the worker fills in yesterday (UTC) once it has ended."""
import logging
import time
import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.db import SessionLocal
from app.models import TenantUsageDaily

log = logging.getLogger(__name__)
CHECK_SECONDS = 600  # look for a missing day this often
_last_check = 0.0


def snapshot(db: Session, day: date) -> int:
    """Write (or rewrite) every tenant's counts for the day. The caller commits."""
    return db.scalar(text("SELECT platform_snapshot_usage(:d)"), {"d": day}) or 0


def latest_day(db: Session) -> date | None:
    return db.scalar(select(TenantUsageDaily.day).order_by(TenantUsageDaily.day.desc()).limit(1))


def due(force: bool = False) -> int | None:
    """Worker step: snapshot yesterday (UTC) if it is not stored yet. Checks about every ten minutes."""
    global _last_check
    if not force and _last_check and time.monotonic() - _last_check < CHECK_SECONDS:
        return None
    _last_check = time.monotonic()
    yesterday = datetime.now(UTC).date() - timedelta(days=1)
    with SessionLocal() as db:
        if db.scalar(select(TenantUsageDaily.day).where(TenantUsageDaily.day == yesterday).limit(1)) is not None:
            return None
        n = snapshot(db, yesterday)
        db.commit()
    log.info("usage snapshot for %s: %s tenants", yesterday, n)
    return n


def row_out(r: TenantUsageDaily) -> dict:
    return {"day": r.day, "locations": r.locations, "devices": r.devices, "staff": r.staff,
            "orders_day": r.orders_day, "sales_day_cents": r.sales_day_cents, "orders_30d": r.orders_30d,
            "sales_30d_cents": r.sales_30d_cents, "last_order_at": r.last_order_at,
            "last_sign_in_at": r.last_sign_in_at}


def history(db: Session, tenant_id: uuid.UUID, days: int) -> list[dict]:
    since = datetime.now(UTC).date() - timedelta(days=days)
    rows = db.scalars(select(TenantUsageDaily).where(TenantUsageDaily.tenant_id == tenant_id,
                                                     TenantUsageDaily.day > since)
                      .order_by(TenantUsageDaily.day)).all()
    return [row_out(r) for r in rows]
