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
    TAKEOUT = "takeout"  # takeout / packing screen: pickup and delivery orders only, whole orders and hand-off
    CUSTOMER_DISPLAY = "customer_display"  # faces the customer at the counter: shows a POS's current order


class OrderChannel(StrEnum):
    DINE_IN = "dine_in"
    TAKEOUT = "takeout"
    DELIVERY = "delivery"
    ONLINE = "online"
    QR = "qr"
    CATERING = "catering"


# Channels a POS terminal opens orders on. Online, QR and delivery orders come in through the customer
# portal (Phase 4); catering is reserved for Phase 5.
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
    GIFT_CARD = "gift_card"  # the business's own gift cards (cafés): stored value, no provider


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
    LABEL = "label"  # a cup label: one item, one sticker


# ---------- Phase 4: online, mobile and QR ordering ----------
class OnlineState(StrEnum):
    """Where an order placed by a customer (web, phone, QR code) stands with the restaurant.
    Kitchen progress stays in FulfillmentStatus; handing over / delivery in Delivery."""
    AWAITING_PAYMENT = "awaiting_payment"  # paying online; not sent to the restaurant until the payment succeeds
    RECEIVED = "received"  # waiting for the restaurant to accept it (manual acceptance)
    ACCEPTED = "accepted"  # accepted: goes to the kitchen now, or at its scheduled time
    REJECTED = "rejected"  # turned down by the restaurant (online payments are refunded)
    CANCELED = "canceled"  # abandoned online payment, or cancelled by the customer before acceptance


class FulfillmentType(StrEnum):
    PICKUP = "pickup"
    DELIVERY = "delivery"
    TABLE = "table"  # QR-code ordering at a table


class AcceptMode(StrEnum):
    AUTO = "auto"  # online orders go to the kitchen without a tap on the POS
    MANUAL = "manual"  # staff accept or reject each online order on the POS


class QrOrderMode(StrEnum):
    SCAN = "scan"  # scanning a table's code opens an ordering session
    STAFF = "staff"  # staff start the table's session on the POS before guests can order


class DeliveryProviderCode(StrEnum):
    OWN = "own"  # the restaurant's own drivers
    UBER_DIRECT = "uber_direct"
    DOORDASH_DRIVE = "doordash_drive"


class DeliveryStatus(StrEnum):
    PENDING = "pending"  # waiting to be dispatched (order not in the kitchen yet)
    REQUESTED = "requested"  # courier requested from the provider
    ASSIGNED = "assigned"  # a courier accepted it / is on the way to the restaurant
    PICKED_UP = "picked_up"  # out for delivery
    DELIVERED = "delivered"
    CANCELED = "canceled"
    FAILED = "failed"  # the provider refused or gave up; staff retry or use their own driver


class NotificationChannel(StrEnum):
    SMS = "sms"
    EMAIL = "email"


class NotificationStatus(StrEnum):
    QUEUED = "queued"
    SENT = "sent"
    FAILED = "failed"  # gave up after retries
    SKIPPED = "skipped"  # the channel is not configured on this server


class TableSessionStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class AssistanceKind(StrEnum):
    SERVER = "server"
    BILL = "bill"
    OTHER = "other"


class AssistanceStatus(StrEnum):
    OPEN = "open"
    DONE = "done"


class CateringStatus(StrEnum):
    """A catering event's commercial life. Kitchen progress (in production, ready, handed over) comes from the
    linked order's fulfillment status."""
    DRAFT = "draft"  # being prepared by staff, or a customer's request waiting for a quote
    QUOTED = "quoted"  # quote sent to the customer
    ACCEPTED = "accepted"  # the customer accepted the quote; waiting for the deposit
    CONFIRMED = "confirmed"  # deposit paid (or none required, or confirmed by a manager)
    CANCELLED = "cancelled"  # cancelled after acceptance: the cancellation policy applied
    DECLINED = "declined"  # turned down before acceptance (by the restaurant or the customer)
    EXPIRED = "expired"  # the quote was not accepted in time


class CateringPricing(StrEnum):
    PER_PERSON = "per_person"
    PER_PACKAGE = "per_package"  # a tray / box serving a set number of people


