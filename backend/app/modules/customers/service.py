"""Customer management: visit statistics, segments and the visit-based stamp card.

* Statistics (visits, spend, first/last visit) are recomputed from the customer's orders whenever an order's
  payment status changes (``payments.recompute_order`` calls :func:`payment_changed`), so refunds and voids are
  always reflected.
* Loyalty: one stamp per order paid in full (at least the program's minimum spend). ``stamps_required`` stamps
  become one reward. A reward is used as the order's discount (like a promo code) and is given back if the
  discount is removed or the order is voided, cancelled or rejected. A fully refunded order loses its stamp."""
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.deps import utcnow
from app.core.errors import AppError, Conflict
from app.models import Customer, LoyaltyAccount, LoyaltyEvent, LoyaltyProgram, Order
from app.models.enums import (
    DiscountType,
    LoyaltyEventKind,
    LoyaltyRewardType,
    OrderChannel,
    OrderItemStatus,
    OrderStatus,
    PaymentStatus,
)

COUNTED = (PaymentStatus.PAID, PaymentStatus.PARTIALLY_REFUNDED)
ONLINE_CHANNELS = (OrderChannel.ONLINE, OrderChannel.CATERING)
LAPSED_DAYS = 60
REGULAR_VISITS = 5
NEW_DAYS = 30
SEGMENTS = ("all", "new", "regular", "vip", "lapsed", "never", "marketing", "birthday_month", "reward_ready",
            "account")


def name(c: Customer) -> str:
    return f"{c.first_name} {c.last_name or ''}".strip()


# ---------- statistics ----------
def refresh_stats(db: Session, customer_id: uuid.UUID) -> None:
    db.flush()  # the session does not autoflush: count the order being paid right now
    c = db.get(Customer, customer_id)
    if c is None:
        return
    n, spent, first, last = db.execute(select(
        func.count(), func.coalesce(func.sum(Order.paid_cents), 0), func.min(Order.opened_at),
        func.max(Order.opened_at),
    ).where(Order.customer_id == customer_id, Order.status != OrderStatus.VOIDED,
            Order.payment_status.in_(COUNTED))).one()
    c.visit_count, c.total_spent_cents, c.first_visit_at, c.last_visit_at = n, int(spent), first, last


def stats(c: Customer, now: datetime | None = None) -> dict:
    now = now or utcnow()
    aov = c.total_spent_cents // c.visit_count if c.visit_count else 0
    per_month = None
    if c.visit_count and c.first_visit_at:
        months = max((now - c.first_visit_at).days / 30.4, 1)
        per_month = round(c.visit_count / months, 2)
    return {"visit_count": c.visit_count, "total_spent_cents": c.total_spent_cents, "average_order_cents": aov,
            "visits_per_month": per_month, "first_visit_at": c.first_visit_at, "last_visit_at": c.last_visit_at}


def vip_threshold(db: Session) -> int:
    """Top 10% of spend among customers who have visited (at least $1)."""
    v = db.scalar(select(func.percentile_cont(0.9).within_group(Customer.total_spent_cents))
                  .where(Customer.visit_count > 0))
    return max(int(v or 0), 100)


def segment_filter(db: Session, segment: str, now: datetime | None = None):  # noqa: ANN201
    now = now or utcnow()
    if segment == "new":
        return and_(Customer.visit_count <= 1, Customer.created_at >= now - timedelta(days=NEW_DAYS))
    if segment == "regular":
        return Customer.visit_count >= REGULAR_VISITS
    if segment == "vip":
        return and_(Customer.visit_count > 0, Customer.total_spent_cents >= vip_threshold(db))
    if segment == "lapsed":
        return and_(Customer.visit_count > 0, Customer.last_visit_at < now - timedelta(days=LAPSED_DAYS))
    if segment == "never":
        return Customer.visit_count == 0
    if segment == "marketing":
        return Customer.marketing_opt_in.is_(True)
    if segment == "birthday_month":
        return Customer.birthday.like(f"{now.month:02d}-%")
    if segment == "reward_ready":
        return Customer.id.in_(select(LoyaltyAccount.customer_id).where(LoyaltyAccount.rewards_available > 0))
    if segment == "account":
        return Customer.password_hash.is_not(None)
    return None


