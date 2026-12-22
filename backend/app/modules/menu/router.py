import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from app.core.audit import audit
from app.core.deps import Ctx, get_ctx, require
from app.core.errors import AppError, Conflict
from app.core.permissions import P
from app.models import (
    CategoryProduct, Location, Menu, MenuCategory, MenuLocation, Modifier, ModifierGroup, Product,
    ProductLocationOverride, ProductModifierGroup, ProductVariant, Restaurant, TaxCategory,
)
from app.modules.common import apply_patch, get_or_404, sync_links
from app.modules.menu.schemas import (
    CategoryIn, CategoryOut, CategoryPatch, MenuIn, MenuOut, MenuPatch, ModifierGroupIn, ModifierGroupOut,
    ModifierGroupPatch, ModifierIn, ProductIn, ProductOut, ProductPatch, VariantIn,
)

router = APIRouter(tags=["menu"])
MENU = require(P.MENU_MANAGE)


# ---------- helpers ----------
def _sync_children(collection: list, incoming: list, factory, what: str) -> None:  # noqa: ANN001
    """Upsert nested rows by id (update listed, create new, remove missing); keeps list order."""
    existing = {c.id: c for c in collection}
    keep = []
    for i, item in enumerate(incoming):
        fields = item.model_dump(exclude={"id"})
        if item.id is not None:
            child = existing.get(item.id)
            if child is None:
                raise AppError(f"{what} {item.id} does not belong to this record", code="invalid_reference")
            apply_patch(child, fields)
        else:
            child = factory(**fields)
        child.sort_order = i
        keep.append(child)
    collection[:] = keep


def _category_out(c: MenuCategory) -> CategoryOut:
    return CategoryOut.model_validate({
        **{k: getattr(c, k) for k in ("id", "created_at", "updated_at", "menu_id", "name", "description", "color",
                                      "sort_order", "is_active", "sales_class")},
        "product_ids": [link.product_id for link in c.product_links]})


def _menu_out(m: Menu, with_categories: bool = True) -> MenuOut:
    return MenuOut.model_validate({
        **{k: getattr(m, k) for k in ("id", "created_at", "updated_at", "restaurant_id", "name", "description",
                                      "is_active", "sort_order", "location_ids")},
        "categories": [_category_out(c) for c in m.categories] if with_categories else []})


def _check_locations(ctx: Ctx, ids: list[uuid.UUID]) -> None:
    for lid in ids:
        get_or_404(ctx.db, Location, lid, "Location")


def _check_products(ctx: Ctx, ids: list[uuid.UUID]) -> None:
    for pid in ids:
        get_or_404(ctx.db, Product, pid, "Product")


def _set_category_products(c: MenuCategory, ids: list[uuid.UUID]) -> None:
    sync_links(c.product_links, ids, "product_id", lambda pid: CategoryProduct(product_id=pid), order_attr="sort_order")


def _product_category_ids(ctx: Ctx, product_id: uuid.UUID) -> list[uuid.UUID]:
    return list(ctx.db.scalars(select(CategoryProduct.category_id).where(CategoryProduct.product_id == product_id)))


def _product_out(ctx: Ctx, p: Product) -> ProductOut:
    out = ProductOut.model_validate(p)
    return out.model_copy(update={"category_ids": _product_category_ids(ctx, p.id)})


# ---------- menus ----------
@router.get("/menus", response_model=list[MenuOut])
def list_menus(restaurant_id: uuid.UUID | None = None, ctx: Ctx = Depends(get_ctx)):
    q = select(Menu).order_by(Menu.sort_order, Menu.name)
    if restaurant_id:
        q = q.where(Menu.restaurant_id == restaurant_id)
    return [_menu_out(m) for m in ctx.db.scalars(q)]


@router.post("/menus", response_model=MenuOut, status_code=201)
def create_menu(body: MenuIn, ctx: Ctx = Depends(MENU)):
    get_or_404(ctx.db, Restaurant, body.restaurant_id, "Restaurant")
    _check_locations(ctx, body.location_ids)
    m = Menu(**body.model_dump(exclude={"location_ids"}))
    m.location_links = [MenuLocation(location_id=lid) for lid in dict.fromkeys(body.location_ids)]
    ctx.db.add(m)
    ctx.db.flush()
    audit(ctx, "menu.created", entity_type="menu", entity_id=m.id, data={"name": m.name})
    ctx.db.commit()
    return _menu_out(m)


