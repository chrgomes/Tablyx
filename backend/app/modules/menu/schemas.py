import uuid
from typing import Annotated

from pydantic import Field, model_validator

from app.core.schemas import Cents, Color, Name, Schema, SignedCents, Stamped
from app.models.enums import SalesClass

Tag = Annotated[str, Field(min_length=1, max_length=40)]


class MenuIn(Schema):
    restaurant_id: uuid.UUID
    name: Name
    description: str | None = None
    is_active: bool = True
    sort_order: int = 0
    location_ids: list[uuid.UUID] = []


class MenuPatch(Schema):
    name: Name | None = None
    description: str | None = None
    is_active: bool | None = None
    sort_order: int | None = None
    location_ids: list[uuid.UUID] | None = None


class CategoryIn(Schema):
    name: Name
    description: str | None = None
    color: Color | None = None
    sort_order: int = 0
    is_active: bool = True
    sales_class: SalesClass = SalesClass.FOOD
    product_ids: list[uuid.UUID] = []


class CategoryPatch(Schema):
    name: Name | None = None
    description: str | None = None
    color: Color | None = None
    sort_order: int | None = None
    is_active: bool | None = None
    sales_class: SalesClass | None = None
    product_ids: list[uuid.UUID] | None = None


class CategoryOut(Stamped):
    menu_id: uuid.UUID
    name: str
    description: str | None
    color: str | None
    sort_order: int
    is_active: bool
    sales_class: SalesClass
    product_ids: list[uuid.UUID]


class MenuOut(Stamped):
    restaurant_id: uuid.UUID
    name: str
    description: str | None
    is_active: bool
    sort_order: int
    location_ids: list[uuid.UUID]
    categories: list[CategoryOut] = []


class VariantIn(Schema):
    id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=80)
    price_cents: Cents
    is_default: bool = False
    is_active: bool = True


class VariantOut(Stamped):
    name: str
    price_cents: int
    is_default: bool
    is_active: bool
    sort_order: int


class LocationOverrideIn(Schema):
    location_id: uuid.UUID
    price_cents: Cents | None = None
    is_available: bool = True


class LocationOverrideOut(Schema):
    location_id: uuid.UUID
    price_cents: int | None
    is_available: bool


def _one_default(variants: list[VariantIn] | None) -> None:
    if variants and sum(v.is_default for v in variants) > 1:
        raise ValueError("only one variant can be the default")


class ProductIn(Schema):
    restaurant_id: uuid.UUID
    tax_category_id: uuid.UUID
    name: Name
    short_name: str | None = Field(default=None, max_length=40)
    description: str | None = None
    sku: str | None = Field(default=None, max_length=60)
    base_price_cents: Cents = 0
    image_url: str | None = Field(default=None, max_length=500, pattern=r"^https://")
    color: Color | None = None
    is_active: bool = True
    is_quick_access: bool = False
    allergens: list[Tag] = []
    dietary_tags: list[Tag] = []
    sort_order: int = 0
    sales_class: SalesClass | None = None  # None = from the product's category
    variants: list[VariantIn] = []
    modifier_group_ids: list[uuid.UUID] = []
    location_overrides: list[LocationOverrideIn] = []
    category_ids: list[uuid.UUID] = []

    @model_validator(mode="after")
    def _check(self):
        _one_default(self.variants)
        return self


class ProductPatch(Schema):
    tax_category_id: uuid.UUID | None = None
    name: Name | None = None
    short_name: str | None = Field(default=None, max_length=40)
    description: str | None = None
    sku: str | None = Field(default=None, max_length=60)
    base_price_cents: Cents | None = None
    image_url: str | None = Field(default=None, max_length=500, pattern=r"^https://")
    color: Color | None = None
    is_active: bool | None = None
    is_quick_access: bool | None = None
    allergens: list[Tag] | None = None
    dietary_tags: list[Tag] | None = None
    sort_order: int | None = None
    sales_class: SalesClass | None = None  # send null to follow the category again
    variants: list[VariantIn] | None = None
    modifier_group_ids: list[uuid.UUID] | None = None
    location_overrides: list[LocationOverrideIn] | None = None
    category_ids: list[uuid.UUID] | None = None

    @model_validator(mode="after")
    def _check(self):
        _one_default(self.variants)
        return self


class ProductOut(Stamped):
    restaurant_id: uuid.UUID
    tax_category_id: uuid.UUID
    name: str
    short_name: str | None
    description: str | None
    sku: str | None
    base_price_cents: int
    image_url: str | None
    color: str | None
    is_active: bool
    is_quick_access: bool
    allergens: list[str]
    dietary_tags: list[str]
    sort_order: int
    sales_class: SalesClass | None = None
    variants: list[VariantOut]
    modifier_group_ids: list[uuid.UUID]
    location_overrides: list[LocationOverrideOut]
    category_ids: list[uuid.UUID] = []


class ModifierIn(Schema):
    id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=120)
    price_delta_cents: SignedCents = 0
    is_default: bool = False
    is_active: bool = True
    product_id: uuid.UUID | None = None  # meal deals: the item this choice makes


class ModifierOut(Stamped):
    name: str
    price_delta_cents: int
    is_default: bool
    is_active: bool
    sort_order: int
    product_id: uuid.UUID | None = None


class ModifierGroupIn(Schema):
    restaurant_id: uuid.UUID
    name: Name
    display_name: str | None = Field(default=None, max_length=120)
    min_select: int = Field(default=0, ge=0, le=50)
    max_select: int | None = Field(default=1, ge=1, le=50)
    is_active: bool = True
    modifiers: list[ModifierIn] = []

    @model_validator(mode="after")
    def _check(self):
        if self.max_select is not None and self.max_select < self.min_select:
            raise ValueError("max_select must be >= min_select")
        return self


class ModifierGroupPatch(Schema):
    name: Name | None = None
    display_name: str | None = Field(default=None, max_length=120)
    min_select: int | None = Field(default=None, ge=0, le=50)
    max_select: int | None = Field(default=None, ge=1, le=50)
    unlimited: bool | None = None  # set true to clear max_select
    is_active: bool | None = None
    modifiers: list[ModifierIn] | None = None


class ModifierGroupOut(Stamped):
    restaurant_id: uuid.UUID
    name: str
    display_name: str | None
    min_select: int
    max_select: int | None
    is_active: bool
    modifiers: list[ModifierOut]
