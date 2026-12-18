import uuid
from decimal import Decimal

from app.models.enums import DiscountType
from app.modules.orders.pricing import Line, Rate, allocate, compute, line_total

FOOD, ALC = uuid.uuid4(), uuid.uuid4()


def rate(name, pct, *cats):
    return Rate(uuid.uuid4(), name, Decimal(pct), frozenset(cats))


def test_line_total_includes_modifiers_per_unit():
    assert line_total(1250, 400, 3) == 4950


def test_ontario_hst_rounds_half_up():
    t = compute([Line(FOOD, 1250)], [rate("HST", "13", FOOD, ALC)])
    assert (t.subtotal_cents, t.tax_cents, t.total_cents) == (1250, 163, 1413)  # 162.5 -> 163


def test_quebec_gst_and_qst_are_separate_lines():
    t = compute([Line(FOOD, 2000)], [rate("GST", "5", FOOD), rate("QST", "9.975", FOOD)])
    assert [x.amount_cents for x in t.taxes] == [100, 200]  # 199.5 -> 200
    assert t.total_cents == 2300


def test_bc_pst_applies_to_alcohol_only():
    t = compute([Line(FOOD, 1000), Line(ALC, 800)],
                [rate("GST", "5", FOOD, ALC), rate("PST", "10", ALC)])
    assert {x.rate.name: x.amount_cents for x in t.taxes} == {"GST": 90, "PST": 80}


def test_exempt_category_has_no_tax():
    exempt = uuid.uuid4()
    t = compute([Line(exempt, 500)], [rate("HST", "13", FOOD)])
    assert t.tax_cents == 0 and t.taxes == []


def test_percent_discount_reduces_taxable_base_proportionally():
    t = compute([Line(FOOD, 1000), Line(ALC, 1000)], [rate("GST", "5", FOOD), rate("PST", "10", ALC)],
                DiscountType.PERCENT, Decimal("10"))
    assert t.discount_cents == 200
    assert {x.rate.name: x.taxable_cents for x in t.taxes} == {"GST": 900, "PST": 900}
    assert t.total_cents == 2000 - 200 + 45 + 90


def test_amount_discount_capped_at_subtotal_and_fully_comped_is_zero():
    t = compute([Line(FOOD, 700)], [rate("HST", "13", FOOD)], DiscountType.AMOUNT, Decimal("1000"))
    assert (t.discount_cents, t.tax_cents, t.total_cents) == (700, 0, 0)


def test_allocation_sums_exactly():
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    parts = allocate(100, {a: 1, b: 1, c: 1})
    assert sum(parts.values()) == 100 and sorted(parts.values()) == [33, 33, 34]


def test_delivery_fee_is_taxed_in_proportion_to_the_items():
    # $10 food (HST 13%) + $10 alcohol in BC style (GST 5% food+alc, PST 10% alc): a $5 fee splits 50/50.
    t = compute([Line(FOOD, 1000), Line(ALC, 1000)], [rate("GST", "5", FOOD, ALC), rate("PST", "10", ALC)],
                fee_cents=500)
    assert t.fee_cents == 500
    assert [x.amount_cents for x in t.taxes] == [125, 125]  # GST on 2500, PST on 1250
    assert t.total_cents == 2000 + 500 + 250
