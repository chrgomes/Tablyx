import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, MetaData, func, text
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


class UUIDPk:
    id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()")
    )


class Timestamps:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class TenantScoped:
    """Marker + column for tables protected by the tenant row-level-security policy."""

    __tenant_scoped__ = True

    @declared_attr
    def tenant_id(cls) -> Mapped[uuid.UUID]:  # noqa: N805
        return mapped_column(PgUUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)


def fk(target: str, *, nullable: bool = False, ondelete: str | None = None, index: bool = True) -> Mapped:
    return mapped_column(PgUUID(as_uuid=True), ForeignKey(target, ondelete=ondelete), nullable=nullable, index=index)


def pk_fk(target: str, *, ondelete: str = "CASCADE") -> Mapped:
    """A UUID column that is both part of a composite primary key and a foreign key."""
    return mapped_column(PgUUID(as_uuid=True), ForeignKey(target, ondelete=ondelete), primary_key=True)


def str_enum(e):  # noqa: ANN001
    from sqlalchemy import Enum

    return Enum(e, native_enum=False, length=32, values_callable=lambda x: [m.value for m in x], validate_strings=True)
