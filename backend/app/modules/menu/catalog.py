"""What a location sells, at what price. Used for the POS menu payload *and* for validating
order lines, so the terminal and the server can never disagree on availability or price."""
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CategoryProduct, Menu, MenuCategory, MenuLocation, ModifierGroup, Product, ProductVariant


@dataclass
class Priced:
    product: Product
    price_cents: int  # effective price when the product has no variants
    variants: list[ProductVariant]


def offered_product_ids(db: Session, location_id: uuid.UUID) -> set[uuid.UUID]:
    q = (select(CategoryProduct.product_id)
         .join(MenuCategory, MenuCategory.id == CategoryProduct.category_id)
         .join(Menu, Menu.id == MenuCategory.menu_id)
         .join(MenuLocation, MenuLocation.menu_id == Menu.id)
         .where(MenuLocation.location_id == location_id, Menu.is_active.is_(True), MenuCategory.is_active.is_(True)))
    return set(db.scalars(q))


def price_for_location(product: Product, location_id: uuid.UUID) -> Priced | None:
    """None if the product is inactive or unavailable at the location."""
    if not product.is_active:
        return None
    override = next((o for o in product.location_overrides if o.location_id == location_id), None)
    if override is not None and not override.is_available:
        return None
    price = product.base_price_cents
    if override is not None and override.price_cents is not None:
        price = override.price_cents
    return Priced(product=product, price_cents=price, variants=[v for v in product.variants if v.is_active])


def location_menu(db: Session, location_id: uuid.UUID) -> dict:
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
        priced = price_for_location(p, location_id)
        if priced is None:
            continue
        available.add(p.id)
        group_ids.extend(p.modifier_group_ids)
        products_out.append({
            "id": p.id, "name": p.name, "short_name": p.short_name, "description": p.description, "sku": p.sku,
            "price_cents": priced.price_cents, "image_url": p.image_url, "color": p.color,
            "is_quick_access": p.is_quick_access, "allergens": p.allergens, "dietary_tags": p.dietary_tags,
            "tax_category_id": p.tax_category_id,
            "variants": [{"id": v.id, "name": v.name, "price_cents": v.price_cents, "is_default": v.is_default}
                         for v in priced.variants],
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
