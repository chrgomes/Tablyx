import uuid
from datetime import timedelta

import jwt
from fastapi import APIRouter, Cookie, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import record
from app.core.config import get_settings
from app.core.db import get_db, set_tenant
from app.core.deps import Ctx, client_ip, get_ctx
from app.core.errors import Conflict, Forbidden, Unauthorized
from app.core.permissions import P
from app.core.ratelimit import login_limiter, pin_limiter, register_limiter
from app.core.security import decode_jwt, pin_lookup_key, sha256_hex, verify_password
from app.models import Device, Employee, Plan, Tenant
from app.models.enums import DeviceRole, DeviceStatus, TenantStatus
from app.modules.auth import service as svc
from app.modules.auth.schemas import (
    LoginIn,
    MeOut,
    PinLoginIn,
    RegisterTenantIn,
    TokenOut,
)
from app.modules.platform import invites
from app.modules.tenants.service import create_tenant

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=TokenOut, status_code=201)
def register_tenant(body: RegisterTenantIn, request: Request, response: Response, db: Session = Depends(get_db)):
    """Self-service sign-up: creates a tenant (trial) with its first restaurant, location and owner. While sign-up is
    by invitation (``signup_mode`` invite), it needs a valid beta invite; the invite decides the plan and marks the
    tenant as a beta tester until its "free until" date."""
    register_limiter.hit(client_ip(request) or "?")
    invite = None
    if body.invite:
        invite = invites.claim(db, body.invite, body.email)
    elif get_settings().signup_mode == "invite":
        raise Forbidden("Tablyx is in beta: sign-up needs an invite link", code="invite_required")
    try:
        tenant, owner = create_tenant(db, body, plan_code=invite.plan_code if invite else None)
        if invite:
            invites.mark_used(db, invite, tenant, client_ip(request))
        record(db, "tenant.registered", actor_employee_id=owner.id, entity_type="tenant", entity_id=tenant.id,
               ip=client_ip(request))
        token, exp = svc.issue_access(owner, "admin")
        svc.issue_refresh(db, response, owner)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise Conflict("An account with this email already exists", code="email_taken") from None
    return TokenOut(access_token=token, expires_at=exp, scope="admin")


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    s = get_settings()
    login_limiter.hit(f"{client_ip(request)}:{body.email.lower()}")
    resolved = svc.resolve_email(db, body.email)
    if resolved is None:
        verify_password(body.password, None)  # equalise timing
        raise Unauthorized("Invalid email or password", code="invalid_credentials")
    employee_id, tenant_id = resolved
    db.rollback()  # start a fresh transaction bound to the tenant
    set_tenant(db, tenant_id)
    employee = db.get(Employee, employee_id, with_for_update=True)
    if employee is None:
        raise Unauthorized("Invalid email or password", code="invalid_credentials")
    if employee.locked_until and employee.locked_until > svc.now():
        raise Unauthorized("Account temporarily locked after failed attempts", code="account_locked")
    if not verify_password(body.password, employee.password_hash):
        employee.failed_login_count += 1
        if employee.failed_login_count >= s.login_max_failures:
            employee.locked_until = svc.now() + timedelta(minutes=s.login_lockout_minutes)
            employee.failed_login_count = 0
        record(db, "auth.login_failed", actor_employee_id=employee.id, ip=client_ip(request))
        db.commit()
        raise Unauthorized("Invalid email or password", code="invalid_credentials")
    if not employee.is_active:
        raise Unauthorized("Account is not active", code="account_inactive")
    tenant = db.get(Tenant, tenant_id)
    if tenant.status in (TenantStatus.SUSPENDED, TenantStatus.CANCELLED):
        raise Forbidden("This account is suspended", code="tenant_suspended")
    employee.failed_login_count = 0
    employee.locked_until = None
    employee.last_login_at = svc.now()
    token, exp = svc.issue_access(employee, "admin")
    svc.issue_refresh(db, response, employee)
    record(db, "auth.login", actor_employee_id=employee.id, ip=client_ip(request))
    db.commit()
    return TokenOut(access_token=token, expires_at=exp, scope="admin")


@router.post("/refresh", response_model=TokenOut)
def refresh(response: Response, db: Session = Depends(get_db), pos_refresh: str | None = Cookie(default=None)):
    employee = svc.rotate_refresh(db, response, pos_refresh)
    token, exp = svc.issue_access(employee, "admin")
    db.commit()
    return TokenOut(access_token=token, expires_at=exp, scope="admin")


@router.post("/logout", status_code=204)
def logout(response: Response, db: Session = Depends(get_db), pos_refresh: str | None = Cookie(default=None)):
    svc.revoke_refresh(db, pos_refresh)
    db.commit()
    svc.clear_refresh_cookie(response)


