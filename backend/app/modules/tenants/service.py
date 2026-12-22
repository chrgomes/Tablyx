"""Tenant onboarding: creates the company, its first restaurant and location, system roles,
tax categories and default provincial taxes, and the owner account, in one transaction."""
import re
import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import set_tenant
from app.core.permissions import SYSTEM_ROLE_DEPARTMENTS, SYSTEM_ROLES
from app.core.security import hash_password
from app.models import Employee, Location, Restaurant, Role, TaxCategory, Tenant
from app.models.tenancy import BUSINESS_TYPE_DEFAULTS
from app.modules.locations.service import seed_location_taxes
from app.modules.locations.tax_defaults import DEFAULT_TAX_CATEGORIES


def slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "restaurant"
    return f"{base}-{secrets.token_hex(3)}"


def create_tenant(db: Session, data, plan_code: str | None = None) -> tuple[Tenant, Employee]:  # noqa: ANN001
    tenant_id = uuid.uuid4()
    set_tenant(db, tenant_id)
    business_type = getattr(data, "business_type", None) or "restaurant"
    # A food cart or stand starts on Solo unless an invite chose the plan.
    plan_code = plan_code or ("solo" if business_type == "food_cart" else get_settings().signup_plan)
    tenant = Tenant(id=tenant_id, name=data.company_name, slug=slugify(data.company_name), timezone=data.timezone,
                    plan_code=plan_code)
    db.add(tenant)
    db.flush()
    from app.modules.platform import billing

    billing.start_trial(db, tenant)  # Phase 8b: every new tenant starts a 14-day trial

    for code, (name, desc) in DEFAULT_TAX_CATEGORIES.items():
        db.add(TaxCategory(code=code, name=name, description=desc))
    roles = {}
    for name, (perms, all_locations) in SYSTEM_ROLES.items():
        roles[name] = Role(name=name, permissions=list(perms), all_locations=all_locations, is_system=True,
                           department=SYSTEM_ROLE_DEPARTMENTS.get(name))
        db.add(roles[name])
    restaurant = Restaurant(name=data.restaurant_name, legal_name=data.company_name)
    db.add(restaurant)
    db.flush()

    location = Location(
        restaurant_id=restaurant.id, name=data.location_name, province=data.province, city=data.city,
        address_line1=data.address_line1, postal_code=data.postal_code, timezone=data.timezone,
        business_type=business_type, **BUSINESS_TYPE_DEFAULTS[business_type],
    )
    db.add(location)
    db.flush()
    seed_location_taxes(db, location)

    owner = Employee(
        role_id=roles["Owner"].id, first_name=data.owner_first_name, last_name=data.owner_last_name,
        email=data.email.lower(), password_hash=hash_password(data.password),
    )
    db.add(owner)
    db.flush()
    return tenant, owner


def tax_category_ids(db: Session) -> dict[str, uuid.UUID]:
    return {c.code: c.id for c in db.scalars(select(TaxCategory))}
