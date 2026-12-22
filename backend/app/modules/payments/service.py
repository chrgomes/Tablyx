"""Payment service: the only code that changes payment state or an order's paid amounts.

State is decided by the provider for card payments (API responses, signed webhooks, or a
reconcile pass that asks the provider), and by staff for cash. Every transition writes an
immutable ``payment_events`` row and an audit entry.
"""
import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit import record
from app.core.config import get_settings
from app.core.deps import Ctx, utcnow
from app.core.errors import AppError, Conflict, NotFound
from app.models import (
    Device, Location, LocationPaymentSettings, MerchantAccount, Order, OrderItem, Payment, PaymentEvent, Refund,
    Restaurant, TaxRate, TerminalReader,
)
from app.models.enums import (
    MerchantStatus, OrderChannel, OrderItemStatus, OrderStatus, PaymentMethod, PaymentState, PaymentStatus, ReaderStatus, RefundState,
)
from app.modules.orders import pricing
from app.modules.payments.gateway import require_provider
from app.modules.payments.provider import (
    AccountInfo, IntentResult, IntentStatus, PaymentProvider, ProviderError, ReaderInfo,
)

IN_FLIGHT = (PaymentState.PENDING, PaymentState.PROCESSING)
PAYABLE = (OrderStatus.OPEN, OrderStatus.HELD)
# A reader that has not picked up a payment this long after it was sent has dropped it.
READER_PICKUP_GRACE = timedelta(seconds=20)


class Actor:
    """Who caused a change: staff (ctx) or the provider (webhook / reconcile)."""

    def __init__(self, db: Session, *, source: str, ctx: Ctx | None = None, provider_event_id: str | None = None):
        self.db, self.source, self.ctx, self.provider_event_id = db, source, ctx, provider_event_id

    @property
    def employee_id(self) -> uuid.UUID | None:
        return self.ctx.principal.employee_id if self.ctx else None

    def audit(self, action: str, *, entity_type: str, entity_id: uuid.UUID, location_id: uuid.UUID | None,
              data: dict) -> None:
        p = self.ctx.principal if self.ctx else None
        record(self.db, action, actor_employee_id=p.employee_id if p else None,
               actor_device_id=p.device_id if p else None, location_id=location_id, entity_type=entity_type,
               entity_id=entity_id, data={**data, "source": self.source}, ip=self.ctx.ip if self.ctx else None)


# ---------- settings & accounts ----------
def location_settings(db: Session, location_id: uuid.UUID) -> LocationPaymentSettings:
    s = db.get(LocationPaymentSettings, location_id)
    if s is None:
        s = LocationPaymentSettings(location_id=location_id)
        db.add(s)
        db.flush()
    return s


def merchant_for_location(db: Session, location_id: uuid.UUID) -> MerchantAccount | None:
    loc = db.get(Location, location_id)
    return db.scalar(select(MerchantAccount).where(MerchantAccount.restaurant_id == loc.restaurant_id)) if loc else None


def apply_account_info(m: MerchantAccount, info: AccountInfo) -> dict:
    before = m.status
    m.charges_enabled, m.payouts_enabled, m.details_submitted = info.charges_enabled, info.payouts_enabled, info.details_submitted
    m.requirements_due, m.disabled_reason, m.livemode = info.requirements_due, info.disabled_reason, info.livemode
    m.default_currency, m.country = info.default_currency, info.country
    if info.charges_enabled:
        m.status = MerchantStatus.ACTIVE
    elif info.disabled_reason and info.disabled_reason.startswith("rejected"):
        m.status = MerchantStatus.DISABLED
    elif info.details_submitted:
        m.status = MerchantStatus.RESTRICTED
    else:
        m.status = MerchantStatus.ONBOARDING
    m.synced_at = utcnow()
    return {"status": [before.value if before else None, m.status.value]} if before != m.status else {}


