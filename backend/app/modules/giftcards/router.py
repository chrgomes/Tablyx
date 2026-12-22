"""Gift cards: sold and checked on the POS, listed and stopped in the back office. Paying with one is a payment of
method ``gift_card`` (POST /orders/{id}/payments with ``gift_card_code``)."""
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import Field
from sqlalchemy import func, select

from app.core.audit import audit
from app.core.deps import Ctx, require, require_pos
from app.core.permissions import P
from app.core.schemas import Schema
from app.models import GiftCard, GiftCardEvent, Location
from app.modules.common import get_or_404
from app.modules.giftcards import service as svc
from app.modules.orders import service as orders
from app.modules.orders.router import _out
from app.modules.orders.schemas import OrderOut

router = APIRouter(tags=["gift cards"])


class SellIn(Schema):
    amount_cents: int = Field(ge=svc.MIN_CENTS, le=svc.MAX_CENTS)
    code: str | None = Field(default=None, max_length=64)  # a physical card's number; empty: make a new code


class SellOut(Schema):
    order: OrderOut
    gift_card_id: uuid.UUID
    last4: str
    code: str | None  # a new code, shown this once: write it on the card or print it


class CheckIn(Schema):
    code: str = Field(min_length=1, max_length=64)


class CheckOut(Schema):
    last4: str
    status: str
    balance_cents: int


class CardOut(Schema):
    id: uuid.UUID
    last4: str
    status: str
    initial_cents: int
    balance_cents: int
    location_id: uuid.UUID
    location_name: str | None = None
    order_id: uuid.UUID | None
    created_at: datetime
    activated_at: datetime | None
    note: str | None


class EventOut(Schema):
    id: uuid.UUID
    kind: str
    amount_cents: int
    balance_after_cents: int
    location_id: uuid.UUID | None
    order_id: uuid.UUID | None
    payment_id: uuid.UUID | None
    note: str | None
    created_at: datetime


class CardDetailOut(CardOut):
    events: list[EventOut]


class CardListOut(Schema):
    cards: list[CardOut]
    outstanding_cents: int  # what active cards can still buy: owed to customers
    active_count: int
    sold_cents: int  # value of every card activated
    redeemed_cents: int  # spent, net of refunds back onto cards


class StatusIn(Schema):
    note: str | None = Field(default=None, max_length=200)


# ---------- POS ----------
@router.post("/orders/{order_id}/gift-cards", response_model=SellOut, status_code=201)
def sell(order_id: uuid.UUID, body: SellIn, ctx: Ctx = Depends(require_pos(P.POS_ACCESS, P.ORDERS_CREATE))):
    order = orders.load_editable(ctx, order_id)
    card, _, code = svc.sell(ctx.db, ctx.tenant_id, order, body.amount_cents, body.code, ctx.principal.employee_id)
    orders.recalculate(ctx, order)
    audit(ctx, "gift_card.sold", entity_type="gift_card", entity_id=card.id, location_id=order.location_id,
          data={"order_id": str(order.id), "amount_cents": body.amount_cents, "last4": card.last4,
                "new_code": code is not None})
    ctx.db.commit()
    return SellOut(order=_out(order), gift_card_id=card.id, last4=card.last4, code=code)


@router.post("/pos/gift-cards/check", response_model=CheckOut)
def check(body: CheckIn, ctx: Ctx = Depends(require_pos(P.POS_ACCESS))):
    """A card's balance (the code is sent in the body, never in a URL)."""
    card = svc.find(ctx.db, ctx.tenant_id, body.code)
    if card is None or card.status in ("pending", "cancelled"):
        return CheckOut(last4=svc.normalize(body.code)[-4:], status="unknown", balance_cents=0)
    return CheckOut(last4=card.last4, status=card.status, balance_cents=card.balance_cents)


# ---------- back office ----------
def _card_out(c: GiftCard, names: dict) -> dict:
    return {**{k: getattr(c, k) for k in ("id", "last4", "status", "initial_cents", "balance_cents", "location_id",
                                          "order_id", "created_at", "activated_at", "note")},
            "location_name": names.get(c.location_id)}


@router.get("/gift-cards", response_model=CardListOut)
def list_cards(q: str | None = Query(default=None, max_length=4), status: str | None = None,
               ctx: Ctx = Depends(require(P.PAYMENTS_VIEW))):
    """Cards of the business (valid at every location), newest first, with what is owed on them."""
    rows = select(GiftCard).where(GiftCard.status != "cancelled")
    if q:
        rows = rows.where(GiftCard.last4 == q.upper())
    if status:
        rows = rows.where(GiftCard.status == status)
    cards = ctx.db.scalars(rows.order_by(GiftCard.created_at.desc()).limit(200)).all()
    names = dict(ctx.db.execute(select(Location.id, Location.name)).all())
    outstanding, count = ctx.db.execute(select(func.coalesce(func.sum(GiftCard.balance_cents), 0), func.count())
                                        .where(GiftCard.status == "active")).one()
    sold = ctx.db.scalar(select(func.coalesce(func.sum(GiftCard.initial_cents), 0)).where(
        GiftCard.activated_at.is_not(None))) or 0
    spent = ctx.db.scalar(select(func.coalesce(func.sum(-GiftCardEvent.amount_cents), 0)).where(
        GiftCardEvent.kind.in_(("redeemed", "refunded")))) or 0
    return CardListOut(cards=[_card_out(c, names) for c in cards], outstanding_cents=int(outstanding),
                       active_count=count, sold_cents=int(sold), redeemed_cents=int(spent))


@router.get("/gift-cards/{card_id}", response_model=CardDetailOut)
def get_card(card_id: uuid.UUID, ctx: Ctx = Depends(require(P.PAYMENTS_VIEW))):
    c = get_or_404(ctx.db, GiftCard, card_id, "Gift card")
    events = ctx.db.scalars(select(GiftCardEvent).where(GiftCardEvent.gift_card_id == c.id)
                            .order_by(GiftCardEvent.created_at, GiftCardEvent.id)).all()
    names = dict(ctx.db.execute(select(Location.id, Location.name)).all())
    return CardDetailOut(**_card_out(c, names), events=events)


def _set(card_id: uuid.UUID, body: StatusIn, ctx: Ctx, active: bool) -> CardDetailOut:
    c = ctx.db.scalar(select(GiftCard).where(GiftCard.id == card_id).with_for_update())
    if c is None:
        get_or_404(ctx.db, GiftCard, card_id, "Gift card")
    svc.set_status(ctx.db, c, active, ctx.principal.employee_id, body.note)
    if body.note:
        c.note = body.note
    audit(ctx, "gift_card.enabled" if active else "gift_card.disabled", entity_type="gift_card", entity_id=c.id,
          location_id=c.location_id, data={"last4": c.last4, "balance_cents": c.balance_cents, "note": body.note})
    ctx.db.commit()
    return get_card(card_id, ctx)


@router.post("/gift-cards/{card_id}/disable", response_model=CardDetailOut)
def disable(card_id: uuid.UUID, body: StatusIn, ctx: Ctx = Depends(require(P.PAYMENTS_REFUND))):
    """Stop a card (lost, or handed back for a refund). Its balance is kept; enabling it again restores it."""
    return _set(card_id, body, ctx, False)


@router.post("/gift-cards/{card_id}/enable", response_model=CardDetailOut)
def enable(card_id: uuid.UUID, body: StatusIn, ctx: Ctx = Depends(require(P.PAYMENTS_REFUND))):
    return _set(card_id, body, ctx, True)
