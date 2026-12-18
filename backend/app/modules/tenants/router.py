import uuid

from fastapi import APIRouter, Depends
from pydantic import EmailStr, Field
from sqlalchemy import select

from app.core.audit import audit
from app.core.deps import Ctx, get_ctx, require
from app.core.permissions import P
from app.core.schemas import Name, Schema, Stamped
from app.models import Restaurant, Tenant
from app.modules.common import apply_patch, get_or_404

router = APIRouter(tags=["tenant"])


class TenantOut(Stamped):
    name: str
    slug: str
    status: str
    plan_code: str
    country: str
    currency: str
    timezone: str


class TenantPatch(Schema):
    name: Name | None = None
    timezone: str | None = Field(default=None, max_length=64)


class RestaurantIn(Schema):
    name: Name
    legal_name: str | None = Field(default=None, max_length=200)
    gst_hst_number: str | None = Field(default=None, max_length=30)
    qst_number: str | None = Field(default=None, max_length=30)
    phone: str | None = Field(default=None, max_length=40)
    email: EmailStr | None = None
    website: str | None = Field(default=None, max_length=300)
    is_active: bool = True


class RestaurantPatch(Schema):
    name: Name | None = None
    legal_name: str | None = Field(default=None, max_length=200)
    gst_hst_number: str | None = Field(default=None, max_length=30)
    qst_number: str | None = Field(default=None, max_length=30)
    phone: str | None = Field(default=None, max_length=40)
    email: EmailStr | None = None
    website: str | None = Field(default=None, max_length=300)
    is_active: bool | None = None


class RestaurantOut(Stamped, RestaurantIn):
    pass


@router.get("/tenant", response_model=TenantOut)
def get_tenant(ctx: Ctx = Depends(get_ctx)):
    return ctx.db.get(Tenant, ctx.tenant_id)


@router.patch("/tenant", response_model=TenantOut)
def patch_tenant(body: TenantPatch, ctx: Ctx = Depends(require(P.TENANT_MANAGE))):
    tenant = ctx.db.get(Tenant, ctx.tenant_id)
    changes = apply_patch(tenant, body.model_dump(exclude_unset=True, exclude_none=True))
    audit(ctx, "tenant.updated", entity_type="tenant", entity_id=tenant.id, data=changes)
    ctx.db.commit()
    return tenant


@router.get("/restaurants", response_model=list[RestaurantOut])
def list_restaurants(ctx: Ctx = Depends(get_ctx)):
    return ctx.db.scalars(select(Restaurant).order_by(Restaurant.name)).all()


@router.post("/restaurants", response_model=RestaurantOut, status_code=201)
def create_restaurant(body: RestaurantIn, ctx: Ctx = Depends(require(P.TENANT_MANAGE))):
    r = Restaurant(**body.model_dump())
    ctx.db.add(r)
    ctx.db.flush()
    audit(ctx, "restaurant.created", entity_type="restaurant", entity_id=r.id, data={"name": r.name})
    ctx.db.commit()
    return r


@router.get("/restaurants/{restaurant_id}", response_model=RestaurantOut)
def get_restaurant(restaurant_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    return get_or_404(ctx.db, Restaurant, restaurant_id, "Restaurant")


@router.patch("/restaurants/{restaurant_id}", response_model=RestaurantOut)
def patch_restaurant(restaurant_id: uuid.UUID, body: RestaurantPatch, ctx: Ctx = Depends(require(P.TENANT_MANAGE))):
    r = get_or_404(ctx.db, Restaurant, restaurant_id, "Restaurant")
    changes = apply_patch(r, body.model_dump(exclude_unset=True))
    audit(ctx, "restaurant.updated", entity_type="restaurant", entity_id=r.id, data=changes)
    ctx.db.commit()
    return r
