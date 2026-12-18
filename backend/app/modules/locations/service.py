from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Location, TaxCategory, TaxRate, TaxRateCategory
from app.modules.locations.tax_defaults import PROVINCE_TAXES


def seed_location_taxes(db: Session, location: Location) -> list[TaxRate]:
    cats = {c.code: c.id for c in db.scalars(select(TaxCategory))}
    rates = []
    for i, (name, pct, applies_to) in enumerate(PROVINCE_TAXES.get(location.province, [])):
        rate = TaxRate(location_id=location.id, name=name, rate_percent=pct, sort_order=i, needs_review=True)
        rate.categories = [TaxRateCategory(tax_category_id=cats[c]) for c in applies_to if c in cats]
        db.add(rate)
        rates.append(rate)
    db.flush()
    return rates
