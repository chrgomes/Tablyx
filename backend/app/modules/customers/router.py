"""Customer management API: profiles, addresses, notes, order history, segments, marketing list, the loyalty
program; and on the POS: customer lookup, attaching a customer to an order, rewards and promo codes."""
import csv
import io
import uuid

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select

from app.core.audit import audit
from app.core.deps import Ctx, get_ctx, require, require_pos, utcnow
from app.core.errors import AppError, Conflict, Forbidden, NotFound
from app.core.permissions import P
from app.core.schemas import Page
from app.models import (
    Customer,
    CustomerAddress,
    CustomerNote,
    Employee,
    LoyaltyAccount,
    LoyaltyEvent,
    LoyaltyProgram,
    Order,
    OrderItem,
    Product,
)
from app.models.enums import OrderItemStatus, OrderStatus
from app.modules.common import apply_patch, get_or_404
from app.modules.customers import service as svc
from app.modules.customers.schemas import (
    AttachIn,
    CustomerAddressIn,
    CustomerAddressOut,
    CustomerDetail,
    CustomerIn,
    CustomerOrderOut,
    CustomerRow,
    LoyaltyAdjustIn,
    LoyaltyEventOut,
    LoyaltyOut,
    NoteIn,
    NoteOut,
    PosCustomerOut,
    ProgramIn,
    ProgramOut,
    PromoApplyIn,
    QuickCustomerIn,
    SegmentCount,
)
from app.modules.orders import service as orders
from app.modules.orders.schemas import OrderOut

router = APIRouter(tags=["customers"])
manage = require(P.CUSTOMERS_MANAGE)
POS_LOOKUP = require_pos(P.POS_ACCESS, P.CUSTOMERS_VIEW)
POS_ORDER = require_pos(P.POS_ACCESS, P.ORDERS_CREATE)

SEGMENT_LABELS = {
    "all": "All customers", "new": "New (last 30 days)", "regular": f"Regulars ({svc.REGULAR_VISITS}+ visits)",
    "vip": "Top spenders (top 10%)", "lapsed": f"Lapsed ({svc.LAPSED_DAYS}+ days)", "never": "No visits yet",
    "marketing": "Marketing consent", "birthday_month": "Birthday this month", "reward_ready": "Reward ready",
    "account": "Online account",
}


def viewer(ctx: Ctx = Depends(get_ctx)) -> Ctx:
    p = ctx.principal
    if not (p.has(P.CUSTOMERS_MANAGE) or p.has(P.ONLINE_MANAGE)):
        raise Forbidden("Missing permission: customers.manage", code="permission_denied",
                        details={"permission": P.CUSTOMERS_MANAGE})
    return ctx


def _loyalty(ctx: Ctx, customer_id: uuid.UUID) -> LoyaltyOut | None:
    prog = svc.program(ctx.db)
    if prog is None or not prog.enabled:
        return None
    acc = ctx.db.get(LoyaltyAccount, customer_id)
    return LoyaltyOut(stamps=acc.stamps if acc else 0, stamps_required=prog.stamps_required,
                      rewards_available=acc.rewards_available if acc else 0,
                      lifetime_stamps=acc.lifetime_stamps if acc else 0,
                      rewards_redeemed=acc.rewards_redeemed if acc else 0)


def _row(c: Customer, rewards: int = 0) -> CustomerRow:
    return CustomerRow.model_validate(c).model_copy(update={"has_account": c.password_hash is not None,
                                                           "rewards_available": rewards})


def _emp_names(ctx: Ctx, ids: set) -> dict:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {e.id: e.display_name or f"{e.first_name} {e.last_name}".strip()
            for e in ctx.db.scalars(select(Employee).where(Employee.id.in_(ids)))}


def _detail(ctx: Ctx, c: Customer) -> CustomerDetail:
    addresses = ctx.db.scalars(select(CustomerAddress).where(CustomerAddress.customer_id == c.id)
                               .order_by(CustomerAddress.is_default.desc(), CustomerAddress.created_at)).all()
    notes = ctx.db.scalars(select(CustomerNote).where(CustomerNote.customer_id == c.id)
                           .order_by(CustomerNote.pinned.desc(), CustomerNote.created_at.desc())).all()
    names = _emp_names(ctx, {n.employee_id for n in notes})
    loyalty = _loyalty(ctx, c.id)
    base = _row(c, loyalty.rewards_available if loyalty else 0).model_dump()
    return CustomerDetail(
        **base, birthday=c.birthday, dietary_tags=c.dietary_tags or [], preferences=c.preferences,
        is_active=c.is_active, marketing_consent_at=c.marketing_consent_at,
        marketing_consent_source=c.marketing_consent_source, stats=svc.stats(c), loyalty=loyalty,
        addresses=[CustomerAddressOut.model_validate(a) for a in addresses],
        notes=[NoteOut.model_validate(n).model_copy(update={"employee_name": names.get(n.employee_id)})
               for n in notes])