@router.get("/menus/{menu_id}", response_model=MenuOut)
def get_menu(menu_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    return _menu_out(get_or_404(ctx.db, Menu, menu_id, "Menu"))


@router.patch("/menus/{menu_id}", response_model=MenuOut)
def patch_menu(menu_id: uuid.UUID, body: MenuPatch, ctx: Ctx = Depends(MENU)):
    m = get_or_404(ctx.db, Menu, menu_id, "Menu")
    data = body.model_dump(exclude_unset=True)
    loc_ids = data.pop("location_ids", None)
    changes = apply_patch(m, {k: v for k, v in data.items() if v is not None or k == "description"})
    if loc_ids is not None:
        _check_locations(ctx, loc_ids)
        sync_links(m.location_links, loc_ids, "location_id", lambda lid: MenuLocation(location_id=lid))
        changes["location_ids"] = [str(x) for x in loc_ids]
    audit(ctx, "menu.updated", entity_type="menu", entity_id=m.id, data=changes)
    ctx.db.commit()
    return _menu_out(m)


@router.delete("/menus/{menu_id}", status_code=204)
def delete_menu(menu_id: uuid.UUID, ctx: Ctx = Depends(MENU)):
    m = get_or_404(ctx.db, Menu, menu_id, "Menu")
    audit(ctx, "menu.deleted", entity_type="menu", entity_id=m.id, data={"name": m.name})
    ctx.db.delete(m)
    ctx.db.commit()


# ---------- categories ----------
@router.post("/menus/{menu_id}/categories", response_model=CategoryOut, status_code=201)
def create_category(menu_id: uuid.UUID, body: CategoryIn, ctx: Ctx = Depends(MENU)):
    get_or_404(ctx.db, Menu, menu_id, "Menu")
    _check_products(ctx, body.product_ids)
    c = MenuCategory(menu_id=menu_id, **body.model_dump(exclude={"product_ids"}))
    _set_category_products(c, body.product_ids)
    ctx.db.add(c)
    ctx.db.flush()
    audit(ctx, "menu_category.created", entity_type="menu_category", entity_id=c.id, data={"name": c.name})
    ctx.db.commit()
    return _category_out(c)


@router.patch("/categories/{category_id}", response_model=CategoryOut)
def patch_category(category_id: uuid.UUID, body: CategoryPatch, ctx: Ctx = Depends(MENU)):
    c = get_or_404(ctx.db, MenuCategory, category_id, "Category")
    data = body.model_dump(exclude_unset=True)
    product_ids = data.pop("product_ids", None)
    changes = apply_patch(c, {k: v for k, v in data.items() if v is not None or k in ("description", "color")})
    if product_ids is not None:
        _check_products(ctx, product_ids)
        _set_category_products(c, product_ids)
        changes["product_ids"] = [str(x) for x in product_ids]
    audit(ctx, "menu_category.updated", entity_type="menu_category", entity_id=c.id, data=changes)
    ctx.db.commit()
    return _category_out(c)


@router.delete("/categories/{category_id}", status_code=204)
def delete_category(category_id: uuid.UUID, ctx: Ctx = Depends(MENU)):
    c = get_or_404(ctx.db, MenuCategory, category_id, "Category")
    audit(ctx, "menu_category.deleted", entity_type="menu_category", entity_id=c.id, data={"name": c.name})
    ctx.db.delete(c)
    ctx.db.commit()


# ---------- products ----------
def _apply_product_relations(ctx: Ctx, p: Product, data: dict) -> None:
    if data.get("tax_category_id"):
        get_or_404(ctx.db, TaxCategory, data["tax_category_id"], "Tax category")
    if data.get("variants") is not None:
        _sync_children(p.variants, [VariantIn.model_validate(v) for v in data["variants"]], ProductVariant, "Variant")
    if data.get("modifier_group_ids") is not None:
        for gid in data["modifier_group_ids"]:
            g = get_or_404(ctx.db, ModifierGroup, gid, "Modifier group")
            if g.restaurant_id != p.restaurant_id:
                raise AppError("Modifier group belongs to another restaurant", code="invalid_reference")
        sync_links(p.modifier_group_links, data["modifier_group_ids"], "modifier_group_id",
                   lambda gid: ProductModifierGroup(modifier_group_id=gid), order_attr="sort_order")
    if data.get("location_overrides") is not None:
        wanted = {o["location_id"]: o for o in data["location_overrides"]}
        _check_locations(ctx, list(wanted))
        sync_links(p.location_overrides, list(wanted), "location_id",
                   lambda lid: ProductLocationOverride(location_id=lid))
        for o in p.location_overrides:
            o.price_cents = wanted[o.location_id].get("price_cents")
            o.is_available = wanted[o.location_id].get("is_available", True)


def _apply_product_categories(ctx: Ctx, p: Product, category_ids: list[uuid.UUID]) -> None:
    current = set(_product_category_ids(ctx, p.id))
    wanted = list(dict.fromkeys(category_ids))
    for cid in wanted:
        get_or_404(ctx.db, MenuCategory, cid, "Category")
    for cid in current - set(wanted):
        ctx.db.delete(ctx.db.get(CategoryProduct, (cid, p.id)))
    for cid in wanted:
        if cid not in current:
            ctx.db.add(CategoryProduct(category_id=cid, product_id=p.id, sort_order=1000))


@router.get("/products", response_model=list[ProductOut])
def list_products(restaurant_id: uuid.UUID | None = None, q: str | None = None, include_inactive: bool = True,
                  ctx: Ctx = Depends(get_ctx)):
    stmt = select(Product).order_by(Product.sort_order, Product.name)
    if restaurant_id:
        stmt = stmt.where(Product.restaurant_id == restaurant_id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Product.name.ilike(like), Product.sku.ilike(like), Product.short_name.ilike(like)))
    if not include_inactive:
        stmt = stmt.where(Product.is_active.is_(True))
    products = ctx.db.scalars(stmt).all()
    links: dict[uuid.UUID, list[uuid.UUID]] = {}
    for cat_id, prod_id in ctx.db.execute(select(CategoryProduct.category_id, CategoryProduct.product_id)):
        links.setdefault(prod_id, []).append(cat_id)
    return [ProductOut.model_validate(p).model_copy(update={"category_ids": links.get(p.id, [])}) for p in products]


