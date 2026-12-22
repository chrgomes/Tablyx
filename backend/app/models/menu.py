import uuid

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, Timestamps, TenantScoped, UUIDPk, fk, pk_fk, str_enum
from app.models.enums import SalesClass


class Menu(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "menus"
    restaurant_id: Mapped[uuid.UUID] = fk("restaurants.id", ondelete="CASCADE")
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    location_links: Mapped[list["MenuLocation"]] = relationship(cascade="all, delete-orphan", lazy="selectin")
    categories: Mapped[list["MenuCategory"]] = relationship(
        back_populates="menu", cascade="all, delete-orphan", order_by="MenuCategory.sort_order"
    )

    @property
    def location_ids(self) -> list[uuid.UUID]:
        return [link.location_id for link in self.location_links]


class MenuLocation(TenantScoped, Base):
    """A menu is offered only at the locations linked here."""

    __tablename__ = "menu_locations"
    menu_id: Mapped[uuid.UUID] = pk_fk("menus.id")
    location_id: Mapped[uuid.UUID] = pk_fk("locations.id")


class MenuCategory(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "menu_categories"
    menu_id: Mapped[uuid.UUID] = fk("menus.id", ondelete="CASCADE")
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    color: Mapped[str | None] = mapped_column(String(9))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Reporting class for the products in this category (Phase 7); a product can override it.
    sales_class: Mapped[SalesClass] = mapped_column(str_enum(SalesClass), default=SalesClass.FOOD,
                                                    server_default="food")

    menu: Mapped[Menu] = relationship(back_populates="categories")
    product_links: Mapped[list["CategoryProduct"]] = relationship(
        cascade="all, delete-orphan", order_by="CategoryProduct.sort_order", lazy="selectin"
    )


class CategoryProduct(TenantScoped, Base):
    """Products are defined once and placed in any number of categories/menus."""

    __tablename__ = "category_products"
    category_id: Mapped[uuid.UUID] = pk_fk("menu_categories.id")
    product_id: Mapped[uuid.UUID] = pk_fk("products.id")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class Product(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("base_price_cents >= 0", name="price_nonneg"),
        UniqueConstraint("tenant_id", "sku"),
    )
    restaurant_id: Mapped[uuid.UUID] = fk("restaurants.id", ondelete="CASCADE")
    tax_category_id: Mapped[uuid.UUID] = fk("tax_categories.id", ondelete="RESTRICT")
    name: Mapped[str] = mapped_column(String(160))
    short_name: Mapped[str | None] = mapped_column(String(40))  # for POS buttons / kitchen tickets
    description: Mapped[str | None] = mapped_column(Text)
    sku: Mapped[str | None] = mapped_column(String(60))
    base_price_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    image_url: Mapped[str | None] = mapped_column(String(500))
    color: Mapped[str | None] = mapped_column(String(9))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_quick_access: Mapped[bool] = mapped_column(Boolean, default=False)
    allergens: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list, server_default=text("'{}'"))
    dietary_tags: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list, server_default=text("'{}'"))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    sales_class: Mapped[SalesClass | None] = mapped_column(str_enum(SalesClass))  # None = from its category

    variants: Mapped[list["ProductVariant"]] = relationship(
        cascade="all, delete-orphan", order_by="ProductVariant.sort_order", lazy="selectin"
    )
    modifier_group_links: Mapped[list["ProductModifierGroup"]] = relationship(
        cascade="all, delete-orphan", order_by="ProductModifierGroup.sort_order", lazy="selectin"
    )
    location_overrides: Mapped[list["ProductLocationOverride"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def modifier_group_ids(self) -> list[uuid.UUID]:
        return [link.modifier_group_id for link in self.modifier_group_links]


class ProductVariant(UUIDPk, Timestamps, TenantScoped, Base):
    """Sizes / variations. When a product has variants, one must be chosen and its price is used."""

    __tablename__ = "product_variants"
    __table_args__ = (CheckConstraint("price_cents >= 0", name="price_nonneg"),)
    product_id: Mapped[uuid.UUID] = fk("products.id", ondelete="CASCADE")
    name: Mapped[str] = mapped_column(String(80))
    price_cents: Mapped[int] = mapped_column(BigInteger)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class ProductLocationOverride(TenantScoped, Base):
    """Location-specific availability and price."""

    __tablename__ = "product_location_overrides"
    __table_args__ = (CheckConstraint("price_cents IS NULL OR price_cents >= 0", name="price_nonneg"),)
    product_id: Mapped[uuid.UUID] = pk_fk("products.id")
    location_id: Mapped[uuid.UUID] = pk_fk("locations.id")
    price_cents: Mapped[int | None] = mapped_column(BigInteger)  # applies to products without variants
    is_available: Mapped[bool] = mapped_column(Boolean, default=True)


class ModifierGroup(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "modifier_groups"
    __table_args__ = (
        CheckConstraint("min_select >= 0", name="min_nonneg"),
        CheckConstraint("max_select IS NULL OR max_select >= GREATEST(min_select, 1)", name="max_ge_min"),
    )
    restaurant_id: Mapped[uuid.UUID] = fk("restaurants.id", ondelete="CASCADE")
    name: Mapped[str] = mapped_column(String(120))
    display_name: Mapped[str | None] = mapped_column(String(120))  # customer/staff facing prompt
    min_select: Mapped[int] = mapped_column(Integer, default=0)
    max_select: Mapped[int | None] = mapped_column(Integer, default=1)  # NULL = unlimited
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    modifiers: Mapped[list["Modifier"]] = relationship(
        cascade="all, delete-orphan", order_by="Modifier.sort_order", lazy="selectin"
    )


class Modifier(UUIDPk, Timestamps, TenantScoped, Base):
    __tablename__ = "modifiers"
    group_id: Mapped[uuid.UUID] = fk("modifier_groups.id", ondelete="CASCADE")
    name: Mapped[str] = mapped_column(String(120))
    price_delta_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    # Meal deals (combos): choosing this modifier means making this product. The kitchen, cup labels and stock see
    # the product; the deal is billed as one line.
    product_id: Mapped[uuid.UUID | None] = fk("products.id", nullable=True, ondelete="SET NULL", index=False)


class ProductModifierGroup(TenantScoped, Base):
    __tablename__ = "product_modifier_groups"
    product_id: Mapped[uuid.UUID] = pk_fk("products.id")
    modifier_group_id: Mapped[uuid.UUID] = pk_fk("modifier_groups.id")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
