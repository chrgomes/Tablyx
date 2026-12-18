import uuid

from sqlalchemy import Boolean, CheckConstraint, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, TenantScoped, UUIDPk, fk, str_enum
from app.models.enums import TableShape


class FloorArea(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "floor_areas"
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE")
    name: Mapped[str] = mapped_column(String(80))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class DiningTable(UUIDPk, Timestamps, TenantScoped, Base):
    """Occupancy is derived from open orders, not stored, so it cannot drift."""

    __tablename__ = "dining_tables"
    __table_args__ = (
        UniqueConstraint("location_id", "label"),
        CheckConstraint("seats > 0", name="seats_pos"),
    )
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE")
    area_id: Mapped[uuid.UUID | None] = fk("floor_areas.id", nullable=True, ondelete="SET NULL")
    label: Mapped[str] = mapped_column(String(20))
    seats: Mapped[int] = mapped_column(Integer, default=4)
    shape: Mapped[TableShape] = mapped_column(str_enum(TableShape), default=TableShape.SQUARE)
    # Floor-plan geometry in grid units.
    pos_x: Mapped[int] = mapped_column(Integer, default=0)
    pos_y: Mapped[int] = mapped_column(Integer, default=0)
    width: Mapped[int] = mapped_column(Integer, default=1)
    height: Mapped[int] = mapped_column(Integer, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    out_of_service: Mapped[bool] = mapped_column(Boolean, default=False)
    # Printed in the table's QR code (/t/<token>). Unique across the platform; rotate to retire printed codes.
    qr_token: Mapped[str | None] = mapped_column(String(32), unique=True)
