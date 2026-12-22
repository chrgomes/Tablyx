import uuid
from datetime import datetime

from pydantic import Field

from app.core.schemas import Schema


class StopPriceIn(Schema):
    """An item's price at this stop; with ``variant_id``, one size's."""
    product_id: uuid.UUID
    variant_id: uuid.UUID | None = None
    price_cents: int = Field(ge=0, le=10_000_000)


class StopPriceOut(StopPriceIn):
    product_name: str
    variant_name: str | None
    usual_cents: int  # the price outside the stop, for comparison


class StopIn(Schema):
    place_name: str = Field(min_length=1, max_length=120)
    address: str | None = Field(default=None, max_length=250)
    notes: str | None = Field(default=None, max_length=300)
    starts_at: datetime
    ends_at: datetime
    menu_id: uuid.UUID | None = None
    prices: list[StopPriceIn] = Field(default_factory=list, max_length=500)


class StopPatch(Schema):
    place_name: str | None = Field(default=None, min_length=1, max_length=120)
    address: str | None = Field(default=None, max_length=250)
    notes: str | None = Field(default=None, max_length=300)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    menu_id: uuid.UUID | None = None
    prices: list[StopPriceIn] | None = Field(default=None, max_length=500)  # replaces the stop's prices


class StartNowIn(Schema):
    """Start selling here, now ("We're at Ontario Place until 8"). With ``stop_id``, a stop entered ahead starts
    early; otherwise a new stop is made from the place, address and end time."""
    stop_id: uuid.UUID | None = None
    place_name: str | None = Field(default=None, min_length=1, max_length=120)
    address: str | None = Field(default=None, max_length=250)
    notes: str | None = Field(default=None, max_length=300)
    ends_at: datetime | None = None
    menu_id: uuid.UUID | None = None


class StopOut(Schema):
    id: uuid.UUID
    location_id: uuid.UUID
    place_name: str
    address: str | None
    notes: str | None
    starts_at: datetime
    ends_at: datetime
    menu_id: uuid.UUID | None
    menu_name: str | None = None
    status: str  # upcoming | current | ended
    orders: int = 0
    prices: list[StopPriceOut] = []


class PublicStopOut(Schema):
    id: uuid.UUID  # customers can order ahead for a stop (its menu, prices and pickup times)
    place_name: str
    address: str | None
    notes: str | None
    starts_at: datetime
    ends_at: datetime


class MenuChoice(Schema):
    id: uuid.UUID
    name: str


class PosStopsOut(Schema):
    enabled: bool  # the location sells from truck stops
    current: StopOut | None
    upcoming: list[StopOut]
    menus: list[MenuChoice]  # event menus a stop can use
