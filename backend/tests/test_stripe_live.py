"""Runs the real StripeProvider against Stripe test mode with Stripe's simulated reader.

Skipped unless both are set:
  POS_STRIPE_SECRET_KEY   a test-mode platform key (sk_test_...)
  POS_STRIPE_TEST_ACCOUNT a connected account (acct_...) on that platform that has finished
                          test-mode onboarding (charges enabled)
"""
import os
import time
import uuid

import pytest

from app.modules.payments.provider import Address, IntentStatus
from app.modules.payments.stripe_provider import StripeProvider

KEY = os.environ.get("POS_STRIPE_SECRET_KEY", "")
ACCT = os.environ.get("POS_STRIPE_TEST_ACCOUNT", "")
pytestmark = pytest.mark.skipif(not (KEY.startswith("sk_test_") and ACCT), reason="needs a Stripe test-mode key")


@pytest.fixture(scope="module")
def stripe_live():
    return StripeProvider(KEY, None, ca_bundle=os.environ.get("POS_STRIPE_CA_BUNDLE"))


def wait_for(fn, check, timeout=20):
    end = time.time() + timeout
    while True:
        v = fn()
        if check(v) or time.time() > end:
            return v
        time.sleep(1)


def test_account_is_ready(stripe_live):
    assert stripe_live.retrieve_account(ACCT).charges_enabled


def test_simulated_reader_payment_and_refund(stripe_live):
    run = uuid.uuid4().hex[:12]
    tml = stripe_live.ensure_terminal_location(
        ACCT, existing=None, display_name="Live test", idempotency_key=f"tml-{run}",
        address=Address(line1="1 King St W", city="Toronto", state="ON", postal_code="M5H 1A1"))
    reader = stripe_live.register_reader(ACCT, registration_code="simulated-wpe", label=f"Test {run}", location=tml,
                                         metadata={"test": run})
    try:
        intent = stripe_live.create_card_present_intent(
            ACCT, amount_cents=1234, currency="cad", application_fee_cents=0, description="Live test",
            idempotency_key=f"pi-{run}", metadata={"test": run})
        assert intent.status == IntentStatus.REQUIRES_PAYMENT_METHOD
        stripe_live.process_on_reader(ACCT, reader=reader.provider_ref, intent=intent.provider_ref,
                                      idempotency_key=f"proc-{run}")
        stripe_live.simulate_card_tap(ACCT, reader.provider_ref, card="visa")
        done = wait_for(lambda: stripe_live.retrieve_intent(ACCT, intent.provider_ref),
                        lambda i: i.status == IntentStatus.SUCCEEDED)
        assert done.status == IntentStatus.SUCCEEDED and done.amount_received_cents == 1234
        assert done.card and done.card.last4 and done.card.brand
        refund = stripe_live.refund(ACCT, intent=intent.provider_ref, amount_cents=234, idempotency_key=f"re-{run}",
                                    metadata={"test": run})
        assert refund.amount_cents == 234 and refund.status in ("succeeded", "pending")
    finally:
        stripe_live.delete_reader(ACCT, reader.provider_ref)
