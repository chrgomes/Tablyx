"""What a tenant's plan allows: limits on locations, devices and staff, and features. Overrides from platform staff
add to the plan for one tenant until they end. Every check runs in the tenant's own database context."""
import uuid
from dataclasses import dataclass
from datetime import date

from fastapi import Depends
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import Forbidden
from app.models import Device, Employee, Location, Plan, Tenant, TenantOverride
from app.models.enums import DeviceStatus
from app.modules.platform.plans import FEATURES, LIMIT_KINDS


@dataclass
class Entitlements:
    plan: Plan
    features: frozenset[str]
    limits: dict[str, int | None]  # kind -> allowed (None = unlimited)
    usage: dict[str, int]

    def has(self, feature: str) -> bool:
        return feature in self.features

    def as_dict(self) -> dict:
        return {
            "plan": {"code": self.plan.code, "name": self.plan.name, "price_cents": self.plan.price_cents},
            "features": sorted(self.features),
            "limits": [{"kind": k, "label": LIMIT_KINDS[k], "used": self.usage[k], "allowed": self.limits[k]}
                       for k in LIMIT_KINDS],
        }


def active_overrides(db: Session, today: date | None = None) -> list[TenantOverride]:
    today = today or date.today()
    return list(db.scalars(select(TenantOverride).where(
        TenantOverride.ended_at.is_(None),
        or_(TenantOverride.ends_on.is_(None), TenantOverride.ends_on >= today))))


def usage(db: Session) -> dict[str, int]:
    return {
        "locations": db.scalar(select(func.count()).select_from(Location).where(Location.is_active.is_(True))) or 0,
        "devices": db.scalar(select(func.count()).select_from(Device)
                             .where(Device.status == DeviceStatus.ACTIVE)) or 0,
        "staff": db.scalar(select(func.count()).select_from(Employee).where(Employee.is_active.is_(True))) or 0,
    }


def features_of(db: Session, tenant: Tenant) -> frozenset[str]:
    """The plan's features plus feature overrides (cheap: used on every request)."""
    plan = db.get(Plan, tenant.plan_code)
    extra = db.scalars(select(TenantOverride.feature).where(
        TenantOverride.kind == "feature", TenantOverride.ended_at.is_(None),
        or_(TenantOverride.ends_on.is_(None), TenantOverride.ends_on >= date.today()))).all()
    return frozenset(plan.features or []) | {f for f in extra if f}


def tenant_features(db: Session) -> frozenset[str]:
    """Features of the tenant the session is bound to (background jobs)."""
    return features_of(db, db.get(Tenant, db.info["tenant_id"]))


def withheld(features: frozenset[str]) -> dict[str, str]:
    """permission -> the feature that would allow it, for features not in the plan."""
    return {perm: code for code, (_, perms) in FEATURES.items() if code not in features for perm in perms}


def load(db: Session, tenant: Tenant | uuid.UUID) -> Entitlements:
    """Entitlements of the session's tenant (the session must already be bound to it)."""
    if not isinstance(tenant, Tenant):
        tenant = db.get(Tenant, tenant)
    plan = db.get(Plan, tenant.plan_code)
    overrides = active_overrides(db)
    used = usage(db)
    extra = {k: sum(o.amount or 0 for o in overrides if o.kind == k) for k in LIMIT_KINDS}
    devices = plan.max_devices
    if devices is None and plan.devices_per_location is not None:
        devices = plan.devices_per_location * max(used["locations"], 1)
    base = {"locations": plan.max_locations, "devices": devices, "staff": plan.max_staff}
    limits = {k: None if base[k] is None else base[k] + extra[k] for k in LIMIT_KINDS}
    features = frozenset(plan.features or []) | {o.feature for o in overrides if o.kind == "feature" and o.feature}
    return Entitlements(plan=plan, features=features, limits=limits, usage=used)


def check_limit(db: Session, tenant_id: uuid.UUID, kind: str, adding: int = 1) -> None:
    """Refuse adding one more location, device or staff account over the plan's limit. Existing ones keep working."""
    ent = load(db, tenant_id)
    allowed, used = ent.limits[kind], ent.usage[kind]
    if allowed is not None and used + adding > allowed:
        raise Forbidden(
            f"Your {ent.plan.name} plan allows {allowed} {LIMIT_KINDS[kind]}, and you have {used}. "
            "Existing ones keep working; upgrade your plan to add more.",
            code="plan_limit", details={"kind": kind, "used": used, "allowed": allowed, "plan": ent.plan.code})


def feature_error(feature: str) -> Forbidden:
    return Forbidden(f"{FEATURES[feature][0]} is not included in your plan", code="feature_not_in_plan",
                     details={"feature": feature})


def require_feature_in(db: Session, tenant_id: uuid.UUID, feature: str) -> None:
    if not load(db, tenant_id).has(feature):
        raise feature_error(feature)


def require_feature(feature: str):
    """Route dependency for a feature with no permission of its own (advanced analytics)."""
    from app.core.deps import Ctx, get_ctx

    def _dep(ctx: Ctx = Depends(get_ctx)) -> None:
        if feature not in ctx.principal.features:
            raise feature_error(feature)

    return _dep
