import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator

from app.core.schemas import Out, Schema
from app.models.enums import LoyaltyEventKind, LoyaltyRewardType, OrderChannel, OrderStatus, PaymentStatus

Email = Annotated[str, StringConstraints(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
                                         strip_whitespace=True, to_lower=True)]
Phone = Annotated[str, StringConstraints(max_length=20, pattern=r"^\+?[0-9 ().-]{7,20}$")]
Tag = Annotated[str, StringConstraints(min_length=1, max_length=40, strip_whitespace=True, to_lower=True)]
DIETARY = Literal["vegetarian", "vegan", "gluten_free", "dairy_free", "nut_free", "halal", "kosher"]


def normalize_phone(v: str | None) -> str | None:
    """Store North American numbers as +1XXXXXXXXXX; others as + and digits."""
    if not v:
        return None
    digits = "".join(ch for ch in v if ch.isdigit())
    if len(digits) == 10:
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    return "+" + digits


class CustomerIn(Schema):
    first_name: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    last_name: Annotated[str, StringConstraints(max_length=80)] | None = None
    email: Email | None = None
    phone: Phone | None = None
    marketing_opt_in: bool = False
    birthday: Annotated[str, StringConstraints(pattern=r"^(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")] | None = None
    tags: list[Tag] = Field(default_factory=list, max_length=20)
    dietary_tags: list[DIETARY] = Field(default_factory=list)
    preferences: Annotated[str, StringConstraints(max_length=500)] | None = None
    is_active: bool = True

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        return normalize_phone(v)


class QuickCustomerIn(Schema):
    """POS: a new profile at the counter."""
    first_name: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    last_name: Annotated[str, StringConstraints(max_length=80)] | None = None
    phone: Phone | None = None
    email: Email | None = None
    marketing_opt_in: bool = False

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        return normalize_phone(v)


class LoyaltyOut(Schema):
    stamps: int = 0
    stamps_required: int = 0
    rewards_available: int = 0
    lifetime_stamps: int = 0
    rewards_redeemed: int = 0


class StatsOut(Schema):
    visit_count: int
    total_spent_cents: int
    average_order_cents: int
    visits_per_month: float | None
    first_visit_at: datetime | None
    last_visit_at: datetime | None


class CustomerRow(Out):
    first_name: str
    last_name: str | None
    email: str | None
    phone: str | None
    marketing_opt_in: bool
    has_account: bool = False
    tags: list[str]
    source: str
    visit_count: int
    total_spent_cents: int
    last_visit_at: datetime | None
    created_at: datetime
    rewards_available: int = 0


class CustomerAddressIn(Schema):
    label: Annotated[str, StringConstraints(max_length=40)] | None = None
    line1: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    line2: Annotated[str, StringConstraints(max_length=200)] | None = None
    city: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    province: Annotated[str, StringConstraints(pattern=r"^(AB|BC|MB|NB|NL|NS|NT|NU|ON|PE|QC|SK|YT)$",
                                               to_upper=True)]
    postal_code: Annotated[str, StringConstraints(pattern=r"^[A-Za-z]\d[A-Za-z] ?\d[A-Za-z]\d$", to_upper=True)]
    instructions: Annotated[str, StringConstraints(max_length=300)] | None = None
    is_default: bool = False

    @field_validator("province", "postal_code", mode="before")
    @classmethod
    def _upper(cls, v):  # noqa: ANN001, ANN206
        return v.strip().upper() if isinstance(v, str) else v


class CustomerAddressOut(CustomerAddressIn, Out):
    pass


class NoteIn(Schema):
    body: Annotated[str, StringConstraints(min_length=1, max_length=2000)]
    pinned: bool = False


class NoteOut(Out):
    body: str
    pinned: bool
    employee_id: uuid.UUID | None
    employee_name: str | None = None
    created_at: datetime


class CustomerDetail(CustomerRow):
    birthday: str | None
    dietary_tags: list[str]
    preferences: str | None
    is_active: bool
    marketing_consent_at: datetime | None
    marketing_consent_source: str | None
    stats: StatsOut
    loyalty: LoyaltyOut | None = None
    addresses: list[CustomerAddressOut] = []
    notes: list[NoteOut] = []


class CustomerOrderOut(Schema):
    id: uuid.UUID
    order_number: int
    location_id: uuid.UUID
    channel: OrderChannel
    status: OrderStatus
    payment_status: PaymentStatus
    total_cents: int
    paid_cents: int
    item_count: int
    opened_at: datetime
    loyalty_reward: bool


class LoyaltyEventOut(Out):
    kind: LoyaltyEventKind
    stamps: int
    rewards: int
    order_id: uuid.UUID | None
    note: str | None
    created_at: datetime


class LoyaltyAdjustIn(Schema):
    stamps: Annotated[int, Field(ge=-100, le=100)] = 0
    rewards: Annotated[int, Field(ge=-20, le=20)] = 0
    note: Annotated[str, StringConstraints(min_length=1, max_length=200)]


class ProgramIn(Schema):
    enabled: bool = False
    name: Annotated[str, StringConstraints(min_length=1, max_length=80)] = "Stamp card"
    stamps_required: Annotated[int, Field(ge=2, le=50)] = 10
    min_spend_cents: Annotated[int, Field(ge=0, le=1_000_000)] = 0
    reward_type: LoyaltyRewardType = LoyaltyRewardType.FREE_ITEM
    reward_product_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    reward_value: Annotated[int, Field(ge=0, le=1_000_000)] = 0
    reward_label: Annotated[str, StringConstraints(min_length=1, max_length=80)] = "Free item"
    channels: list[Literal["pos", "online"]] = Field(default=["pos", "online"])


class ProgramOut(ProgramIn):
    pass


class SegmentCount(Schema):
    key: str
    label: str
    count: int


class PosCustomerOut(Schema):
    """What the POS shows for an attached customer."""
    id: uuid.UUID
    first_name: str
    last_name: str | None
    phone: str | None
    email: str | None
    visit_count: int
    last_visit_at: datetime | None
    dietary_tags: list[str] = []
    preferences: str | None = None
    pinned_notes: list[str] = []
    loyalty: LoyaltyOut | None = None
    reward_label: str | None = None


class AttachIn(Schema):
    customer_id: uuid.UUID | None


class PromoApplyIn(Schema):
    code: Annotated[str, StringConstraints(min_length=1, max_length=40)]
