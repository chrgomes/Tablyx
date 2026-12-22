"""What a location sells, at what price. Used for the POS menu payload *and* for validating
order lines, so the terminal and the server can never disagree on availability or price."""
import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CategoryProduct, Menu, MenuCategory, MenuLocation, ModifierGroup, Product, ProductVariant


@dataclass
class Priced:
    product: Product
    price_cents: int  # effective price when the product has no variants
    variants: list[ProductVariant]
    variant_prices: dict[uuid.UUID, int] = field(default_factory=dict)  # sizes priced differently (a truck stop)

    def variant_price(self, v: ProductVariant) -> int:
        return self.variant_prices.get(v.id, v.price_cents)


Prices = dict[tuple[uuid.UUID, uuid.UUID | None], int]  # (product, size or None) -> price at a truck stop


@dataclass
class Selling:
    """What the location sells right now (or at the stop orders are taken for): the products offered, and the
    stop's prices, if any."""
    offered: set[uuid.UUID]
    prices: Prices
    stop_id: uuid.UUID | None = None


def _stop(db: Session, location_id: uuid.UUID, ahead: bool, stop_id: uuid.UUID | None = None):  # noqa: ANN202
    from app.modules.stops import service as stops  # truck stops (quick service part 2)

    return stops.selling_stop(db, location_id, ahead=ahead, stop_id=stop_id)


def _event_menu(db: Session, stop) -> uuid.UUID | None:  # noqa: ANN001
    from app.modules.stops.service import event_menu

    return event_menu(db, stop)


def selling(db: Session, location_id: uuid.UUID, *, ahead: bool = False, stop_id: uuid.UUID | None = None,
            events: bool = True) -> Selling:
    """The products and prices for a new order: the current truck stop's, or (``ahead``, online) the stop the order
    is for. ``events=False``: always the usual menus and prices, e.g. catering on another day."""
    from app.modules.stops.service import prices_at

    stop = _stop(db, location_id, ahead, stop_id) if events else None
    return Selling(offered=_offered(db, location_id, stop, events), prices=prices_at(db, stop),
                   stop_id=stop.id if stop else None)


def offered_product_ids(db: Session, location_id: uuid.UUID, *, ahead: bool = False,
                        events: bool = True) -> set[uuid.UUID]:
    """Products on the location's menus, or on the event menu of its current truck stop (``ahead``: of the stop
    online orders are taken for; ``events=False``: always the usual menus, e.g. for catering on another day)."""
    return _offered(db, location_id, _stop(db, location_id, ahead) if events else None, events)


def _offered(db: Session, location_id: uuid.UUID, stop, events: bool) -> set[uuid.UUID]:  # noqa: ANN001
    q = (select(CategoryProduct.product_id)
         .join(MenuCategory, MenuCategory.id == CategoryProduct.category_id)
         .join(Menu, Menu.id == MenuCategory.menu_id)
         .where(Menu.is_active.is_(True), MenuCategory.is_active.is_(True)))
    event = _event_menu(db, stop) if events else None
    if event is not None:
        q = q.where(Menu.id == event)
    else:
        q = q.join(MenuLocation, MenuLocation.menu_id == Menu.id).where(MenuLocation.location_id == location_id)
    return set(db.scalars(q))


def price_for_location(product: Product, location_id: uuid.UUID, prices: Prices | None = None) -> Priced | None:
    """None if the product is inactive or unavailable at the location. ``prices``: a truck stop's prices."""
    if not product.is_active:
        return None
    override = next((o for o in product.location_overrides if o.location_id == location_id), None)
    if override is not None and not override.is_available:
        return None
    price = product.base_price_cents
    if override is not None and override.price_cents is not None:
        price = override.price_cents
    prices = prices or {}
    price = prices.get((product.id, None), price)
    variants = [v for v in product.variants if v.is_active]
    return Priced(product=product, price_cents=price, variants=variants,
                  variant_prices={v.id: prices[(product.id, v.id)] for v in variants if (product.id, v.id) in prices})


def location_menu(db: Session, location_id: uuid.UUID, *, ahead: bool = False,
                  stop_id: uuid.UUID | None = None) -> dict:
    """The menu to sell from: a truck stop's event menu replaces the usual ones, and its prices apply."""
    from app.modules.stops.service import prices_at

    stop = _stop(db, location_id, ahead, stop_id)
    prices = prices_at(db, stop)
    event = _event_menu(db, stop)
    if event is not None:  # a truck stop's event menu replaces the usual ones
        menus = db.scalars(select(Menu).where(Menu.id == event)).all()
    else:
        menus = db.scalars(
            select(Menu).join(MenuLocation, MenuLocation.menu_id == Menu.id)
            .where(MenuLocation.location_id == location_id, Menu.is_active.is_(True))
            .order_by(Menu.sort_order, Menu.name)).all()
    product_ids: set[uuid.UUID] = set()
    menus_out = []
    for m in menus:
        cats = []
        for c in m.categories:
            if not c.is_active:
                continue
            ids = [link.product_id for link in c.product_links]
            product_ids.update(ids)
            cats.append({"id": c.id, "name": c.name, "color": c.color, "product_ids": ids})
        menus_out.append({"id": m.id, "name": m.name, "categories": cats})

    products_out, group_ids = [], []
    available: set[uuid.UUID] = set()
    for p in db.scalars(select(Product).where(Product.id.in_(product_ids)).order_by(Product.sort_order, Product.name)):
        priced = price_for_location(p, location_id, prices)
        if priced is None:
            continue
        available.add(p.id)
        group_ids.extend(p.modifier_group_ids)
        products_out.append({
            "id": p.id, "name": p.name, "short_name": p.short_name, "description": p.description, "sku": p.sku,
            "price_cents": priced.price_cents, "image_url": p.image_url, "color": p.color,
            "is_quick_access": p.is_quick_access, "allergens": p.allergens, "dietary_tags": p.dietary_tags,
            "tax_category_id": p.tax_category_id,
            "variants": [{"id": v.id, "name": v.name, "price_cents": priced.variant_price(v),
                          "is_default": v.is_default} for v in priced.variants],
            "modifier_group_ids": p.modifier_group_ids,
        })
    for m in menus_out:
        for c in m["categories"]:
            c["product_ids"] = [pid for pid in c["product_ids"] if pid in available]

    groups = db.scalars(select(ModifierGroup).where(ModifierGroup.id.in_(set(group_ids)),
                                                    ModifierGroup.is_active.is_(True))).all()
    groups_out = [{
        "id": g.id, "name": g.name, "display_name": g.display_name, "min_select": g.min_select,
        "max_select": g.max_select,
        "modifiers": [{"id": mo.id, "name": mo.name, "price_delta_cents": mo.price_delta_cents,
                       "is_default": mo.is_default} for mo in g.modifiers if mo.is_active],
    } for g in groups]
    return {"menus": menus_out, "products": products_out, "modifier_groups": groups_out}
