"""The restaurant's own view of its plan (Phase 8a): plan, limits and usage, features, and the plans it could move
to. Choosing and paying for a plan arrives with billing (8b); until then platform staff change plans."""
from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.core.deps import Ctx, get_ctx
from app.models import Plan, Tenant
from app.modules.platform import entitlements
from app.modules.platform.plans import FEATURES

router = APIRouter(tags=["subscription"])


@router.get("/subscription")
def subscription(ctx: Ctx = Depends(get_ctx)):
    tenant = ctx.db.get(Tenant, ctx.tenant_id)
    ent = entitlements.load(ctx.db, tenant)
    plans = ctx.db.scalars(select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.sort_order)).all()
    return {
        **ent.as_dict(), "status": tenant.status.value, "beta_until": tenant.beta_until,
        "feature_labels": {c: label for c, (label, _) in FEATURES.items()},
        "plans": [{"code": p.code, "name": p.name, "description": p.description, "price_cents": p.price_cents,
                   "extra_location_price_cents": p.extra_location_price_cents,
                   "included_locations": p.included_locations, "max_locations": p.max_locations,
                   "max_devices": p.max_devices, "devices_per_location": p.devices_per_location,
                   "max_staff": p.max_staff, "features": p.features, "current": p.code == tenant.plan_code}
                  for p in plans],
    }
