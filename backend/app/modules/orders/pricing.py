"""Order totals: pure functions over integer cents.

Rules (Canadian practice, tax-exclusive menu prices):
* line total = (unit price + per-unit modifier deltas) x quantity
* an order-level discount is allocated across tax categories in proportion to their subtotal
  (largest-remainder, so allocations sum exactly to the discount) and reduces the taxable base
* a delivery fee follows the tax status of the food it delivers: it is allocated across tax categories in
  proportion to their (discounted) subtotal and added to their taxable base (to be confirmed by the
  restaurant's accountant, like the seeded tax rates)
* each tax rate is applied once to its aggregated taxable base and rounded half-up to the cent
"""
import uuid
from collections import defaultdict
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.models.enums import DiscountType


@dataclass(frozen=True)
class Line:
    tax_category_id: uuid.UUID
    total_cents: int


@dataclass(frozen=True)
class Rate:
    id: uuid.UUID
    name: str
    rate_percent: Decimal
    category_ids: frozenset[uuid.UUID]


@dataclass(frozen=True)
class TaxLine:
    rate: Rate
    taxable_cents: int
    amount_cents: int


@dataclass(frozen=True)
class Totals:
    subtotal_cents: int
    discount_cents: int
    fee_cents: int
    tax_cents: int
    total_cents: int
    taxes: list[TaxLine]


def round_cents(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def line_total(unit_cents: int, modifiers_cents: int, quantity: int) -> int:
    return max(unit_cents + modifiers_cents, 0) * quantity


def discount_amount(subtotal: int, dtype: DiscountType | None, value: Decimal | None) -> int:
    if not dtype or value is None or subtotal <= 0:
        return 0
    if dtype == DiscountType.PERCENT:
        amount = round_cents(Decimal(subtotal) * Decimal(value) / Decimal(100))
    else:
        amount = int(value)
    return max(0, min(amount, subtotal))


def allocate(total: int, weights: dict[uuid.UUID, int]) -> dict[uuid.UUID, int]:
    """Split `total` across keys proportionally to weights; parts sum exactly to `total`."""
    wsum = sum(weights.values())
    if total == 0 or wsum == 0:
        return {k: 0 for k in weights}
    raw = {k: Decimal(total) * w / wsum for k, w in weights.items()}
    parts = {k: int(v) for k, v in raw.items()}
    remainder = total - sum(parts.values())
    for k in sorted(raw, key=lambda k: (raw[k] - parts[k], str(k)), reverse=True)[:remainder]:
        parts[k] += 1
    return parts


def compute(lines: list[Line], rates: list[Rate], dtype: DiscountType | None = None,
            dvalue: Decimal | None = None, fee_cents: int = 0) -> Totals:
    by_cat: dict[uuid.UUID, int] = defaultdict(int)
    for ln in lines:
        by_cat[ln.tax_category_id] += ln.total_cents
    subtotal = sum(by_cat.values())
    discount = discount_amount(subtotal, dtype, dvalue)
    alloc = allocate(discount, dict(by_cat))
    net = {cat: amount - alloc[cat] for cat, amount in by_cat.items()}
    fee = max(fee_cents, 0)
    fees = allocate(fee, net)
    taxes = []
    for r in rates:
        base = sum(net[cat] + fees[cat] for cat in net if cat in r.category_ids)
        if base <= 0:
            continue
        taxes.append(TaxLine(rate=r, taxable_cents=base, amount_cents=round_cents(Decimal(base) * r.rate_percent / 100)))
    tax = sum(t.amount_cents for t in taxes)
    return Totals(subtotal_cents=subtotal, discount_cents=discount, fee_cents=fee, tax_cents=tax,
                  total_cents=subtotal - discount + fee + tax, taxes=taxes)
