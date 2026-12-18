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


class PaymentMethod(StrEnum):
    CASH = "cash"
    CARD_PRESENT = "card_present"  # Stripe Terminal smart reader (Phase 2) / Tap to Pay (native, later)
    CARD_ONLINE = "card_online"  # Stripe Payments, online ordering (Phase 4)


class PaymentState(StrEnum):
    PENDING = "pending"  # created; card: waiting for the customer at the reader
    PROCESSING = "processing"  # provider is processing (e.g. after tap)
    SUCCEEDED = "succeeded"
    FAILED = "failed"  # declined / reader error; a new attempt is a new payment
    CANCELED = "canceled"


class RefundState(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"


class MerchantStatus(StrEnum):
    ONBOARDING = "onboarding"  # account created, details not yet submitted
    RESTRICTED = "restricted"  # submitted but charges disabled / requirements due
    ACTIVE = "active"  # charges enabled
    DISABLED = "disabled"


class ReaderStatus(StrEnum):
    ONLINE = "online"
    OFFLINE = "offline"
    UNKNOWN = "unknown"
