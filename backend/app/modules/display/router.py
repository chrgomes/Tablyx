"""Customer displays (cafés): the POS says which order it is working on; a screen facing the customer shows it.

A display is a device registered as a *Customer display* and paired with a POS terminal, or the POS terminal itself
(a second window on the POS computer, for a second monitor). The order is read from the server, never from the POS,
so the display shows what is billed."""
import uuid
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Cookie, Depends, Request
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import Ctx, require_pos, utcnow
from app.core.errors import AppError
from app.core.permissions import P
from app.core.schemas import Schema
from app.models import CustomerDisplayState, Device, Location, Order, Restaurant
from app.models.enums import DeviceRole, OrderItemStatus, OrderStatus
from app.modules.kitchen.realtime import notify
from app.modules.kitchen.router import _device_ctx

router = APIRouter(tags=["customer display"])
Stage = Literal["idle", "order", "paying", "done"]
DONE_FOR = timedelta(seconds=30)  # "thank you" shows this long, then the welcome screen


class DisplayIn(Schema):
    order_id: uuid.UUID | None = None
    stage: Stage = "order"
    change_cents: int = Field(default=0, ge=0, le=10_000_000)


class DisplayLineOut(Schema):
    name: str
    variant_name: str | None
    quantity: int
    modifiers: list[str]
    line_total_cents: int


class DisplayTaxOut(Schema):
    name: str
    amount_cents: int


class DisplayOrderOut(Schema):
    order_number: int
    customer_name: str | None
    items: list[DisplayLineOut]
    subtotal_cents: int
    discount_cents: int
    taxes: list[DisplayTaxOut]
    tax_cents: int
    tip_cents: int
    total_cents: int
    paid_cents: int
    balance_cents: int


class DisplayOut(Schema):
    restaurant_name: str
    location_name: str
    paired: bool  # False: a customer display not yet paired with a POS terminal
    pos_name: str | None = None
    stage: Stage = "idle"
    order: DisplayOrderOut | None = None
    change_cents: int = 0
    server_time: datetime


@router.put("/pos/display", status_code=204)
def set_display(body: DisplayIn, ctx: Ctx = Depends(require_pos(P.POS_ACCESS))):
    """The POS shows ``order_id`` at ``stage`` on its customer display(s). Idle clears it."""
    device_id = ctx.principal.device_id
    if body.order_id is not None:
        o = ctx.db.get(Order, body.order_id)
        if o is None or o.location_id != ctx.principal.location_id:
            raise AppError("Order not found", code="invalid_order")
    st = ctx.db.scalar(select(CustomerDisplayState).where(CustomerDisplayState.pos_device_id == device_id))
    if st is None:
        st = CustomerDisplayState(pos_device_id=device_id)
        ctx.db.add(st)
    st.order_id = body.order_id if body.stage != "idle" else None
    st.stage = body.stage if body.order_id is not None else "idle"
    st.change_cents = body.change_cents if st.stage == "done" else 0
    st.updated_at = utcnow()
    ctx.db.flush()
    notify(ctx.db, ctx.principal.location_id, "display")
    ctx.db.commit()


def display_ctx(request: Request, db: Session = Depends(get_db), pos_device: str | None = Cookie(default=None)) -> Ctx:
    return _device_ctx(request, db, pos_device, (DeviceRole.CUSTOMER_DISPLAY, DeviceRole.POS))


def _order_out(o: Order) -> DisplayOrderOut:
    items = [i for i in o.items if i.status != OrderItemStatus.VOIDED]
    return DisplayOrderOut(
        order_number=o.order_number, customer_name=o.customer_name,
        items=[DisplayLineOut(name=i.name, variant_name=i.variant_name, quantity=i.quantity,
                              modifiers=[m.name for m in i.modifiers], line_total_cents=i.line_total_cents)
               for i in items],
        subtotal_cents=o.subtotal_cents or 0, discount_cents=o.discount_cents or 0,
        taxes=[DisplayTaxOut(name=t.name, amount_cents=t.amount_cents) for t in o.taxes],
        tax_cents=o.tax_cents or 0, tip_cents=o.tip_cents or 0, total_cents=o.total_cents or 0,
        paid_cents=o.paid_cents or 0, balance_cents=max(o.balance_due_cents, 0))


@router.get("/display/current", response_model=DisplayOut)
def current(ctx: Ctx = Depends(display_ctx)):
    """What the customer display shows now. A POS terminal may read its own (a second window on the POS)."""
    me = ctx.db.get(Device, ctx.principal.device_id)
    loc = ctx.db.get(Location, me.location_id)
    base = {"restaurant_name": ctx.db.get(Restaurant, loc.restaurant_id).name, "location_name": loc.name,
            "server_time": utcnow()}
    pos_id = me.id if me.role == DeviceRole.POS else me.paired_pos_id
    pos = ctx.db.get(Device, pos_id) if pos_id else None
    if pos is None or pos.location_id != me.location_id:
        return DisplayOut(**base, paired=False)
    out = DisplayOut(**base, paired=True, pos_name=pos.name)
    st = ctx.db.scalar(select(CustomerDisplayState).where(CustomerDisplayState.pos_device_id == pos.id))
    if st is None or st.stage == "idle" or st.order_id is None:
        return out
    o = ctx.db.get(Order, st.order_id)
    if o is None or o.status == OrderStatus.VOIDED or (st.stage == "done" and utcnow() - st.updated_at > DONE_FOR):
        return out
    out.stage, out.order, out.change_cents = st.stage, _order_out(o), st.change_cents
    return out
