"""Plan features and the default plan catalogue.

A feature switches on parts of the product. Core POS, kitchen, payments, menu, inventory, staff, customers and
reports are in every plan. A feature that hides a whole area does it by withholding the permissions that open it, so
the admin app hides that area the same way it hides anything a role cannot use, and the API refuses it with
``feature_not_in_plan``. Features without a permission of their own are checked on their routes.
"""
from app.core.permissions import P

# code -> (label, permissions withheld when the feature is not in the plan)
FEATURES: dict[str, tuple[str, list[str]]] = {
    "online_ordering": ("Online and QR ordering, delivery apps", [P.ONLINE_MANAGE]),
    "catering": ("Catering", [P.CATERING_MANAGE]),
    "advanced_analytics": ("Alerts, scheduled reports, insights and forecasts", []),
    "multi_location": ("Multi-location comparison", [P.ANALYTICS_COMPARE]),
    "custom_roles": ("Custom roles and role editing", [P.ROLES_MANAGE]),
}

LIMIT_KINDS = {"locations": "locations", "devices": "devices and screens", "staff": "staff accounts"}

# Kept in step with the seeds in migrations b4c5d6e7f8a9 and f8a9b0c1d2e3 (tests reset plans to these).
# Empty limits = unlimited.
DEFAULT_PLANS: list[dict] = [
    dict(code="solo", name="Solo", description="Food carts and stands", price_cents=3900,
         extra_location_price_cents=0, included_locations=1, max_locations=1, max_devices=2,
         devices_per_location=None, max_staff=5, features=[], sort_order=5, is_active=True),
    dict(code="starter", name="Starter", description="One restaurant", price_cents=7900, extra_location_price_cents=0,
         included_locations=1, max_locations=1, max_devices=6, devices_per_location=None, max_staff=25,
         features=[], sort_order=10, is_active=True),
    dict(code="growth", name="Growth", description="Growing business", price_cents=16900,
         extra_location_price_cents=0, included_locations=3, max_locations=3, max_devices=25,
         devices_per_location=None, max_staff=100,
         features=["online_ordering", "catering", "advanced_analytics"], sort_order=20, is_active=True),
    dict(code="group", name="Group", description="Restaurant groups", price_cents=29900,
         extra_location_price_cents=9900, included_locations=3, max_locations=None, max_devices=None,
         devices_per_location=15, max_staff=None,
         features=["online_ordering", "catering", "advanced_analytics", "multi_location", "custom_roles"],
         sort_order=30, is_active=True),
]
