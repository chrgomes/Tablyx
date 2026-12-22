import uuid
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.audit import audit
from app.core.deps import Ctx, get_ctx, require
from app.core.errors import AppError, Conflict
from app.core.permissions import P
from app.core.schemas import Name, Schema, Stamped
from app.models import (
    Location,
    Product,
    Restaurant,
    TaxCategory,
    TaxRate,
    TaxRateCategory,
)
from app.models.tenancy import BUSINESS_TYPE_DEFAULTS
from app.modules.analytics.business_day import validate_business_hours
from app.modules.common import apply_patch, get_or_404, sync_links
from app.modules.locations.service import seed_location_taxes
from app.modules.locations.tax_defaults import PROVINCES
from app.modules.platform.entitlements import check_limit

router = APIRouter(tags=["locations"])
SERVICE_FIELDS = {"counter_mode", "fire_after_payment", "ask_customer_name", "show_floor", "offline_cash",
                  "truck_stops"}


def _province(v: str | None) -> str | None:
    if v is None:
        return v
    v = v.upper()
    if v not in PROVINCES:
        raise ValueError("must be a Canadian province or territory code")
    return v


class LocationFields(Schema):
    address_line1: str | None = Field(default=None, max_length=200)
    address_line2: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=120)
    postal_code: str | None = Field(default=None, max_length=10)
    phone: str | None = Field(default=None, max_length=40)


def _hours(v: dict | None) -> dict | None:
    return None if v is None else validate_business_hours(v)


BusinessType = Literal["restaurant", "quick_service", "food_truck", "food_cart"]


class ServiceSettings(Schema):
    """How the location works (quick service). Left empty, a setting takes its business type's default."""
    counter_mode: bool | None = None
    fire_after_payment: bool | None = None
    ask_customer_name: bool | None = None
    show_floor: bool | None = None
    offline_cash: bool | None = None  # cash-only offline mode on one tablet; counter service only
    truck_stops: bool | None = None  # sells from truck stops: online ordering, menus and reports follow the stop


class LocationIn(LocationFields, ServiceSettings):
    restaurant_id: uuid.UUID
    name: Name
    province: str
    timezone: str = "America/Toronto"
    is_active: bool = True
    seed_default_taxes: bool = True
    business_hours: dict | None = None  # None = the default hours
    business_type: BusinessType = "restaurant"

    _p = field_validator("province")(classmethod(lambda cls, v: _province(v)))
    _h = field_validator("business_hours")(classmethod(lambda cls, v: _hours(v)))


class LocationPatch(LocationFields, ServiceSettings):
    name: Name | None = None
    province: str | None = None
    timezone: str | None = None
    is_active: bool | None = None
    business_hours: dict | None = None
    business_type: BusinessType | None = None
    # with a new business type: reset the service settings to its defaults (settings sent here still win)
    apply_defaults: bool = False

    _p = field_validator("province")(classmethod(lambda cls, v: _province(v)))
    _h = field_validator("business_hours")(classmethod(lambda cls, v: _hours(v)))


class LocationOut(Stamped, LocationFields):
    restaurant_id: uuid.UUID
    name: str
    province: str
    timezone: str
    business_hours: dict
    business_type: str
    counter_mode: bool
    fire_after_payment: bool
    ask_customer_name: bool
    show_floor: bool
    offline_cash: bool
    truck_stops: bool = False
    is_active: bool


class TaxCategoryIn(Schema):
    code: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    name: Name
    description: str | None = None


class TaxCategoryPatch(Schema):
    name: Name | None = None
    description: str | None = None


class TaxCategoryOut(Stamped):
    code: str
    name: str
    description: str | None


class TaxRateIn(Schema):
    name: str = Field(min_length=1, max_length=40)
    rate_percent: Decimal = Field(ge=0, le=100, decimal_places=4)
    tax_category_ids: list[uuid.UUID]
    sort_order: int = 0
    is_active: bool = True


class TaxRatePatch(Schema):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    rate_percent: Decimal | None = Field(default=None, ge=0, le=100, decimal_places=4)
    tax_category_ids: list[uuid.UUID] | None = None
    sort_order: int | None = None
    is_active: bool | None = None
    needs_review: bool | None = None  # set false to confirm a seeded default


