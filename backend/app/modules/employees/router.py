import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends
from pydantic import EmailStr, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.audit import audit
from app.core.deps import Ctx, Principal, get_ctx, require, utcnow
from app.core.errors import AppError, Conflict, Forbidden
from app.core.permissions import (
    ALL_PERMISSIONS,
    PERMISSION_DESCRIPTIONS,
    ROLE_TEMPLATES,
    P,
)
from app.core.schemas import Pin, Schema, ShortName, Stamped
from app.core.security import hash_password, pin_lookup_key
from app.models import Employee, EmployeeLocation, Location, Role
from app.models.enums import Department
from app.modules.auth.schemas import Password
from app.modules.common import apply_patch, get_or_404, sync_links
from app.modules.platform.entitlements import check_limit

router = APIRouter(tags=["employees"])


# ---------- schemas ----------
class PermissionOut(Schema):
    code: str
    description: str


def _valid_perms(v: list[str] | None) -> list[str] | None:
    if v is None:
        return v
    bad = sorted(set(v) - set(ALL_PERMISSIONS))
    if bad:
        raise ValueError(f"unknown permissions: {', '.join(bad)}")
    return sorted(set(v))


class RoleIn(Schema):
    name: ShortName
    description: str | None = Field(default=None, max_length=300)
    permissions: list[str] = []
    all_locations: bool = False
    department: Department | None = None
    _v = field_validator("permissions")(classmethod(lambda cls, v: _valid_perms(v)))


class RolePatch(Schema):
    name: ShortName | None = None
    description: str | None = Field(default=None, max_length=300)
    permissions: list[str] | None = None
    all_locations: bool | None = None
    department: Department | None = None
    _v = field_validator("permissions")(classmethod(lambda cls, v: _valid_perms(v)))


class RoleOut(Stamped):
    name: str
    description: str | None
    permissions: list[str]
    all_locations: bool
    is_system: bool
    department: Department | None = None
    employee_count: int = 0


class RoleTemplateOut(Schema):
    name: str
    description: str
    permissions: list[str]
    all_locations: bool
    department: Department


def _local_today(ctx: Ctx, e: Employee) -> date:
    """Today where the employee works (their first location), else where the owner signed up."""
    from zoneinfo import ZoneInfo

    lid = next(iter(e.location_ids), None)
    loc = ctx.db.get(Location, lid) if lid else ctx.db.scalar(select(Location).order_by(Location.created_at))
    return utcnow().astimezone(ZoneInfo(loc.timezone)).date() if loc else utcnow().date()


class EmployeeIn(Schema):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(default="", max_length=100)
    display_name: str | None = Field(default=None, max_length=60)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    password: Password | None = None
    pin: Pin | None = None
    role_id: uuid.UUID
    location_ids: list[uuid.UUID] = []
    is_active: bool = True
    hourly_rate_cents: int | None = Field(default=None, ge=0, le=100_000)  # labour cost; needs analytics.labour
    hired_on: date | None = None  # turnover reports (Phase 7b)
    ended_on: date | None = None


class EmployeePatch(Schema):
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    display_name: str | None = Field(default=None, max_length=60)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    password: Password | None = None
    role_id: uuid.UUID | None = None
    location_ids: list[uuid.UUID] | None = None
    is_active: bool | None = None
    hourly_rate_cents: int | None = Field(default=None, ge=0, le=100_000)
    hired_on: date | None = None
    ended_on: date | None = None


class EmployeeOut(Stamped):
    first_name: str
    last_name: str
    display_name: str | None
    email: str | None
    phone: str | None
    role_id: uuid.UUID
    location_ids: list[uuid.UUID]
    is_active: bool
    has_pin: bool
    has_password: bool
    last_login_at: datetime | None
    hourly_rate_cents: int | None = None  # only shown to users with analytics.labour
    hired_on: date | None = None
    ended_on: date | None = None

    @classmethod
    def of(cls, e: Employee, p: Principal | None = None) -> "EmployeeOut":
        return cls.model_validate({**{k: getattr(e, k) for k in (
            "id", "created_at", "updated_at", "first_name", "last_name", "display_name", "email", "phone",
            "role_id", "location_ids", "is_active", "has_pin", "last_login_at", "hired_on", "ended_on")},
            "has_password": e.password_hash is not None,
            "hourly_rate_cents": e.hourly_rate_cents if p is not None and p.has(P.ANALYTICS_LABOUR) else None})


