"""Payment provider abstraction (architecture only; NOT wired into any Phase 1 workflow).

Phase 2 implements ``StripeProvider`` (Stripe Terminal for in-person, Payment Intents for
online, Stripe Connect for merchant accounts) against this interface. Design rules carried
into that work:

* No card data ever touches this system: card-present payments are collected by the Stripe
  Terminal SDK (native iOS/Android shell, Tap to Pay, or a certified reader). Browser NFC APIs
  cannot accept payment cards and are not used.
* A payment is only "succeeded" when the provider says so (API response or signed webhook);
  the client's report is never authoritative.
* Every provider call carries an idempotency key derived from our payment-attempt id.
* Payment rows are append-only (attempts, captures, refunds are separate records), and the
  order's ``paid_cents`` / ``payment_status`` are derived from them.
* Each restaurant has its own connected account; charges are created on its behalf. Platform
  fees, refund allocation and settlement reconciliation follow the Connect model chosen after
  legal review.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum


class IntentStatus(StrEnum):
    REQUIRES_PAYMENT_METHOD = "requires_payment_method"
    PROCESSING = "processing"
    REQUIRES_CAPTURE = "requires_capture"
    SUCCEEDED = "succeeded"
    CANCELED = "canceled"
    FAILED = "failed"


@dataclass(frozen=True)
class IntentResult:
    provider_ref: str
    status: IntentStatus
    amount_cents: int
    currency: str
    client_secret: str | None = None  # handed to the Terminal SDK / Payment Element only
    failure_code: str | None = None


@dataclass(frozen=True)
class RefundResult:
    provider_ref: str
    status: str
    amount_cents: int


class PaymentProvider(ABC):
    code: str

    @abstractmethod
    def create_card_present_intent(self, *, merchant_account: str, amount_cents: int, currency: str,
                                   idempotency_key: str, metadata: dict[str, str]) -> IntentResult: ...

    @abstractmethod
    def create_online_intent(self, *, merchant_account: str, amount_cents: int, currency: str,
                             idempotency_key: str, metadata: dict[str, str]) -> IntentResult: ...

    @abstractmethod
    def capture(self, *, merchant_account: str, provider_ref: str, amount_cents: int | None,
                idempotency_key: str) -> IntentResult: ...

    @abstractmethod
    def cancel(self, *, merchant_account: str, provider_ref: str, idempotency_key: str) -> IntentResult: ...

    @abstractmethod
    def refund(self, *, merchant_account: str, provider_ref: str, amount_cents: int,
               idempotency_key: str) -> RefundResult: ...

    @abstractmethod
    def retrieve(self, *, merchant_account: str, provider_ref: str) -> IntentResult: ...

    @abstractmethod
    def verify_webhook(self, payload: bytes, signature_header: str) -> dict: ...