class TaxRateOut(Stamped):
    location_id: uuid.UUID
    name: str
    rate_percent: Decimal
    sort_order: int
    is_active: bool
    needs_review: bool
    tax_category_ids: list[uuid.UUID]

    @classmethod
    def of(cls, r: TaxRate) -> "TaxRateOut":
        return cls.model_validate({**{k: getattr(r, k) for k in (
            "id", "created_at", "updated_at", "location_id", "name", "rate_percent", "sort_order", "is_active",
            "needs_review")}, "tax_category_ids": [c.tax_category_id for c in r.categories]})


# ---- locations ----
@router.get("/locations", response_model=list[LocationOut])
def list_locations(ctx: Ctx = Depends(get_ctx)):
    rows = ctx.db.scalars(select(Location).order_by(Location.name)).all()
    return [loc for loc in rows if ctx.principal.can_access_location(loc.id)]


@router.post("/locations", response_model=LocationOut, status_code=201)
def create_location(body: LocationIn, ctx: Ctx = Depends(require(P.LOCATIONS_MANAGE))):
    if not ctx.principal.all_locations:
        raise AppError("Only users with access to all locations can create locations", code="location_denied")
    get_or_404(ctx.db, Restaurant, body.restaurant_id, "Restaurant")
    check_limit(ctx.db, ctx.tenant_id, "locations")
    service = {**BUSINESS_TYPE_DEFAULTS[body.business_type],
               **body.model_dump(include=SERVICE_FIELDS, exclude_none=True)}
    service["offline_cash"] = service["offline_cash"] and service["counter_mode"]
    loc = Location(**body.model_dump(exclude={"seed_default_taxes", "business_hours", *SERVICE_FIELDS}), **service)
    if body.business_hours:
        loc.business_hours = body.business_hours
    ctx.db.add(loc)
    ctx.db.flush()
    if body.seed_default_taxes:
        seed_location_taxes(ctx.db, loc)
    audit(ctx, "location.created", entity_type="location", entity_id=loc.id, data={"name": loc.name},
          location_id=loc.id)
    ctx.db.commit()
    return loc


