"""Payment provider interface. ``StripeProvider`` (stripe_provider.py) is the first
implementation; the payment service only talks to this interface so other providers can be
added later.

Rules every implementation follows:

* No card data ever touches this system. Card-present payments are collected by certified
  hardware (Stripe Terminal smart readers now; Tap to Pay via native apps later). Browser NFC
  APIs cannot accept payment cards and are not used. Online, the customer types their card into
  Stripe's own Payment Element (an iframe served by Stripe); this system only sees the result.
* A payment is only "succeeded" when the provider says so (API response or signed webhook).
  A client's report is never authoritative.
* Every mutating provider call carries an idempotency key derived from our own record id.
* Merchant model: Stripe Connect *direct charges*. Each restaurant has its own connected
  account and is the merchant of record; every call is made on behalf of that account.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum


class ProviderError(Exception):
    """The provider rejected a request or could not be reached."""

    def __init__(self, message: str, *, code: str | None = None, retryable: bool = False):
        super().__init__(message)
        self.message = message
        self.code = code
        self.retryable = retryable


class IntentStatus(StrEnum):
    REQUIRES_PAYMENT_METHOD = "requires_payment_method"
    REQUIRES_CONFIRMATION = "requires_confirmation"
    REQUIRES_ACTION = "requires_action"
    PROCESSING = "processing"
    REQUIRES_CAPTURE = "requires_capture"
    SUCCEEDED = "succeeded"
    CANCELED = "canceled"


@dataclass(frozen=True)
class CardDetails:
    brand: str | None = None
    last4: str | None = None
    funding: str | None = None
    network: str | None = None
    wallet: str | None = None
    entry_mode: str | None = None
    receipt: dict | None = None  # EMV receipt fields (application name, AID, auth code, ...)
    interac: bool = False  # Interac debit: refunds need the card present at a reader


@dataclass(frozen=True)
class IntentResult:
    provider_ref: str
    status: IntentStatus
    amount_cents: int
    amount_received_cents: int
    currency: str
    livemode: bool
    failure_code: str | None = None
    failure_message: str | None = None
    card: CardDetails | None = None
    application_fee_cents: int | None = None
    # Online payments only: handed to the customer's browser (Stripe Payment Element). Never stored.
    client_secret: str | None = None


@dataclass(frozen=True)
class RefundResult:
    provider_ref: str
    status: str  # pending | succeeded | failed | canceled | requires_action
    amount_cents: int
    failure_reason: str | None = None


@dataclass(frozen=True)
class ReaderAction:
    type: str  # process_payment_intent | refund_payment | ...
    status: str  # in_progress | succeeded | failed
    payment_intent: str | None = None
    refund: str | None = None
    failure_code: str | None = None
    failure_message: str | None = None


@dataclass(frozen=True)
class ReaderInfo:
    provider_ref: str
    label: str
    device_type: str | None
    serial_number: str | None
    online: bool | None
    livemode: bool
    action: ReaderAction | None = None


@dataclass(frozen=True)
class AccountInfo:
    provider_ref: str
    charges_enabled: bool
    payouts_enabled: bool
    details_submitted: bool
    requirements_due: list[str] = field(default_factory=list)
    disabled_reason: str | None = None
    livemode: bool = False
    country: str = "CA"
    default_currency: str = "cad"


@dataclass(frozen=True)
class Address:
    line1: str
    city: str
    state: str  # province code
    postal_code: str
    country: str = "CA"
    line2: str | None = None


class PaymentProvider(ABC):
    code: str
    test_mode: bool

    # ---- merchant accounts (Connect) ----
    @abstractmethod
    def create_account(self, *, country: str, email: str | None, business_name: str,
                       idempotency_key: str, metadata: dict[str, str]) -> AccountInfo: ...

    @abstractmethod
    def retrieve_account(self, account: str) -> AccountInfo: ...

    @abstractmethod
    def onboarding_link(self, account: str, *, refresh_url: str, return_url: str) -> str: ...

    @abstractmethod
    def dashboard_link(self, account: str) -> str | None: ...

    # ---- readers ----
    @abstractmethod
    def ensure_terminal_location(self, account: str, *, existing: str | None, display_name: str,
                                 address: Address, idempotency_key: str) -> str: ...

    @abstractmethod
    def register_reader(self, account: str, *, registration_code: str, label: str, location: str,
                        metadata: dict[str, str]) -> ReaderInfo: ...

    @abstractmethod
    def retrieve_reader(self, account: str, reader: str) -> ReaderInfo: ...

    @abstractmethod
    def delete_reader(self, account: str, reader: str) -> None: ...

    # ---- card-present payments ----
    @abstractmethod
    def create_card_present_intent(self, account: str, *, amount_cents: int, currency: str,
                                   application_fee_cents: int, description: str, idempotency_key: str,
                                   metadata: dict[str, str]) -> IntentResult: ...

    # ---- online payments (customer portal: Payment Element, cards and wallets) ----
    @abstractmethod
    def create_online_intent(self, account: str, *, amount_cents: int, currency: str, application_fee_cents: int,
                             description: str, receipt_email: str | None, idempotency_key: str,
                             metadata: dict[str, str]) -> IntentResult: ...

    @abstractmethod
    def process_on_reader(self, account: str, *, reader: str, intent: str, idempotency_key: str) -> ReaderInfo: ...

    @abstractmethod
    def cancel_reader_action(self, account: str, reader: str) -> ReaderInfo: ...

    @abstractmethod
    def retrieve_intent(self, account: str, intent: str) -> IntentResult: ...

    @abstractmethod
    def cancel_intent(self, account: str, intent: str, *, idempotency_key: str) -> IntentResult: ...

    # ---- refunds ----
    @abstractmethod
    def refund(self, account: str, *, intent: str, amount_cents: int, idempotency_key: str,
               metadata: dict[str, str]) -> RefundResult: ...

    @abstractmethod
    def refund_on_reader(self, account: str, *, reader: str, intent: str, amount_cents: int,
                         idempotency_key: str, metadata: dict[str, str]) -> ReaderInfo: ...

    @abstractmethod
    def retrieve_refund(self, account: str, refund: str) -> RefundResult: ...

    # ---- test mode only: Stripe's simulated reader ----
    @abstractmethod
    def simulate_card_tap(self, account: str, reader: str, *, card: str) -> ReaderInfo: ...

    # ---- webhooks ----
    @abstractmethod
    def verify_webhook(self, payload: bytes, signature_header: str) -> dict: ...
