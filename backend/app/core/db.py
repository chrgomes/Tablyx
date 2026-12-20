"""Database engine and session management.

Tenant isolation: every tenant-scoped table has a PostgreSQL row-level security policy
comparing ``tenant_id`` with the transaction-local setting ``app.tenant_id``. The session
hook below re-applies that setting at the start of *every* transaction from
``session.info["tenant_id"]``, so commits inside a request never lose the tenant context.
"""
from collections.abc import Iterator
from uuid import UUID

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

engine = create_engine(get_settings().database_url, pool_pre_ping=True, pool_size=10, max_overflow=20)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


@event.listens_for(Session, "after_begin")
def _apply_tenant_context(session: Session, transaction, connection) -> None:  # noqa: ANN001
    tenant_id = session.info.get("tenant_id")
    connection.execute(
        text("SELECT set_config('app.tenant_id', :tid, true)"),
        {"tid": str(tenant_id) if tenant_id else ""},
    )
    if session.info.get("read_only"):  # support view (Phase 8c): the database refuses every write
        connection.execute(text("SET LOCAL transaction_read_only = on"))


@event.listens_for(Session, "before_flush")
def _stamp_tenant_id(session: Session, flush_context, instances) -> None:  # noqa: ANN001
    """Fill tenant_id on new tenant-scoped rows from the session's tenant context."""
    tenant_id = session.info.get("tenant_id")
    for obj in session.new:
        if hasattr(obj, "tenant_id") and getattr(obj, "tenant_id", None) is None and tenant_id:
            obj.tenant_id = tenant_id


def set_tenant(session: Session, tenant_id: UUID) -> None:
    """Bind the session to a tenant. Applies immediately if a transaction is already open."""
    session.info["tenant_id"] = tenant_id
    if session.in_transaction():
        session.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant_id)})


def set_read_only(session: Session) -> None:
    """Make this session's transactions read-only, starting with the open one."""
    session.info["read_only"] = True
    if session.in_transaction():
        session.execute(text("SET LOCAL transaction_read_only = on"))


def get_db() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
