"""Kitchen and fulfillment (Phase 3): stations, routing, tickets, cloud printers."""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, Timestamps, TenantScoped, UUIDPk, fk, pk_fk, str_enum
from app.models.enums import (
    OrderChannel, PrinterCommandSet, PrinterProtocol, PrintJobKind, PrintJobStatus, StationKind, TicketItemStatus,
    TicketStatus,
)


class KitchenSettings(Timestamps, TenantScoped, Base):
    """Per-location kitchen behaviour (one row per location, created on first use)."""

    __tablename__ = "kitchen_settings"
    location_id: Mapped[uuid.UUID] = pk_fk("locations.id")
    warn_after_minutes: Mapped[int] = mapped_column(Integer, default=8)
    late_after_minutes: Mapped[int] = mapped_column(Integer, default=12)
    board_show_names: Mapped[bool] = mapped_column(Boolean, default=False)  # first name on the "Now ready" board
    board_clear_minutes: Mapped[int] = mapped_column(Integer, default=30)  # ready orders drop off after this
    # Bump bar layout shared by every kitchen screen here ({action: [key id, ...]}); NULL: built-in default.
    bump_keys: Mapped[dict | None] = mapped_column(JSONB)
    bump_keys_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    bump_keys_updated_by: Mapped[str | None] = mapped_column(String(120))  # screen or person, for display


