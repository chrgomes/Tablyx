import uuid
from datetime import UTC, datetime, timedelta

from fastapi import Response
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import set_tenant
from app.core.errors import Unauthorized
from app.core.security import create_jwt, new_opaque_token, sha256_hex
from app.models import Employee, RefreshToken

REFRESH_COOKIE = "pos_refresh"
DEVICE_COOKIE = "pos_device"


def now() -> datetime:
    return datetime.now(UTC)


def resolve_email(db: Session, email: str) -> tuple[uuid.UUID, uuid.UUID] | None:
    row = db.execute(text("SELECT employee_id, tenant_id FROM auth_resolve_employee_email(:e)"), {"e": email}).first()
    return (row.employee_id, row.tenant_id) if row else None


def issue_access(employee: Employee, scope: str, *, device_id: uuid.UUID | None = None,
                 location_id: uuid.UUID | None = None) -> tuple[str, datetime]:
    s = get_settings()
    claims = {"sub": employee.id, "tid": employee.tenant_id, "scope": scope}
    minutes = s.access_token_minutes
    if scope == "pos":
        claims |= {"dev": device_id, "loc": location_id}
        minutes = s.pos_session_minutes
    return create_jwt(claims, minutes, "access")


def issue_refresh(db: Session, response: Response, employee: Employee, family_id: uuid.UUID | None = None) -> None:
    s = get_settings()
    raw = new_opaque_token()
    db.add(RefreshToken(
        employee_id=employee.id, token_hash=sha256_hex(raw), family_id=family_id or uuid.uuid4(),
        expires_at=now() + timedelta(days=s.refresh_token_days),
    ))
    response.set_cookie(
        REFRESH_COOKIE, f"{employee.tenant_id}.{raw}", max_age=s.refresh_token_days * 86400,
        httponly=True, secure=s.cookie_secure, samesite="strict", path=f"{s.api_prefix}/auth",
    )


def clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(REFRESH_COOKIE, path=f"{get_settings().api_prefix}/auth")


def rotate_refresh(db: Session, response: Response, cookie: str | None) -> Employee:
    """Validate and rotate a refresh token. Re-use of a rotated token revokes the whole chain."""
    try:
        tenant_part, raw = (cookie or "").split(".", 1)
        tenant_id = uuid.UUID(tenant_part)
    except ValueError:
        raise Unauthorized("Not signed in") from None
    set_tenant(db, tenant_id)
    token = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(raw)).with_for_update())
    if token is None:
        raise Unauthorized("Not signed in")
    if token.revoked_at is not None:
        db.execute(update(RefreshToken).where(RefreshToken.family_id == token.family_id,
                                              RefreshToken.revoked_at.is_(None)).values(revoked_at=now()))
        db.commit()
        raise Unauthorized("Session was revoked", code="refresh_reused")
    if token.expires_at <= now():
        raise Unauthorized("Session expired", code="token_expired")
    employee = db.get(Employee, token.employee_id)
    if employee is None or not employee.is_active:
        raise Unauthorized("Account is not active")
    token.revoked_at = now()
    issue_refresh(db, response, employee, family_id=token.family_id)
    return employee


def revoke_refresh(db: Session, cookie: str | None) -> None:
    try:
        tenant_part, raw = (cookie or "").split(".", 1)
        set_tenant(db, uuid.UUID(tenant_part))
    except ValueError:
        return
    db.execute(update(RefreshToken).where(RefreshToken.token_hash == sha256_hex(raw)).values(revoked_at=now()))
