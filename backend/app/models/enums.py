from enum import StrEnum


class TenantStatus(StrEnum):
    TRIAL = "trial"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CANCELLED = "cancelled"


class DeviceCategory(StrEnum):
    PHONE = "phone"
    TABLET = "tablet"
    DESKTOP = "desktop"
    LAPTOP = "laptop"
    UNKNOWN = "unknown"


class DeviceStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"
    REVOKED = "revoked"


class DeviceRole(StrEnum):
    POS = "pos"
    KDS = "kds"  # Phase 3


class OrderChannel(StrEnum):
    DINE_IN = "dine_in"
    TAKEOUT = "takeout"
    DELIVERY = "delivery"
    ONLINE = "online"
    QR = "qr"
    CATERING = "catering"


# Channels whose workflows are implemented; others are reserved for later phases.
ENABLED_CHANNELS = {OrderChannel.DINE_IN, OrderChannel.TAKEOUT}


class OrderStatus(StrEnum):
    OPEN = "open"
    HELD = "held"
    CLOSED = "closed"
    VOIDED = "voided"


class PaymentStatus(StrEnum):
    UNPAID = "unpaid"
    PARTIALLY_PAID = "partially_paid"
    PAID = "paid"
    REFUNDED = "refunded"
    PARTIALLY_REFUNDED = "partially_refunded"


class OrderItemStatus(StrEnum):
    PENDING = "pending"  # on the ticket, not yet sent to the kitchen
    SENT = "sent"
    VOIDED = "voided"


class DiscountType(StrEnum):
    PERCENT = "percent"
    AMOUNT = "amount"


class TableShape(StrEnum):
    SQUARE = "square"
    ROUND = "round"
    RECTANGLE = "rectangle"
