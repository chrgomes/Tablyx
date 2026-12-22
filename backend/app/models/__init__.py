from app.models.analytics import (
    AlertEvent, AlertRule, DashboardPreference, DayClose, Forecast, Insight, KpiMeasurement, KpiSetting, KpiTarget,
    MarketingSpend, ReportSchedule, SavedComparisonPeriod, SavedReport,
)
from app.models.audit import AuditLog
from app.models.base import Base
from app.models.billing import BillingEvent, SubscriptionInvoice, TenantSubscription
from app.models.crm import CustomerAddress, CustomerNote, LoyaltyAccount, LoyaltyEvent, LoyaltyProgram
from app.models.inventory import (
    InventoryItem, InventoryStock, PurchaseOrder, PurchaseOrderLine, RecipeLine, StockMovement, Supplier,
)
from app.models.catering import CateringEvent, CateringPackage, CateringPackageItem, CateringSettings
from app.models.devices import Device
from app.models.floor import DiningTable, FloorArea
from app.models.kitchen import (
    KitchenPrinter, KitchenRoute, KitchenSettings, KitchenStation, KitchenTicket, KitchenTicketItem, PrintJob,
)
from app.models.menu import (
    CategoryProduct, Menu, MenuCategory, MenuLocation, Modifier, ModifierGroup, Product,
    ProductLocationOverride, ProductModifierGroup, ProductVariant,
)
from app.models.online import (
    AssistanceRequest, Customer, Delivery, DeliveryIntegration, Notification, PromoCode, PromoRedemption, Storefront,
    TableSession,
)
from app.models.orders import ItemRemake, Order, OrderItem, OrderItemModifier, OrderTax
from app.models.platform import (
    BetaInvite,
    Plan,
    PlatformAuditLog,
    PlatformUser,
    SupportGrant,
    TenantFeedback,
    TenantNote,
    TenantOverride,
    TenantUsageDaily,
)
from app.models.offline import OfflineKit, OfflineSync
from app.models.display import CustomerDisplayState
from app.models.giftcards import GiftCard, GiftCardEvent
from app.models.stops import TruckStop, TruckStopPrice
from app.models.payments import (
    LocationPaymentSettings, MerchantAccount, Payment, PaymentEvent, Refund, TerminalReader, WebhookEvent,
)
from app.models.staff import Employee, EmployeeLocation, RefreshToken, Role
from app.models.workforce import (
    CashDrawerMovement, CashDrawerSession, Shift, StaffSettings, TimeBreak, TimeEntry,
)
from app.models.tenancy import Location, LocationCounter, Restaurant, TaxCategory, TaxRate, TaxRateCategory, Tenant

__all__ = [
    "CustomerDisplayState",
    "GiftCard",
    "GiftCardEvent",
    "BillingEvent", "SubscriptionInvoice", "TenantSubscription",
    "BetaInvite", "Plan", "PlatformAuditLog", "PlatformUser", "SupportGrant", "TenantFeedback", "TenantNote", "TenantOverride",
    "TenantUsageDaily", "OfflineKit", "OfflineSync", "TruckStop", "TruckStopPrice",
    "AlertEvent", "AlertRule", "DashboardPreference", "DayClose", "Forecast", "Insight", "KpiMeasurement", "KpiSetting",
    "KpiTarget", "MarketingSpend", "ReportSchedule", "SavedComparisonPeriod", "SavedReport",
    "CustomerAddress", "CustomerNote", "LoyaltyAccount", "LoyaltyEvent", "LoyaltyProgram",
    "InventoryItem", "InventoryStock", "PurchaseOrder", "PurchaseOrderLine", "RecipeLine", "StockMovement",
    "Supplier", "CashDrawerMovement", "CashDrawerSession", "Shift", "StaffSettings", "TimeBreak", "TimeEntry",
    "CateringEvent", "CateringPackage", "CateringPackageItem", "CateringSettings",
    "AssistanceRequest", "Customer", "Delivery", "DeliveryIntegration", "Notification", "PromoCode",
    "PromoRedemption", "Storefront", "TableSession",
    "AuditLog", "Base", "CategoryProduct", "Device", "DiningTable", "Employee", "EmployeeLocation", "FloorArea",
    "LocationPaymentSettings", "MerchantAccount", "Payment", "PaymentEvent", "Refund", "TerminalReader",
    "WebhookEvent", "KitchenPrinter", "KitchenRoute", "KitchenSettings", "KitchenStation", "KitchenTicket",
    "KitchenTicketItem", "PrintJob",
    "Location", "LocationCounter", "Menu", "MenuCategory", "MenuLocation", "Modifier", "ModifierGroup", "Order",
    "ItemRemake", "OrderItem", "OrderItemModifier", "OrderTax",
    "Product", "ProductLocationOverride", "ProductModifierGroup",
    "ProductVariant", "RefreshToken", "Restaurant", "Role", "TaxCategory", "TaxRate", "TaxRateCategory", "Tenant",
]


def tenant_scoped_tables() -> list[str]:
    return sorted(t.name for t in Base.metadata.sorted_tables if "tenant_id" in t.c)
