"""Permission codes and the system roles seeded for every new tenant."""
from enum import StrEnum


class P(StrEnum):
    TENANT_MANAGE = "tenant.manage"
    LOCATIONS_MANAGE = "locations.manage"
    EMPLOYEES_MANAGE = "employees.manage"
    ROLES_MANAGE = "roles.manage"
    DEVICES_MANAGE = "devices.manage"
    MENU_MANAGE = "menu.manage"
    TABLES_MANAGE = "tables.manage"
    TAXES_MANAGE = "taxes.manage"
    POS_ACCESS = "pos.access"
    ORDERS_CREATE = "orders.create"
    ORDERS_VIEW_ALL = "orders.view_all"
    ORDERS_VOID = "orders.void"
    ORDERS_DISCOUNT = "orders.discount"
    ORDERS_TRANSFER = "orders.transfer"
    AUDIT_VIEW = "audit.view"
    PAYMENTS_TAKE = "payments.take"
    PAYMENTS_REFUND = "payments.refund"
    PAYMENTS_VIEW = "payments.view"
    PAYMENTS_MANAGE = "payments.manage"
    KITCHEN_MANAGE = "kitchen.manage"
    ONLINE_MANAGE = "online.manage"
    CATERING_MANAGE = "catering.manage"
    INVENTORY_MANAGE = "inventory.manage"
    INVENTORY_COUNT = "inventory.count"
    CUSTOMERS_VIEW = "customers.view"
    CUSTOMERS_MANAGE = "customers.manage"
    STAFF_MANAGE = "staff.manage"
    CASH_DRAWER = "cash.drawer"
    CASH_MANAGE = "cash.manage"
    ANALYTICS_VIEW = "analytics.view"
    ANALYTICS_FINANCIAL = "analytics.financial"
    ANALYTICS_LABOUR = "analytics.labour"
    ANALYTICS_EXPORT = "analytics.export"
    ANALYTICS_COMPARE = "analytics.compare"
    ANALYTICS_MANAGE = "analytics.manage"
    ANALYTICS_CUSTOMERS = "analytics.customers"
    SUBSCRIPTION_MANAGE = "subscription.manage"
    SUPPORT_GRANT = "support.grant"


PERMISSION_DESCRIPTIONS: dict[str, str] = {
    P.TENANT_MANAGE: "Edit company and restaurant details",
    P.LOCATIONS_MANAGE: "Create and edit locations and operating settings",
    P.EMPLOYEES_MANAGE: "Create and edit employees, PINs and location access",
    P.ROLES_MANAGE: "Create and edit roles and permissions",
    P.DEVICES_MANAGE: "Register, edit and revoke POS devices",
    P.MENU_MANAGE: "Manage menus, categories, products and modifiers",
    P.TABLES_MANAGE: "Manage floor areas and tables",
    P.TAXES_MANAGE: "Manage tax categories and tax rates",
    P.POS_ACCESS: "Sign in to POS terminals",
    P.ORDERS_CREATE: "Create and edit orders",
    P.ORDERS_VIEW_ALL: "View all orders at a location (not only own)",
    P.ORDERS_VOID: "Void orders and sent items (manager approval)",
    P.ORDERS_DISCOUNT: "Apply discounts (manager approval)",
    P.ORDERS_TRANSFER: "Transfer orders between employees and tables",
    P.AUDIT_VIEW: "View the audit log",
    P.PAYMENTS_TAKE: "Take cash and card payments",
    P.PAYMENTS_REFUND: "Refund payments (manager approval)",
    P.PAYMENTS_VIEW: "View transaction history for the location",
    P.PAYMENTS_MANAGE: "Manage card readers and location payment settings",
    P.KITCHEN_MANAGE: "Manage kitchen stations, routing, printers and view kitchen performance",
    P.ONLINE_MANAGE: "Manage online and QR ordering, promo codes, delivery services and customers",
    P.CATERING_MANAGE: "Manage catering packages, quotes, events, deposits and cancellations",
    P.INVENTORY_MANAGE: "Manage inventory items, recipes, suppliers, purchase orders and food cost",
    P.INVENTORY_COUNT: "Record stock counts, waste and deliveries received",
    P.CUSTOMERS_VIEW: "Look up customers and attach them to orders (POS)",
    P.CUSTOMERS_MANAGE: "Manage customer profiles, notes, loyalty and marketing lists",
    P.STAFF_MANAGE: "Edit timesheets, schedules, tips and staff settings; view staff performance",
    P.CASH_DRAWER: "Open and close a cash drawer, pay in and pay out",
    P.CASH_MANAGE: "View all cash drawers, expected cash and over/short",
    P.ANALYTICS_VIEW: "View the Today dashboard and sales and operational reports",
    P.ANALYTICS_FINANCIAL: "View food, labour and prime cost, gross profit and margins",
    P.ANALYTICS_LABOUR: "View labour hours and cost and sales by employee",
    P.ANALYTICS_EXPORT: "Export reports as CSV, Excel or PDF",
    P.ANALYTICS_COMPARE: "Combine and compare several locations in reports",
    P.ANALYTICS_MANAGE: "Set KPI targets, alert rules, KPI labels and marketing spend; schedule reports for others",
    P.ANALYTICS_CUSTOMERS: "View customer and loyalty analytics: new and returning customers, spend, retention",
    P.SUBSCRIPTION_MANAGE: "Choose and pay for the Tablyx plan, see Tablyx invoices",
    P.SUPPORT_GRANT: "Let Tablyx support view the account read-only for a set time, and end that access",
}

