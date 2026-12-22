"""Customer displays (cafés): a screen facing the customer shows the order a POS terminal is working on.

The POS says which order it shows and at what stage; the display reads the order itself from the server, so what
the customer sees is what is billed."""
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, UUIDPk, fk


class CustomerDisplayState(UUIDPk, TenantScoped, Base):
    __tablename__ = "customer_display_states"
    __table_args__ = (
        CheckConstraint("stage IN ('idle', 'order', 'paying', 'done')", name="stage"),
        CheckConstraint("change_cents >= 0", name="change_not_negative"),
        UniqueConstraint("pos_device_id"),
    )
    pos_device_id: Mapped[uuid.UUID] = fk("devices.id", ondelete="CASCADE", index=False)
    order_id: Mapped[uuid.UUID | None] = fk("orders.id", nullable=True, ondelete="SET NULL", index=False)
    stage: Mapped[str] = mapped_column(String(16), default="idle")
    change_cents: Mapped[int] = mapped_column(Integer, default=0)  # cash change to hand back, shown when done
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