# ---------------- Phase 6: inventory ----------------
class StockUnit(StrEnum):
    """Units of measurement. Mass and volume convert within their family; "each" counts pieces."""
    G = "g"
    KG = "kg"
    LB = "lb"
    OZ = "oz"
    ML = "ml"
    L = "l"
    FL_OZ = "fl_oz"
    EACH = "each"


class MovementKind(StrEnum):
    SALE = "sale"  # recipe quantities deducted when an item is sent to the kitchen
    SALE_RETURN = "sale_return"  # voided before the kitchen started it: back on the shelf
    WASTE = "waste"  # recorded waste (spoiled, dropped, voided after it was made)
    ADJUSTMENT = "adjustment"  # manual correction
    RECEIVE = "receive"  # delivery received (with or without a purchase order)
    COUNT = "count"  # stock count: the difference between counted and expected


class PurchaseOrderStatus(StrEnum):
    DRAFT = "draft"
    SENT = "sent"  # ordered from the supplier
    PARTIAL = "partial"  # some lines received
    RECEIVED = "received"
    CANCELLED = "cancelled"


# ---------------- Phase 6: customers ----------------
class LoyaltyRewardType(StrEnum):
    FREE_ITEM = "free_item"  # the reward product's price comes off (up to a cap)
    AMOUNT = "amount"  # a fixed amount off
    PERCENT = "percent"  # a percentage off the order


class LoyaltyEventKind(StrEnum):
    EARN = "earn"  # a stamp for a paid visit
    REDEEM = "redeem"  # a reward used on an order
    RELEASE = "release"  # a redeemed reward given back (discount removed, order voided)
    REVERSE = "reverse"  # an earned stamp taken back (order fully refunded)
    ADJUST = "adjust"  # a manager added or removed stamps


# ---------------- Phase 6: staff ----------------
class DrawerStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class DrawerMovementKind(StrEnum):
    CASH_SALE = "cash_sale"  # cash kept from a payment (tendered minus change, tip included)
    CASH_REFUND = "cash_refund"
    PAY_IN = "pay_in"
    PAY_OUT = "pay_out"  # petty cash, supplier COD
    TIP_OUT = "tip_out"  # cash tips paid out to staff


class SalesClass(StrEnum):
    """What a product counts as in sales and cost reporting (Phase 7)."""
    FOOD = "food"
    BEVERAGE = "beverage"  # non-alcoholic drinks
    ALCOHOL = "alcohol"
    OTHER = "other"  # merchandise, gift cards, fees


class Department(StrEnum):
    """Where a role works, for labour and staffing reports (Phase 7)."""
    FRONT_OF_HOUSE = "front_of_house"
    BACK_OF_HOUSE = "back_of_house"
    MANAGEMENT = "management"


class VoidCode(StrEnum):
    """Why an item was voided or remade (Phase 7b). Error codes count against order accuracy."""
    CUSTOMER_CHANGED_MIND = "customer_changed_mind"
    WRONG_ITEM_ENTERED = "wrong_item_entered"  # server rang in the wrong thing
    MADE_INCORRECTLY = "made_incorrectly"  # kitchen made it wrong
    QUALITY = "quality"  # cold, overcooked, foreign object
    LONG_WAIT = "long_wait"
    OUT_OF_STOCK = "out_of_stock"
    OTHER = "other"


ERROR_CODES = frozenset({VoidCode.WRONG_ITEM_ENTERED, VoidCode.MADE_INCORRECTLY, VoidCode.QUALITY,
                         VoidCode.LONG_WAIT})


# ---------- Phase 7c: targets, alerts, scheduled reports ----------
class AlertCondition(StrEnum):
    BELOW = "below"
    ABOVE = "above"


class AlertScope(StrEnum):
    DAY_CLOSE = "day_close"  # the closed business day's value, checked once when the day closes
    LIVE = "live"  # today so far, checked every few minutes


class AlertSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class ScheduleFrequency(StrEnum):
    DAILY = "daily"  # the previous business day
    WEEKLY = "weekly"  # the previous Monday-to-Sunday week
    MONTHLY = "monthly"  # the previous calendar month
