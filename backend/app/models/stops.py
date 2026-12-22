"""Truck stops (quick service part 2): where a moving location sells, and when.

A location with ``truck_stops`` on sells from one stop at a time. While a stop runs, online ordering is open (its
window replaces the storefront's weekly hours), pickup orders go to the stop's address, the stop's event menu (if
any) replaces the location's menus, and orders are tagged with the stop for reports."""
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, TenantScoped, UUIDPk, fk


class TruckStop(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "truck_stops"
    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="stop_window"),
        Index("ix_truck_stops_location_starts", "location_id", "starts_at"),
    )

    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE", index=False)
    place_name: Mapped[str] = mapped_column(String(120))  # "Ontario Place"
    address: Mapped[str | None] = mapped_column(String(250))  # where pickup orders are collected
    notes: Mapped[str | None] = mapped_column(String(300))  # shown to customers ("by the east gate")
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # ending early moves this to the end time
    # An event menu: replaces the location's menus while the stop runs (an existing menu, not a new system).
    menu_id: Mapped[uuid.UUID | None] = fk("menus.id", nullable=True, ondelete="SET NULL", index=False)
    created_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL",
                                                          index=False)


class TruckStopPrice(UUIDPk, Timestamps, TenantScoped, Base):
    """A price at one stop (festival prices): replaces the item's price, or one size's, while the stop runs."""
    __tablename__ = "truck_stop_prices"
    __table_args__ = (
        UniqueConstraint("stop_id", "product_id", "variant_id", postgresql_nulls_not_distinct=True,
                         name="uq_truck_stop_prices_item"),
        CheckConstraint("price_cents >= 0", name="price_not_negative"),
    )

    stop_id: Mapped[uuid.UUID] = fk("truck_stops.id", ondelete="CASCADE", index=False)
    product_id: Mapped[uuid.UUID] = fk("products.id", ondelete="CASCADE", index=False)
    variant_id: Mapped[uuid.UUID | None] = fk("product_variants.id", nullable=True, ondelete="CASCADE", index=False)
    price_cents: Mapped[int] = mapped_column(Integer)
