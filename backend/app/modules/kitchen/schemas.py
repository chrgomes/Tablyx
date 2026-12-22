import uuid
from datetime import datetime

from pydantic import Field, model_validator

from app.core.schemas import Schema, Stamped
from app.models.enums import (
    DeliveryProviderCode, DeliveryStatus, DeviceRole, FulfillmentStatus, FulfillmentType, OrderChannel,
    PrinterCommandSet, PrinterProtocol, PrintJobKind, PrintJobStatus, StationKind, TicketItemStatus, TicketStatus,
)

HexColor = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")


class KitchenSettingsIn(Schema):
    warn_after_minutes: int = Field(ge=1, le=240)
    late_after_minutes: int = Field(ge=1, le=240)
    board_show_names: bool = False
    board_clear_minutes: int = Field(default=30, ge=1, le=240)

    @model_validator(mode="after")
    def _order(self):  # noqa: ANN202
        if self.late_after_minutes < self.warn_after_minutes:
            raise ValueError("late_after_minutes must be at least warn_after_minutes")
        return self


BUMP_ACTIONS = ("next", "prev", "itemDown", "itemUp", "bump", "toggleItem", "start", "recall", "rush", "reprint",
                "pageDown", "pageUp", "switchView", "expo", "switchPane", "help")
KEY_ID = r"^(?:(?:Ctrl|Alt|Meta|Shift)\+){0,4}[A-Za-z0-9]{1,30}$"


class BumpKeysIn(Schema):
    """A bump bar layout: actions with their keys (physical key codes, e.g. "Enter", "Shift+Tab"). Screens
    give an action that is left out its default keys, so layouts saved before an action existed keep working."""
    keys: dict[str, list[str]]

    @model_validator(mode="after")
    def _check(self):  # noqa: ANN202
        import re

        unknown = set(self.keys) - set(BUMP_ACTIONS)
        if unknown:
            raise ValueError(f"unknown actions: {', '.join(sorted(unknown))}; known: {', '.join(BUMP_ACTIONS)}")
        seen: set[str] = set()
        for action, ids in self.keys.items():
            if len(ids) > 10:
                raise ValueError(f"at most 10 keys for {action}")
            for k in ids:
                if not re.match(KEY_ID, k):
                    raise ValueError(f"not a key: {k!r}")
                if re.match(r"^(?:Digit|Numpad)[1-9]$", k):
                    raise ValueError("number keys 1-9 are kept for jumping to a ticket")
                if k in seen:
                    raise ValueError(f"{k} is assigned twice")
                seen.add(k)
        return self


class KitchenSettingsOut(KitchenSettingsIn):
    location_id: uuid.UUID
    bump_keys: dict[str, list[str]] | None = None
    bump_keys_updated_at: datetime | None = None
    bump_keys_updated_by: str | None = None


class StationIn(Schema):
    location_id: uuid.UUID
    name: str = Field(min_length=1, max_length=60)
    kind: StationKind = StationKind.GENERAL
    color: str | None = HexColor
    sort_order: int = 0
    printer_id: uuid.UUID | None = None
    label_printer_id: uuid.UUID | None = None  # cup labels for what this station makes


class StationPatch(Schema):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    kind: StationKind | None = None
    color: str | None = HexColor
    sort_order: int | None = None
    is_active: bool | None = None
    printer_id: uuid.UUID | None = None
    label_printer_id: uuid.UUID | None = None


class StationOut(Stamped):
    location_id: uuid.UUID
    name: str
    kind: StationKind
    color: str | None
    sort_order: int
    is_active: bool
    is_default: bool
    printer_id: uuid.UUID | None
    label_printer_id: uuid.UUID | None = None


class RouteIn(Schema):
    product_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    station_id: uuid.UUID | None = None  # None: not sent to the kitchen

    @model_validator(mode="after")
    def _one(self):  # noqa: ANN202
        if (self.product_id is None) == (self.category_id is None):
            raise ValueError("give exactly one of product_id or category_id")
        return self


class RoutesIn(Schema):
    routes: list[RouteIn] = Field(max_length=2000)


class RouteOut(Schema):
    product_id: uuid.UUID | None
    category_id: uuid.UUID | None
    station_id: uuid.UUID | None


# ---------- tickets ----------
class TicketItemOut(Schema):
    id: uuid.UUID
    order_item_id: uuid.UUID | None
    name: str
    variant_name: str | None
    quantity: int
    modifiers: list[str]
    notes: str | None
    seat: int | None
    course: int | None
    status: TicketItemStatus
    ready_at: datetime | None
    voided_at: datetime | None


class TicketOut(Schema):
    id: uuid.UUID
    order_id: uuid.UUID
    station_id: uuid.UUID | None
    station_name: str
    order_number: int
    fire_number: int
    channel: OrderChannel
    table_label: str | None
    customer_name: str | None
    dine_option: str | None = None
    server_name: str | None
    order_notes: str | None
    status: TicketStatus
    priority: bool
    fired_at: datetime
    started_at: datetime | None
    done_at: datetime | None
    voided_at: datetime | None
    recall_count: int
    items: list[TicketItemOut]


class PriorityIn(Schema):
    priority: bool


class ExpoOrderOut(Schema):
    """One order on the expo screen, with every station's ticket for it."""
    order_id: uuid.UUID
    order_number: int
    channel: OrderChannel
    table_label: str | None
    customer_name: str | None
    dine_option: str | None = None
    server_name: str | None
    order_notes: str | None
    is_rush: bool
    fulfillment_status: FulfillmentStatus
    first_fired_at: datetime
    ready_at: datetime | None
    picked_up_at: datetime | None
    tickets: list[TicketOut]


