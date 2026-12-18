"""Staff side of catering: settings, packages, the event list and editor (custom menu, quote, acceptance,
confirmation, cancellation), quote/invoice PDFs, and the production schedule. Deposits and balances are taken at
the POS like any order payment (the order is an ordinary order with channel ``catering``)."""
import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, or_, select

from app.core.audit import audit
from app.core.config import get_settings
from app.core.deps import Ctx, get_ctx, require, require_pos
from app.core.errors import AppError
from app.core.permissions import P
from app.core.schemas import Page
from app.models import CateringEvent, CateringPackage, Location, Order, Restaurant
from app.models.enums import CateringStatus, OrderStatus
from app.modules.catering import service as svc
from app.modules.catering.schemas import (
    CancelIn,
    CancelPreviewOut,
    CateringSettingsIn,
    CateringSettingsOut,
    EventCreate,
    EventOut,
    EventPatch,
    EventSummaryOut,
    LinesIn,
    PackageIn,
    PackageOut,
    ProductionOut,
    ReasonIn,
)
from app.modules.common import get_or_404
from app.modules.kitchen.realtime import notify as live

router = APIRouter(tags=["catering"])
manage = require(P.CATERING_MANAGE)


def _location(ctx: Ctx, location_id: uuid.UUID) -> Location:
    ctx.principal.require_location(location_id)
    return get_or_404(ctx.db, Location, location_id, "Location")


def _event(ctx: Ctx, event_id: uuid.UUID, *, lock: bool = False):  # noqa: ANN202
    event, order = svc.load(ctx.db, event_id, lock=lock)
    if not ctx.principal.can_access_location(event.location_id):
        from app.core.errors import NotFound

        raise NotFound("Catering order not found")
    return event, order


def _out(ctx: Ctx, event: CateringEvent, order: Order) -> EventOut:
    ctx.db.flush()
    ctx.db.refresh(order)
    return EventOut(**svc.event_out(ctx.db, event, order))


def _done(ctx: Ctx, event: CateringEvent, order: Order) -> EventOut:
    out = _out(ctx, event, order)
    ctx.db.commit()
    live(ctx.db, event.location_id, "catering")
    return out


# ======================= settings =======================
def _settings_out(ctx: Ctx, location_id: uuid.UUID) -> CateringSettingsOut:
    s = svc.settings_for(ctx.db, location_id)
    data = {k: getattr(s, k) for k in CateringSettingsIn.model_fields}
    return CateringSettingsOut(**data, location_id=location_id, request_url=svc.request_url(ctx.db, location_id),
                               email_configured=get_settings().email_configured)


