import uuid
from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.audit import audit
from app.core.deps import Ctx, get_ctx, require, require_pos
from app.core.errors import AppError, Conflict
from app.core.permissions import P
from app.core.schemas import Schema, ShortName, Stamped
from app.models import DiningTable, Employee, FloorArea, Location, Order
from app.models.enums import OrderStatus, TableShape
from app.modules.common import apply_patch, get_or_404

router = APIRouter(tags=["tables"])
TABLES = require(P.TABLES_MANAGE)
OPEN_STATES = (OrderStatus.OPEN, OrderStatus.HELD)


class AreaIn(Schema):
    name: ShortName
    sort_order: int = 0
    is_active: bool = True


class AreaPatch(Schema):
    name: ShortName | None = None
    sort_order: int | None = None
    is_active: bool | None = None


class AreaOut(Stamped):
    location_id: uuid.UUID
    name: str
    sort_order: int
    is_active: bool


class Geometry(Schema):
    pos_x: int = Field(default=0, ge=0, le=200)
    pos_y: int = Field(default=0, ge=0, le=200)
    width: int = Field(default=1, ge=1, le=20)
    height: int = Field(default=1, ge=1, le=20)


class TableIn(Geometry):
    label: str = Field(min_length=1, max_length=20)
    area_id: uuid.UUID | None = None
    seats: int = Field(default=4, ge=1, le=100)
    shape: TableShape = TableShape.SQUARE
    is_active: bool = True
    out_of_service: bool = False


class TablePatch(Schema):
    label: str | None = Field(default=None, min_length=1, max_length=20)
    area_id: uuid.UUID | None = None
    seats: int | None = Field(default=None, ge=1, le=100)
    shape: TableShape | None = None
    pos_x: int | None = Field(default=None, ge=0, le=200)
    pos_y: int | None = Field(default=None, ge=0, le=200)
    width: int | None = Field(default=None, ge=1, le=20)
    height: int | None = Field(default=None, ge=1, le=20)
    is_active: bool | None = None
    out_of_service: bool | None = None


class TableOut(Stamped, Geometry):
    location_id: uuid.UUID
    area_id: uuid.UUID | None
    label: str
    seats: int
    shape: TableShape
    is_active: bool
    out_of_service: bool


class LayoutItem(Geometry):
    id: uuid.UUID
    area_id: uuid.UUID | None = None


class OpenOrderSummary(Schema):
    id: uuid.UUID
    order_number: int
    status: OrderStatus
    total_cents: int
    guest_count: int | None
    opened_at: datetime
    server_employee_id: uuid.UUID | None
    server_name: str | None


class TableStatusOut(TableOut):
    status: str = "available"  # available | occupied | out_of_service
    open_orders: list[OpenOrderSummary] = []
    seated_since: datetime | None = None


def _location(ctx: Ctx, location_id: uuid.UUID) -> Location:
    ctx.principal.require_location(location_id)
    return get_or_404(ctx.db, Location, location_id, "Location")


def _check_area(ctx: Ctx, area_id: uuid.UUID | None, location_id: uuid.UUID) -> None:
    if area_id is None:
        return
    area = get_or_404(ctx.db, FloorArea, area_id, "Floor area")
    if area.location_id != location_id:
        raise AppError("Floor area belongs to another location", code="invalid_reference")


