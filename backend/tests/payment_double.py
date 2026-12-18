"""In-memory stand-in for Stripe, for automated tests only. It follows the behaviour of Stripe's
test mode (simulated reader, test cards, Interac in-person refunds) closely enough to drive the
payment service through every path; the real StripeProvider is exercised by test_stripe_live.py
when a test-mode key is available."""
import itertools
from dataclasses import replace

from app.modules.payments.provider import (
    AccountInfo, CardDetails, IntentResult, IntentStatus, PaymentProvider, ProviderError, ReaderAction, ReaderInfo,
    RefundResult,
)

_n = itertools.count(1)


def _id(prefix: str) -> str:
    return f"{prefix}_test{next(_n):06d}"


class FakeStripe(PaymentProvider):
    code = "stripe"
    test_mode = True

    def __init__(self):
        self.accounts: dict[str, AccountInfo] = {}
        self.locations: set[str] = set()
        self.readers: dict[str, ReaderInfo] = {}
        self.intents: dict[str, IntentResult] = {}
        self.refunds: dict[str, RefundResult] = {}
        self.refunds_by_intent: dict[str, int] = {}
        self.idem: dict[str, object] = {}
        self.calls: list[str] = []
        self.fail_next: str | None = None

    def _maybe_fail(self, name: str):
        self.calls.append(name)
        if self.fail_next == name:
            self.fail_next = None
            raise ProviderError("Reader is offline", code="terminal_reader_offline")

    # accounts
    def create_account(self, *, country, email, business_name, idempotency_key, metadata):
        if idempotency_key in self.idem:
            return self.idem[idempotency_key]
        a = AccountInfo(provider_ref=_id("acct"), charges_enabled=False, payouts_enabled=False,
                        details_submitted=False, requirements_due=["external_account", "tos_acceptance.date"])
        self.accounts[a.provider_ref] = self.idem[idempotency_key] = a
        return a

    def complete_onboarding(self, acct: str):
        self.accounts[acct] = replace(self.accounts[acct], charges_enabled=True, payouts_enabled=True,
                                      details_submitted=True, requirements_due=[])

    def retrieve_account(self, account):
        return self.accounts[account]

    def onboarding_link(self, account, *, refresh_url, return_url):
        return f"https://connect.stripe.com/setup/s/{account}"

    def dashboard_link(self, account):
        return "https://dashboard.stripe.com/test/"

    # readers
    def ensure_terminal_location(self, account, *, existing, display_name, address, idempotency_key):
        if existing in self.locations:
            return existing
        tml = _id("tml")
        self.locations.add(tml)
        return tml

    def register_reader(self, account, *, registration_code, label, location, metadata):
        if registration_code not in ("simulated-wpe", "simulated-s700"):
            raise ProviderError("Invalid registration code", code="resource_missing")
        r = ReaderInfo(provider_ref=_id("tmr"), label=label, device_type="simulated_wisepos_e",
                       serial_number="SIM-0001", online=True, livemode=False)
        self.readers[r.provider_ref] = r
        return r

    def retrieve_reader(self, account, reader):
        return self.readers[reader]

    def delete_reader(self, account, reader):
        self.readers.pop(reader, None)

    # intents
    def create_card_present_intent(self, account, *, amount_cents, currency, application_fee_cents, description,
                                   idempotency_key, metadata):
        self._maybe_fail("create_intent")
        if idempotency_key in self.idem:
            return self.idem[idempotency_key]
        i = IntentResult(provider_ref=_id("pi"), status=IntentStatus.REQUIRES_PAYMENT_METHOD, amount_cents=amount_cents,
                         amount_received_cents=0, currency=currency, livemode=False,
                         application_fee_cents=application_fee_cents or None)
        self.intents[i.provider_ref] = self.idem[idempotency_key] = i
        return i

    def create_online_intent(self, account, *, amount_cents, currency, application_fee_cents, description,
                             receipt_email, idempotency_key, metadata):
        self._maybe_fail("create_online_intent")
        if idempotency_key in self.idem:
            return self.idem[idempotency_key]
        ref = _id("pi")
        i = IntentResult(provider_ref=ref, status=IntentStatus.REQUIRES_PAYMENT_METHOD, amount_cents=amount_cents,
                         amount_received_cents=0, currency=currency, livemode=False,
                         application_fee_cents=application_fee_cents or None, client_secret=f"{ref}_secret_test")
        self.intents[ref] = self.idem[idempotency_key] = i
        return i

    # test helper: the customer completes the Payment Element in their browser
    def confirm_online(self, intent: str, *, card: str = "visa", wallet: str | None = None):
        i = self.intents[intent]
        if card == "declined":
            self.intents[intent] = replace(i, failure_code="card_declined", failure_message="Your card was declined.")
        else:
            self.intents[intent] = replace(i, status=IntentStatus.SUCCEEDED, amount_received_cents=i.amount_cents,
                                           card=CardDetails(brand=card, last4="4242", funding="credit", network=card,
                                                            wallet=wallet))
        return self.intents[intent]

    def process_on_reader(self, account, *, reader, intent, idempotency_key):
        self._maybe_fail("process")
        r = self.readers[reader]
        if r.action and r.action.status == "in_progress":
            raise ProviderError("Reader is busy", code="terminal_reader_busy")
        self.readers[reader] = replace(r, action=ReaderAction(type="process_payment_intent", status="in_progress",
                                                              payment_intent=intent))
        return self.readers[reader]

    def cancel_reader_action(self, account, reader):
        r = self.readers[reader]
        if not r.action or r.action.status != "in_progress":
            raise ProviderError("No action in progress", code="terminal_reader_action_not_found")
        self.readers[reader] = replace(r, action=None)
        return self.readers[reader]

    def retrieve_intent(self, account, intent):
        return self.intents[intent]

    def cancel_intent(self, account, intent, *, idempotency_key):
        i = self.intents[intent]
        if i.status == IntentStatus.SUCCEEDED:
            raise ProviderError("PaymentIntent has already succeeded", code="payment_intent_unexpected_state")
        self.intents[intent] = replace(i, status=IntentStatus.CANCELED)
        return self.intents[intent]

    # refunds
    def refund(self, account, *, intent, amount_cents, idempotency_key, metadata):
        if idempotency_key in self.idem:
            return self.idem[idempotency_key]
        i = self.intents[intent]
        if self.refunds_by_intent.get(intent, 0) + amount_cents > i.amount_received_cents:
            raise ProviderError("Refund exceeds charge", code="charge_already_refunded")
        self.refunds_by_intent[intent] = self.refunds_by_intent.get(intent, 0) + amount_cents
        r = RefundResult(provider_ref=_id("re"), status="succeeded", amount_cents=amount_cents)
        self.refunds[r.provider_ref] = self.idem[idempotency_key] = r
        return r

    def refund_on_reader(self, account, *, reader, intent, amount_cents, idempotency_key, metadata):
        r = self.readers[reader]
        self.readers[reader] = replace(r, action=ReaderAction(type="refund_payment", status="in_progress",
                                                              payment_intent=intent))
        self._pending_reader_refund = (reader, intent, amount_cents)
        return self.readers[reader]

    def tap_for_refund(self):
        reader, intent, amount = self._pending_reader_refund
        re = RefundResult(provider_ref=_id("re"), status="succeeded", amount_cents=amount)
        self.refunds[re.provider_ref] = re
        self.readers[reader] = replace(self.readers[reader], action=ReaderAction(
            type="refund_payment", status="succeeded", payment_intent=intent, refund=re.provider_ref))

    def retrieve_refund(self, account, refund):
        return self.refunds[refund]

    # test helper: the customer taps a card
    def simulate_card_tap(self, account, reader, *, card):
        r = self.readers[reader]
        if not r.action or r.action.status != "in_progress":
            raise ProviderError("Reader has no action", code="terminal_reader_action_not_found")
        pi = r.action.payment_intent
        i = self.intents[pi]
        if card in ("declined", "insufficient_funds"):
            self.intents[pi] = replace(i, failure_code="card_declined", failure_message="Your card was declined.")
            self.readers[reader] = replace(r, action=replace(r.action, status="failed", failure_code="card_declined",
                                                             failure_message="Your card was declined."))
        else:
            interac = card == "interac"
            self.intents[pi] = replace(i, status=IntentStatus.SUCCEEDED, amount_received_cents=i.amount_cents,
                                       card=CardDetails(brand="interac" if interac else card, last4="4242",
                                                        funding="debit" if interac else "credit",
                                                        network="interac" if interac else card,
                                                        entry_mode="contactless_emv",
                                                        receipt={"application_preferred_name": "VISA CREDIT",
                                                                 "dedicated_file_name": "A0000000031010",
                                                                 "authorization_code": "123456"},
                                                        interac=interac))
            self.readers[reader] = replace(r, action=replace(r.action, status="succeeded"))
        return self.readers[reader]

    def verify_webhook(self, payload, signature_header):
        raise NotImplementedError