class PinIn(Schema):
    pin: Pin


# ---------- guards ----------
def _guard_role_grant(p: Principal, perms: list[str], all_locations: bool) -> None:
    """Nobody can create/assign a role that is more powerful than their own."""
    extra = set(perms) - p.permissions - set(p.plan_withheld)  # held by the role, only paused by the plan
    if extra:
        raise Forbidden("You cannot grant permissions you do not hold", code="privilege_escalation",
                        details={"permissions": sorted(extra)})
    if all_locations and not p.all_locations:
        raise Forbidden("You cannot grant access to all locations", code="privilege_escalation")


def _guard_manage_employee(ctx: Ctx, e: Employee) -> None:
    _guard_role_grant(ctx.principal, e.role.permissions or [], e.role.all_locations)
    if not ctx.principal.all_locations and not set(e.location_ids) <= ctx.principal.location_ids:
        raise Forbidden("Employee works at locations you cannot manage", code="location_denied")


def _check_locations(ctx: Ctx, ids: list[uuid.UUID]) -> None:
    for lid in ids:
        get_or_404(ctx.db, Location, lid, "Location")
        ctx.principal.require_location(lid)


def _owner_level(role: Role) -> bool:
    return role.all_locations and P.ROLES_MANAGE in (role.permissions or [])


def _would_leave_no_owner(ctx: Ctx, e: Employee, new_role: Role | None, deactivating: bool) -> bool:
    """Keep at least one active employee who can manage roles at every location."""
    if not _owner_level(e.role):
        return False
    if not deactivating and new_role is not None and _owner_level(new_role):
        return False
    others = ctx.db.scalar(
        select(func.count()).select_from(Employee).join(Role).where(
            Employee.is_active.is_(True), Role.all_locations.is_(True),
            Role.permissions.contains([P.ROLES_MANAGE.value]), Employee.id != e.id))
    return others == 0


# ---------- permissions & roles ----------
@router.get("/permissions", response_model=list[PermissionOut])
def list_permissions(_: Ctx = Depends(get_ctx)):
    return [PermissionOut(code=c, description=PERMISSION_DESCRIPTIONS[c]) for c in ALL_PERMISSIONS]


@router.get("/roles/templates", response_model=list[RoleTemplateOut])
def role_templates(_: Ctx = Depends(require(P.ROLES_MANAGE))):
    """Starting points for new roles: the form is filled in from one, then saved as a normal role."""
    return [RoleTemplateOut(name=n, description=d, permissions=sorted(str(p) for p in perms), all_locations=a,
                            department=Department(dep)) for n, (d, perms, a, dep) in ROLE_TEMPLATES.items()]


@router.get("/roles", response_model=list[RoleOut])
def list_roles(ctx: Ctx = Depends(get_ctx)):
    counts = dict(ctx.db.execute(select(Employee.role_id, func.count()).group_by(Employee.role_id)).all())
    roles = ctx.db.scalars(select(Role).order_by(Role.is_system.desc(), Role.name)).all()
    return [RoleOut.model_validate(r).model_copy(update={"employee_count": counts.get(r.id, 0)}) for r in roles]


@router.post("/roles", response_model=RoleOut, status_code=201)
def create_role(body: RoleIn, ctx: Ctx = Depends(require(P.ROLES_MANAGE))):
    _guard_role_grant(ctx.principal, body.permissions, body.all_locations)
    role = Role(**body.model_dump())
    ctx.db.add(role)
    try:
        ctx.db.flush()
    except IntegrityError:
        raise Conflict("A role with this name exists") from None
    audit(ctx, "role.created", entity_type="role", entity_id=role.id, data=body.model_dump())
    ctx.db.commit()
    return role


@router.patch("/roles/{role_id}", response_model=RoleOut)
def patch_role(role_id: uuid.UUID, body: RolePatch, ctx: Ctx = Depends(require(P.ROLES_MANAGE))):
    role = get_or_404(ctx.db, Role, role_id, "Role")
    if role.is_system and role.name == "Owner":
        raise AppError("The Owner role cannot be changed", code="role_locked")
    _guard_role_grant(ctx.principal, role.permissions, role.all_locations)
    data = body.model_dump(exclude_unset=True, exclude_none=True)
    _guard_role_grant(ctx.principal, data.get("permissions", []), data.get("all_locations", False))
    if role.is_system and "name" in data and data["name"] != role.name:
        raise AppError("System roles cannot be renamed", code="role_locked")
    changes = apply_patch(role, data)
    try:
        ctx.db.flush()
    except IntegrityError:
        raise Conflict("A role with this name exists") from None
    audit(ctx, "role.updated", entity_type="role", entity_id=role.id, data=changes)
    ctx.db.commit()
    return role


