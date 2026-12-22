"""Gift cards (cafés): selling, activating, spending, refunding and stopping cards. See app/models/giftcards.py.

Rules:
* A card is put on an order as a line of its own (not taxed, not discounted, not sent to the kitchen, not a sale in
  reports) and becomes active only when the order is fully paid. Its line voided before that cancels it.
* Spending a card is a payment of method ``gift_card``: at most its balance, no tip, and not towards gift cards.
* Refunding such a payment puts the amount back on the card.
* Money paid for a card that is active stays on the order: refunds cannot take it back until a manager disables the
  card (for example when the customer returns it unused).
* Cards do not expire and carry no fees."""
import hashlib
import re
import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import utcnow
from app.core.errors import AppError, Conflict
from app.models import GiftCard, GiftCardEvent, Order, OrderItem, Payment, TaxCategory
from app.models.enums import OrderItemStatus, PaymentStatus

MIN_CENTS, MAX_CENTS = 500, 50_000  # $5 to $500 a card
_CODE = re.compile(r"^[A-Z0-9]{8,32}$")


def normalize(code: str) -> str:
    return re.sub(r"[\s-]", "", code or "").upper()


def code_hash(tenant_id: uuid.UUID, code: str) -> str:
    return hashlib.sha256(f"{tenant_id}:{normalize(code)}".encode()).hexdigest()


def new_code() -> str:
    """16 digits, grouped by four (easy to read out and to type)."""
    digits = "".join(str(secrets.randbelow(10)) for _ in range(16))
    return " ".join(digits[i:i + 4] for i in range(0, 16, 4))


def find(db: Session, tenant_id: uuid.UUID, code: str, *, lock: bool = False) -> GiftCard | None:
    q = select(GiftCard).where(GiftCard.code_hash == code_hash(tenant_id, code))
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    return db.scalar(q)


def record(db: Session, card: GiftCard, kind: str, amount_cents: int = 0, *, location_id: uuid.UUID | None = None,
           order_id: uuid.UUID | None = None, payment_id: uuid.UUID | None = None,
           employee_id: uuid.UUID | None = None, note: str | None = None) -> GiftCardEvent:
    ev = GiftCardEvent(gift_card_id=card.id, kind=kind, amount_cents=amount_cents,
                       balance_after_cents=card.balance_cents, location_id=location_id, order_id=order_id,
                       payment_id=payment_id, employee_id=employee_id, note=note)
    db.add(ev)
    return ev


def _no_tax_category(db: Session) -> uuid.UUID:
    cat = db.scalar(select(TaxCategory).where(TaxCategory.code == "exempt"))
    if cat is None:
        raise AppError("Add a tax category with code 'exempt' (no sales tax) to sell gift cards",
                       code="exempt_category_missing")
    return cat.id


def sell(db: Session, tenant_id: uuid.UUID, order: Order, amount_cents: int, code: str | None,
         employee_id: uuid.UUID | None) -> tuple[GiftCard, OrderItem, str | None]:
    """Put a card on the order. ``code``: a physical card's number (scanned or typed); None makes a new code, which is
    returned once (only its hash is kept)."""
    if not MIN_CENTS <= amount_cents <= MAX_CENTS:
        raise AppError(f"A gift card is ${MIN_CENTS // 100} to ${MAX_CENTS // 100}", code="gift_card_amount")
    shown = None
    if code is None:
        shown = new_code()
        code = shown
    elif not _CODE.match(normalize(code)):
        raise AppError("A card number is 8 to 32 letters or digits", code="gift_card_code")
    card = find(db, tenant_id, code, lock=True)
    if card is not None and card.status != "cancelled":
        raise Conflict("That card is already in use", code="gift_card_exists")
    if card is None:
        card = GiftCard(code_hash=code_hash(tenant_id, code), last4=normalize(code)[-4:])
        db.add(card)
    card.initial_cents, card.balance_cents, card.status = amount_cents, 0, "pending"
    card.location_id, card.order_id, card.activated_at = order.location_id, order.id, None
    db.flush()
    item = OrderItem(product_id=None, tax_category_id=_no_tax_category(db), name="Gift card",
                     variant_name=f"···{card.last4}", unit_price_cents=amount_cents, modifiers_cents=0, quantity=1,
                     line_total_cents=amount_cents, status=OrderItemStatus.SENT, sent_at=utcnow(),
                     added_by_employee_id=employee_id, gift_card_id=card.id)
    order.items.append(item)
    return card, item, shown


