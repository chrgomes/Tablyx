"""Small helpers shared by domain routers."""
import uuid
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from app.core.errors import NotFound

T = TypeVar("T")


def get_or_404(db: Session, model: type[T], id_: uuid.UUID, what: str | None = None) -> T:
    """Load by id under the tenant policy; rows of other tenants are indistinguishable from missing."""
    obj = db.get(model, id_)
    if obj is None:
        raise NotFound(f"{what or model.__name__} not found")
    return obj


def apply_patch(obj: Any, patch: dict[str, Any], exclude: set[str] = frozenset()) -> dict[str, Any]:
    """Set the given fields, returning {field: [old, new]} for those that changed (for audit)."""
    changes = {}
    for k, v in patch.items():
        if k in exclude:
            continue
        old = getattr(obj, k)
        if old != v:
            setattr(obj, k, v)
            changes[k] = [_j(old), _j(v)]
    return changes


def _j(v: Any) -> Any:
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (list, tuple)):
        return [_j(x) for x in v]
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    return str(v)


def sync_links(collection: list, wanted: list[uuid.UUID], attr: str, factory, order_attr: str | None = None) -> None:  # noqa: ANN001
    """Make a link collection (composite-PK association rows) match `wanted`, keeping rows that
    stay, so the unit of work never deletes and re-inserts the same primary key."""
    wanted = list(dict.fromkeys(wanted))
    existing = {getattr(link, attr): link for link in collection}
    for key, link in existing.items():
        if key not in wanted:
            collection.remove(link)
    for i, key in enumerate(wanted):
        link = existing.get(key)
        if link is None:
            link = factory(key)
            collection.append(link)
        if order_attr:
            setattr(link, order_attr, i)
