import uuid
from datetime import date, datetime

from sqlalchemy import BigInteger, Boolean, Date, DateTime, Index, Integer, String, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, Timestamps, TenantScoped, UUIDPk, fk, pk_fk, str_enum
from app.models.enums import Department


class Role(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "roles"
    __table_args__ = (UniqueConstraint("tenant_id", "name"),)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(String(300))
    permissions: Mapped[list[str]] = mapped_column(ARRAY(String(60)), default=list, server_default=text("'{}'"))
    all_locations: Mapped[bool] = mapped_column(Boolean, default=False)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    department: Mapped[Department | None] = mapped_column(str_enum(Department))  # labour reports (Phase 7)


class Employee(UUIDPk, Timestamps, TenantScoped, Base):
    """A person working for the tenant. May sign in to the admin app (email+password)
    and/or POS terminals (PIN)."""

    __tablename__ = "employees"
    __table_args__ = (
        # Email is a global sign-in identifier, so it is unique across tenants.
        Index("uq_employees_email_lower", func.lower(text("email")), unique=True, postgresql_where=text("email IS NOT NULL")),
        UniqueConstraint("tenant_id", "pin_lookup"),
    )
    role_id: Mapped[uuid.UUID] = fk("roles.id", ondelete="RESTRICT")
    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100), default="")
    display_name: Mapped[str | None] = mapped_column(String(60))
    email: Mapped[str | None] = mapped_column(String(254))
    phone: Mapped[str | None] = mapped_column(String(40))
    password_hash: Mapped[str | None] = mapped_column(String(255))
    pin_lookup: Mapped[str | None] = mapped_column(String(64))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    hourly_rate_cents: Mapped[int | None] = mapped_column(BigInteger)  # for labour cost (Phase 6)
    hired_on: Mapped[date | None] = mapped_column(Date)  # turnover reports (Phase 7b)
    ended_on: Mapped[date | None] = mapped_column(Date)  # last day worked; set when deactivated
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    role: Mapped[Role] = relationship(lazy="joined", innerjoin=True)
    location_links: Mapped[list["EmployeeLocation"]] = relationship(cascade="all, delete-orphan", lazy="selectin")

    @property
    def location_ids(self) -> list[uuid.UUID]:
        return [link.location_id for link in self.location_links]

    @property
    def has_pin(self) -> bool:
        return self.pin_lookup is not None


class EmployeeLocation(TenantScoped, Base):
    __tablename__ = "employee_locations"
    employee_id: Mapped[uuid.UUID] = pk_fk("employees.id")
    location_id: Mapped[uuid.UUID] = pk_fk("locations.id")


class RefreshToken(UUIDPk, TenantScoped, Base):
    __tablename__ = "refresh_tokens"
    employee_id: Mapped[uuid.UUID] = fk("employees.id", ondelete="CASCADE")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    family_id: Mapped[uuid.UUID] = mapped_column(index=True)  # rotation chain; reuse revokes the family