class TakeoutDeliveryOut(Schema):
    provider: DeliveryProviderCode
    status: DeliveryStatus
    courier_name: str | None
    pickup_eta: datetime | None


class TakeoutOrderOut(ExpoOrderOut):
    """One order on the takeout screen: the expo card plus what the packer needs (when it is due, how it leaves,
    whether money is still owed)."""
    lane: str  # counter (takeout rung in at the POS), online (online pickup) or delivery
    fulfillment_type: FulfillmentType | None
    scheduled_for: datetime | None
    promised_at: datetime | None
    balance_due_cents: int
    delivery: TakeoutDeliveryOut | None


class UpcomingOrderOut(Schema):
    """An accepted scheduled order that has not gone to the kitchen yet."""
    order_id: uuid.UUID
    order_number: int
    lane: str
    customer_name: str | None
    fire_at: datetime | None
    promised_at: datetime | None
    item_count: int


class TakeoutBoardOut(Schema):
    orders: list[TakeoutOrderOut]
    upcoming: list[UpcomingOrderOut]


class KdsConfigOut(Schema):
    device_id: uuid.UUID
    device_name: str
    device_role: DeviceRole  # kds (a line screen), expo or takeout
    location_id: uuid.UUID
    location_name: str
    timezone: str
    stations: list[StationOut]
    settings: KitchenSettingsOut
    server_time: datetime


class BoardEntry(Schema):
    order_number: int
    name: str | None = None
    ready_at: datetime | None = None


class ReadyOrderOut(Schema):
    order_id: uuid.UUID
    order_number: int
    channel: OrderChannel
    customer_name: str | None
    table_id: uuid.UUID | None
    ready_at: datetime | None


class BoardOut(Schema):
    location_name: str
    preparing: list[BoardEntry]
    ready: list[BoardEntry]
    server_time: datetime


# ---------- printers ----------
class PrinterIn(Schema):
    location_id: uuid.UUID
    name: str = Field(min_length=1, max_length=80)
    protocol: PrinterProtocol
    paper_width_mm: int = Field(default=80)
    # Terminal printers: the POS or kitchen screen it is plugged into / paired with, and its language.
    relay_device_id: uuid.UUID | None = None
    command_set: PrinterCommandSet = PrinterCommandSet.ESCPOS

    @model_validator(mode="after")
    def _check(self):  # noqa: ANN202
        if self.paper_width_mm not in (58, 80):
            raise ValueError("paper_width_mm must be 58 or 80")
        if self.protocol == PrinterProtocol.TERMINAL and self.relay_device_id is None:
            raise ValueError("relay_device_id is required for a printer attached to a terminal")
        if self.protocol != PrinterProtocol.TERMINAL and self.relay_device_id is not None:
            raise ValueError("relay_device_id applies only to printers attached to a terminal")
        return self


class PrinterPatch(Schema):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    paper_width_mm: int | None = None
    is_active: bool | None = None
    relay_device_id: uuid.UUID | None = None
    command_set: PrinterCommandSet | None = None


class PrinterOut(Stamped):
    location_id: uuid.UUID
    name: str
    protocol: PrinterProtocol
    paper_width_mm: int
    is_active: bool
    last_poll_at: datetime | None
    last_status: str | None
    device_mac: str | None
    relay_device_id: uuid.UUID | None = None
    command_set: PrinterCommandSet = PrinterCommandSet.ESCPOS
    online: bool = False
    queued_jobs: int = 0


class PrinterSetupOut(Schema):
    """Cloud printers: shown once, what to type into the printer's web configuration page.
    Terminal printers have no credentials: they are connected on the terminal itself."""
    printer: PrinterOut
    server_url: str | None = None
    username: str | None = None
    password: str | None = None
    poll_interval_seconds: int | None = None


class RelayPrinterOut(Schema):
    id: uuid.UUID
    name: str
    command_set: PrinterCommandSet
    paper_width_mm: int
    is_active: bool
    queued_jobs: int = 0


class RelayJobOut(Schema):
    job_id: uuid.UUID
    kind: PrintJobKind
    data_base64: str  # the printer's own command bytes, ready to write to the USB / Bluetooth connection


class RelayStatusIn(Schema):
    connected: bool
    connection: str | None = Field(default=None, max_length=40)  # "USB", "Bluetooth", "Serial"
    message: str | None = Field(default=None, max_length=160)


class RelayResultIn(Schema):
    ok: bool
    message: str | None = Field(default=None, max_length=160)


class PrintJobOut(Stamped):
    printer_id: uuid.UUID
    ticket_id: uuid.UUID | None
    kind: PrintJobKind
    status: PrintJobStatus
    attempts: int
    claimed_at: datetime | None
    finished_at: datetime | None
    result: str | None


# ---------- performance ----------
class PerfRow(Schema):
    key: str
    label: str
    tickets: int
    items: int
    avg_seconds: float | None
    p90_seconds: float | None
    late: int


class PerformanceOut(Schema):
    location_id: uuid.UUID
    since: datetime
    until: datetime
    late_after_minutes: int
    total: PerfRow
    stations: list[PerfRow]
    hours: list[PerfRow]  # local hour of day the ticket was fired
    products: list[PerfRow]  # top items by quantity, with the ticket time of the tickets they were on
    open_tickets: int
    open_late: int
