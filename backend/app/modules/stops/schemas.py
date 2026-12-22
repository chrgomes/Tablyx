import uuid
from datetime import datetime

from pydantic import Field

from app.core.schemas import Schema


class StopIn(Schema):
    place_name: str = Field(min_length=1, max_length=120)
    address: str | None = Field(default=None, max_length=250)
    notes: str | None = Field(default=None, max_length=300)
    starts_at: datetime
    ends_at: datetime
    menu_id: uuid.UUID | None = None


class StopPatch(Schema):
    place_name: str | None = Field(default=None, min_length=1, max_length=120)
    address: str | None = Field(default=None, max_length=250)
    notes: str | None = Field(default=None, max_length=300)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    menu_id: uuid.UUID | None = None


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


class PublicStopOut(Schema):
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
