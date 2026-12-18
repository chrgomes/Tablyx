import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import Field, StringConstraints, model_validator

from app.core.schemas import Cents, Out, Schema
from app.models.enums import DrawerMovementKind, DrawerStatus
from app.modules.orders.schemas import Approval

Note = Annotated[str, StringConstraints(max_length=300)]


class StaffSettingsIn(Schema):
    require_clock_in: bool = False
    require_cash_drawer: bool = False
    default_float_cents: Cents = 20000
    tip_pooling: bool = False
    tip_role_weights: dict[str, Annotated[float, Field(ge=0, le=10)]] = Field(default_factory=dict)
    pay_period_days: Annotated[int, Field(ge=7, le=31)] = 14
    pay_period_anchor: date = date(2026, 1, 5)
    max_shift_hours: Annotated[int, Field(ge=4, le=24)] = 16


class StaffSettingsOut(StaffSettingsIn):
    location_id: uuid.UUID


class BreakOut(Out):
    started_at: datetime
    ended_at: datetime | None
    paid: bool


class TimeEntryOut(Out):
    employee_id: uuid.UUID
    employee_name: str = ""
    location_id: uuid.UUID
    role_name: str | None
    clock_in_at: datetime
    clock_out_at: datetime | None
    declared_cash_tips_cents: int
    note: str | None
    edited_at: datetime | None
    edited_by_employee_id: uuid.UUID | None
    breaks: list[BreakOut]
    worked_minutes: int = 0
    overlong: bool = False  # still open past the location's maximum shift length


class ClockStatusOut(Schema):
    clocked_in: bool
    entry: TimeEntryOut | None = None
    on_break: bool = False
    elsewhere: bool = False  # clocked in at another location
    required: bool = False  # this location requires clocking in for orders and payments
    next_shift: "ShiftOut | None" = None


class ClockOutIn(Schema):
    declared_cash_tips_cents: Cents = 0


class BreakIn(Schema):
    paid: bool = False


class TimeEntryIn(Schema):
    employee_id: uuid.UUID
    location_id: uuid.UUID
    clock_in_at: datetime
    clock_out_at: datetime | None = None
    declared_cash_tips_cents: Cents = 0
    note: Note | None = None
    unpaid_break_minutes: Annotated[int, Field(ge=0, le=600)] = 0

    @model_validator(mode="after")
    def _check(self):
        if self.clock_out_at is not None and self.clock_out_at <= self.clock_in_at:
            raise ValueError("Clock-out must be after clock-in")
        return self


class TimeEntryPatch(Schema):
    clock_in_at: datetime | None = None
    clock_out_at: datetime | None = None
    declared_cash_tips_cents: Cents | None = None
    note: Note | None = None


class TimesheetRow(Schema):
    employee_id: uuid.UUID
    name: str
    role: str | None
    entries: int
    hours: float
    scheduled_hours: float
    open_entries: int
    labour_cost_cents: int | None


class TimesheetOut(Schema):
    start: date
    end: date
    rows: list[TimesheetRow]
    entries: list[TimeEntryOut]


class ShiftIn(Schema):
    employee_id: uuid.UUID
    location_id: uuid.UUID
    starts_at: datetime
    ends_at: datetime
    position: Annotated[str, StringConstraints(max_length=60)] | None = None
    notes: Note | None = None
    published: bool = False

    @model_validator(mode="after")
    def _check(self):
        if self.ends_at <= self.starts_at:
            raise ValueError("A shift must end after it starts")
        if (self.ends_at - self.starts_at).total_seconds() > 24 * 3600:
            raise ValueError("A shift is at most 24 hours")
        return self


class ShiftOut(Out):
    employee_id: uuid.UUID
    employee_name: str = ""
    location_id: uuid.UUID
    starts_at: datetime
    ends_at: datetime
    position: str | None
    notes: str | None
    published: bool


class PublishIn(Schema):
    location_id: uuid.UUID
    start: datetime
    end: datetime


class TipRow(Schema):
    employee_id: uuid.UUID
    name: str
    hours: float
    card_tips_cents: int
    cash_tips_cents: int
    declared_cash_cents: int
    pool_in_cents: int
    pool_out_cents: int
    tips_payable_cents: int


class TipDay(Schema):
    date: str
    pool_cents: int
    shared: bool


class TipReportOut(Schema):
    location_id: uuid.UUID
    start: date
    end: date
    pooling: bool
    total_tips_cents: int
    unassigned_cents: int
    employees: list[TipRow]
    days: list[TipDay]


class PerformanceRow(Schema):
    employee_id: uuid.UUID
    name: str
    orders: int
    net_sales_cents: int
    average_check_cents: int
    guests: int
    items_sold: int
    discounts_cents: int
    voids: int
    tips_cents: int
    hours: float
    sales_per_hour_cents: int | None
    labour_cost_cents: int | None


class DrawerMovementOut(Out):
    kind: DrawerMovementKind
    amount_cents: int
    reason: str | None
    payment_id: uuid.UUID | None
    employee_id: uuid.UUID | None
    employee_name: str | None = None
    created_at: datetime


class DrawerOut(Out):
    location_id: uuid.UUID
    device_id: uuid.UUID
    device_name: str
    status: DrawerStatus
    opened_by_employee_id: uuid.UUID | None
    opened_by_name: str | None = None
    opened_at: datetime
    opening_float_cents: int
    closed_by_employee_id: uuid.UUID | None
    closed_by_name: str | None = None
    closed_at: datetime | None
    counted_cents: int | None
    notes: str | None
    # hidden from staff while the drawer is open (blind count)
    expected_cents: int | None = None
    over_short_cents: int | None = None
    totals: dict[str, int] | None = None
    movements: list[DrawerMovementOut] = []


class DrawerOpenIn(Schema):
    opening_float_cents: Cents


class DrawerCashIn(Schema):
    kind: DrawerMovementKind
    amount_cents: Annotated[int, Field(gt=0, le=10_000_000)]
    reason: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    approval: Approval | None = None


class DrawerCloseIn(Schema):
    counted_cents: Cents | None = None
    count_detail: dict[str, int] | None = None  # denomination (cents) -> how many
    notes: Note | None = None

    @model_validator(mode="after")
    def _check(self):
        if self.counted_cents is None and not self.count_detail:
            raise ValueError("Enter the counted cash")
        return self


class OverShortRow(Schema):
    employee_id: uuid.UUID | None
    name: str
    sessions: int
    over_short_cents: int


ClockStatusOut.model_rebuild()