ALL_PERMISSIONS = [p.value for p in P]

# name -> (permissions, all_locations)
SYSTEM_ROLES: dict[str, tuple[list[str], bool]] = {
    "Owner": (ALL_PERMISSIONS, True),
    "Manager": (
        [p.value for p in P if p not in (P.TENANT_MANAGE, P.ROLES_MANAGE, P.SUBSCRIPTION_MANAGE, P.SUPPORT_GRANT)],
        False,
    ),
    "Server": ([P.POS_ACCESS, P.ORDERS_CREATE, P.PAYMENTS_TAKE, P.CUSTOMERS_VIEW, P.CASH_DRAWER], False),
    "Cashier": ([P.POS_ACCESS, P.ORDERS_CREATE, P.PAYMENTS_TAKE, P.CUSTOMERS_VIEW, P.CASH_DRAWER], False),
    "Kitchen": ([P.POS_ACCESS, P.INVENTORY_COUNT], False),
}

SYSTEM_ROLE_DEPARTMENTS = {"Owner": "management", "Manager": "management", "Server": "front_of_house",
                           "Cashier": "front_of_house", "Kitchen": "back_of_house"}

_MANAGER = SYSTEM_ROLES["Manager"][0]
_ANALYTICS = [P.ANALYTICS_VIEW, P.ANALYTICS_FINANCIAL, P.ANALYTICS_LABOUR, P.ANALYTICS_EXPORT, P.ANALYTICS_COMPARE,
              P.ANALYTICS_MANAGE, P.ANALYTICS_CUSTOMERS]

# Starting points for new roles (Phase 7). Creating a role from a template copies these values; the copy can then be
# edited like any role. name -> (description, permissions, all_locations, department)
ROLE_TEMPLATES: dict[str, tuple[str, list[str], bool, str]] = {
    "General manager": (
        "Runs assigned locations: financial and operational reports, staff, food and labour cost",
        list(_MANAGER), False, "management"),
    "Assistant manager": (
        "Daily sales and operations, kitchen and front of house, schedules, stock counts and closing reports",
        [P.POS_ACCESS, P.ORDERS_CREATE, P.ORDERS_VIEW_ALL, P.ORDERS_VOID, P.ORDERS_DISCOUNT, P.ORDERS_TRANSFER,
         P.PAYMENTS_TAKE, P.PAYMENTS_REFUND, P.PAYMENTS_VIEW, P.CUSTOMERS_VIEW, P.INVENTORY_COUNT, P.CASH_DRAWER,
         P.CASH_MANAGE, P.STAFF_MANAGE, P.ANALYTICS_VIEW, P.ANALYTICS_EXPORT], False, "management"),
    "Kitchen manager": (
        "Kitchen performance, recipes, inventory, waste and purchasing",
        [P.POS_ACCESS, P.KITCHEN_MANAGE, P.INVENTORY_MANAGE, P.INVENTORY_COUNT, P.ANALYTICS_VIEW, P.ANALYTICS_EXPORT],
        False, "back_of_house"),
    "Multi-location admin": (
        "Consolidated reports and location comparisons across all locations, without operating rights",
        [P.ORDERS_VIEW_ALL, P.PAYMENTS_VIEW, *_ANALYTICS], True, "management"),
}
