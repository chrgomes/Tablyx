"""Request context: authenticated principal + tenant-bound database session."""
import ipaddress
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

import jwt
from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.db import get_db, set_tenant
from app.core.errors import Forbidden, Unauthorized
from app.core.permissions import P
from app.models import Device, Employee
from app.models.enums import DeviceStatus


@dataclass
class Principal:
    tenant_id: uuid.UUID
    employee_id: uuid.UUID | None  # None for device-only principals (kitchen screens)
    scope: str  # "admin" (email/password) | "pos" (PIN on a registered device) | "device" (KDS/board) | "support"
    permissions: frozenset[str]
    all_locations: bool
    location_ids: frozenset[uuid.UUID]
    location_id: uuid.UUID | None = None  # pos scope: the device's location
    device_id: uuid.UUID | None = None
    employee: Employee | None = field(default=None, repr=False)
    features: frozenset[str] = frozenset()  # the tenant plan's features (Phase 8)
    plan_withheld: dict[str, str] = field(default_factory=dict, repr=False)  # permission -> feature not in the plan
    support: dict | None = field(default=None, repr=False)  # scope "support": grant id, until, staff name (8c)

    def has(self, perm: str) -> bool:
        return perm in self.permissions

    def require(self, perm: str) -> None:
        if perm in self.plan_withheld:
            from app.modules.platform.entitlements import feature_error

            raise feature_error(self.plan_withheld[perm])
        if not self.has(perm):
            raise Forbidden(f"Missing permission: {perm}", code="permission_denied", details={"permission": perm})

    def can_access_location(self, location_id: uuid.UUID) -> bool:
        if self.scope == "pos":
            return location_id == self.location_id
        return self.all_locations or location_id in self.location_ids

    def require_location(self, location_id: uuid.UUID) -> None:
        if not self.can_access_location(location_id):
            raise Forbidden("No access to this location", code="location_denied")


@dataclass
class Ctx:
    db: Session
    principal: Principal
    ip: str | None

    @property
    def tenant_id(self) -> uuid.UUID:
        return self.principal.tenant_id


def client_ip(request: Request) -> str | None:
    """Peer address as seen by the app. Behind a load balancer run uvicorn with --proxy-headers
    and --forwarded-allow-ips so this is the real client address."""
    host = request.client.host if request.client else None
    try:
        return str(ipaddress.ip_address(host)) if host else None
    except ValueError:
        return None


def _bearer(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise Unauthorized("Authentication required")
    return token


def load_principal(db: Session, claims: dict) -> Principal:
    tenant_id = uuid.UUID(claims["tid"])
    set_tenant(db, tenant_id)
    employee = db.get(Employee, uuid.UUID(claims["sub"]))
    if employee is None or not employee.is_active:
        raise Unauthorized("Account is not active")
    from app.models import Tenant
    from app.models.enums import TenantStatus

    tenant = db.get(Tenant, tenant_id)
    if tenant is None or tenant.status in (TenantStatus.SUSPENDED, TenantStatus.CANCELLED):
        raise Forbidden("This account is suspended", code="tenant_suspended")

    scope = claims.get("scope", "admin")
    location_id = device_id = None
    if scope == "pos":
        device_id = uuid.UUID(claims["dev"])
        device = db.get(Device, device_id)
        if device is None or device.status != DeviceStatus.ACTIVE:
            raise Unauthorized("This device is no longer registered", code="device_revoked")
        location_id = device.location_id

    from app.modules.platform.entitlements import features_of, withheld

    role = employee.role
    features = features_of(db, tenant)
    blocked = {p: f for p, f in withheld(features).items() if p in (role.permissions or [])}
    return Principal(
        tenant_id=tenant_id,
        employee_id=employee.id,
        scope=scope,
        permissions=frozenset(role.permissions or []) - set(blocked),
        features=features,
        plan_withheld=blocked,
        all_locations=role.all_locations,
        location_ids=frozenset(employee.location_ids),
        location_id=location_id,
        device_id=device_id,
        employee=employee,
    )


READ_METHODS = ("GET", "HEAD", "OPTIONS")


def get_ctx(request: Request, db: Session = Depends(get_db)) -> Ctx:
    from app.core.security import decode_jwt

    token = _bearer(request)
    try:
        claims = decode_jwt(token, "access")
    except jwt.ExpiredSignatureError:
        if jwt.decode(token, options={"verify_signature": False}).get("typ") == "support":  # only picks the message
            raise Unauthorized("The support session has ended", code="support_ended") from None
        raise Unauthorized("Session expired", code="token_expired") from None
    except (jwt.InvalidTokenError, KeyError, ValueError):
        claims = None
    if claims is None:  # Tablyx support viewing the account under the restaurant's grant (Phase 8c)
        from app.modules.platform import support

        principal = support.load_principal(db, token, request.method)
        support.record_view(principal, request, client_ip(request))
        return Ctx(db=db, principal=principal, ip=client_ip(request))
    principal = load_principal(db, claims)
    return Ctx(db=db, principal=principal, ip=client_ip(request))


def require(*perms: P):
    """Dependency factory: authenticated context holding all given permissions."""

    def _dep(ctx: Ctx = Depends(get_ctx)) -> Ctx:
        for p in perms:
            ctx.principal.require(p)
        return ctx

    return _dep


def require_pos(*perms: P):
    """Dependency factory for terminal endpoints: PIN session on a registered device."""

    def _dep(ctx: Ctx = Depends(get_ctx)) -> Ctx:
        if ctx.principal.scope != "pos":
            raise Forbidden("This action must be performed from a registered POS terminal", code="pos_only")
        for p in perms:
            ctx.principal.require(p)
        if P.ORDERS_CREATE in perms or P.PAYMENTS_TAKE in perms:
            from app.modules.staff.service import require_on_clock

            require_on_clock(ctx)  # locations can require clocking in before orders and payments
        return ctx

    return _dep


def utcnow() -> datetime:
    return datetime.now(UTC)