def lines_changed(db: Session, order: Order) -> None:
    """After an order's lines change: a gift card whose line was voided is cancelled (or refused, once active)."""
    for it in order.items:
        if it.gift_card_id and it.status == OrderItemStatus.VOIDED:
            card = db.get(GiftCard, it.gift_card_id)
            if card is None or card.status == "cancelled":
                continue
            if card.status != "pending":
                raise Conflict("This gift card is active; disable it in Gift cards, then refund",
                               code="gift_card_active")
            card.status = "cancelled"
            record(db, card, "cancelled", location_id=order.location_id, order_id=order.id, note="line voided")


def order_paid(db: Session, order: Order) -> None:
    """The order is fully paid: its gift cards become active, with their value."""
    if not order.gift_card_cents or order.payment_status != PaymentStatus.PAID:
        return
    for card in db.scalars(select(GiftCard).where(GiftCard.order_id == order.id, GiftCard.status == "pending")
                           .with_for_update()):
        if not any(i.gift_card_id == card.id and i.status != OrderItemStatus.VOIDED for i in order.items):
            continue
        card.status, card.balance_cents, card.activated_at = "active", card.initial_cents, utcnow()
        record(db, card, "activated", card.initial_cents, location_id=order.location_id, order_id=order.id)


def check_spend(db: Session, tenant_id: uuid.UUID, order: Order, code: str | None, amount_cents: int,
                tip_cents: int) -> GiftCard:
    if not code:
        raise AppError("Enter or scan the gift card number", code="gift_card_code")
    if tip_cents:
        raise AppError("Tips cannot be paid with a gift card", code="tip_not_allowed")
    if order.gift_card_cents:
        raise AppError("Gift cards cannot pay for gift cards", code="gift_card_for_gift_card")
    card = find(db, tenant_id, code, lock=True)
    if card is None or card.status != "active":
        raise AppError("This gift card cannot be used", code="gift_card_invalid",
                       details={"status": card.status if card else "unknown"})
    if amount_cents > card.balance_cents:
        raise AppError("More than the card's balance", code="gift_card_insufficient",
                       details={"balance_cents": card.balance_cents})
    return card


def spend(db: Session, card: GiftCard, payment: Payment) -> None:
    card.balance_cents -= payment.amount_cents
    record(db, card, "redeemed", -payment.amount_cents, location_id=payment.location_id, order_id=payment.order_id,
           payment_id=payment.id, employee_id=payment.employee_id)


def refund_to_card(db: Session, payment: Payment, amount_cents: int, employee_id: uuid.UUID | None) -> None:
    card = db.scalar(select(GiftCard).where(GiftCard.id == payment.gift_card_id).with_for_update())
    card.balance_cents += amount_cents
    record(db, card, "refunded", amount_cents, location_id=payment.location_id, order_id=payment.order_id,
           payment_id=payment.id, employee_id=employee_id)


def check_refund(db: Session, order: Order, amount_cents: int) -> None:
    """Money paid for active cards stays on the order until the cards are disabled."""
    if not order.gift_card_cents:
        return
    held = sum(c.initial_cents for c in db.scalars(select(GiftCard).where(
        GiftCard.order_id == order.id, GiftCard.status == "active")))
    if held and (order.paid_cents or 0) - amount_cents < held:
        raise AppError("Part of this refund paid for an active gift card. Disable the card in Gift cards first "
                       "(once the customer hands it back)", code="gift_card_sold",
                       details={"held_cents": held})


def set_status(db: Session, card: GiftCard, active: bool, employee_id: uuid.UUID | None, note: str | None) -> None:
    if card.status not in ("active", "disabled"):
        raise Conflict(f"This card is {card.status}", code="gift_card_not_issued")
    want = "active" if active else "disabled"
    if card.status == want:
        return
    if active and card.order_id:  # not if its sale was refunded while it was disabled
        order = db.get(Order, card.order_id)
        others = sum(c.initial_cents for c in db.scalars(select(GiftCard).where(
            GiftCard.order_id == card.order_id, GiftCard.status == "active", GiftCard.id != card.id)))
        if order is not None and (order.paid_cents or 0) - others < card.initial_cents:
            raise Conflict("The sale of this card was refunded", code="gift_card_refunded")
    card.status = want
    record(db, card, "enabled" if active else "disabled", employee_id=employee_id, note=note)