def search_filter(q: str):  # noqa: ANN201
    like = f"%{q.strip()}%"
    digits = "".join(ch for ch in q if ch.isdigit())
    conds = [Customer.email.ilike(like), Customer.first_name.ilike(like), Customer.last_name.ilike(like),
             func.concat(Customer.first_name, " ", Customer.last_name).ilike(like)]
    if len(digits) >= 3:
        conds.append(Customer.phone.like(f"%{digits}%"))
    return or_(*conds)


def set_consent(c: Customer, opt_in: bool, source: str) -> None:
    """Marketing consent (CASL): record when and how it was given; withdrawing it is immediate."""
    if opt_in and not c.marketing_opt_in:
        c.marketing_consent_at, c.marketing_consent_source = utcnow(), source
    elif not opt_in and c.marketing_opt_in:
        c.marketing_consent_at, c.marketing_consent_source = utcnow(), f"withdrawn:{source}"[:40]
    c.marketing_opt_in = opt_in


# ---------- loyalty ----------
def program(db: Session) -> LoyaltyProgram | None:
    return db.scalar(select(LoyaltyProgram))


def account(db: Session, customer_id: uuid.UUID, *, lock: bool = True) -> LoyaltyAccount:
    q = select(LoyaltyAccount).where(LoyaltyAccount.customer_id == customer_id)
    if lock:
        q = q.with_for_update()
    acc = db.scalar(q)
    if acc is None:
        acc = LoyaltyAccount(customer_id=customer_id, stamps=0, rewards_available=0, lifetime_stamps=0,
                             rewards_redeemed=0)
        db.add(acc)
        db.flush()
    return acc


def channel_key(order: Order) -> str:
    return "online" if order.online_state is not None or order.channel in ONLINE_CHANNELS else "pos"


def _event(db: Session, acc: LoyaltyAccount, kind: LoyaltyEventKind, *, stamps: int = 0, rewards: int = 0,
           order: Order | None = None, employee_id: uuid.UUID | None = None, note: str | None = None) -> None:
    db.add(LoyaltyEvent(customer_id=acc.customer_id, kind=kind, stamps=stamps, rewards=rewards,
                        order_id=order.id if order else None, location_id=order.location_id if order else None,
                        employee_id=employee_id, note=note))