@router.delete("/roles/{role_id}", status_code=204)
def delete_role(role_id: uuid.UUID, ctx: Ctx = Depends(require(P.ROLES_MANAGE))):
    role = get_or_404(ctx.db, Role, role_id, "Role")
    if role.is_system:
        raise AppError("System roles cannot be deleted", code="role_locked")
    if ctx.db.scalar(select(Employee.id).where(Employee.role_id == role.id).limit(1)):
        raise Conflict("Role is assigned to employees", code="in_use")
    audit(ctx, "role.deleted", entity_type="role", entity_id=role.id, data={"name": role.name})
    ctx.db.delete(role)
    ctx.db.commit()


# ---------- employees ----------
@router.get("/employees", response_model=list[EmployeeOut])
def list_employees(location_id: uuid.UUID | None = None, include_inactive: bool = False,
                   ctx: Ctx = Depends(require(P.EMPLOYEES_MANAGE))):
    q = select(Employee).order_by(Employee.first_name, Employee.last_name)
    if not include_inactive:
        q = q.where(Employee.is_active.is_(True))
    rows = ctx.db.scalars(q).all()
    p = ctx.principal
    out = []
    for e in rows:
        locs = set(e.location_ids)
        if location_id and location_id not in locs and not e.role.all_locations:
            continue
        if not p.all_locations and not (locs & p.location_ids):
            continue
        out.append(EmployeeOut.of(e, p))
    return out


@router.post("/employees", response_model=EmployeeOut, status_code=201)
def create_employee(body: EmployeeIn, ctx: Ctx = Depends(require(P.EMPLOYEES_MANAGE))):
    role = get_or_404(ctx.db, Role, body.role_id, "Role")
    _guard_role_grant(ctx.principal, role.permissions, role.all_locations)
    if not role.all_locations and not body.location_ids:
        raise AppError("Assign at least one location", code="location_required")
    _check_locations(ctx, body.location_ids)
    if body.password and not body.email:
        raise AppError("A password requires an email address", code="email_required")
    if body.hourly_rate_cents is not None:
        ctx.principal.require(P.ANALYTICS_LABOUR)
    if body.is_active:
        check_limit(ctx.db, ctx.tenant_id, "staff")
    e = Employee(
        role_id=role.id, first_name=body.first_name, last_name=body.last_name, display_name=body.display_name,
        email=body.email.lower() if body.email else None, phone=body.phone, is_active=body.is_active,
        password_hash=hash_password(body.password) if body.password else None,
        pin_lookup=pin_lookup_key(ctx.tenant_id, body.pin) if body.pin else None,
        hourly_rate_cents=body.hourly_rate_cents, hired_on=body.hired_on, ended_on=body.ended_on,
    )
    e.location_links = [EmployeeLocation(location_id=lid) for lid in dict.fromkeys(body.location_ids)]
    ctx.db.add(e)
    try:
        ctx.db.flush()
    except IntegrityError as exc:
        raise Conflict(_dup_message(exc), code="duplicate") from None
    audit(ctx, "employee.created", entity_type="employee", entity_id=e.id,
          data={"name": f"{e.first_name} {e.last_name}".strip(), "role": role.name})
    ctx.db.commit()
    ctx.db.refresh(e)
    return EmployeeOut.of(e, ctx.principal)


def _dup_message(exc: IntegrityError) -> str:
    msg = str(exc.orig)
    if "pin_lookup" in msg:
        return "This PIN is already in use; choose another"
    if "email" in msg:
        return "This email is already in use"
    return "Duplicate value"


@router.get("/employees/{employee_id}", response_model=EmployeeOut)
def get_employee(employee_id: uuid.UUID, ctx: Ctx = Depends(require(P.EMPLOYEES_MANAGE))):
    e = get_or_404(ctx.db, Employee, employee_id, "Employee")
    _guard_manage_employee(ctx, e)
    return EmployeeOut.of(e, ctx.principal)


