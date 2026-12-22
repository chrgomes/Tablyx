import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, TenantScoped, UUIDPk, fk, str_enum
from app.models.enums import DeviceCategory, DeviceRole, DeviceStatus


class Device(UUIDPk, Timestamps, TenantScoped, Base):
    """A registered terminal (POS now, KDS later) bound to one location."""

    __tablename__ = "devices"
    # Quick service offline mode: at most one offline tablet per location.
    __table_args__ = (Index("uq_devices_offline_location", "location_id", unique=True,
                            postgresql_where=text("offline_enabled")),)
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="RESTRICT")
    name: Mapped[str] = mapped_column(String(100))
    role: Mapped[DeviceRole] = mapped_column(str_enum(DeviceRole), default=DeviceRole.POS)
    status: Mapped[DeviceStatus] = mapped_column(str_enum(DeviceStatus), default=DeviceStatus.ACTIVE)
    # Reported capabilities (self-reported by the client; informational, re-sent on heartbeat).
    category: Mapped[DeviceCategory] = mapped_column(str_enum(DeviceCategory), default=DeviceCategory.UNKNOWN)
    os_name: Mapped[str | None] = mapped_column(String(60))
    os_version: Mapped[str | None] = mapped_column(String(60))
    browser_name: Mapped[str | None] = mapped_column(String(60))
    browser_version: Mapped[str | None] = mapped_column(String(60))
    app_version: Mapped[str | None] = mapped_column(String(40))
    user_agent: Mapped[str | None] = mapped_column(String(500))
    is_native_shell: Mapped[bool] = mapped_column(Boolean, default=False)
    nfc_available: Mapped[bool] = mapped_column(Boolean, default=False)
    payment_sdk_available: Mapped[bool] = mapped_column(Boolean, default=False)
    reader_compatible: Mapped[bool] = mapped_column(Boolean, default=False)
    printer_compatible: Mapped[bool] = mapped_column(Boolean, default=False)
    # Credential: hash of the current token id; rotating it invalidates the old cookie.
    token_hash: Mapped[str | None] = mapped_column(String(64))
    registered_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL")
    # Card reader this terminal sends card payments to by default.
    default_reader_id: Mapped[uuid.UUID | None] = fk("terminal_readers.id", nullable=True, ondelete="SET NULL")
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_pin_count: Mapped[int] = mapped_column(Integer, default=0)
    pin_locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # This tablet may sell cash orders without internet (quick service part 3).
    offline_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # A customer display: the POS terminal whose order it shows (cafés).
    paired_pos_id: Mapped[uuid.UUID | None] = fk("devices.id", nullable=True, ondelete="SET NULL", index=False)
