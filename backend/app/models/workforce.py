"""Employee time, tips and cash accountability (Phase 6).

* Time clock: employees clock in and out (with breaks) on a POS terminal. A location can require being clocked in
  before taking orders or payments.
* Shifts: the published schedule (planned hours), compared with the time clock.
* Tips are credited to the employee who served the order; a location can pool them per business day, split by
  hours worked × role weight (computed in reports from payments and time entries, nothing duplicated here).
* Cash drawers: one session per POS terminal (till) at a time: opening float, cash sales and refunds, pay-ins and
  pay-outs, a blind count at close, and the over/short charged to the employee who closed it."""
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, DateTime, Index, Integer, String, UniqueConstraint, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TenantScoped, Timestamps, UUIDPk, fk, pk_fk, str_enum
from app.models.enums import DrawerMovementKind, DrawerStatus


class StaffSettings(Timestamps, TenantScoped, Base):
    __tablename__ = "staff_settings"
    location_id: Mapped[uuid.UUID] = pk_fk("locations.id")
    require_clock_in: Mapped[bool] = mapped_column(Boolean, default=False)  # before orders / payments on the POS
    require_cash_drawer: Mapped[bool] = mapped_column(Boolean, default=False)  # an open drawer for cash payments
    default_float_cents: Mapped[int] = mapped_column(BigInteger, default=20000)
    tip_pooling: Mapped[bool] = mapped_column(Boolean, default=False)
    # role id -> weight for the pool (missing = 1; 0 = not in the pool, e.g. managers)
    tip_role_weights: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    pay_period_days: Mapped[int] = mapped_column(Integer, default=14)
    pay_period_anchor: Mapped[str] = mapped_column(String(10), default="2026-01-05")  # a period's first day
    max_shift_hours: Mapped[int] = mapped_column(Integer, default=16)  # forgotten clock-outs are flagged after this


class TimeEntry(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "time_entries"
    __table_args__ = (
        Index("uq_time_entries_open", "employee_id", unique=True, postgresql_where=text("clock_out_at IS NULL")),
        CheckConstraint("clock_out_at IS NULL OR clock_out_at >= clock_in_at", name="out_after_in"),
    )
    employee_id: Mapped[uuid.UUID] = fk("employees.id", ondelete="CASCADE")
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE")
    role_id: Mapped[uuid.UUID | None] = fk("roles.id", nullable=True, ondelete="SET NULL", index=False)
    role_name: Mapped[str | None] = mapped_column(String(80))  # role at clock-in (pay rate, tip weight)
    clock_in_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    clock_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    clock_in_device_id: Mapped[uuid.UUID | None] = fk("devices.id", nullable=True, ondelete="SET NULL", index=False)
    clock_out_device_id: Mapped[uuid.UUID | None] = fk("devices.id", nullable=True, ondelete="SET NULL", index=False)
    declared_cash_tips_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    note: Mapped[str | None] = mapped_column(String(300))
    edited_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL",
                                                        index=False)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    breaks: Mapped[list["TimeBreak"]] = relationship(cascade="all, delete-orphan", lazy="selectin",
                                                     order_by="TimeBreak.started_at")


class TimeBreak(UUIDPk, TenantScoped, Base):
    __tablename__ = "time_breaks"
    __table_args__ = (CheckConstraint("ended_at IS NULL OR ended_at >= started_at", name="end_after_start"),)
    time_entry_id: Mapped[uuid.UUID] = fk("time_entries.id", ondelete="CASCADE")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid: Mapped[bool] = mapped_column(Boolean, default=False)


class Shift(UUIDPk, Timestamps, TenantScoped, Base):
    """A scheduled shift."""

    __tablename__ = "shifts"
    __table_args__ = (CheckConstraint("ends_at > starts_at", name="ends_after_starts"),
                      Index("ix_shifts_location_starts", "location_id", "starts_at"))
    employee_id: Mapped[uuid.UUID] = fk("employees.id", ondelete="CASCADE")
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="CASCADE", index=False)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    position: Mapped[str | None] = mapped_column(String(60))  # Server, Line cook, Bar
    notes: Mapped[str | None] = mapped_column(String(300))
    published: Mapped[bool] = mapped_column(Boolean, default=False)


class CashDrawerSession(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "cash_drawer_sessions"
    __table_args__ = (
        Index("uq_cash_drawer_sessions_open", "device_id", unique=True, postgresql_where=text("status = 'open'")),
        UniqueConstraint("tenant_id", "client_session_id"),
    )
    location_id: Mapped[uuid.UUID] = fk("locations.id", ondelete="RESTRICT")
    device_id: Mapped[uuid.UUID] = fk("devices.id", ondelete="RESTRICT")
    device_name: Mapped[str] = mapped_column(String(100))
    status: Mapped[DrawerStatus] = mapped_column(str_enum(DrawerStatus), default=DrawerStatus.OPEN)
    opened_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL",
                                                        index=False)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    opening_float_cents: Mapped[int] = mapped_column(BigInteger)
    closed_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    counted_cents: Mapped[int | None] = mapped_column(BigInteger)  # blind count at close
    expected_cents: Mapped[int | None] = mapped_column(BigInteger)  # fixed at close
    over_short_cents: Mapped[int | None] = mapped_column(BigInteger)  # counted − expected
    count_detail: Mapped[dict | None] = mapped_column(JSONB)  # denominations, if counted that way
    notes: Mapped[str | None] = mapped_column(String(300))
    # Opened on an offline tablet: the tablet's id for it, so a retried upload does not open it twice.
    client_session_id: Mapped[str | None] = mapped_column(String(64))
    movements: Mapped[list["CashDrawerMovement"]] = relationship(lazy="selectin",
                                                                 order_by="CashDrawerMovement.created_at")


class CashDrawerMovement(UUIDPk, TenantScoped, Base):
    """Append-only. ``amount_cents`` is signed: money into the drawer is positive."""

    __tablename__ = "cash_drawer_movements"
    session_id: Mapped[uuid.UUID] = fk("cash_drawer_sessions.id", ondelete="CASCADE")
    kind: Mapped[DrawerMovementKind] = mapped_column(str_enum(DrawerMovementKind))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str | None] = mapped_column(String(200))
    payment_id: Mapped[uuid.UUID | None] = fk("payments.id", nullable=True, ondelete="SET NULL")
    refund_id: Mapped[uuid.UUID | None] = fk("refunds.id", nullable=True, ondelete="SET NULL", index=False)
    employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL", index=False)
    approved_by_employee_id: Mapped[uuid.UUID | None] = fk("employees.id", nullable=True, ondelete="SET NULL",
                                                          index=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