@router.post("/products", response_model=ProductOut, status_code=201)
def create_product(body: ProductIn, ctx: Ctx = Depends(MENU)):
    get_or_404(ctx.db, Restaurant, body.restaurant_id, "Restaurant")
    data = body.model_dump()
    p = Product(**{k: v for k, v in data.items()
                   if k not in ("variants", "modifier_group_ids", "location_overrides", "category_ids")})
    _apply_product_relations(ctx, p, data)
    ctx.db.add(p)
    try:
        ctx.db.flush()
    except IntegrityError:
        raise Conflict("A product with this SKU exists", code="duplicate") from None
    _apply_product_categories(ctx, p, body.category_ids)
    audit(ctx, "product.created", entity_type="product", entity_id=p.id,
          data={"name": p.name, "price_cents": p.base_price_cents})
    ctx.db.commit()
    return _product_out(ctx, p)


@router.get("/products/{product_id}", response_model=ProductOut)
def get_product(product_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    return _product_out(ctx, get_or_404(ctx.db, Product, product_id, "Product"))


@router.patch("/products/{product_id}", response_model=ProductOut)
def patch_product(product_id: uuid.UUID, body: ProductPatch, ctx: Ctx = Depends(MENU)):
    p = get_or_404(ctx.db, Product, product_id, "Product")
    data = body.model_dump(exclude_unset=True)
    nullable = {"short_name", "description", "sku", "image_url", "color", "sales_class"}
    scalars = {k: v for k, v in data.items()
               if k not in ("variants", "modifier_group_ids", "location_overrides", "category_ids")
               and (v is not None or k in nullable)}
    _apply_product_relations(ctx, p, data)
    changes = apply_patch(p, scalars)
    for rel in ("variants", "modifier_group_ids", "location_overrides"):
        if data.get(rel) is not None:
            changes[rel] = "updated"
    if data.get("category_ids") is not None:
        _apply_product_categories(ctx, p, data["category_ids"])
        changes["category_ids"] = [str(c) for c in data["category_ids"]]
    try:
        ctx.db.flush()
    except IntegrityError:
        raise Conflict("A product with this SKU exists", code="duplicate") from None
    audit(ctx, "product.updated", entity_type="product", entity_id=p.id, data=changes)
    ctx.db.commit()
    return _product_out(ctx, p)


@router.delete("/products/{product_id}", status_code=204)
def delete_product(product_id: uuid.UUID, ctx: Ctx = Depends(MENU)):
    """Hard delete. Past orders keep their own name/price snapshots."""
    p = get_or_404(ctx.db, Product, product_id, "Product")
    audit(ctx, "product.deleted", entity_type="product", entity_id=p.id, data={"name": p.name})
    ctx.db.delete(p)
    ctx.db.commit()


# ---------- modifier groups ----------
@router.get("/modifier-groups", response_model=list[ModifierGroupOut])
def list_modifier_groups(restaurant_id: uuid.UUID | None = None, ctx: Ctx = Depends(get_ctx)):
    q = select(ModifierGroup).order_by(ModifierGroup.name)
    if restaurant_id:
        q = q.where(ModifierGroup.restaurant_id == restaurant_id)
    return ctx.db.scalars(q).all()


def _check_deal_products(ctx: Ctx, restaurant_id: uuid.UUID, mods: list[ModifierIn]) -> None:
    """Meal deals: a choice can make a product of the same restaurant, which is not itself a deal."""
    for m in mods:
        if m.product_id is None:
            continue
        p = ctx.db.get(Product, m.product_id)
        if p is None or p.restaurant_id != restaurant_id:
            raise AppError(f"{m.name}: product not found", code="invalid_product")
        if ctx.db.scalar(select(Modifier.id).join(ProductModifierGroup, ProductModifierGroup.modifier_group_id
                                                  == Modifier.group_id).where(
                ProductModifierGroup.product_id == p.id, Modifier.product_id.is_not(None)).limit(1)):
            raise AppError(f"{m.name}: {p.name} is a meal deal itself", code="nested_deal")


@router.post("/modifier-groups", response_model=ModifierGroupOut, status_code=201)
def create_modifier_group(body: ModifierGroupIn, ctx: Ctx = Depends(MENU)):
    get_or_404(ctx.db, Restaurant, body.restaurant_id, "Restaurant")
    _check_deal_products(ctx, body.restaurant_id, body.modifiers)
    g = ModifierGroup(**body.model_dump(exclude={"modifiers"}))
    _sync_children(g.modifiers, body.modifiers, Modifier, "Modifier")
    ctx.db.add(g)
    ctx.db.flush()
    audit(ctx, "modifier_group.created", entity_type="modifier_group", entity_id=g.id, data={"name": g.name})
    ctx.db.commit()
    return g


@router.get("/modifier-groups/{group_id}", response_model=ModifierGroupOut)
def get_modifier_group(group_id: uuid.UUID, ctx: Ctx = Depends(get_ctx)):
    return get_or_404(ctx.db, ModifierGroup, group_id, "Modifier group")


@router.patch("/modifier-groups/{group_id}", response_model=ModifierGroupOut)
def patch_modifier_group(group_id: uuid.UUID, body: ModifierGroupPatch, ctx: Ctx = Depends(MENU)):
    g = get_or_404(ctx.db, ModifierGroup, group_id, "Modifier group")
    data = body.model_dump(exclude_unset=True)
    mods = data.pop("modifiers", None)
    if data.pop("unlimited", None):
        data["max_select"] = None
        g.max_select = None
    changes = apply_patch(g, {k: v for k, v in data.items() if v is not None or k == "display_name"})
    if g.max_select is not None and g.max_select < max(g.min_select, 1):
        raise AppError("max_select must be >= min_select", code="validation_error")
    if mods is not None:
        mods = [ModifierIn.model_validate(m) for m in mods]
        _check_deal_products(ctx, g.restaurant_id, mods)
        _sync_children(g.modifiers, mods, Modifier, "Modifier")
        changes["modifiers"] = "updated"
    audit(ctx, "modifier_group.updated", entity_type="modifier_group", entity_id=g.id, data=changes)
    ctx.db.commit()
    return g


@router.delete("/modifier-groups/{group_id}", status_code=204)
def delete_modifier_group(group_id: uuid.UUID, ctx: Ctx = Depends(MENU)):
    g = get_or_404(ctx.db, ModifierGroup, group_id, "Modifier group")
    audit(ctx, "modifier_group.deleted", entity_type="modifier_group", entity_id=g.id, data={"name": g.name})
    ctx.db.delete(g)
    ctx.db.commit()