def _customer(ctx: Ctx, customer_id: uuid.UUID) -> Customer:
    return get_or_404(ctx.db, Customer, customer_id, "Customer")


def _unique_email(ctx: Ctx, email: str | None, exclude: uuid.UUID | None = None) -> None:
    if not email:
        return
    q = select(Customer.id).where(Customer.email == email)
    if exclude:
        q = q.where(Customer.id != exclude)
    if ctx.db.scalar(q):
        raise Conflict("Another customer already uses this email", code="email_taken")


# ======================= back office =======================
@router.get("/customers", response_model=Page[CustomerRow])
def list_customers(q: str | None = Query(default=None, max_length=80), segment: str = "all",
                   tag: str | None = Query(default=None, max_length=40), sort: str = "recent",
                   limit: int = Query(default=50, ge=1, le=500), offset: int = Query(default=0, ge=0),
                   ctx: Ctx = Depends(viewer)):
    if segment not in svc.SEGMENTS:
        raise AppError("Unknown segment", code="invalid_segment")
    stmt = select(Customer)
    if q and q.strip():
        stmt = stmt.where(svc.search_filter(q))
    if (f := svc.segment_filter(ctx.db, segment)) is not None:
        stmt = stmt.where(f)
    if tag:
        stmt = stmt.where(Customer.tags.any(tag.strip().lower()))
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    order = {"recent": Customer.created_at.desc(), "spend": Customer.total_spent_cents.desc(),
             "visits": Customer.visit_count.desc(), "last_visit": Customer.last_visit_at.desc().nulls_last(),
             "name": Customer.first_name}.get(sort, Customer.created_at.desc())
    rows = ctx.db.scalars(stmt.order_by(order, Customer.id).limit(limit).offset(offset)).all()
    rewards = dict(ctx.db.execute(select(LoyaltyAccount.customer_id, LoyaltyAccount.rewards_available).where(
        LoyaltyAccount.customer_id.in_([c.id for c in rows]))).all()) if rows else {}
    return Page(items=[_row(c, rewards.get(c.id, 0)) for c in rows], total=total)


@router.get("/customers/segments", response_model=list[SegmentCount])
def segments(ctx: Ctx = Depends(viewer)):
    out = []
    for key in svc.SEGMENTS:
        stmt = select(func.count()).select_from(Customer)
        if (f := svc.segment_filter(ctx.db, key)) is not None:
            stmt = stmt.where(f)
        out.append(SegmentCount(key=key, label=SEGMENT_LABELS[key], count=ctx.db.scalar(stmt)))
    return out


@router.get("/customers/export.csv")
def export_marketing(segment: str = "marketing", ctx: Ctx = Depends(manage)):
    """Contact list for email/SMS marketing. Only customers who gave marketing consent are ever exported
    (Canada's anti-spam law); the consent date and source are included as the record of consent."""
    if segment not in svc.SEGMENTS:
        raise AppError("Unknown segment", code="invalid_segment")
    stmt = select(Customer).where(Customer.marketing_opt_in.is_(True), Customer.is_active.is_(True))
    if (f := svc.segment_filter(ctx.db, segment)) is not None:
        stmt = stmt.where(f)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["first_name", "last_name", "email", "phone", "visits", "last_visit", "consent_at", "consent_source"])
    n = 0
    for c in ctx.db.scalars(stmt.order_by(Customer.first_name)):
        w.writerow([c.first_name, c.last_name or "", c.email or "", c.phone or "", c.visit_count,
                    c.last_visit_at.date().isoformat() if c.last_visit_at else "",
                    c.marketing_consent_at.isoformat() if c.marketing_consent_at else "",
                    c.marketing_consent_source or ""])
        n += 1
    audit(ctx, "customers.exported", data={"segment": segment, "rows": n})
    ctx.db.commit()
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="customers-{segment}.csv"'})


