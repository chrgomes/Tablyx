"""Cash-only offline mode on one tablet (quick service part 3).

While online, the tablet downloads an offline kit: what it needs to sell without a connection (menu, tax rates,
staff, receipt details) and a block of order numbers of its own. It then sells cash orders offline for up to 72
hours and uploads them when the connection is back; each upload is logged in ``offline_syncs``."""
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, TenantScoped, UUIDPk, fk


class OfflineKit(UUIDPk, Timestamps, TenantScoped, Base):
    """One download of the offline kit by a tablet. A newer kit replaces the device's previous one."""

    __tablename__ = "offline_kits"
    __table_args__ = (Index("ix_offline_kits_device_issued", "device_id", "issued_at"),)

    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE", index=False)
    device_id: Mapped[uuid.UUID] = fk("devices.id", ondelete="CASCADE", index=False)
    issued_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL",
                                                         index=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # no offline sales after this
    # Order numbers reserved for this tablet's offline orders, inclusive.
    number_start: Mapped[int] = mapped_column(Integer)
    number_end: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12), default="active")  # active | replaced | revoked
    # The tax rates the tablet was given, to check its totals when its orders come in.
    tax_rates: Mapped[list] = mapped_column(JSONB)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OfflineSync(UUIDPk, TenantScoped, Base):
    """One upload from an offline tablet. Append-only record of what came in and what was saved."""

    __tablename__ = "offline_syncs"
    __table_args__ = (Index("ix_offline_syncs_device_received", "device_id", "received_at"),)

    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE", index=False)
    device_id: Mapped[uuid.UUID] = fk("devices.id", ondelete="CASCADE", index=False)
    kit_id: Mapped[uuid.UUID | None] = fk("offline_kits.id", nullable=True, ondelete="SET NULL", index=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    events: Mapped[int] = mapped_column(Integer, default=0)
    saved: Mapped[int] = mapped_column(Integer, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, default=0)
    rejected: Mapped[int] = mapped_column(Integer, default=0)
    details: Mapped[list | None] = mapped_column(JSONB)  # rejected events: id, code, message