class KitchenStation(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "kitchen_stations"
    __table_args__ = (UniqueConstraint("location_id", "name"),)
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE")
    name: Mapped[str] = mapped_column(String(60))
    kind: Mapped[StationKind] = mapped_column(str_enum(StationKind), default=StationKind.GENERAL)
    color: Mapped[str | None] = mapped_column(String(9))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Catch-all: items with no routing rule go here. Exactly one per location (partial unique index).
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    printer_id: Mapped[uuid.UUID | None] = fk("kitchen_printers.id", nullable=True, ondelete="SET NULL")
    # Cup labels (cafés): a sticker for each cup or item sent to this station, on a label printer.
    label_printer_id: Mapped[uuid.UUID | None] = fk("kitchen_printers.id", nullable=True, ondelete="SET NULL",
                                                    index=False)


Index("uq_kitchen_stations_default", KitchenStation.location_id, unique=True,
      postgresql_where=text("is_default"))


class KitchenRoute(UUIDPk, TenantScoped, Base):
    """Where a product (or every product in a category) is prepared at a location.
    station_id NULL means "not sent to the kitchen" (e.g. bottled drinks).
    Resolution: product rule, then category rule, then the location's default station."""

    __tablename__ = "kitchen_routes"
    __table_args__ = (
        CheckConstraint("(product_id IS NULL) <> (category_id IS NULL)", name="one_target"),
        UniqueConstraint("location_id", "product_id"),
        UniqueConstraint("location_id", "category_id"),
    )
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE")
    product_id: Mapped[uuid.UUID | None] = fk("products.id", nullable=True, ondelete="CASCADE")
    category_id: Mapped[uuid.UUID | None] = fk("menu_categories.id", nullable=True, ondelete="CASCADE")
    station_id: Mapped[uuid.UUID | None] = fk("kitchen_stations.id", nullable=True, ondelete="CASCADE")


class KitchenTicket(UUIDPk, Timestamps, TenantScoped, Base):
    """One fire of an order to one station. Snapshots what the cook needs to see."""

    __tablename__ = "kitchen_tickets"
    __table_args__ = (
        Index("ix_kitchen_tickets_location_status", "location_id", "status"),
        Index("ix_kitchen_tickets_location_fired", "location_id", "fired_at"),
    )
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE")
    order_id: Mapped[uuid.UUID] = fk("orders.id", ondelete="CASCADE")
    station_id: Mapped[uuid.UUID | None] = fk("kitchen_stations.id", nullable=True, ondelete="SET NULL")
    station_name: Mapped[str] = mapped_column(String(60))
    order_number: Mapped[int] = mapped_column(Integer)
    fire_number: Mapped[int] = mapped_column(Integer, default=1)  # 1st, 2nd... send of this order
    channel: Mapped[OrderChannel] = mapped_column(str_enum(OrderChannel))
    table_label: Mapped[str | None] = mapped_column(String(40))
    customer_name: Mapped[str | None] = mapped_column(String(120))
    dine_option: Mapped[str | None] = mapped_column(String(10))  # counter orders: "here" | "to_go"
    server_name: Mapped[str | None] = mapped_column(String(80))
    order_notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[TicketStatus] = mapped_column(str_enum(TicketStatus), default=TicketStatus.NEW)
    priority: Mapped[bool] = mapped_column(Boolean, default=False)
    fired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recall_count: Mapped[int] = mapped_column(Integer, default=0)
    bumped_by_device_id: Mapped[uuid.UUID | None] = fk("devices.id", nullable=True, ondelete="SET NULL")

    items: Mapped[list["KitchenTicketItem"]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan", order_by="KitchenTicketItem.position", lazy="selectin")


class KitchenTicketItem(UUIDPk, TenantScoped, Base):
    __tablename__ = "kitchen_ticket_items"
    ticket_id: Mapped[uuid.UUID] = fk("kitchen_tickets.id", ondelete="CASCADE")
    order_item_id: Mapped[uuid.UUID | None] = fk("order_items.id", nullable=True, ondelete="SET NULL")
    product_id: Mapped[uuid.UUID | None] = fk("products.id", nullable=True, ondelete="SET NULL", index=False)
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(160))
    variant_name: Mapped[str | None] = mapped_column(String(80))
    quantity: Mapped[int] = mapped_column(Integer)
    modifiers: Mapped[list[str]] = mapped_column(JSONB, default=list)
    notes: Mapped[str | None] = mapped_column(String(300))
    seat: Mapped[int | None] = mapped_column(Integer)
    course: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[TicketItemStatus] = mapped_column(str_enum(TicketItemStatus), default=TicketItemStatus.NEW)
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    ticket: Mapped[KitchenTicket] = relationship(back_populates="items")


class KitchenPrinter(UUIDPk, Timestamps, TenantScoped, Base):
    """A kitchen printer. Cloud printers poll Tablyx over HTTPS (Star CloudPRNT or Epson Server Direct
    Print) and authenticate with HTTP Basic auth: user = printer id, password = its secret.
    Terminal printers are plugged into (USB) or paired with (Bluetooth) a registered POS or kitchen
    screen, which collects their jobs and sends the bytes to the printer."""

    __tablename__ = "kitchen_printers"
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE")
    name: Mapped[str] = mapped_column(String(80))
    protocol: Mapped[PrinterProtocol] = mapped_column(str_enum(PrinterProtocol))
    paper_width_mm: Mapped[int] = mapped_column(Integer, default=80)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    secret_hash: Mapped[str] = mapped_column(String(64))
    last_poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str | None] = mapped_column(String(200))  # what the printer last reported
    device_mac: Mapped[str | None] = mapped_column(String(40))
    # Terminal printers only: the screen that relays jobs, and the printer's command language.
    relay_device_id: Mapped[uuid.UUID | None] = fk("devices.id", nullable=True, ondelete="SET NULL")
    command_set: Mapped[PrinterCommandSet] = mapped_column(
        str_enum(PrinterCommandSet), default=PrinterCommandSet.ESCPOS, server_default="escpos")


class PrintJob(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "print_jobs"
    __table_args__ = (Index("ix_print_jobs_printer_status", "printer_id", "status", "created_at"),)
    printer_id: Mapped[uuid.UUID] = fk("kitchen_printers.id", ondelete="CASCADE", index=False)
    ticket_id: Mapped[uuid.UUID | None] = fk("kitchen_tickets.id", nullable=True, ondelete="SET NULL")
    kind: Mapped[PrintJobKind] = mapped_column(str_enum(PrintJobKind))
    status: Mapped[PrintJobStatus] = mapped_column(str_enum(PrintJobStatus), default=PrintJobStatus.QUEUED)
    # Rendered, printer-neutral document: [{"text": str, "size": "normal"|"large", "align": "left"|"center"}...]
    document: Mapped[list[dict]] = mapped_column(JSONB)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[str | None] = mapped_column(String(200))