def device_from_cookie(db: Session, cookie: str | None) -> Device:
    """Authenticate the terminal itself from its HttpOnly device cookie."""
    if not cookie:
        raise Unauthorized("This terminal is not registered", code="device_not_registered")
    try:
        claims = decode_jwt(cookie, "device")
        tenant_id, device_id = uuid.UUID(claims["tid"]), uuid.UUID(claims["dev"])
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise Unauthorized("This terminal is not registered", code="device_not_registered") from None
    set_tenant(db, tenant_id)
    device = db.get(Device, device_id)
    if device is None or device.token_hash != sha256_hex(claims["jti"]):
        raise Unauthorized("This terminal is not registered", code="device_not_registered")
    if device.status != DeviceStatus.ACTIVE:
        raise Unauthorized("This terminal has been disabled", code="device_disabled")
    return device


@router.post("/pin-login", response_model=TokenOut)
def pin_login(body: PinLoginIn, request: Request, db: Session = Depends(get_db),
              pos_device: str | None = Cookie(default=None)):
    s = get_settings()
    device = device_from_cookie(db, pos_device)
    if device.role != DeviceRole.POS:
        raise Forbidden("This screen is not a POS terminal", code="wrong_device_role")
    pin_limiter.hit(str(device.id))
    if device.pin_locked_until and device.pin_locked_until > svc.now():
        raise Unauthorized("Too many incorrect PINs; terminal locked briefly", code="pin_locked")
    employee = db.scalar(select(Employee).where(Employee.pin_lookup == pin_lookup_key(device.tenant_id, body.pin)))
    ok = (
        employee is not None and employee.is_active
        and P.POS_ACCESS in (employee.role.permissions or [])
        and (employee.role.all_locations or device.location_id in employee.location_ids)
    )
    if not ok:
        device.failed_pin_count += 1
        if device.failed_pin_count >= s.login_max_failures:
            device.pin_locked_until = svc.now() + timedelta(minutes=5)
            device.failed_pin_count = 0
        record(db, "auth.pin_failed", actor_device_id=device.id, location_id=device.location_id, ip=client_ip(request))
        db.commit()
        raise Unauthorized("Incorrect PIN", code="invalid_pin")
    tenant = db.get(Tenant, device.tenant_id)
    if tenant.status in (TenantStatus.SUSPENDED, TenantStatus.CANCELLED):
        raise Forbidden("This account is suspended", code="tenant_suspended")
    device.failed_pin_count = 0
    device.last_seen_at = svc.now()
    employee.last_login_at = svc.now()
    token, exp = svc.issue_access(employee, "pos", device_id=device.id, location_id=device.location_id)
    record(db, "auth.pin_login", actor_employee_id=employee.id, actor_device_id=device.id,
           location_id=device.location_id, ip=client_ip(request))
    db.commit()
    return TokenOut(access_token=token, expires_at=exp, scope="pos")


@router.get("/me", response_model=MeOut)
def me(ctx: Ctx = Depends(get_ctx)):
    p, e = ctx.principal, ctx.principal.employee
    tenant = ctx.db.get(Tenant, p.tenant_id)
    if e is None:  # a support view (8c): Tablyx support, read-only, under the restaurant's grant
        who = {"employee_id": None, "first_name": "Tablyx", "last_name": "support", "display_name": "Tablyx support",
               "email": None, "role_id": None, "role_name": "Support (read-only)"}
    else:
        who = {"employee_id": e.id, "first_name": e.first_name, "last_name": e.last_name,
               "display_name": e.display_name, "email": e.email, "role_id": e.role_id, "role_name": e.role.name}
    return MeOut(
        **who, permissions=sorted(p.permissions),
        all_locations=p.all_locations, location_ids=sorted(p.location_ids), scope=p.scope,
        tenant_id=tenant.id, tenant_name=tenant.name, tenant_status=tenant.status,
        location_id=p.location_id, device_id=p.device_id,
        plan_code=tenant.plan_code, plan_name=ctx.db.get(Plan, tenant.plan_code).name, features=sorted(p.features),
        beta_until=tenant.beta_until, billing=_billing_summary(ctx.db, tenant), support=p.support,
    )


def _billing_summary(db, tenant: Tenant) -> dict:  # noqa: ANN001
    """For the admin banner and the POS (8b): trial days left, past due, or read-only and why."""
    from app.modules.platform import billing

    st = billing.status_for(db, tenant)
    return {"state": st.state, "reason": st.reason, "days_left": st.days_left, "trial_ends_at": st.trial_ends_at,
            "grace_ends_at": st.grace_ends_at, "read_only": st.read_only, "message": st.message}