@router.get("/locations/{location_id}/catering-settings", response_model=CateringSettingsOut)
def get_settings_(location_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    _location(ctx, location_id)
    out = _settings_out(ctx, location_id)
    ctx.db.commit()
    return out


@router.put("/locations/{location_id}/catering-settings", response_model=CateringSettingsOut)
def put_settings(location_id: uuid.UUID, body: CateringSettingsIn, ctx: Ctx = Depends(manage)):
    _location(ctx, location_id)
    s = svc.settings_for(ctx.db, location_id)
    data = body.model_dump(mode="json")
    for k, v in data.items():
        setattr(s, k, v)
    audit(ctx, "catering.settings_updated", entity_type="location", entity_id=location_id, location_id=location_id,
          data=data)
    ctx.db.flush()
    out = _settings_out(ctx, location_id)
    ctx.db.commit()
    return out


# ======================= packages =======================
def _pkg_out(p: CateringPackage) -> PackageOut:
    return PackageOut.model_validate(p)


@router.get("/catering/packages", response_model=list[PackageOut])
def list_packages(restaurant_id: uuid.UUID | None = None, include_inactive: bool = True,
                  ctx: Ctx = Depends(get_ctx)):
    # read by anyone who builds catering orders; changed only with catering.manage
    q = select(CateringPackage)
    if restaurant_id:
        q = q.where(CateringPackage.restaurant_id == restaurant_id)
    if not include_inactive:
        q = q.where(CateringPackage.is_active.is_(True))
    return [_pkg_out(p) for p in ctx.db.scalars(q.order_by(CateringPackage.sort_order, CateringPackage.name))]


@router.post("/catering/packages", response_model=PackageOut, status_code=201)
def create_package(body: PackageIn, ctx: Ctx = Depends(manage)):
    get_or_404(ctx.db, Restaurant, body.restaurant_id, "Restaurant")
    pkg = CateringPackage(restaurant_id=body.restaurant_id)
    svc.apply_package(ctx.db, pkg, body)
    ctx.db.add(pkg)
    ctx.db.flush()
    audit(ctx, "catering.package_created", entity_type="catering_package", entity_id=pkg.id,
          data={"name": pkg.name, "price_cents": pkg.price_cents})
    ctx.db.commit()
    return _pkg_out(pkg)


@router.put("/catering/packages/{package_id}", response_model=PackageOut)
def update_package(package_id: uuid.UUID, body: PackageIn, ctx: Ctx = Depends(manage)):
    pkg = get_or_404(ctx.db, CateringPackage, package_id, "Package")
    if body.restaurant_id != pkg.restaurant_id:
        raise AppError("A package cannot move to another restaurant", code="invalid_restaurant")
    before = {"price_cents": pkg.price_cents, "is_active": pkg.is_active}
    svc.apply_package(ctx.db, pkg, body)
    audit(ctx, "catering.package_updated", entity_type="catering_package", entity_id=pkg.id,
          data={"before": before, "price_cents": pkg.price_cents, "is_active": pkg.is_active})
    ctx.db.commit()
    return _pkg_out(pkg)


@router.delete("/catering/packages/{package_id}", status_code=204)
def delete_package(package_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    """Packages already on orders keep their lines (the line copies name and price); the link is cleared."""
    pkg = get_or_404(ctx.db, CateringPackage, package_id, "Package")
    audit(ctx, "catering.package_deleted", entity_type="catering_package", entity_id=pkg.id, data={"name": pkg.name})
    ctx.db.delete(pkg)
    ctx.db.commit()
    return Response(status_code=204)


# ======================= events =======================
@router.get("/catering/events", response_model=Page[EventSummaryOut])
def list_events(location_id: uuid.UUID | None = None, status: list[CateringStatus] = Query(default=[]),
                view: str = Query(default="upcoming", pattern="^(upcoming|requests|past|all)$"),
                since: date | None = None, until: date | None = None,
                q: str | None = Query(default=None, max_length=60),
                limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0),
                ctx: Ctx = Depends(manage)):
    p = ctx.principal
    stmt = select(CateringEvent, Order).join(Order, Order.id == CateringEvent.order_id)
    if location_id:
        p.require_location(location_id)
        stmt = stmt.where(CateringEvent.location_id == location_id)
    elif p.scope == "pos":
        stmt = stmt.where(CateringEvent.location_id == p.location_id)
    elif not p.all_locations:
        stmt = stmt.where(CateringEvent.location_id.in_(p.location_ids or [uuid.UUID(int=0)]))
    now = datetime.now().astimezone()
    open_ = (CateringStatus.DRAFT, CateringStatus.QUOTED, CateringStatus.ACCEPTED, CateringStatus.CONFIRMED)
    order_by = CateringEvent.serve_at
    if status:
        stmt = stmt.where(CateringEvent.status.in_(status))
    elif view == "upcoming":
        stmt = stmt.where(CateringEvent.status.in_(open_), Order.status == OrderStatus.OPEN)
    elif view == "requests":
        stmt = stmt.where(CateringEvent.status == CateringStatus.DRAFT, CateringEvent.source == "online")
    elif view == "past":
        stmt = stmt.where(or_(CateringEvent.status.notin_(open_), Order.status != OrderStatus.OPEN,
                              CateringEvent.serve_at < now))
        order_by = CateringEvent.serve_at.desc()
    if since:
        stmt = stmt.where(CateringEvent.serve_at >= datetime.combine(since, datetime.min.time()).astimezone())
    if until:
        stmt = stmt.where(CateringEvent.serve_at < datetime.combine(until, datetime.min.time()).astimezone())
    if q:
        conds = [CateringEvent.contact_name.ilike(f"%{q}%"), CateringEvent.company.ilike(f"%{q}%"),
                 CateringEvent.event_name.ilike(f"%{q}%")]
        if q.isdigit():
            conds.append(Order.order_number == int(q))
        stmt = stmt.where(or_(*conds))
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = ctx.db.execute(stmt.order_by(order_by).limit(limit).offset(offset)).all()
    return Page(items=[EventSummaryOut(**svc.summary_out(e, o)) for e, o in rows], total=total, limit=limit,
                offset=offset)


@router.post("/catering/events", response_model=EventOut, status_code=201)
def create_event(body: EventCreate, ctx: Ctx = Depends(manage)):
    _location(ctx, body.location_id)
    event, order = svc.create(ctx, body.location_id, body, source="staff", lines=body.lines,
                              internal_notes=body.internal_notes)
    return _done(ctx, event, order)


@router.get("/catering/events/{event_id}", response_model=EventOut)
def get_event(event_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    event, order = _event(ctx, event_id)
    return _out(ctx, event, order)


@router.patch("/catering/events/{event_id}", response_model=EventOut)
def update_event(event_id: uuid.UUID, body: EventPatch, ctx: Ctx = Depends(manage)):
    """Event details. A change to a sent quote takes it back to draft: send the new version."""
    event, order = _event(ctx, event_id, lock=True)
    if event.status not in svc.EDITABLE_STATUSES:
        raise AppError(f"This catering order is {event.status.value}", code="catering_not_editable")
    s = svc.settings_for(ctx.db, event.location_id)
    svc.apply_details(ctx.db, event, order, body, s)
    event.internal_notes = body.internal_notes
    if body.deposit_percent is not None and event.status in (CateringStatus.DRAFT, CateringStatus.QUOTED):
        event.deposit_percent = body.deposit_percent
    svc.recalc(ctx.db, event, order)
    svc.reopen_quote(event)
    audit(ctx, "catering.updated", entity_type="catering_event", entity_id=event.id, location_id=event.location_id,
          data={"serve_at": event.serve_at.isoformat(), "guests": event.guest_count, "status": event.status.value})
    return _done(ctx, event, order)


@router.put("/catering/events/{event_id}/lines", response_model=EventOut)
def put_lines(event_id: uuid.UUID, body: LinesIn, ctx: Ctx = Depends(manage)):
    event, order = _event(ctx, event_id, lock=True)
    s = svc.settings_for(ctx.db, event.location_id)
    fee = body.delivery_fee_cents if body.delivery_fee_cents is not None else s.delivery_fee_cents
    svc.set_lines(ctx, event, order, body.lines, discount=(body.discount_type, body.discount_value),
                  delivery_fee_cents=fee)
    svc.reopen_quote(event)
    svc.schedule(ctx.db, event, order, s)
    audit(ctx, "catering.menu_updated", entity_type="catering_event", entity_id=event.id, location_id=event.location_id,
          data={"lines": len(body.lines), "total_cents": order.total_cents})
    return _done(ctx, event, order)


@router.post("/catering/events/{event_id}/send-quote", response_model=EventOut)
def send_quote(event_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    event, order = _event(ctx, event_id, lock=True)
    svc.send_quote(ctx, event, order)
    return _done(ctx, event, order)


@router.post("/catering/events/{event_id}/accept", response_model=EventOut)
def accept(event_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    """The customer agreed by phone or in person: staff record the acceptance."""
    event, order = _event(ctx, event_id, lock=True)
    if event.status in (CateringStatus.DRAFT, CateringStatus.EXPIRED):
        svc.mark_quoted(ctx, event, order)
    svc.accept(ctx.db, event, order, by=f"staff: {svc.staff_name(ctx)}", ctx=ctx)
    return _done(ctx, event, order)


@router.post("/catering/events/{event_id}/confirm", response_model=EventOut)
def confirm(event_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    """Confirm without waiting for the deposit (a regular client, a cheque in the mail...)."""
    event, order = _event(ctx, event_id, lock=True)
    if event.status in (CateringStatus.DRAFT, CateringStatus.EXPIRED):
        svc.mark_quoted(ctx, event, order)
    svc.confirm(ctx.db, event, order, by=f"staff: {svc.staff_name(ctx)}", ctx=ctx)
    return _done(ctx, event, order)


@router.post("/catering/events/{event_id}/decline", response_model=EventOut)
def decline(event_id: uuid.UUID, body: ReasonIn, ctx: Ctx = Depends(manage)):
    event, order = _event(ctx, event_id, lock=True)
    svc.decline(ctx.db, event, order, body.reason, by="staff", ctx=ctx)
    return _done(ctx, event, order)


@router.get("/catering/events/{event_id}/cancel-preview", response_model=CancelPreviewOut)
def cancel_preview(event_id: uuid.UUID, keep_cents: int | None = Query(default=None, ge=0),
                   ctx: Ctx = Depends(manage)):
    event, order = _event(ctx, event_id)
    return svc.cancel_preview(ctx.db, event, order, keep_override=keep_cents)


@router.post("/catering/events/{event_id}/cancel", response_model=EventOut)
def cancel(event_id: uuid.UUID, body: CancelIn, ctx: Ctx = Depends(manage)):
    event, order = _event(ctx, event_id, lock=True)
    svc.cancel(ctx.db, event, order, body.reason, by="staff", keep_override=body.keep_cents, ctx=ctx)
    return _done(ctx, event, order)


@router.post("/catering/events/{event_id}/send-to-kitchen", response_model=EventOut)
def send_to_kitchen(event_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    """Start production now instead of at the scheduled time."""
    event, order = _event(ctx, event_id, lock=True)
    if event.status != CateringStatus.CONFIRMED:
        raise AppError("Confirm the order before sending it to the kitchen", code="not_confirmed")
    if order.status != OrderStatus.OPEN:
        raise AppError(f"Order is {order.status.value}", code="order_not_open")
    svc.fire(ctx.db, event, order)
    audit(ctx, "catering.sent_to_kitchen", entity_type="catering_event", entity_id=event.id,
          location_id=event.location_id, data={"early": True})
    return _done(ctx, event, order)


@router.get("/catering/events/{event_id}/{kind}.pdf")
def document(event_id: uuid.UUID, kind: str, ctx: Ctx = Depends(manage)):
    if kind not in ("quote", "invoice"):
        from app.core.errors import NotFound

        raise NotFound("Document not found")
    event, order = _event(ctx, event_id)
    body, name = svc.document(ctx.db, event, order, kind)
    return Response(body, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{name}"'})


# ======================= production =======================
@router.get("/catering/production", response_model=ProductionOut)
def production(location_id: uuid.UUID, day: date = Query(alias="date"), ctx: Ctx = Depends(manage)):
    _location(ctx, location_id)
    return svc.production(ctx.db, location_id, day.isoformat())


# ======================= POS: deposits and balances =======================
@router.get("/pos/catering", response_model=list[EventSummaryOut])
def pos_catering(ctx: Ctx = Depends(require_pos(P.PAYMENTS_TAKE))):
    """Accepted and confirmed catering at this terminal's location, soonest first, to take a deposit or balance."""
    rows = ctx.db.execute(select(CateringEvent, Order).join(Order, Order.id == CateringEvent.order_id).where(
        CateringEvent.location_id == ctx.principal.location_id, Order.status == OrderStatus.OPEN,
        CateringEvent.status.in_((CateringStatus.QUOTED, CateringStatus.ACCEPTED, CateringStatus.CONFIRMED,
                                  CateringStatus.CANCELLED)))
        .order_by(CateringEvent.serve_at).limit(200)).all()
    return [EventSummaryOut(**svc.summary_out(e, o)) for e, o in rows]