# ---------- floor areas ----------
@router.get("/locations/{location_id}/floor-areas", response_model=list[AreaOut])
def list_areas(location_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    _location(ctx, location_id)
    return ctx.db.scalars(select(FloorArea).where(FloorArea.location_id == location_id)
                          .order_by(FloorArea.sort_order, FloorArea.name)).all()


@router.post("/locations/{location_id}/floor-areas", response_model=AreaOut, status_code=201)
def create_area(location_id: uuid.UUID, body: AreaIn, ctx: Ctx = Depends(TABLES)):
    _location(ctx, location_id)
    a = FloorArea(location_id=location_id, **body.model_dump())
    ctx.db.add(a)
    ctx.db.flush()
    audit(ctx, "floor_area.created", entity_type="floor_area", entity_id=a.id, location_id=location_id,
          data={"name": a.name})
    ctx.db.commit()
    return a


@router.patch("/floor-areas/{area_id}", response_model=AreaOut)
def patch_area(area_id: uuid.UUID, body: AreaPatch, ctx: Ctx = Depends(TABLES)):
    a = get_or_404(ctx.db, FloorArea, area_id, "Floor area")
    ctx.principal.require_location(a.location_id)
    changes = apply_patch(a, body.model_dump(exclude_unset=True, exclude_none=True))
    audit(ctx, "floor_area.updated", entity_type="floor_area", entity_id=a.id, location_id=a.location_id,
          data=changes)
    ctx.db.commit()
    return a


@router.delete("/floor-areas/{area_id}", status_code=204)
def delete_area(area_id: uuid.UUID, ctx: Ctx = Depends(TABLES)):
    a = get_or_404(ctx.db, FloorArea, area_id, "Floor area")
    ctx.principal.require_location(a.location_id)
    audit(ctx, "floor_area.deleted", entity_type="floor_area", entity_id=a.id, location_id=a.location_id)
    ctx.db.delete(a)  # tables keep existing, unassigned
    ctx.db.commit()


# ---------- tables ----------
@router.get("/locations/{location_id}/tables", response_model=list[TableOut])
def list_tables(location_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    _location(ctx, location_id)
    return ctx.db.scalars(select(DiningTable).where(DiningTable.location_id == location_id)
                          .order_by(DiningTable.label)).all()


@router.post("/locations/{location_id}/tables", response_model=TableOut, status_code=201)
def create_table(location_id: uuid.UUID, body: TableIn, ctx: Ctx = Depends(TABLES)):
    _location(ctx, location_id)
    _check_area(ctx, body.area_id, location_id)
    t = DiningTable(location_id=location_id, **body.model_dump())
    ctx.db.add(t)
    try:
        ctx.db.flush()
    except IntegrityError:
        raise Conflict(f"Table {body.label} already exists at this location", code="duplicate") from None
    audit(ctx, "table.created", entity_type="table", entity_id=t.id, location_id=location_id,
          data={"label": t.label, "seats": t.seats})
    ctx.db.commit()
    return t


@router.patch("/tables/{table_id}", response_model=TableOut)
def patch_table(table_id: uuid.UUID, body: TablePatch, ctx: Ctx = Depends(TABLES)):
    t = get_or_404(ctx.db, DiningTable, table_id, "Table")
    ctx.principal.require_location(t.location_id)
    data = body.model_dump(exclude_unset=True)
    if "area_id" in data:
        _check_area(ctx, data["area_id"], t.location_id)
    changes = apply_patch(t, {k: v for k, v in data.items() if v is not None or k == "area_id"})
    try:
        ctx.db.flush()
    except IntegrityError:
        raise Conflict("Another table has this label", code="duplicate") from None
    audit(ctx, "table.updated", entity_type="table", entity_id=t.id, location_id=t.location_id, data=changes)
    ctx.db.commit()
    return t


@router.put("/locations/{location_id}/tables/layout", response_model=list[TableOut])
def save_layout(location_id: uuid.UUID, body: list[LayoutItem], ctx: Ctx = Depends(TABLES)):
    """Bulk-save floor-plan positions from the layout editor."""
    _location(ctx, location_id)
    for item in body:
        t = get_or_404(ctx.db, DiningTable, item.id, "Table")
        if t.location_id != location_id:
            raise AppError("Table belongs to another location", code="invalid_reference")
        _check_area(ctx, item.area_id, location_id)
        apply_patch(t, item.model_dump(exclude={"id"}))
    audit(ctx, "table.layout_saved", entity_type="location", entity_id=location_id, location_id=location_id,
          data={"tables": len(body)})
    ctx.db.commit()
    return list_tables(location_id, ctx)


@router.delete("/tables/{table_id}", status_code=204)
def delete_table(table_id: uuid.UUID, ctx: Ctx = Depends(TABLES)):
    t = get_or_404(ctx.db, DiningTable, table_id, "Table")
    ctx.principal.require_location(t.location_id)
    if ctx.db.scalar(select(func.count()).select_from(Order).where(Order.table_id == t.id,
                                                                    Order.status.in_(OPEN_STATES))):
        raise Conflict("Table has open orders", code="in_use")
    if ctx.db.scalar(select(Order.id).where(Order.table_id == t.id).limit(1)):
        t.is_active = False  # keep history: deactivate instead of deleting
        audit(ctx, "table.deactivated", entity_type="table", entity_id=t.id, location_id=t.location_id)
    else:
        audit(ctx, "table.deleted", entity_type="table", entity_id=t.id, location_id=t.location_id)
        ctx.db.delete(t)
    ctx.db.commit()


# ---------- POS floor view ----------
def table_statuses(ctx: Ctx, location_id: uuid.UUID) -> list[TableStatusOut]:
    tables = ctx.db.scalars(select(DiningTable).where(DiningTable.location_id == location_id,
                                                      DiningTable.is_active.is_(True))
                            .order_by(DiningTable.label)).all()
    rows = ctx.db.execute(
        select(Order, Employee.first_name, Employee.display_name)
        .outerjoin(Employee, Employee.id == Order.server_employee_id)
        .where(Order.location_id == location_id, Order.table_id.is_not(None), Order.status.in_(OPEN_STATES))
        .order_by(Order.opened_at)).all()
    by_table: dict[uuid.UUID, list[OpenOrderSummary]] = {}
    for o, first, display in rows:
        by_table.setdefault(o.table_id, []).append(OpenOrderSummary(
            id=o.id, order_number=o.order_number, status=o.status, total_cents=o.total_cents,
            guest_count=o.guest_count, opened_at=o.opened_at, server_employee_id=o.server_employee_id,
            server_name=display or first))
    out = []
    for t in tables:
        orders = by_table.get(t.id, [])
        status = "out_of_service" if t.out_of_service else ("occupied" if orders else "available")
        out.append(TableStatusOut.model_validate(t).model_copy(update={
            "status": status, "open_orders": orders, "seated_since": orders[0].opened_at if orders else None}))
    return out


@router.get("/pos/tables", response_model=list[TableStatusOut])
def pos_tables(ctx: Ctx = Depends(require_pos(P.POS_ACCESS))):
    return table_statuses(ctx, ctx.principal.location_id)


@router.get("/pos/floor-areas", response_model=list[AreaOut])
def pos_areas(ctx: Ctx = Depends(require_pos(P.POS_ACCESS))):
    return ctx.db.scalars(select(FloorArea).where(FloorArea.location_id == ctx.principal.location_id,
                                                  FloorArea.is_active.is_(True))
                          .order_by(FloorArea.sort_order, FloorArea.name)).all()