@router.patch("/employees/{employee_id}", response_model=EmployeeOut)
def patch_employee(employee_id: uuid.UUID, body: EmployeePatch, ctx: Ctx = Depends(require(P.EMPLOYEES_MANAGE))):
    e = get_or_404(ctx.db, Employee, employee_id, "Employee")
    _guard_manage_employee(ctx, e)
    data = body.model_dump(exclude_unset=True)
    new_role = None
    if data.get("role_id") and data["role_id"] != e.role_id:
        new_role = get_or_404(ctx.db, Role, data["role_id"], "Role")
        _guard_role_grant(ctx.principal, new_role.permissions, new_role.all_locations)
    deactivating = data.get("is_active") is False and e.is_active
    if (deactivating or new_role) and e.id == ctx.principal.employee_id:
        raise AppError("You cannot deactivate yourself or change your own role", code="self_change")
    if (deactivating or new_role) and _would_leave_no_owner(ctx, e, new_role, deactivating):
        raise AppError("At least one active owner-level account is required", code="last_owner")
    if deactivating and not data.get("ended_on") and e.ended_on is None:  # turnover counts from the end date
        data["ended_on"] = _local_today(ctx, e)
    if data.get("is_active") is True and not e.is_active:
        check_limit(ctx.db, ctx.tenant_id, "staff")
        if "ended_on" not in data:
            data["ended_on"] = None  # rehired
    hired, ended = data.get("hired_on", e.hired_on), data.get("ended_on", e.ended_on)
    if hired and ended and ended < hired:
        raise AppError("The end date is before the start date", code="invalid_dates")

    changes: dict = {}
    if "hourly_rate_cents" in data:
        ctx.principal.require(P.ANALYTICS_LABOUR)
        if data["hourly_rate_cents"] != e.hourly_rate_cents:
            e.hourly_rate_cents = data["hourly_rate_cents"]
            changes["hourly_rate"] = "changed"  # the amount itself stays out of the audit log
        del data["hourly_rate_cents"]
    if "location_ids" in data and data["location_ids"] is not None:
        _check_locations(ctx, data["location_ids"])
        sync_links(e.location_links, data["location_ids"], "location_id", lambda lid: EmployeeLocation(location_id=lid))
        changes["location_ids"] = [str(x) for x in data["location_ids"]]
    if data.get("password"):
        if not (data.get("email") or e.email):
            raise AppError("A password requires an email address", code="email_required")
        e.password_hash = hash_password(data["password"])
        changes["password"] = "changed"
    if "email" in data:
        data["email"] = data["email"].lower() if data["email"] else None
        if data["email"] is None:
            e.password_hash = None  # no email = no admin sign-in
    nullable = ("email", "display_name", "phone", "hired_on", "ended_on")
    changes |= apply_patch(e, {k: v for k, v in data.items() if k not in ("location_ids", "password")
                               and (v is not None or k in nullable)})
    if new_role:
        e.role = new_role
    try:
        ctx.db.flush()
    except IntegrityError as exc:
        raise Conflict(_dup_message(exc), code="duplicate") from None
    audit(ctx, "employee.updated", entity_type="employee", entity_id=e.id, data=changes)
    ctx.db.commit()
    ctx.db.refresh(e)
    return EmployeeOut.of(e, ctx.principal)


@router.put("/employees/{employee_id}/pin", status_code=204)
def set_pin(employee_id: uuid.UUID, body: PinIn, ctx: Ctx = Depends(require(P.EMPLOYEES_MANAGE))):
    e = get_or_404(ctx.db, Employee, employee_id, "Employee")
    _guard_manage_employee(ctx, e)
    e.pin_lookup = pin_lookup_key(ctx.tenant_id, body.pin)
    try:
        ctx.db.flush()
    except IntegrityError:
        raise Conflict("This PIN is already in use; choose another", code="duplicate") from None
    audit(ctx, "employee.pin_set", entity_type="employee", entity_id=e.id)
    ctx.db.commit()


@router.delete("/employees/{employee_id}/pin", status_code=204)
def clear_pin(employee_id: uuid.UUID, ctx: Ctx = Depends(require(P.EMPLOYEES_MANAGE))):
    e = get_or_404(ctx.db, Employee, employee_id, "Employee")
    _guard_manage_employee(ctx, e)
    e.pin_lookup = None
    audit(ctx, "employee.pin_cleared", entity_type="employee", entity_id=e.id)
    ctx.db.commit()