@router.get("/locations/{location_id}", response_model=LocationOut)
def get_location(location_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    ctx.principal.require_location(location_id)
    return get_or_404(ctx.db, Location, location_id, "Location")


@router.patch("/locations/{location_id}", response_model=LocationOut)
def patch_location(location_id: uuid.UUID, body: LocationPatch, ctx: Ctx = Depends(require(P.LOCATIONS_MANAGE))):
    ctx.principal.require_location(location_id)
    loc = get_or_404(ctx.db, Location, location_id, "Location")
    if body.is_active and not loc.is_active:  # reopening a location counts against the plan like a new one
        check_limit(ctx.db, ctx.tenant_id, "locations")
    data = body.model_dump(exclude_unset=True, exclude={"business_hours", "apply_defaults"})
    data = {k: v for k, v in data.items() if v is not None or k not in SERVICE_FIELDS | {"business_type"}}
    if body.apply_defaults and body.business_type:
        # changing the type offers its defaults; orders, menus and history are never touched
        data = {**BUSINESS_TYPE_DEFAULTS[body.business_type], **data}
    changes = apply_patch(loc, data)
    if loc.offline_cash and not loc.counter_mode:  # offline mode is for counter service only
        changes["offline_cash"] = [True, False]
        loc.offline_cash = False
    if body.business_hours is not None and body.business_hours != loc.business_hours:
        changes["business_hours"] = [loc.business_hours, body.business_hours]
        loc.business_hours = body.business_hours
    audit(ctx, "location.updated", entity_type="location", entity_id=loc.id, data=changes, location_id=loc.id)
    ctx.db.commit()
    return loc


# ---- tax categories ----
@router.get("/tax-categories", response_model=list[TaxCategoryOut])
def list_tax_categories(ctx: Ctx = Depends(get_ctx)):
    return ctx.db.scalars(select(TaxCategory).order_by(TaxCategory.name)).all()


@router.post("/tax-categories", response_model=TaxCategoryOut, status_code=201)
def create_tax_category(body: TaxCategoryIn, ctx: Ctx = Depends(require(P.TAXES_MANAGE))):
    c = TaxCategory(**body.model_dump())
    ctx.db.add(c)
    try:
        ctx.db.flush()
    except IntegrityError:
        raise Conflict("A tax category with this code exists") from None
    audit(ctx, "tax_category.created", entity_type="tax_category", entity_id=c.id, data=body.model_dump())
    ctx.db.commit()
    return c


@router.patch("/tax-categories/{category_id}", response_model=TaxCategoryOut)
def patch_tax_category(category_id: uuid.UUID, body: TaxCategoryPatch, ctx: Ctx = Depends(require(P.TAXES_MANAGE))):
    c = get_or_404(ctx.db, TaxCategory, category_id, "Tax category")
    changes = apply_patch(c, body.model_dump(exclude_unset=True, exclude_none=True))
    audit(ctx, "tax_category.updated", entity_type="tax_category", entity_id=c.id, data=changes)
    ctx.db.commit()
    return c


@router.delete("/tax-categories/{category_id}", status_code=204)
def delete_tax_category(category_id: uuid.UUID, ctx: Ctx = Depends(require(P.TAXES_MANAGE))):
    c = get_or_404(ctx.db, TaxCategory, category_id, "Tax category")
    if ctx.db.scalar(select(Product.id).where(Product.tax_category_id == c.id).limit(1)):
        raise Conflict("Tax category is used by products", code="in_use")
    ctx.db.delete(c)
    try:
        ctx.db.flush()
    except IntegrityError:
        raise Conflict("Tax category is referenced by past orders", code="in_use") from None
    audit(ctx, "tax_category.deleted", entity_type="tax_category", entity_id=category_id)
    ctx.db.commit()


# ---- tax rates ----
def _check_categories(ctx: Ctx, ids: list[uuid.UUID]) -> None:
    for cid in ids:
        get_or_404(ctx.db, TaxCategory, cid, "Tax category")


@router.get("/locations/{location_id}/tax-rates", response_model=list[TaxRateOut])
def list_tax_rates(location_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    ctx.principal.require_location(location_id)
    rows = ctx.db.scalars(select(TaxRate).where(TaxRate.location_id == location_id).order_by(TaxRate.sort_order))
    return [TaxRateOut.of(r) for r in rows]


@router.post("/locations/{location_id}/tax-rates", response_model=TaxRateOut, status_code=201)
def create_tax_rate(location_id: uuid.UUID, body: TaxRateIn, ctx: Ctx = Depends(require(P.TAXES_MANAGE))):
    ctx.principal.require_location(location_id)
    get_or_404(ctx.db, Location, location_id, "Location")
    _check_categories(ctx, body.tax_category_ids)
    r = TaxRate(location_id=location_id, **body.model_dump(exclude={"tax_category_ids"}))
    r.categories = [TaxRateCategory(tax_category_id=c) for c in dict.fromkeys(body.tax_category_ids)]
    ctx.db.add(r)
    ctx.db.flush()
    audit(ctx, "tax_rate.created", entity_type="tax_rate", entity_id=r.id, location_id=location_id,
          data={"name": r.name, "rate_percent": str(r.rate_percent)})
    ctx.db.commit()
    return TaxRateOut.of(r)


@router.patch("/tax-rates/{rate_id}", response_model=TaxRateOut)
def patch_tax_rate(rate_id: uuid.UUID, body: TaxRatePatch, ctx: Ctx = Depends(require(P.TAXES_MANAGE))):
    r = get_or_404(ctx.db, TaxRate, rate_id, "Tax rate")
    ctx.principal.require_location(r.location_id)
    data = body.model_dump(exclude_unset=True)
    cat_ids = data.pop("tax_category_ids", None)
    changes = apply_patch(r, {k: v for k, v in data.items() if v is not None})
    if cat_ids is not None:
        _check_categories(ctx, cat_ids)
        sync_links(r.categories, cat_ids, "tax_category_id", lambda c: TaxRateCategory(tax_category_id=c))
        changes["tax_category_ids"] = [str(c) for c in cat_ids]
    audit(ctx, "tax_rate.updated", entity_type="tax_rate", entity_id=r.id, location_id=r.location_id, data=changes)
    ctx.db.commit()
    return TaxRateOut.of(r)


@router.delete("/tax-rates/{rate_id}", status_code=204)
def delete_tax_rate(rate_id: uuid.UUID, ctx: Ctx = Depends(require(P.TAXES_MANAGE))):
    r = get_or_404(ctx.db, TaxRate, rate_id, "Tax rate")
    ctx.principal.require_location(r.location_id)
    audit(ctx, "tax_rate.deleted", entity_type="tax_rate", entity_id=r.id, location_id=r.location_id,
          data={"name": r.name})
    ctx.db.delete(r)
    ctx.db.commit()
