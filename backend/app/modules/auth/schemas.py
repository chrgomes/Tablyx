import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import EmailStr, Field, StringConstraints, field_validator

from app.core.schemas import Name, Pin, Schema
from app.modules.locations.tax_defaults import PROVINCES

Password = Annotated[str, StringConstraints(min_length=10, max_length=128)]


class RegisterTenantIn(Schema):
    company_name: Name
    restaurant_name: Name
    owner_first_name: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    owner_last_name: Annotated[str, StringConstraints(max_length=100)] = ""
    email: EmailStr
    password: Password
    location_name: Name
    province: str
    city: str | None = Field(default=None, max_length=120)
    address_line1: str | None = Field(default=None, max_length=200)
    postal_code: str | None = Field(default=None, max_length=10)
    timezone: str = "America/Toronto"
    invite: str | None = Field(default=None, max_length=100)  # a beta invite token (8a.1)
    # quick service: sets up the first location for this kind of business (food carts start on the Solo plan)
    business_type: Literal["restaurant", "quick_service", "food_truck", "food_cart"] = "restaurant"

    @field_validator("province")
    @classmethod
    def _province(cls, v: str) -> str:
        v = v.upper()
        if v not in PROVINCES:
            raise ValueError("must be a Canadian province or territory code")
        return v


class LoginIn(Schema):
    email: EmailStr
    password: Annotated[str, StringConstraints(min_length=1, max_length=128)]


class PinLoginIn(Schema):
    pin: Pin


class TokenOut(Schema):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    scope: Literal["admin", "pos"]


class MeOut(Schema):
    employee_id: uuid.UUID | None  # None in a support view (8c)
    first_name: str
    last_name: str
    display_name: str | None
    email: str | None
    role_id: uuid.UUID | None
    role_name: str
    permissions: list[str]
    all_locations: bool
    location_ids: list[uuid.UUID]
    scope: Literal["admin", "pos", "support"]
    tenant_id: uuid.UUID
    tenant_name: str
    tenant_status: str
    location_id: uuid.UUID | None
    device_id: uuid.UUID | None
    plan_code: str
    plan_name: str
    features: list[str]
    beta_until: date | None = None  # a beta tester, free until this date (8a.1)
    billing: dict | None = None  # 8b: state, reason, days_left, trial_ends_at, grace_ends_at, read_only, message
    support: dict | None = None  # 8c, support view only: grant_id, until, staff_name
