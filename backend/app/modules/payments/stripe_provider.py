"""Stripe implementation: Connect (direct charges on the restaurant's account), Terminal
server-driven smart readers, refunds (Interac debit refunds go through the reader with the
card present, as Interac requires), and webhook signature verification."""
from collections.abc import Callable
from typing import Any, TypeVar

import stripe

from app.modules.payments.provider import (
    AccountInfo, CardDetails, IntentResult, IntentStatus, PaymentProvider, ProviderError, ReaderAction,
    ReaderInfo, RefundResult,
)

T = TypeVar("T")

# Stripe's documented test card numbers for the simulated reader (test mode only).
TEST_CARDS = {
    "visa": ("card_present", "4242424242424242"),
    "mastercard": ("card_present", "5555555555554444"),
    "declined": ("card_present", "4000000000000002"),
    "insufficient_funds": ("card_present", "4000000000009995"),
    "interac": ("interac_present", "4506445006931933"),
}
RECEIPT_FIELDS = ("application_preferred_name", "dedicated_file_name", "authorization_code", "authorization_response_code",
                  "account_type", "cardholder_verification_method", "terminal_verification_results",
                  "transaction_status_information")


def _d(obj: Any) -> dict:
    if obj is None:
        return {}
    if isinstance(obj, dict) and not hasattr(obj, "to_dict"):
        return obj
    return obj.to_dict() if hasattr(obj, "to_dict") else dict(obj)


def _id(v: Any) -> str | None:
    if v is None or isinstance(v, str):
        return v
    return v.get("id") if isinstance(v, dict) else getattr(v, "id", None)


