import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditLog


def record(
    db: Session,
    action: str,
    *,
    tenant_id: uuid.UUID | None = None,
    actor_employee_id: uuid.UUID | None = None,
    actor_device_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    data: dict[str, Any] | None = None,
    ip: str | None = None,
) -> None:
    """Add an audit row to the current transaction (committed or rolled back with the change)."""
    entry = AuditLog(
        action=action, actor_employee_id=actor_employee_id, actor_device_id=actor_device_id,
        location_id=location_id, entity_type=entity_type, entity_id=entity_id, data=data, ip_address=ip,
    )
    if tenant_id:
        entry.tenant_id = tenant_id
    db.add(entry)


def audit(ctx, action: str, *, entity_type: str | None = None, entity_id: uuid.UUID | None = None,  # noqa: ANN001
          data: dict[str, Any] | None = None, location_id: uuid.UUID | None = None) -> None:
    p = ctx.principal
    record(
        ctx.db, action, actor_employee_id=p.employee_id, actor_device_id=p.device_id,
        location_id=location_id or p.location_id, entity_type=entity_type, entity_id=entity_id,
        data=data, ip=ctx.ip,
    )
