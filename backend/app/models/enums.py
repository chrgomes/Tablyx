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
    KDS = "kds"  # kitchen display: device-authenticated, no PIN
    DISPLAY = "display"  # customer-facing "Now ready" board: read-only
    EXPO = "expo"  # expediter screen: whole orders and hand-off, kept apart from the line's kitchen displays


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


class StationKind(StrEnum):
    GRILL = "grill"
    FRYER = "fryer"
    PANTRY = "pantry"
    BEVERAGE = "beverage"
    DESSERT = "dessert"
    GENERAL = "general"


class TicketStatus(StrEnum):
    NEW = "new"  # fired, nobody has started it
    PREPARING = "preparing"
    DONE = "done"  # bumped off the screen (recallable)
    VOIDED = "voided"  # every item on it was voided / the order was voided


class TicketItemStatus(StrEnum):
    NEW = "new"
    READY = "ready"
    VOIDED = "voided"


class FulfillmentStatus(StrEnum):
    NONE = "none"  # nothing sent to the kitchen yet
    IN_KITCHEN = "in_kitchen"
    READY = "ready"  # every ticket done
    PICKED_UP = "picked_up"  # handed to the customer (takeout) / served


class PrinterProtocol(StrEnum):
    STAR_CLOUDPRNT = "star_cloudprnt"
    EPSON_SDP = "epson_sdp"  # Epson Server Direct Print
    TERMINAL = "terminal"  # USB / Bluetooth printer attached to a registered POS or kitchen screen


class PrinterCommandSet(StrEnum):
    """Byte-level language of a printer driven through a terminal."""
    ESCPOS = "escpos"  # Epson ESC/POS and the many printers that copy it
    STARPRNT = "starprnt"  # Star StarPRNT / Line Mode


class PrintJobStatus(StrEnum):
    QUEUED = "queued"
    PRINTING = "printing"  # handed to the printer, awaiting its result
    DONE = "done"
    FAILED = "failed"


class PrintJobKind(StrEnum):
    TICKET = "ticket"
    VOID = "void"
    REPRINT = "reprint"
    TEST = "test"