@router.post("/customers", response_model=CustomerDetail, status_code=201)
def create_customer(body: CustomerIn, ctx: Ctx = Depends(manage)):
    _unique_email(ctx, body.email)
    c = Customer(**body.model_dump(exclude={"marketing_opt_in"}), source="admin",
                 created_by_employee_id=ctx.principal.employee_id)
    svc.set_consent(c, body.marketing_opt_in, "admin")
    ctx.db.add(c)
    ctx.db.flush()
    audit(ctx, "customer.created", entity_type="customer", entity_id=c.id)
    ctx.db.commit()
    return _detail(ctx, c)


@router.get("/customers/{customer_id}", response_model=CustomerDetail)
def get_customer(customer_id: uuid.UUID, ctx: Ctx = Depends(viewer)):
    return _detail(ctx, _customer(ctx, customer_id))


@router.patch("/customers/{customer_id}", response_model=CustomerDetail)
def update_customer(customer_id: uuid.UUID, body: CustomerIn, ctx: Ctx = Depends(manage)):
    c = _customer(ctx, customer_id)
    if c.password_hash is not None and body.email != c.email:
        raise Conflict("This customer signs in online with their email; they change it themselves",
                       code="email_locked")
    _unique_email(ctx, body.email, exclude=c.id)
    svc.set_consent(c, body.marketing_opt_in, "admin")
    changes = apply_patch(c, body.model_dump(exclude={"marketing_opt_in"}))
    if changes:
        audit(ctx, "customer.updated", entity_type="customer", entity_id=c.id, data={"fields": sorted(changes)})
    ctx.db.commit()
    return _detail(ctx, c)


@router.get("/customers/{customer_id}/orders", response_model=list[CustomerOrderOut])
def customer_orders(customer_id: uuid.UUID, limit: int = Query(default=50, ge=1, le=200), ctx: Ctx = Depends(viewer)):
    _customer(ctx, customer_id)
    counts = (select(OrderItem.order_id, func.coalesce(func.sum(OrderItem.quantity), 0).label("n"))
              .where(OrderItem.status != OrderItemStatus.VOIDED).group_by(OrderItem.order_id).subquery())
    rows = ctx.db.execute(select(Order, counts.c.n).outerjoin(counts, counts.c.order_id == Order.id)
                          .where(Order.customer_id == customer_id).order_by(Order.opened_at.desc()).limit(limit)).all()
    return [CustomerOrderOut(id=o.id, order_number=o.order_number, location_id=o.location_id, channel=o.channel,
                             status=o.status, payment_status=o.payment_status, total_cents=o.total_cents,
                             paid_cents=o.paid_cents, item_count=n or 0, opened_at=o.opened_at,
                             loyalty_reward=o.loyalty_reward)
            for o, n in rows]


@router.post("/customers/{customer_id}/addresses", response_model=CustomerAddressOut, status_code=201)
def add_address(customer_id: uuid.UUID, body: CustomerAddressIn, ctx: Ctx = Depends(manage)):
    _customer(ctx, customer_id)
    if body.is_default:
        for a in ctx.db.scalars(select(CustomerAddress).where(CustomerAddress.customer_id == customer_id)):
            a.is_default = False
    a = CustomerAddress(customer_id=customer_id, **body.model_dump())
    ctx.db.add(a)
    ctx.db.commit()
    return a


@router.patch("/customers/{customer_id}/addresses/{address_id}", response_model=CustomerAddressOut)
def update_address(customer_id: uuid.UUID, address_id: uuid.UUID, body: CustomerAddressIn, ctx: Ctx = Depends(manage)):
    a = get_or_404(ctx.db, CustomerAddress, address_id, "Address")
    if a.customer_id != customer_id:
        raise NotFound("Address not found")
    if body.is_default:
        for o in ctx.db.scalars(select(CustomerAddress).where(CustomerAddress.customer_id == customer_id,
                                                              CustomerAddress.id != a.id)):
            o.is_default = False
    apply_patch(a, body.model_dump())
    ctx.db.commit()
    return a


