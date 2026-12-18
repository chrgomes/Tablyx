"""Promo codes on customer orders. A code becomes the order's discount (the same discount the POS
applies, so taxes and receipts treat it identically) and is redeemed when the order is placed."""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.deps import utcnow
from app.core.errors import AppError
from app.models import Order, PromoCode, PromoRedemption
from app.models.enums import DiscountType
from app.modules.orders import pricing


class PromoInvalid(AppError):
    def __init__(self, message: str):
        super().__init__(message, code="promo_invalid")


def find(db: Session, code: str, *, location_id: uuid.UUID, channel: str, subtotal_cents: int,
         email: str | None = None, customer_id: uuid.UUID | None = None, now: datetime | None = None,
         lock: bool = False) -> PromoCode:
    now = now or utcnow()
    q = select(PromoCode).where(PromoCode.code == code.strip().upper())
    if lock:
        q = q.with_for_update()
    p = db.scalar(q)
    if p is None or not p.is_active:
        raise PromoInvalid("That promo code is not valid")
    if p.location_ids and location_id not in p.location_ids:
        raise PromoInvalid("That promo code cannot be used at this location")
    if channel not in (p.channels or []):
        raise PromoInvalid(f"That promo code is not valid for {channel} orders")
    if p.starts_at and now < p.starts_at:
        raise PromoInvalid("That promo code is not active yet")
    if p.ends_at and now >= p.ends_at:
        raise PromoInvalid("That promo code has expired")
    if subtotal_cents < p.min_subtotal_cents:
        raise PromoInvalid(f"That promo code needs an order of at least ${p.min_subtotal_cents / 100:.2f}")
    if p.max_redemptions is not None and p.redemption_count >= p.max_redemptions:
        raise PromoInvalid("That promo code has been fully used")
    if p.max_per_customer is not None and (email or customer_id):
        who = []
        if customer_id:
            who.append(PromoRedemption.customer_id == customer_id)
        if email:
            who.append(func.lower(PromoRedemption.email) == email.lower())
        used = db.scalar(select(func.count()).select_from(PromoRedemption).where(
            PromoRedemption.promo_code_id == p.id, PromoRedemption.released_at.is_(None), or_(*who)))
        if used >= p.max_per_customer:
            raise PromoInvalid("You have already used that promo code")
    return p


def discount_for(p: PromoCode, subtotal_cents: int) -> tuple[DiscountType, Decimal]:
    """The order discount a promo gives. A capped percentage becomes a fixed amount."""
    if p.discount_type == DiscountType.PERCENT and p.max_discount_cents is not None:
        amount = pricing.discount_amount(subtotal_cents, DiscountType.PERCENT, p.value)
        if amount > p.max_discount_cents:
            return DiscountType.AMOUNT, Decimal(p.max_discount_cents)
    return p.discount_type, p.value


def apply(order: Order, p: PromoCode) -> None:
    order.discount_type, order.discount_value = discount_for(p, order.subtotal_cents)
    order.discount_reason = f"Promo {p.code}"
    order.promo_code_id = p.id


def redeem(db: Session, p: PromoCode, order: Order) -> None:
    p.redemption_count += 1
    db.add(PromoRedemption(promo_code_id=p.id, order_id=order.id, customer_id=order.customer_id,
                           email=order.customer_email, discount_cents=order.discount_cents))


def release(db: Session, order: Order) -> None:
    """The order was cancelled or rejected: the code can be used again."""
    r = db.scalar(select(PromoRedemption).where(PromoRedemption.order_id == order.id,
                                                PromoRedemption.released_at.is_(None)))
    if r is None:
        return
    r.released_at = utcnow()
    p = db.scalar(select(PromoCode).where(PromoCode.id == r.promo_code_id).with_for_update())
    if p is not None and p.redemption_count > 0:
        p.redemption_count -= 1
