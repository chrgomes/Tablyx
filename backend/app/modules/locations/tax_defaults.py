"""Default Canadian sales-tax setup per province/territory.

These are starting points for restaurant sales (prepared food and drink) and are seeded with
``needs_review=True``: rates and their application change (e.g. NS HST moved from 15% to 14% on
2025-04-01) and some rules are not expressible as flat rates (e.g. Ontario's point-of-sale rebate
of the provincial HST portion on prepared food and beverages of $4.00 or less). The restaurant or
its accountant must confirm the configuration before go-live.
"""
from decimal import Decimal

PROVINCES = {
    "AB": "Alberta", "BC": "British Columbia", "MB": "Manitoba", "NB": "New Brunswick",
    "NL": "Newfoundland and Labrador", "NS": "Nova Scotia", "NT": "Northwest Territories", "NU": "Nunavut",
    "ON": "Ontario", "PE": "Prince Edward Island", "QC": "Quebec", "SK": "Saskatchewan", "YT": "Yukon",
}

# Tax categories created for every tenant: code -> (name, description)
DEFAULT_TAX_CATEGORIES = {
    "food": ("Prepared food & beverages", "Restaurant meals and non-alcoholic drinks"),
    "alcohol": ("Alcoholic beverages", "Beer, wine, spirits"),
    "exempt": ("Zero-rated / exempt", "Items on which no sales tax is charged"),
}

_BOTH = ("food", "alcohol")
# province -> list of (tax name, rate %, categories it applies to)
PROVINCE_TAXES: dict[str, list[tuple[str, Decimal, tuple[str, ...]]]] = {
    "AB": [("GST", Decimal("5"), _BOTH)],
    "NT": [("GST", Decimal("5"), _BOTH)],
    "NU": [("GST", Decimal("5"), _BOTH)],
    "YT": [("GST", Decimal("5"), _BOTH)],
    "ON": [("HST", Decimal("13"), _BOTH)],
    "NS": [("HST", Decimal("14"), _BOTH)],
    "NB": [("HST", Decimal("15"), _BOTH)],
    "NL": [("HST", Decimal("15"), _BOTH)],
    "PE": [("HST", Decimal("15"), _BOTH)],
    "QC": [("GST", Decimal("5"), _BOTH), ("QST", Decimal("9.975"), _BOTH)],
    "BC": [("GST", Decimal("5"), _BOTH), ("PST", Decimal("10"), ("alcohol",))],
    "MB": [("GST", Decimal("5"), _BOTH), ("RST", Decimal("7"), _BOTH)],
    "SK": [("GST", Decimal("5"), _BOTH), ("PST", Decimal("6"), ("food",)), ("LCT", Decimal("10"), ("alcohol",))],
}
