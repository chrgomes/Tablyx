"""Customer management and loyalty (Phase 6). The customer record itself is ``customers`` (Phase 4, extended);
this adds addresses, staff notes and the visit-based stamp card."""
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPk, fk, pk_fk, str_enum
from app.models.enums import LoyaltyEventKind, LoyaltyRewardType


class CustomerAddress(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "customer_addresses"
    customer_id: Mapped[uuid.UUID] = fk("customers.id", ondelete="CASCADE")
    label: Mapped[str | None] = mapped_column(String(40))  # Home, Office
    line1: Mapped[str] = mapped_column(String(200))
    line2: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(100))
    province: Mapped[str] = mapped_column(String(2))
    postal_code: Mapped[str] = mapped_column(String(7))
    instructions: Mapped[str | None] = mapped_column(String(300))
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)


class CustomerNote(UUIDPk, TenantScoped, Base):
    __tablename__ = "customer_notes"
    customer_id: Mapped[uuid.UUID] = fk("customers.id", ondelete="CASCADE")
    body: Mapped[str] = mapped_column(Text)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)  # shown on the POS when the customer is attached
    employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL", index=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LoyaltyProgram(UUIDPk, Timestamps, TenantScoped, Base):
    """The company's stamp card: one stamp per paid visit; ``stamps_required`` stamps earn a reward."""

    __tablename__ = "loyalty_programs"
    __table_args__ = (UniqueConstraint("tenant_id"),)  # one program per company
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    name: Mapped[str] = mapped_column(String(80), default="Stamp card")
    stamps_required: Mapped[int] = mapped_column(Integer, default=10)
    min_spend_cents: Mapped[int] = mapped_column(BigInteger, default=0)  # order subtotal needed for a stamp
    reward_type: Mapped[LoyaltyRewardType] = mapped_column(str_enum(LoyaltyRewardType),
                                                           default=LoyaltyRewardType.FREE_ITEM)
    reward_product_ids: Mapped[list[uuid.UUID]] = mapped_column(  # free_item: any of these (the cheapest on the order)
        ARRAY(PgUUID(as_uuid=True)),
        default=list, server_default=text("'{}'"))
    # amount: cents off; percent: % off; free_item: the most it may be worth (0 = no cap)
    reward_value: Mapped[int] = mapped_column(BigInteger, default=0)
    reward_label: Mapped[str] = mapped_column(String(80), default="Free item")
    channels: Mapped[list[str]] = mapped_column(ARRAY(String(20)), default=lambda: ["pos", "online"],
                                                server_default=text("'{pos,online}'"))


class LoyaltyAccount(TenantScoped, Base):
    __tablename__ = "loyalty_accounts"
    customer_id: Mapped[uuid.UUID] = pk_fk("customers.id")
    stamps: Mapped[int] = mapped_column(Integer, default=0)  # towards the next reward
    rewards_available: Mapped[int] = mapped_column(Integer, default=0)
    lifetime_stamps: Mapped[int] = mapped_column(Integer, default=0)
    rewards_redeemed: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


class LoyaltyEvent(UUIDPk, TenantScoped, Base):
    """Append-only stamp ledger. ``stamps`` and ``rewards`` are the signed changes to the account."""

    __tablename__ = "loyalty_events"
    __table_args__ = (
        # one stamp per order, one live redemption per order
        Index("uq_loyalty_events_order_earn", "order_id", unique=True, postgresql_where=text("kind = 'earn'")),
    )
    customer_id: Mapped[uuid.UUID] = fk("customers.id", ondelete="CASCADE")
    kind: Mapped[LoyaltyEventKind] = mapped_column(str_enum(LoyaltyEventKind))
    stamps: Mapped[int] = mapped_column(Integer, default=0)
    rewards: Mapped[int] = mapped_column(Integer, default=0)
    order_id: Mapped[uuid.UUID | None] = fk("orders.id", nullable=True, ondelete="SET NULL")
    location_id: Mapped[uuid.UUID | None] = fk("locations.id", nullable=True, ondelete="SET NULL", index=False)
    employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL", index=False)
    note: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