def platform_fee(m: MerchantAccount, amount_cents: int) -> int:
    fee = amount_cents * m.platform_fee_bps // 10_000 + m.platform_fee_fixed_cents
    return max(0, min(fee, amount_cents // 2))  # never more than half the charge


def apply_reader_info(r: TerminalReader, info: ReaderInfo) -> None:
    if info.label:
        r.label = info.label
    r.device_type, r.serial_number = info.device_type or r.device_type, info.serial_number or r.serial_number
    if info.online is not None:
        r.status = ReaderStatus.ONLINE if info.online else ReaderStatus.OFFLINE
        if info.online:
            r.last_seen_at = utcnow()
    r.synced_at = utcnow()


# ---------- order money ----------
def cash_round(cents: int) -> int:
    """Round a cash total to the nearest 5 cents (Canada stopped distributing pennies in 2013):
    1-2 cents round down, 3-4 round up; 6-7 down to 5, 8-9 up to 10. Only cash is rounded."""
    r = cents % 5
    return cents - r if r <= 2 else cents + (5 - r)


def recompute_order(db: Session, order: Order) -> None:
    """Derive the order's paid / tip / refunded amounts and payment status from its payments.
    A refund reduces the bill portion of a payment first, then its tip."""
    db.flush()
    pays = db.scalars(select(Payment).where(Payment.order_id == order.id, Payment.state == PaymentState.SUCCEEDED)).all()
    paid = tips = refunded = 0
    for p in pays:
        bill_refund = min(p.refunded_cents, p.amount_cents)
        paid += p.amount_cents - bill_refund
        tips += p.tip_cents - (p.refunded_cents - bill_refund)
        refunded += p.refunded_cents
    order.paid_cents, order.tip_cents, order.refunded_cents = paid, tips, refunded
    was_paid = order.payment_status == PaymentStatus.PAID
    if refunded and paid + tips == 0:
        order.payment_status = PaymentStatus.REFUNDED
    elif refunded:
        order.payment_status = PaymentStatus.PARTIALLY_REFUNDED
    elif order.total_cents > 0 and paid >= order.total_cents:
        order.payment_status = PaymentStatus.PAID
    elif paid > 0:
        order.payment_status = PaymentStatus.PARTIALLY_PAID
    elif order.status == OrderStatus.CLOSED and order.total_cents == 0:
        order.payment_status = PaymentStatus.PAID
    else:
        order.payment_status = PaymentStatus.UNPAID
    order.updated_at = utcnow()
    if order.gift_card_cents and not was_paid and order.payment_status == PaymentStatus.PAID:
        from app.modules.giftcards import service as giftcards  # paid in full: its gift cards become active

        giftcards.order_paid(db, order)
    if order.customer_id:
        from app.modules.customers import service as crm  # visit statistics and loyalty stamps

        crm.payment_changed(db, order)


def in_flight_cents(db: Session, order_id: uuid.UUID, exclude: uuid.UUID | None = None) -> int:
    db.flush()
    q = select(func.coalesce(func.sum(Payment.amount_cents), 0)).where(
        Payment.order_id == order_id, Payment.state.in_(IN_FLIGHT))
    if exclude:
        q = q.where(Payment.id != exclude)
    return int(db.scalar(q))


def maybe_close(actor: Actor, order: Order) -> None:
    """Close an order once it is fully paid and nothing is waiting to be sent to the kitchen."""
    if order.status not in PAYABLE or order.balance_due_cents > 0 or order.total_cents <= 0:
        return
    if any(i.status == OrderItemStatus.PENDING for i in order.items):
        return
    if in_flight_cents(actor.db, order.id):
        return
    order.status, order.closed_at = OrderStatus.CLOSED, utcnow()
    actor.audit("order.closed", entity_type="order", entity_id=order.id, location_id=order.location_id,
                data={"total_cents": order.total_cents, "paid_cents": order.paid_cents, "tip_cents": order.tip_cents})


def fire_if_paid(actor: Actor, order: Order) -> None:
    """Quick service "send to the kitchen after payment": once a counter order is fully paid, its pending items
    go to the kitchen. A part payment sends nothing."""
    from app.modules.orders import service as orders

    if order.status not in PAYABLE or order.balance_due_cents > 0 or order.total_cents <= 0:
        return
    if not orders.fires_after_payment(actor.db, order):
        return
    pending, tickets = orders.send_pending(actor.db, order)
    if pending:
        actor.audit("order.sent", entity_type="order", entity_id=order.id, location_id=order.location_id,
                    data={"items": len(pending), "tickets": len(tickets), "after_payment": True})


def lock_order(db: Session, order_id: uuid.UUID) -> Order:
    db.flush()  # populate_existing would otherwise overwrite unflushed changes on loaded rows
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update()
                      .execution_options(populate_existing=True))
    if order is None:
        raise NotFound("Order not found")
    return order


# ---------- transitions ----------
def event(actor: Actor, payment: Payment, kind: str, *, state_from=None, state_to=None, amount_cents=None,
          refund: Refund | None = None, data: dict | None = None) -> None:
    actor.db.add(PaymentEvent(
        payment_id=payment.id, refund_id=refund.id if refund else None, kind=kind,
        state_from=state_from.value if state_from else None, state_to=state_to.value if state_to else None,
        amount_cents=amount_cents, source=actor.source, provider_event_id=actor.provider_event_id,
        employee_id=actor.employee_id, data=data))


def transition(actor: Actor, payment: Payment, to: PaymentState, *, failure_code: str | None = None,
               failure_message: str | None = None, data: dict | None = None) -> bool:
    if payment.state == to:
        return False
    if payment.state not in IN_FLIGHT:  # terminal states are final
        raise Conflict(f"Payment is already {payment.state.value}", code="payment_final")
    before = payment.state
    payment.state = to
    if failure_code or failure_message:
        payment.failure_code, payment.failure_message = failure_code, (failure_message or "")[:300] or None
    if to == PaymentState.SUCCEEDED:
        payment.succeeded_at = utcnow()
    event(actor, payment, f"payment.{to.value}", state_from=before, state_to=to,
          amount_cents=payment.charged_cents, data=data)
    actor.audit(f"payment.{to.value}", entity_type="payment", entity_id=payment.id, location_id=payment.location_id,
                data={"order_id": str(payment.order_id), "method": payment.method.value,
                      "amount_cents": payment.amount_cents, "tip_cents": payment.tip_cents,
                      **({"failure_code": failure_code} if failure_code else {})})
    if to in (PaymentState.SUCCEEDED, PaymentState.FAILED, PaymentState.CANCELED):
        order = lock_order(actor.db, payment.order_id)
        recompute_order(actor.db, order)
        if to == PaymentState.SUCCEEDED and order.online_state is not None:
            from app.modules.online import lifecycle  # customer orders: paid online -> on to the restaurant

            lifecycle.payment_succeeded(actor.db, order)
        if to == PaymentState.SUCCEEDED and order.channel == OrderChannel.CATERING:
            from app.modules.catering import service as catering  # the deposit confirms a catering order

            catering.payment_succeeded(actor.db, order)
        if to == PaymentState.SUCCEEDED:
            fire_if_paid(actor, order)
        maybe_close(actor, order)
    return True


def apply_intent(actor: Actor, payment: Payment, intent: IntentResult) -> None:
    """Move a card payment to whatever the provider says it is."""
    payment.synced_at = utcnow()
    if intent.status == IntentStatus.SUCCEEDED:
        if intent.amount_received_cents != payment.charged_cents:
            # Never happens with on-screen tipping; recorded loudly if it ever does.
            event(actor, payment, "payment.amount_mismatch", amount_cents=intent.amount_received_cents,
                  data={"expected_cents": payment.charged_cents})
        if c := intent.card:
            payment.card_brand, payment.card_last4, payment.card_funding = c.brand, c.last4, c.funding
            payment.card_network, payment.wallet, payment.entry_mode, payment.receipt = (
                c.network, c.wallet, c.entry_mode, c.receipt)
        payment.application_fee_cents = intent.application_fee_cents
        payment.livemode = intent.livemode
        transition(actor, payment, PaymentState.SUCCEEDED)
    elif intent.status == IntentStatus.CANCELED:
        transition(actor, payment, PaymentState.CANCELED, failure_code=payment.failure_code or "canceled",
                   failure_message=payment.failure_message)
    elif intent.status in (IntentStatus.PROCESSING, IntentStatus.REQUIRES_CAPTURE):
        transition(actor, payment, PaymentState.PROCESSING)


# ---------- creating payments ----------
def _existing(db: Session, key: str) -> Payment | None:
    return db.scalar(select(Payment).where(Payment.idempotency_key == key))


def create_payment(ctx: Ctx, order_id: uuid.UUID, body) -> Payment:  # body: PaymentCreate
    from app.modules.orders import service as orders

    key = f"pos:{body.client_payment_id}"
    if (p := _existing(ctx.db, key)) is not None:
        if p.order_id != order_id:
            raise Conflict("Payment id already used", code="duplicate")
        return p
    order = orders.load(ctx, order_id, for_update=True)
    if order.status not in PAYABLE:
        raise Conflict(f"Order is {order.status.value}", code="order_not_payable")
    settings = location_settings(ctx.db, order.location_id)
    remaining = order.balance_due_cents - in_flight_cents(ctx.db, order.id)
    if body.amount_cents > remaining:
        raise AppError("Amount is more than the balance due", code="amount_exceeds_balance",
                       details={"balance_due_cents": max(remaining, 0)})
    if body.tip_cents and not settings.tips_enabled:
        raise AppError("Tips are turned off at this location", code="tips_disabled")
    if body.tip_cents > body.amount_cents:
        raise AppError("Tip cannot be more than the amount paid", code="tip_too_large")

    payment = Payment(
        order_id=order.id, location_id=order.location_id, method=body.method, state=PaymentState.PENDING,
        currency="cad", amount_cents=body.amount_cents, tip_cents=body.tip_cents, idempotency_key=key,
        split_label=body.split_label, employee_id=ctx.principal.employee_id, device_id=ctx.principal.device_id)
    actor = Actor(ctx.db, source="staff", ctx=ctx)

    if body.method == PaymentMethod.GIFT_CARD:  # the business's own stored value: no provider involved
        from app.modules.giftcards import service as giftcards

        card = giftcards.check_spend(ctx.db, ctx.tenant_id, order, body.gift_card_code, body.amount_cents,
                                     body.tip_cents)
        payment.gift_card_id, payment.card_last4 = card.id, card.last4
        ctx.db.add(payment)
        ctx.db.flush()
        event(actor, payment, "payment.created", state_to=PaymentState.PENDING, amount_cents=payment.charged_cents)
        giftcards.spend(ctx.db, card, payment)
        transition(actor, payment, PaymentState.SUCCEEDED, data={"gift_card": card.last4,
                                                                 "balance_cents": card.balance_cents})
        ctx.db.commit()
        return payment

    if body.method == PaymentMethod.CASH:
        if not settings.cash_enabled:
            raise AppError("Cash is turned off at this location", code="cash_disabled")
        from app.modules.staff import service as staff  # the till's cash drawer

        staff.check_cash_allowed(ctx, order.location_id)
        payment.rounding_cents = cash_round(payment.charged_cents) - payment.charged_cents
        due = payment.cash_cents
        tendered = body.tendered_cents or due
        if tendered < due:
            raise AppError("Cash tendered is less than the amount due", code="insufficient_tender",
                           details={"cash_due_cents": due})
        payment.tendered_cents, payment.change_cents = tendered, tendered - due
        ctx.db.add(payment)
        ctx.db.flush()
        event(actor, payment, "payment.created", state_to=PaymentState.PENDING, amount_cents=payment.charged_cents)
        transition(actor, payment, PaymentState.SUCCEEDED, data={"tendered_cents": tendered,
                                                                 "change_cents": payment.change_cents,
                                                                 "rounding_cents": payment.rounding_cents})
        staff.record_cash_payment(ctx.db, payment)
        ctx.db.commit()
        return payment

    # ---- card present (Stripe Terminal smart reader) ----
    if not settings.card_enabled:
        raise AppError("Card payments are turned off at this location", code="card_disabled")
    provider = require_provider()
    merchant = merchant_for_location(ctx.db, order.location_id)
    if merchant is None or not merchant.charges_enabled:
        raise AppError("This restaurant's payment account is not ready to take cards", code="merchant_not_ready")
    reader_id = body.reader_id
    if reader_id is None and ctx.principal.device_id:
        reader_id = ctx.db.get(Device, ctx.principal.device_id).default_reader_id
    reader = ctx.db.get(TerminalReader, reader_id) if reader_id else None
    if reader is None or not reader.is_active or reader.location_id != order.location_id:
        raise AppError("Choose a card reader at this location", code="reader_required")
    busy = ctx.db.scalar(select(Payment.id).where(Payment.reader_id == reader.id, Payment.state.in_(IN_FLIGHT)))
    if busy:
        raise Conflict("That reader is busy with another payment", code="reader_busy", details={"payment_id": str(busy)})

    payment.provider, payment.merchant_account_id, payment.reader_id = provider.code, merchant.id, reader.id
    ctx.db.add(payment)
    ctx.db.flush()
    event(actor, payment, "payment.created", state_to=PaymentState.PENDING, amount_cents=payment.charged_cents,
          data={"reader": reader.provider_reader_id})
    ctx.db.commit()  # the attempt is on record before any money moves

    acct = merchant.provider_account_id
    try:
        intent = provider.create_card_present_intent(
            acct, amount_cents=payment.charged_cents, currency=payment.currency,
            application_fee_cents=platform_fee(merchant, payment.charged_cents),
            description=f"Order #{order.order_number}", idempotency_key=f"pay-{payment.id}-intent",
            metadata={"tenant_id": str(payment.tenant_id), "order_id": str(order.id), "payment_id": str(payment.id),
                      "location_id": str(order.location_id)})
        payment.provider_ref, payment.livemode = intent.provider_ref, intent.livemode
        ctx.db.commit()
        info = provider.process_on_reader(acct, reader=reader.provider_reader_id, intent=intent.provider_ref,
                                          idempotency_key=f"pay-{payment.id}-reader")
        apply_reader_info(reader, info)
        event(actor, payment, "payment.sent_to_reader", data={"reader": reader.provider_reader_id})
    except ProviderError as e:
        payment = ctx.db.get(Payment, payment.id)
        if payment.provider_ref:
            _cancel_intent_quietly(provider, acct, payment)
        transition(actor, payment, PaymentState.FAILED, failure_code=e.code or "provider_error",
                   failure_message=e.message)
    ctx.db.commit()
    return payment


def _cancel_intent_quietly(provider: PaymentProvider, acct: str, payment: Payment) -> IntentResult | None:
    try:
        return provider.cancel_intent(acct, payment.provider_ref, idempotency_key=f"pay-{payment.id}-cancel")
    except ProviderError:
        return None


# ---------- following card payments ----------
def sync_payment(actor: Actor, payment: Payment, provider: PaymentProvider) -> Payment:
    """Ask the provider where an in-flight card payment stands and apply it."""
    if payment.state not in IN_FLIGHT or payment.method == PaymentMethod.CASH:
        return payment
    if payment.method == PaymentMethod.CARD_ONLINE:
        # The customer may retry a declined card on the same intent; it stays pending until it succeeds,
        # is cancelled, or the online order expires.
        if payment.provider_ref:
            acct = actor.db.get(MerchantAccount, payment.merchant_account_id).provider_account_id
            apply_intent(actor, payment, provider.retrieve_intent(acct, payment.provider_ref))
        return payment
    merchant = actor.db.get(MerchantAccount, payment.merchant_account_id)
    acct = merchant.provider_account_id
    age = utcnow() - payment.created_at
    if not payment.provider_ref:
        if age > READER_PICKUP_GRACE:  # the intent was never created (crash between commits)
            transition(actor, payment, PaymentState.FAILED, failure_code="not_started",
                       failure_message="The payment was not started")
        return payment

    intent = provider.retrieve_intent(acct, payment.provider_ref)
    apply_intent(actor, payment, intent)
    if payment.state not in IN_FLIGHT:
        return payment

    reader = actor.db.get(TerminalReader, payment.reader_id) if payment.reader_id else None
    action = None
    if reader is not None:
        info = provider.retrieve_reader(acct, reader.provider_reader_id)
        apply_reader_info(reader, info)
        action = info.action
    if action and action.payment_intent == payment.provider_ref and action.status == "failed":
        _fail_and_cancel(actor, payment, provider, acct, action.failure_code or "reader_failed",
                         action.failure_message or "The card was not accepted")
    elif (not action or action.payment_intent != payment.provider_ref) and age > READER_PICKUP_GRACE:
        if intent.failure_code:
            _fail_and_cancel(actor, payment, provider, acct, intent.failure_code, intent.failure_message)
        else:
            _fail_and_cancel(actor, payment, provider, acct, "reader_released",
                             "The reader is no longer waiting for this payment")
    elif age > timedelta(seconds=get_settings().card_payment_timeout_seconds):
        cancel_card_payment(actor, payment, provider, code="timeout", message="The customer did not pay in time")
    return payment


def _fail_and_cancel(actor: Actor, payment: Payment, provider: PaymentProvider, acct: str, code: str,
                     message: str | None) -> None:
    result = _cancel_intent_quietly(provider, acct, payment)
    if result is not None and result.status == IntentStatus.SUCCEEDED:  # it went through after all
        apply_intent(actor, payment, result)
        return
    if result is None:  # cancel refused: re-read; it may have succeeded
        intent = provider.retrieve_intent(acct, payment.provider_ref)
        if intent.status in (IntentStatus.SUCCEEDED, IntentStatus.PROCESSING):
            apply_intent(actor, payment, intent)
            return
    transition(actor, payment, PaymentState.FAILED, failure_code=code, failure_message=message)


def cancel_card_payment(actor: Actor, payment: Payment, provider: PaymentProvider, *, code: str = "canceled",
                        message: str = "Cancelled at the terminal") -> Payment:
    if payment.state not in IN_FLIGHT:
        raise Conflict(f"Payment is already {payment.state.value}", code="payment_final")
    if payment.method != PaymentMethod.CARD_PRESENT:
        raise Conflict("Only card payments in progress can be cancelled", code="not_cancelable")
    merchant = actor.db.get(MerchantAccount, payment.merchant_account_id)
    acct = merchant.provider_account_id
    reader = actor.db.get(TerminalReader, payment.reader_id) if payment.reader_id else None
    if reader is not None:
        try:
            provider.cancel_reader_action(acct, reader.provider_reader_id)
        except ProviderError:
            pass  # nothing to cancel on the reader, or it is offline; the intent decides
    if payment.provider_ref:
        result = _cancel_intent_quietly(provider, acct, payment)
        if result is None:
            intent = provider.retrieve_intent(acct, payment.provider_ref)
            if intent.status in (IntentStatus.SUCCEEDED, IntentStatus.PROCESSING):
                apply_intent(actor, payment, intent)
                raise Conflict("The card payment already went through", code="payment_completed")
    transition(actor, payment, PaymentState.CANCELED, failure_code=code, failure_message=message)
    return payment


def reconcile_location(actor: Actor, location_id: uuid.UUID, provider: PaymentProvider) -> dict[str, int]:
    """Re-check every in-flight card payment and pending refund at a location with the provider."""
    out = {"payments_checked": 0, "refunds_checked": 0}
    for p in actor.db.scalars(select(Payment).where(Payment.location_id == location_id, Payment.state.in_(IN_FLIGHT),
                                                    Payment.method == PaymentMethod.CARD_PRESENT)).all():
        sync_payment(actor, p, provider)
        out["payments_checked"] += 1
    for r in actor.db.scalars(select(Refund).join(Payment).where(Payment.location_id == location_id,
                                                                 Refund.state == RefundState.PENDING)).all():
        sync_refund(actor, r, provider)
        out["refunds_checked"] += 1
    return out


# ---------- refunds ----------
def refundable_cents(db: Session, payment: Payment) -> int:
    pending = db.scalar(select(func.coalesce(func.sum(Refund.amount_cents), 0)).where(
        Refund.payment_id == payment.id, Refund.state == RefundState.PENDING))
    return payment.charged_cents - payment.refunded_cents - int(pending)


def create_refund(ctx: Ctx, payment: Payment, body, approver_id: uuid.UUID) -> Refund:  # body: RefundCreate
    key = f"pos:{body.client_refund_id}"
    existing = ctx.db.scalar(select(Refund).where(Refund.idempotency_key == key))
    if existing is not None:
        if existing.payment_id != payment.id:
            raise Conflict("Refund id already used", code="duplicate")
        return existing
    ctx.db.flush()
    payment = ctx.db.scalar(select(Payment).where(Payment.id == payment.id).with_for_update()
                            .execution_options(populate_existing=True))
    if payment.state != PaymentState.SUCCEEDED:
        raise Conflict("Only completed payments can be refunded", code="payment_not_refundable")
    if body.amount_cents > refundable_cents(ctx.db, payment):
        raise AppError("Refund is more than what is left on this payment", code="refund_exceeds_payment",
                       details={"refundable_cents": refundable_cents(ctx.db, payment)})
    if payment.method == PaymentMethod.CASH:
        from app.modules.staff import service as staff

        staff.check_cash_allowed(ctx, payment.location_id)
    from app.modules.giftcards import service as giftcards

    giftcards.check_refund(ctx.db, ctx.db.get(Order, payment.order_id), body.amount_cents)
    actor = Actor(ctx.db, source="staff", ctx=ctx)
    refund = Refund(payment_id=payment.id, order_id=payment.order_id, amount_cents=body.amount_cents,
                    state=RefundState.PENDING, reason=body.reason, idempotency_key=key,
                    employee_id=ctx.principal.employee_id, approved_by_employee_id=approver_id)
    if payment.method == PaymentMethod.CASH:  # cash handed back is rounded to 5 cents too
        refund.rounding_cents = cash_round(refund.amount_cents) - refund.amount_cents
    ctx.db.add(refund)
    ctx.db.flush()
    event(actor, payment, "refund.created", refund=refund, amount_cents=refund.amount_cents,
          data={"reason": body.reason, "approved_by": str(approver_id)})
    actor.audit("payment.refund_requested", entity_type="payment", entity_id=payment.id,
                location_id=payment.location_id, data={"refund_id": str(refund.id), "amount_cents": refund.amount_cents,
                                                       "reason": body.reason, "approved_by": str(approver_id)})

    if payment.method == PaymentMethod.CASH:
        refund_succeeded(actor, refund)
        from app.modules.staff import service as staff  # cash handed back comes out of this till's drawer

        staff.record_cash_refund(ctx.db, refund, ctx.principal.device_id, ctx.principal.employee_id)
        ctx.db.commit()
        return refund
    if payment.method == PaymentMethod.GIFT_CARD:  # back onto the card
        giftcards.refund_to_card(ctx.db, payment, refund.amount_cents, ctx.principal.employee_id)
        refund_succeeded(actor, refund)
        ctx.db.commit()
        return refund

    provider = require_provider()
    acct = ctx.db.get(MerchantAccount, payment.merchant_account_id).provider_account_id
    interac = payment.card_network == "interac"
    reader = None
    if interac:
        # Interac requires in-person refunds: the customer taps the same card on a reader.
        reader_id = body.reader_id
        if reader_id is None and ctx.principal.device_id:
            reader_id = ctx.db.get(Device, ctx.principal.device_id).default_reader_id
        reader = ctx.db.get(TerminalReader, reader_id) if reader_id else None
        if reader is None or not reader.is_active or reader.location_id != payment.location_id:
            raise AppError("Interac refunds need the customer's card at a reader; choose a reader",
                           code="reader_required")
        refund.reader_id = reader.id
    ctx.db.commit()
    try:
        meta = {"tenant_id": str(payment.tenant_id), "refund_id": str(refund.id), "payment_id": str(payment.id)}
        if interac:
            info = provider.refund_on_reader(acct, reader=reader.provider_reader_id, intent=payment.provider_ref,
                                             amount_cents=refund.amount_cents, idempotency_key=f"ref-{refund.id}",
                                             metadata=meta)
            apply_reader_info(reader, info)
        else:
            result = provider.refund(acct, intent=payment.provider_ref, amount_cents=refund.amount_cents,
                                     idempotency_key=f"ref-{refund.id}", metadata=meta)
            refund.provider_ref = result.provider_ref
            apply_refund_result(actor, refund, result.status, result.failure_reason)
    except ProviderError as e:
        refund_failed(actor, refund, e.code or "provider_error", e.message)
    ctx.db.commit()
    return refund


def apply_refund_result(actor: Actor, refund: Refund, status: str, failure_reason: str | None) -> None:
    if status == "succeeded":
        refund_succeeded(actor, refund)
    elif status in ("failed", "canceled"):
        refund_failed(actor, refund, failure_reason or status, f"Refund {status}")


def refund_succeeded(actor: Actor, refund: Refund) -> None:
    if refund.state == RefundState.SUCCEEDED:
        return
    actor.db.flush()
    payment = actor.db.scalar(select(Payment).where(Payment.id == refund.payment_id).with_for_update()
                              .execution_options(populate_existing=True))
    refund.state, refund.succeeded_at = RefundState.SUCCEEDED, utcnow()
    payment.refunded_cents += refund.amount_cents
    event(actor, payment, "refund.succeeded", refund=refund, amount_cents=refund.amount_cents)
    actor.audit("payment.refunded", entity_type="payment", entity_id=payment.id, location_id=payment.location_id,
                data={"refund_id": str(refund.id), "amount_cents": refund.amount_cents})
    order = lock_order(actor.db, payment.order_id)
    recompute_order(actor.db, order)
    if order.channel == OrderChannel.CATERING:
        from app.modules.catering import service as catering  # a cancelled event's charge follows its refunds

        catering.refund_settled(actor.db, order)


def refund_failed(actor: Actor, refund: Refund, code: str, message: str | None) -> None:
    if refund.state != RefundState.PENDING:
        return
    refund.state, refund.failure_code, refund.failure_message = RefundState.FAILED, code, (message or "")[:300] or None
    payment = actor.db.get(Payment, refund.payment_id)
    event(actor, payment, "refund.failed", refund=refund, amount_cents=refund.amount_cents, data={"code": code})


def sync_refund(actor: Actor, refund: Refund, provider: PaymentProvider) -> Refund:
    if refund.state != RefundState.PENDING:
        return refund
    payment = actor.db.get(Payment, refund.payment_id)
    acct = actor.db.get(MerchantAccount, payment.merchant_account_id).provider_account_id
    if refund.provider_ref:
        r = provider.retrieve_refund(acct, refund.provider_ref)
        apply_refund_result(actor, refund, r.status, r.failure_reason)
        return refund
    reader = actor.db.get(TerminalReader, refund.reader_id) if refund.reader_id else None
    if reader is None:
        return refund
    info = provider.retrieve_reader(acct, reader.provider_reader_id)
    apply_reader_info(reader, info)
    a = info.action
    if a and a.type == "refund_payment" and a.payment_intent == payment.provider_ref:
        if a.status == "succeeded" and a.refund:
            refund.provider_ref = a.refund
            r = provider.retrieve_refund(acct, a.refund)
            apply_refund_result(actor, refund, r.status, r.failure_reason)
        elif a.status == "failed":
            refund_failed(actor, refund, a.failure_code or "reader_failed", a.failure_message)
    elif utcnow() - refund.created_at > READER_PICKUP_GRACE:
        refund_failed(actor, refund, "reader_released", "The reader is no longer waiting for this refund")
    return refund


# ---------- online payments (customer portal) ----------
def online_payment_config(db: Session, location_id: uuid.UUID) -> dict | None:
    """What the customer's browser needs to show Stripe's Payment Element, or None when online card
    payments are not possible here (no Stripe key on the server, or the restaurant's account cannot
    take payments yet)."""
    s = get_settings()
    from app.modules.payments.gateway import get_provider

    if get_provider() is None or not s.stripe_publishable_key:
        return None
    merchant = merchant_for_location(db, location_id)
    if merchant is None or not merchant.charges_enabled:
        return None
    return {"publishable_key": s.stripe_publishable_key, "account": merchant.provider_account_id}


def create_online_payment(db: Session, order: Order, *, amount_cents: int, tip_cents: int, key: str,
                          receipt_email: str | None, label: str | None = None) -> tuple[Payment, str | None]:
    """Start a card payment the customer completes in their own browser. Returns the payment and the
    client secret for the Payment Element. Retrying with the same key returns the same payment."""
    existing = _existing(db, key)
    provider = require_provider()
    if existing is not None:
        if existing.order_id != order.id:
            raise Conflict("Payment id already used", code="duplicate")
        if existing.state not in IN_FLIGHT or not existing.provider_ref:
            raise Conflict(f"Payment is {existing.state.value}", code="payment_final")
        merchant = db.get(MerchantAccount, existing.merchant_account_id)
        return existing, provider.retrieve_intent(merchant.provider_account_id, existing.provider_ref).client_secret
    merchant = merchant_for_location(db, order.location_id)
    if merchant is None or not merchant.charges_enabled:
        raise AppError("This restaurant cannot take online payments yet", code="online_payments_unavailable")
    if amount_cents <= 0:
        raise AppError("Nothing to pay", code="nothing_to_pay")
    if amount_cents > order.balance_due_cents - in_flight_cents(db, order.id):
        raise AppError("Amount is more than the balance due", code="amount_exceeds_balance")
    actor = Actor(db, source="customer")
    payment = Payment(order_id=order.id, location_id=order.location_id, method=PaymentMethod.CARD_ONLINE,
                      state=PaymentState.PENDING, currency="cad", amount_cents=amount_cents, tip_cents=tip_cents,
                      idempotency_key=key, split_label=label, provider=provider.code, merchant_account_id=merchant.id,
                      application_fee_cents=platform_fee(merchant, amount_cents + tip_cents))
    db.add(payment)
    db.flush()
    event(actor, payment, "payment.created", state_to=PaymentState.PENDING, amount_cents=payment.charged_cents,
          data={"channel": "online"})
    db.commit()  # on record before any money moves
    try:
        intent = provider.create_online_intent(
            merchant.provider_account_id, amount_cents=payment.charged_cents, currency=payment.currency,
            application_fee_cents=payment.application_fee_cents or 0, description=f"Order #{order.order_number}",
            receipt_email=receipt_email, idempotency_key=f"pay-{payment.id}-intent",
            metadata={"tenant_id": str(payment.tenant_id), "order_id": str(order.id), "payment_id": str(payment.id),
                      "location_id": str(order.location_id), "channel": "online"})
    except ProviderError as e:
        transition(actor, payment, PaymentState.FAILED, failure_code=e.code or "provider_error",
                   failure_message=e.message)
        db.commit()
        raise AppError(e.message, code=e.code or "provider_error") from e
    payment.provider_ref, payment.livemode = intent.provider_ref, intent.livemode
    db.commit()
    return payment, intent.client_secret


def cancel_online_payments(db: Session, order: Order, *, code: str) -> None:
    """Cancel unfinished online card payments on an order (abandoned checkout, rejected order)."""
    from app.modules.payments.gateway import get_provider

    provider = get_provider()
    actor = Actor(db, source="system")
    for p in db.scalars(select(Payment).where(Payment.order_id == order.id, Payment.state.in_(IN_FLIGHT),
                                              Payment.method == PaymentMethod.CARD_ONLINE)).all():
        if provider is not None and p.provider_ref:
            acct = db.get(MerchantAccount, p.merchant_account_id).provider_account_id
            intent = _cancel_intent_quietly(provider, acct, p)
            if intent is None:  # could not cancel: it may have just succeeded; the provider decides
                try:
                    apply_intent(actor, p, provider.retrieve_intent(acct, p.provider_ref))
                except ProviderError:
                    pass
                if p.state not in IN_FLIGHT:
                    continue
        p.failure_code = code
        transition(actor, p, PaymentState.CANCELED, failure_code=code)


def refund_order_in_full(db: Session, order: Order, *, reason: str, limit_cents: int | None = None,
                         key_prefix: str = "online-reject") -> list[Refund]:
    """Refund every online card payment on an order (the restaurant rejected or cancelled it), newest first, up to
    ``limit_cents`` when given (a catering cancellation keeps part). In-person payments are refunded at the POS."""
    from app.modules.payments.gateway import get_provider

    provider = get_provider()
    actor = Actor(db, source="system")
    out = []
    left = limit_cents
    for p in db.scalars(select(Payment).where(Payment.order_id == order.id, Payment.state == PaymentState.SUCCEEDED,
                                              Payment.method == PaymentMethod.CARD_ONLINE)
                        .order_by(Payment.created_at.desc())).all():
        amount = refundable_cents(db, p)
        if left is not None:
            amount = min(amount, left)
        if amount <= 0:
            continue
        if left is not None:
            left -= amount
        refund = Refund(payment_id=p.id, order_id=order.id, amount_cents=amount, state=RefundState.PENDING,
                        reason=reason[:200], idempotency_key=f"{key_prefix}:{p.id}")
        db.add(refund)
        db.flush()
        event(actor, p, "refund.created", refund=refund, amount_cents=amount, data={"reason": reason})
        out.append(refund)
        if provider is None:
            refund_failed(actor, refund, "card_payments_unavailable", "Card payments are not configured")
            continue
        acct = db.get(MerchantAccount, p.merchant_account_id).provider_account_id
        try:
            r = provider.refund(acct, intent=p.provider_ref, amount_cents=amount, idempotency_key=f"ref-{refund.id}",
                                metadata={"tenant_id": str(p.tenant_id), "refund_id": str(refund.id),
                                          "payment_id": str(p.id)})
            refund.provider_ref = r.provider_ref
            apply_refund_result(actor, refund, r.status, r.failure_reason)
        except ProviderError as e:
            refund_failed(actor, refund, e.code or "provider_error", e.message)
    return out


# ---------- split bills ----------
def split_quote(db: Session, order: Order, mode: str, ways: int | None, item_ids: list[uuid.UUID]) -> list[dict]:
    balance = max(order.balance_due_cents - in_flight_cents(db, order.id), 0)
    if mode == "even":
        if not ways:
            raise AppError("Say how many ways to split", code="validation_error")
        base, extra = divmod(balance, ways)
        return [{"label": f"{i + 1} of {ways}", "amount_cents": base + (1 if i < extra else 0), "item_ids": []}
                for i in range(ways)]

    live = [i for i in order.items if i.status != OrderItemStatus.VOIDED]
    rates = [pricing.Rate(r.id, r.name, r.rate_percent, frozenset(c.tax_category_id for c in r.categories))
             for r in db.scalars(select(TaxRate).where(TaxRate.location_id == order.location_id,
                                                       TaxRate.is_active.is_(True))).all()]

    def cost(items: list[OrderItem]) -> int:
        """What these items cost including their share of the discount and their own taxes."""
        sub = sum(i.line_total_cents for i in items)
        if sub == 0:
            return 0
        dtype, dval = order.discount_type, order.discount_value
        if dtype is not None and dtype.value == "amount" and order.subtotal_cents:
            dval = type(dval)(order.discount_cents * sub // order.subtotal_cents)
        return pricing.compute([pricing.Line(i.tax_category_id, i.line_total_cents) for i in items], rates,
                               dtype, dval).total_cents

    if mode == "items":
        chosen = [i for i in live if i.id in set(item_ids)]
        if not chosen:
            raise AppError("Choose at least one item", code="validation_error")
        return [{"label": "Selected items", "amount_cents": min(cost(chosen), balance),
                 "item_ids": [i.id for i in chosen]}]

    groups: dict[int | None, list[OrderItem]] = {}
    for i in live:
        groups.setdefault(i.seat, []).append(i)
    if not groups:
        return []
    shares = [{"label": f"Seat {s}" if s else "No seat", "amount_cents": cost(items), "item_ids": [i.id for i in items]}
              for s, items in sorted(groups.items(), key=lambda kv: (kv[0] is None, kv[0] or 0))]
    # Seat shares are of the full order; scale to what is still owed so they add up exactly.
    total = sum(s["amount_cents"] for s in shares)
    if total and total != balance:
        parts = pricing.allocate(balance, {uuid.UUID(int=n): s["amount_cents"] for n, s in enumerate(shares)})
        for n, s in enumerate(shares):
            s["amount_cents"] = parts[uuid.UUID(int=n)]
    return shares


# ---------- receipts ----------
def receipt(db: Session, order: Order) -> dict:
    loc = db.get(Location, order.location_id)
    rest = db.get(Restaurant, loc.restaurant_id)
    settings = location_settings(db, order.location_id)
    pays = db.scalars(select(Payment).where(Payment.order_id == order.id, Payment.state == PaymentState.SUCCEEDED)
                      .order_by(Payment.created_at)).all()
    return {
        "business": {"name": rest.name, "legal_name": rest.legal_name, "gst_hst_number": rest.gst_hst_number,
                     "qst_number": rest.qst_number, "phone": loc.phone or rest.phone,
                     "address": [x for x in (loc.address_line1, loc.address_line2,
                                             " ".join(filter(None, (loc.city, loc.province, loc.postal_code))))
                                 if x]},
        "header": settings.receipt_header, "footer": settings.receipt_footer,
        "order": {"id": order.id, "number": order.order_number, "channel": order.channel.value,
                  "status": order.status.value, "opened_at": order.opened_at, "closed_at": order.closed_at,
                  "guest_count": order.guest_count, "table_id": order.table_id,
                  "customer_name": order.customer_name, "dine_option": order.dine_option},
        "items": [{"name": i.name, "variant_name": i.variant_name, "quantity": i.quantity,
                   "modifiers": [m.name for m in i.modifiers], "line_total_cents": i.line_total_cents}
                  for i in order.items if i.status != OrderItemStatus.VOIDED],
        "subtotal_cents": order.subtotal_cents, "discount_cents": order.discount_cents,
        "discount_reason": order.discount_reason,
        "taxes": [{"name": t.name, "rate_percent": t.rate_percent, "amount_cents": t.amount_cents} for t in order.taxes],
        "total_cents": order.total_cents, "tip_cents": order.tip_cents, "paid_cents": order.paid_cents,
        "refunded_cents": order.refunded_cents, "balance_due_cents": order.balance_due_cents,
        "payments": [{
            "method": p.method.value, "amount_cents": p.amount_cents, "tip_cents": p.tip_cents,
            "tendered_cents": p.tendered_cents, "change_cents": p.change_cents, "rounding_cents": p.rounding_cents,
            "cash_cents": p.cash_cents, "card_brand": p.card_brand,
            "card_last4": p.card_last4, "card_network": p.card_network, "wallet": p.wallet,
            "entry_mode": p.entry_mode, "receipt": p.receipt, "refunded_cents": p.refunded_cents,
            "split_label": p.split_label, "at": p.succeeded_at} for p in pays],
    }
