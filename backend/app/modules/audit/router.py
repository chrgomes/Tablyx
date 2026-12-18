import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.core.deps import Ctx, require
from app.core.permissions import P
from app.core.schemas import Schema
from app.models import AuditLog

router = APIRouter(tags=["audit"])


class AuditOut(Schema):
    id: uuid.UUID
    actor_employee_id: uuid.UUID | None
    actor_device_id: uuid.UUID | None
    location_id: uuid.UUID | None
    action: str
    entity_type: str | None
    entity_id: uuid.UUID | None
    data: dict | None
    ip_address: str | None
    created_at: datetime


class AuditPage(Schema):
    items: list[AuditOut]
    total: int


@router.get("/audit-logs", response_model=AuditPage)
def list_audit(action: str | None = None, entity_id: uuid.UUID | None = None, employee_id: uuid.UUID | None = None,
               limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0),
               ctx: Ctx = Depends(require(P.AUDIT_VIEW))):
    q = select(AuditLog)
    if action:
        q = q.where(AuditLog.action.startswith(action))
    if entity_id:
        q = q.where(AuditLog.entity_id == entity_id)
    if employee_id:
        q = q.where(AuditLog.actor_employee_id == employee_id)
    total = ctx.db.scalar(select(func.count()).select_from(q.subquery()))
    rows = ctx.db.scalars(q.order_by(AuditLog.created_at.desc()).limit(limit).offset(offset)).all()
    return AuditPage(items=[AuditOut.model_validate({**r.__dict__, "ip_address": str(r.ip_address) if r.ip_address else None})
                            for r in rows], total=total)
