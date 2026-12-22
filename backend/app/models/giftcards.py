"""Gift cards (cafés): stored value sold at the counter and spent like cash, at any location of the business.

A card is created when it is put on an order and becomes active only once that order is fully paid. Only a hash of
its code is kept (and the last 4 characters, to tell cards apart); whoever holds the code can spend it, like cash.
Cards do not expire and carry no fees (Ontario's Consumer Protection Act and the rules of most provinces). Every
change of balance is an event in an append-only ledger."""
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Timestamps, TenantScoped, UUIDPk, fk


class GiftCard(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "gift_cards"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code_hash"),
        CheckConstraint("balance_cents >= 0", name="balance_not_negative"),
        CheckConstraint("initial_cents > 0", name="initial_positive"),
        CheckConstraint("status IN ('pending', 'active', 'disabled', 'cancelled')", name="status"),
    )
    code_hash: Mapped[str] = mapped_column(String(64))
    last4: Mapped[str] = mapped_column(String(4))
    initial_cents: Mapped[int] = mapped_column(BigInteger)
    balance_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    # pending: on an order not yet paid; active: can be spent; disabled: stopped by a manager (lost, refunded);
    # cancelled: its line was voided before the order was paid
    status: Mapped[str] = mapped_column(String(16), default="pending")
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="RESTRICT")  # where it was sold
    order_id: Mapped[uuid.UUID | None] = fk("orders.id", nullable=True, ondelete="SET NULL")
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(String(200))


class GiftCardEvent(UUIDPk, TenantScoped, Base):
    """A change of a card's balance or status. Append-only: the app role cannot update or delete rows."""
    __tablename__ = "gift_card_events"
    __table_args__ = (Index("ix_gift_card_events_card_created", "gift_card_id", "created_at"),)
    gift_card_id: Mapped[uuid.UUID] = fk("gift_cards.id", ondelete="CASCADE", index=False)
    kind: Mapped[str] = mapped_column(String(20))  # activated | redeemed | refunded | disabled | enabled | cancelled
    amount_cents: Mapped[int] = mapped_column(BigInteger, default=0)  # + adds to the balance, - spends
    balance_after_cents: Mapped[int] = mapped_column(BigInteger)
    location_id: Mapped[uuid.UUID | None] = fk("locations.id", nullable=True, ondelete="SET NULL", index=False)
    order_id: Mapped[uuid.UUID | None] = fk("orders.id", nullable=True, ondelete="SET NULL", index=False)
    payment_id: Mapped[uuid.UUID | None] = fk("payments.id", nullable=True, ondelete="SET NULL", index=False)
    employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL", index=False)
    note: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