def _add_stamps(acc: LoyaltyAccount, n: int, required: int) -> tuple[int, int]:
    """Add (or take away) stamps; full cards become rewards. Returns the (stamps, rewards) change."""
    before_s, before_r = acc.stamps, acc.rewards_available
    total = acc.stamps + n
    if total >= 0:
        acc.rewards_available += total // required
        acc.stamps = total % required
    else:  # taking back a stamp from a card that just turned into a reward
        take = min(-(total // required), acc.rewards_available) if acc.rewards_available else 0
        acc.rewards_available -= take
        acc.stamps = max(total + take * required, 0)
    if n > 0:
        acc.lifetime_stamps += n
    elif n < 0:
        acc.lifetime_stamps = max(acc.lifetime_stamps + n, 0)
    return acc.stamps - before_s, acc.rewards_available - before_r


def _earned(db: Session, order_id: uuid.UUID) -> LoyaltyEvent | None:
    return db.scalar(select(LoyaltyEvent).where(LoyaltyEvent.order_id == order_id,
                                                LoyaltyEvent.kind == LoyaltyEventKind.EARN))


def payment_changed(db: Session, order: Order) -> None:
    """Called after an order's payment status was recomputed."""
    if order.customer_id is None:
        return
    refresh_stats(db, order.customer_id)
    prog = program(db)
    if prog is None or not prog.enabled:
        return
    if order.payment_status == PaymentStatus.PAID and order.status != OrderStatus.VOIDED:
        if channel_key(order) not in (prog.channels or []):
            return
        if order.subtotal_cents - order.gift_card_cents - order.discount_cents < prog.min_spend_cents:
            return
        if _earned(db, order.id) is not None:
            return
        acc = account(db, order.customer_id)
        ds, dr = _add_stamps(acc, 1, prog.stamps_required)
        _event(db, acc, LoyaltyEventKind.EARN, stamps=ds, rewards=dr, order=order)
        db.flush()
    elif order.payment_status == PaymentStatus.REFUNDED:
        earned = _earned(db, order.id)
        if earned is None or db.scalar(select(LoyaltyEvent.id).where(
                LoyaltyEvent.order_id == order.id, LoyaltyEvent.kind == LoyaltyEventKind.REVERSE)):
            return
        acc = account(db, order.customer_id)
        ds, dr = _add_stamps(acc, -1, prog.stamps_required)
        _event(db, acc, LoyaltyEventKind.REVERSE, stamps=ds, rewards=dr, order=order, note="Order refunded")
        db.flush()


def reward_discount(db: Session, prog: LoyaltyProgram, order: Order) -> tuple[DiscountType, Decimal]:
    if prog.reward_type == LoyaltyRewardType.PERCENT:
        return DiscountType.PERCENT, Decimal(prog.reward_value)
    if prog.reward_type == LoyaltyRewardType.AMOUNT:
        return DiscountType.AMOUNT, Decimal(min(prog.reward_value, order.subtotal_cents))
    eligible = [i for i in order.items if i.status != OrderItemStatus.VOIDED and i.product_id in
                set(prog.reward_product_ids or [])]
    if not eligible:
        raise AppError(f"Add a reward item to the order to use the {prog.reward_label}", code="no_reward_item")
    price = min(i.unit_price_cents + i.modifiers_cents for i in eligible)
    if prog.reward_value:
        price = min(price, prog.reward_value)
    return DiscountType.AMOUNT, Decimal(price)


def check_redeemable(db: Session, order: Order, *, channel: str | None = None) -> LoyaltyProgram:
    prog = program(db)
    if prog is None or not prog.enabled:
        raise Conflict("The loyalty program is not turned on", code="loyalty_disabled")
    if (channel or channel_key(order)) not in (prog.channels or []):
        raise Conflict("Rewards cannot be used on this kind of order", code="loyalty_channel")
    if order.customer_id is None:
        raise AppError("Attach a customer to the order first", code="no_customer")
    if order.loyalty_reward:
        raise Conflict("A reward is already applied", code="reward_applied")
    if order.discount_type is not None:
        raise Conflict("The order already has a discount; remove it first", code="discount_exists")
    acc = account(db, order.customer_id, lock=False)
    if acc.rewards_available < 1:
        raise Conflict("This customer has no reward available yet", code="no_reward")
    return prog


def apply_reward(db: Session, prog: LoyaltyProgram, order: Order) -> None:
    """Make the reward the order's discount (pricing only; :func:`consume` uses up the reward)."""
    order.discount_type, order.discount_value = reward_discount(db, prog, order)
    order.discount_reason, order.loyalty_reward = prog.reward_label, True


def redeem(db: Session, order: Order, *, employee_id: uuid.UUID | None) -> None:
    prog = check_redeemable(db, order)
    apply_reward(db, prog, order)
    consume(db, order, employee_id=employee_id)


def consume(db: Session, order: Order, *, employee_id: uuid.UUID | None = None) -> None:
    acc = account(db, order.customer_id)
    if acc.rewards_available < 1:
        raise Conflict("This customer has no reward available yet", code="no_reward")
    acc.rewards_available -= 1
    acc.rewards_redeemed += 1
    _event(db, acc, LoyaltyEventKind.REDEEM, rewards=-1, order=order, employee_id=employee_id)


def release(db: Session, order: Order, *, employee_id: uuid.UUID | None = None, clear_discount: bool = True) -> None:
    """Give a used reward back (discount removed, order voided / cancelled / rejected)."""
    if not order.loyalty_reward or order.customer_id is None:
        return
    acc = account(db, order.customer_id)
    acc.rewards_available += 1
    acc.rewards_redeemed = max(acc.rewards_redeemed - 1, 0)
    _event(db, acc, LoyaltyEventKind.RELEASE, rewards=1, order=order, employee_id=employee_id)
    order.loyalty_reward = False
    if clear_discount:
        order.discount_type = order.discount_value = order.discount_reason = None


def adjust(db: Session, customer_id: uuid.UUID, *, stamps: int, rewards: int, note: str,
           employee_id: uuid.UUID | None) -> LoyaltyAccount:
    prog = program(db)
    required = prog.stamps_required if prog else 10
    acc = account(db, customer_id)
    ds, dr = _add_stamps(acc, stamps, required) if stamps else (0, 0)
    if rewards:
        if acc.rewards_available + rewards < 0:
            raise AppError("That would leave fewer than zero rewards", code="invalid_adjustment")
        acc.rewards_available += rewards
        dr += rewards
    _event(db, acc, LoyaltyEventKind.ADJUST, stamps=ds, rewards=dr, employee_id=employee_id, note=note)
    return acc