@router.delete("/customers/{customer_id}/addresses/{address_id}", status_code=204)
def delete_address(customer_id: uuid.UUID, address_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    a = get_or_404(ctx.db, CustomerAddress, address_id, "Address")
    if a.customer_id != customer_id:
        raise NotFound("Address not found")
    ctx.db.delete(a)
    ctx.db.commit()


@router.post("/customers/{customer_id}/notes", response_model=NoteOut, status_code=201)
def add_note(customer_id: uuid.UUID, body: NoteIn, ctx: Ctx = Depends(manage)):
    _customer(ctx, customer_id)
    n = CustomerNote(customer_id=customer_id, body=body.body, pinned=body.pinned,
                     employee_id=ctx.principal.employee_id)
    ctx.db.add(n)
    ctx.db.commit()
    return NoteOut.model_validate(n).model_copy(update={
        "employee_name": _emp_names(ctx, {n.employee_id}).get(n.employee_id)})


@router.delete("/customers/{customer_id}/notes/{note_id}", status_code=204)
def delete_note(customer_id: uuid.UUID, note_id: uuid.UUID, ctx: Ctx = Depends(manage)):
    n = get_or_404(ctx.db, CustomerNote, note_id, "Note")
    if n.customer_id != customer_id:
        raise NotFound("Note not found")
    ctx.db.delete(n)
    ctx.db.commit()


@router.get("/customers/{customer_id}/loyalty", response_model=list[LoyaltyEventOut])
def loyalty_history(customer_id: uuid.UUID, ctx: Ctx = Depends(viewer)):
    _customer(ctx, customer_id)
    return ctx.db.scalars(select(LoyaltyEvent).where(LoyaltyEvent.customer_id == customer_id)
                          .order_by(LoyaltyEvent.created_at.desc()).limit(200)).all()


@router.post("/customers/{customer_id}/loyalty/adjust", response_model=LoyaltyOut)
def loyalty_adjust(customer_id: uuid.UUID, body: LoyaltyAdjustIn, ctx: Ctx = Depends(manage)):
    _customer(ctx, customer_id)
    if not body.stamps and not body.rewards:
        raise AppError("Add or remove at least one stamp or reward", code="invalid_adjustment")
    svc.adjust(ctx.db, customer_id, stamps=body.stamps, rewards=body.rewards, note=body.note,
               employee_id=ctx.principal.employee_id)
    audit(ctx, "loyalty.adjusted", entity_type="customer", entity_id=customer_id,
          data={"stamps": body.stamps, "rewards": body.rewards, "note": body.note})
    ctx.db.commit()
    return _loyalty(ctx, customer_id) or LoyaltyOut()


@router.get("/loyalty/program", response_model=ProgramOut)
def get_program(ctx: Ctx = Depends(viewer)):
    p = svc.program(ctx.db)
    return ProgramOut.model_validate(p) if p else ProgramOut()


@router.put("/loyalty/program", response_model=ProgramOut)
def put_program(body: ProgramIn, ctx: Ctx = Depends(manage)):
    if body.reward_type == "free_item" and body.enabled and not body.reward_product_ids:
        raise AppError("Choose the products the free-item reward can be used on", code="reward_products_required")
    if body.reward_type in ("amount", "percent") and body.enabled and body.reward_value <= 0:
        raise AppError("Enter the reward's value", code="reward_value_required")
    if body.reward_type == "percent" and body.reward_value > 100:
        raise AppError("A percentage reward is at most 100%", code="reward_value_invalid")
    if body.reward_product_ids:
        found = set(ctx.db.scalars(select(Product.id).where(Product.id.in_(body.reward_product_ids))))
        if found != set(body.reward_product_ids):
            raise AppError("A reward product was not found", code="invalid_product")
    p = svc.program(ctx.db)
    if p is None:
        p = LoyaltyProgram(**body.model_dump())
        ctx.db.add(p)
        changes = {"created": True}
    else:
        changes = apply_patch(p, body.model_dump())
    audit(ctx, "loyalty.program_updated", data=changes)
    ctx.db.commit()
    return ProgramOut.model_validate(p)


# ======================= POS =======================
def _pos_out(ctx: Ctx, c: Customer) -> PosCustomerOut:
    pinned = ctx.db.scalars(select(CustomerNote.body).where(CustomerNote.customer_id == c.id,
                                                            CustomerNote.pinned.is_(True))
                            .order_by(CustomerNote.created_at.desc()).limit(5)).all()
    prog = svc.program(ctx.db)
    return PosCustomerOut(id=c.id, first_name=c.first_name, last_name=c.last_name, phone=c.phone, email=c.email,
                          visit_count=c.visit_count, last_visit_at=c.last_visit_at, dietary_tags=c.dietary_tags or [],
                          preferences=c.preferences, pinned_notes=list(pinned), loyalty=_loyalty(ctx, c.id),
                          reward_label=prog.reward_label if prog and prog.enabled else None)


@router.get("/pos/customers", response_model=list[PosCustomerOut])
def pos_search(q: str = Query(min_length=2, max_length=80), ctx: Ctx = Depends(POS_LOOKUP)):
    rows = ctx.db.scalars(select(Customer).where(Customer.is_active.is_(True), svc.search_filter(q))
                          .order_by(Customer.last_visit_at.desc().nulls_last()).limit(20)).all()
    return [_pos_out(ctx, c) for c in rows]


@router.get("/pos/customers/{customer_id}", response_model=PosCustomerOut)
def pos_customer(customer_id: uuid.UUID, ctx: Ctx = Depends(POS_LOOKUP)):
    return _pos_out(ctx, _customer(ctx, customer_id))


@router.post("/pos/customers", response_model=PosCustomerOut, status_code=201)
def pos_create(body: QuickCustomerIn, ctx: Ctx = Depends(POS_LOOKUP)):
    if not body.phone and not body.email:
        raise AppError("Enter a phone number or an email", code="contact_required")
    _unique_email(ctx, body.email)
    c = Customer(first_name=body.first_name, last_name=body.last_name, phone=body.phone, email=body.email,
                 source="pos", created_by_employee_id=ctx.principal.employee_id)
    svc.set_consent(c, body.marketing_opt_in, "pos")
    ctx.db.add(c)
    ctx.db.flush()
    audit(ctx, "customer.created", entity_type="customer", entity_id=c.id, data={"source": "pos"})
    ctx.db.commit()
    return _pos_out(ctx, c)


@router.post("/orders/{order_id}/customer", response_model=OrderOut)
def attach_customer(order_id: uuid.UUID, body: AttachIn, ctx: Ctx = Depends(POS_ORDER)):
    """Attach (or detach) a customer: their visit counts, and they earn a stamp when the order is paid."""
    ctx.principal.require(P.CUSTOMERS_VIEW)
    order = orders.load(ctx, order_id, for_update=True)
    if order.status == OrderStatus.VOIDED:
        raise Conflict("The order is voided", code="order_not_editable")
    previous = order.customer_id
    if body.customer_id is None:
        if order.loyalty_reward:
            raise Conflict("Remove the loyalty reward first", code="reward_applied")
        order.customer_id = None
    else:
        c = _customer(ctx, body.customer_id)
        if order.loyalty_reward and previous != c.id:
            raise Conflict("Remove the loyalty reward first", code="reward_applied")
        order.customer_id = c.id
        order.customer_name = order.customer_name or svc.name(c)[:120]
        order.customer_phone = order.customer_phone or c.phone
        order.customer_email = order.customer_email or c.email
    order.updated_at = utcnow()
    ctx.db.flush()
    for cid in {previous, order.customer_id} - {None}:
        svc.refresh_stats(ctx.db, cid)
    if order.customer_id:
        svc.payment_changed(ctx.db, order)  # already paid: the stamp is earned now
    audit(ctx, "order.customer_attached", entity_type="order", entity_id=order.id,
          data={"customer_id": str(order.customer_id) if order.customer_id else None})
    ctx.db.commit()
    ctx.db.refresh(order)
    return OrderOut.model_validate(order)


@router.post("/orders/{order_id}/loyalty/redeem", response_model=OrderOut)
def redeem_reward(order_id: uuid.UUID, ctx: Ctx = Depends(POS_ORDER)):
    order = orders.load_editable(ctx, order_id)
    svc.redeem(ctx.db, order, employee_id=ctx.principal.employee_id)
    orders.recalculate(ctx, order)
    audit(ctx, "loyalty.redeemed", entity_type="order", entity_id=order.id,
          data={"customer_id": str(order.customer_id), "amount_cents": order.discount_cents})
    ctx.db.commit()
    return OrderOut.model_validate(order)


@router.post("/orders/{order_id}/promo", response_model=OrderOut)
def apply_promo(order_id: uuid.UUID, body: PromoApplyIn, ctx: Ctx = Depends(POS_ORDER)):
    """A promo code at the counter (codes that include the "pos" channel)."""
    from app.modules.online import promos

    order = orders.load_editable(ctx, order_id)
    if order.discount_type is not None:
        raise Conflict("The order already has a discount; remove it first", code="discount_exists")
    p = promos.find(ctx.db, body.code, location_id=order.location_id, channel="pos",
                    subtotal_cents=order.subtotal_cents, email=order.customer_email, customer_id=order.customer_id,
                    lock=True)
    promos.apply(order, p)
    orders.recalculate(ctx, order)
    promos.redeem(ctx.db, p, order)
    audit(ctx, "order.promo_applied", entity_type="order", entity_id=order.id,
          data={"code": p.code, "amount_cents": order.discount_cents})
    ctx.db.commit()
    return OrderOut.model_validate(order)