class StripeProvider(PaymentProvider):
    code = "stripe"

    def __init__(self, secret_key: str, webhook_secret: str | None, *, api_version: str | None = None,
                 ca_bundle: str | None = None):
        if ca_bundle:
            stripe.ca_bundle_path = ca_bundle
        self.client = stripe.StripeClient(secret_key, stripe_version=api_version, max_network_retries=2)
        self.webhook_secret = webhook_secret
        self.test_mode = not secret_key.startswith(("sk_live_", "rk_live_"))

    # ---------- helpers ----------
    @staticmethod
    def _opts(account: str | None, idempotency_key: str | None = None) -> dict:
        o: dict[str, Any] = {}
        if account:
            o["stripe_account"] = account
        if idempotency_key:
            o["idempotency_key"] = idempotency_key
        return o

    @staticmethod
    def _call(fn: Callable[[], T]) -> T:
        try:
            return fn()
        except stripe.CardError as e:
            raise ProviderError(e.user_message or str(e), code=e.code) from e
        except (stripe.APIConnectionError, stripe.RateLimitError) as e:
            raise ProviderError("Could not reach the payment provider. Try again.", code="provider_unavailable",
                                retryable=True) from e
        except stripe.StripeError as e:
            raise ProviderError(e.user_message or str(e), code=getattr(e, "code", None) or "provider_error") from e

    def _account(self, a: Any) -> AccountInfo:
        a = _d(a)
        req = a.get("requirements") or {}
        due = sorted(set((req.get("currently_due") or []) + (req.get("past_due") or [])))
        return AccountInfo(
            provider_ref=a["id"], charges_enabled=bool(a.get("charges_enabled")),
            payouts_enabled=bool(a.get("payouts_enabled")), details_submitted=bool(a.get("details_submitted")),
            requirements_due=due, disabled_reason=req.get("disabled_reason"), livemode=not self.test_mode,
            country=a.get("country") or "CA", default_currency=a.get("default_currency") or "cad")

    @staticmethod
    def _reader(r: Any) -> ReaderInfo:
        r = _d(r)
        action = None
        if a := r.get("action"):
            sub = a.get(a.get("type") or "", {}) or {}
            action = ReaderAction(type=a.get("type"), status=a.get("status"), payment_intent=_id(sub.get("payment_intent")),
                                  refund=_id(sub.get("refund")), failure_code=a.get("failure_code"),
                                  failure_message=a.get("failure_message"))
        status = r.get("status")
        return ReaderInfo(provider_ref=r["id"], label=r.get("label") or "", device_type=r.get("device_type"),
                          serial_number=r.get("serial_number"), online=None if status is None else status == "online",
                          livemode=bool(r.get("livemode")), action=action)

    @staticmethod
    def _intent(pi: Any) -> IntentResult:
        pi = _d(pi)
        err = pi.get("last_payment_error") or {}
        card = None
        charge = pi.get("latest_charge")
        if isinstance(charge, dict):
            pmd = charge.get("payment_method_details") or {}
            kind = pmd.get("type")
            det = pmd.get(kind) or {}
            if det:
                receipt = {k: v for k, v in (det.get("receipt") or {}).items() if k in RECEIPT_FIELDS and v}
                wallet = (det.get("wallet") or {}).get("type") if isinstance(det.get("wallet"), dict) else None
                card = CardDetails(
                    brand=det.get("brand"), last4=det.get("last4"), funding=det.get("funding"),
                    network=det.get("network") or ("interac" if kind == "interac_present" else None), wallet=wallet,
                    entry_mode=det.get("read_method"), receipt=receipt or None, interac=kind == "interac_present")
        return IntentResult(
            provider_ref=pi["id"], status=IntentStatus(pi["status"]), amount_cents=pi.get("amount") or 0,
            amount_received_cents=pi.get("amount_received") or 0, currency=pi.get("currency") or "cad",
            livemode=bool(pi.get("livemode")), failure_code=err.get("decline_code") or err.get("code"),
            failure_message=err.get("message"), card=card, application_fee_cents=pi.get("application_fee_amount"),
            client_secret=pi.get("client_secret"))

    @staticmethod
    def _refund(r: Any) -> RefundResult:
        r = _d(r)
        return RefundResult(provider_ref=r["id"], status=r.get("status") or "pending", amount_cents=r.get("amount") or 0,
                            failure_reason=r.get("failure_reason"))

    # ---------- merchant accounts ----------
    def create_account(self, *, country, email, business_name, idempotency_key, metadata):
        params: dict[str, Any] = {
            "country": country,
            # Standard-style connected account: the restaurant has the full Stripe Dashboard, pays
            # Stripe's fees itself and Stripe collects verification (direct charges).
            "controller": {"stripe_dashboard": {"type": "full"}, "fees": {"payer": "account"},
                           "losses": {"payments": "stripe"}, "requirement_collection": "stripe"},
            "capabilities": {"card_payments": {"requested": True}, "transfers": {"requested": True}},
            "business_profile": {"name": business_name, "mcc": "5812"},  # eating places & restaurants
            "metadata": metadata,
        }
        if email:
            params["email"] = email
        return self._account(self._call(lambda: self.client.v1.accounts.create(params, self._opts(None, idempotency_key))))

    def retrieve_account(self, account):
        return self._account(self._call(lambda: self.client.v1.accounts.retrieve(account)))

    def onboarding_link(self, account, *, refresh_url, return_url):
        link = self._call(lambda: self.client.v1.account_links.create(
            {"account": account, "refresh_url": refresh_url, "return_url": return_url, "type": "account_onboarding"}))
        return link.url

    def dashboard_link(self, account):
        return "https://dashboard.stripe.com/" + ("test/" if self.test_mode else "")

    # ---------- readers ----------
    def ensure_terminal_location(self, account, *, existing, display_name, address, idempotency_key):
        if existing:
            try:
                loc = self.client.v1.terminal.locations.retrieve(existing, options=self._opts(account))
                if not _d(loc).get("deleted"):
                    return existing
            except stripe.InvalidRequestError:
                pass
        addr = {"line1": address.line1, "city": address.city, "state": address.state,
                "postal_code": address.postal_code, "country": address.country}
        if address.line2:
            addr["line2"] = address.line2
        loc = self._call(lambda: self.client.v1.terminal.locations.create(
            {"display_name": display_name[:100], "address": addr}, self._opts(account, idempotency_key)))
        return loc.id

    def register_reader(self, account, *, registration_code, label, location, metadata):
        return self._reader(self._call(lambda: self.client.v1.terminal.readers.create(
            {"registration_code": registration_code, "label": label, "location": location, "metadata": metadata},
            self._opts(account))))

    def retrieve_reader(self, account, reader):
        return self._reader(self._call(lambda: self.client.v1.terminal.readers.retrieve(reader, options=self._opts(account))))

    def delete_reader(self, account, reader):
        try:
            self.client.v1.terminal.readers.delete(reader, options=self._opts(account))
        except stripe.InvalidRequestError as e:
            if getattr(e, "code", None) != "resource_missing":
                raise ProviderError(e.user_message or str(e), code=e.code) from e

    # ---------- card-present ----------
    def create_card_present_intent(self, account, *, amount_cents, currency, application_fee_cents, description,
                                   idempotency_key, metadata):
        params: dict[str, Any] = {
            "amount": amount_cents, "currency": currency,
            # Canada: Visa/Mastercard/Amex contactless and Interac debit (interac_present).
            "payment_method_types": ["card_present", "interac_present"],
            "capture_method": "automatic", "description": description[:200], "metadata": metadata,
        }
        if application_fee_cents > 0:
            params["application_fee_amount"] = application_fee_cents
        return self._intent(self._call(lambda: self.client.v1.payment_intents.create(
            params, self._opts(account, idempotency_key))))

    # ---------- online (Payment Element) ----------
    def create_online_intent(self, account, *, amount_cents, currency, application_fee_cents, description,
                             receipt_email, idempotency_key, metadata):
        params: dict[str, Any] = {
            "amount": amount_cents, "currency": currency,
            # Cards, Apple Pay and Google Pay, as enabled in the restaurant's Stripe settings.
            "automatic_payment_methods": {"enabled": True}, "capture_method": "automatic",
            "description": description[:200], "metadata": metadata,
        }
        if receipt_email:
            params["receipt_email"] = receipt_email
        if application_fee_cents > 0:
            params["application_fee_amount"] = application_fee_cents
        return self._intent(self._call(lambda: self.client.v1.payment_intents.create(
            params, self._opts(account, idempotency_key))))

    def process_on_reader(self, account, *, reader, intent, idempotency_key):
        return self._reader(self._call(lambda: self.client.v1.terminal.readers.process_payment_intent(
            reader, {"payment_intent": intent}, self._opts(account, idempotency_key))))

    def cancel_reader_action(self, account, reader):
        return self._reader(self._call(lambda: self.client.v1.terminal.readers.cancel_action(
            reader, {}, self._opts(account))))

    def retrieve_intent(self, account, intent):
        return self._intent(self._call(lambda: self.client.v1.payment_intents.retrieve(
            intent, {"expand": ["latest_charge"]}, self._opts(account))))

    def cancel_intent(self, account, intent, *, idempotency_key):
        return self._intent(self._call(lambda: self.client.v1.payment_intents.cancel(
            intent, {}, self._opts(account, idempotency_key))))

    # ---------- refunds ----------
    def refund(self, account, *, intent, amount_cents, idempotency_key, metadata):
        return self._refund(self._call(lambda: self.client.v1.refunds.create(
            {"payment_intent": intent, "amount": amount_cents, "refund_application_fee": True, "metadata": metadata},
            self._opts(account, idempotency_key))))

    def refund_on_reader(self, account, *, reader, intent, amount_cents, idempotency_key, metadata):
        return self._reader(self._call(lambda: self.client.v1.terminal.readers.refund_payment(
            reader, {"payment_intent": intent, "amount": amount_cents, "refund_application_fee": True,
                     "metadata": metadata}, self._opts(account, idempotency_key))))

    def retrieve_refund(self, account, refund):
        return self._refund(self._call(lambda: self.client.v1.refunds.retrieve(refund, options=self._opts(account))))

    # ---------- test mode ----------
    def simulate_card_tap(self, account, reader, *, card):
        if not self.test_mode:
            raise ProviderError("Simulated cards are only available in test mode", code="not_test_mode")
        kind, number = TEST_CARDS[card]
        return self._reader(self._call(lambda: self.client.v1.test_helpers.terminal.readers.present_payment_method(
            reader, {"type": kind, kind: {"number": number}}, self._opts(account))))

    # ---------- webhooks ----------
    def verify_webhook(self, payload, signature_header):
        if not self.webhook_secret:
            raise ProviderError("Webhook secret is not configured", code="webhook_not_configured")
        try:
            event = stripe.Webhook.construct_event(payload, signature_header, self.webhook_secret)
        except (ValueError, stripe.SignatureVerificationError) as e:
            raise ProviderError("Invalid webhook signature", code="invalid_signature") from e
        return _d(event)

