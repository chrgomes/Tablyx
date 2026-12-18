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
}

ALL_PERMISSIONS = [p.value for p in P]

# name -> (permissions, all_locations)
SYSTEM_ROLES: dict[str, tuple[list[str], bool]] = {
    "Owner": (ALL_PERMISSIONS, True),
    "Manager": (
        [p.value for p in P if p not in (P.TENANT_MANAGE, P.ROLES_MANAGE)],
        False,
    ),
    "Server": ([P.POS_ACCESS, P.ORDERS_CREATE, P.PAYMENTS_TAKE, P.CUSTOMERS_VIEW, P.CASH_DRAWER], False),
    "Cashier": ([P.POS_ACCESS, P.ORDERS_CREATE, P.PAYMENTS_TAKE, P.CUSTOMERS_VIEW, P.CASH_DRAWER], False),
    "Kitchen": ([P.POS_ACCESS, P.INVENTORY_COUNT], False),
}
