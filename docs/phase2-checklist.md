# Phase 2: Stripe Terminal and Payment Integration

Decisions (confirmed with the product owner):
* **Merchant model:** Stripe Connect with direct charges. Each restaurant is the merchant of record on its
  own Stripe account.
* **In-person cards:** Stripe Terminal smart readers (WisePOS E, S700) driven from the web POS. Tap to Pay
  on iPhone and Android follows as a separate step, because it needs native apps, Apple's entitlement and
  real devices.
* **Gift cards:** deferred to Phase 6, together with loyalty, because they need a stored-value ledger.

| Area | Status | Where |
| --- | --- | --- |
| Provider-independent payment layer | Done | `payments/provider.py`, `gateway.py` |
| Stripe implementation (Connect, Terminal, refunds, webhooks) | Done, live run pending a test key | `payments/stripe_provider.py` |
| Merchant onboarding, verification status, platform fee | Done | `/restaurants/{id}/merchant-account*`, admin **Payments** |
| Reader registration, pairing, status, default reader per terminal | Done | `/readers`, admin **Payments** and **Devices** |
| Payment initiation, success, decline, pending, timeout, cancel (void) | Done | `payments/service.py`, POS checkout |
| Cash with tendered amount and change | Done | POS checkout |
| Cash rounding to the nearest 5¢ (no pennies) | Done | cash payments and cash refunds; the bill is settled in full, the rounding is recorded on the payment and shown on the receipt |
| Tips (location presets plus custom) | Done | location payment settings, POS checkout |
| Split payments and split bills (even, by seat, by items, custom amount) | Done | `POST /orders/{id}/split`, POS checkout |
| Refunds and partial refunds (manager approval; Interac in person on the reader) | Done | `/payments/{id}/refunds`, POS ticket, admin **Transactions** |
| Receipts (GST/HST/QST numbers, EMV fields), print view | Done | `/orders/{id}/receipt`, `/pos/receipt/:id` |
| Transaction history with totals and event trail | Done | `/payments`, admin **Transactions** |
| Webhook processing, de-duplication, reconciliation | Done | `/webhooks/stripe`, `/payments/reconcile` |
| Idempotency and immutable history | Done | `client_payment_id`, provider idempotency keys, `payment_events` (insert-only) |
| Tap to Pay (iOS/Android native) | Not started | needs a Mac with Xcode, Apple's Tap to Pay entitlement, and test devices |
| Online card payments (Payment Element) | Phase 4 | interface ready (`card_online`) |
| Gift cards | Phase 6 | — |

## Verification
* `pytest`: 68 tests in total, including 20 payment tests. They cover cash and change, tips, idempotent
  retries, auto-close, even/seat/item splits, the card flow on a simulated reader (success, decline then
  retry, cancel, reader error), card and Interac refunds, manager approval, totals guards, transaction
  history and permissions, cross-tenant isolation, insert-only history at the database level, webhook
  signatures (real Stripe verification), and webhook processing and de-duplication. The Stripe side of
  these tests is an in-memory test double (`tests/payment_double.py`).
* `tests/test_stripe_live.py` runs the real Stripe code against Stripe test mode with the simulated reader.
  It runs when `POS_STRIPE_SECRET_KEY` (sk_test_…) and `POS_STRIPE_TEST_ACCOUNT` (an onboarded test
  connected account) are set, and is **skipped until a key is provided**.
* `e2e/smoke.mjs` now continues through checkout. It splits the bill two ways, adds a 15% tip, takes cash
  with change, takes the second share, prints the receipt, confirms the table frees up, and checks the
  back-office Transactions and Payments pages.

## To turn on card payments (Stripe test mode)
1. In the platform's Stripe account (test mode), enable Connect and copy the test secret key.
2. Set `POS_STRIPE_SECRET_KEY=sk_test_…` and `POS_STRIPE_WEBHOOK_SECRET=whsec_…`. For webhooks, add a
   Connect webhook endpoint at `https://<api-host>/api/v1/webhooks/stripe` for the event types
   `payment_intent.*`, `terminal.reader.action_*`, `refund.*`, `charge.refund.updated` and
   `account.updated`, or use `stripe listen --forward-connect-to …` locally. Without webhooks, the POS
   polling and reconcile still settle every payment.
3. As the owner, go to **Payments → Set up card payments** and complete Stripe's test onboarding.
4. **Add reader** with pairing code `simulated-wpe`, then pick it for the terminal on **Devices**.
5. On the POS, choose Pay → Card, then use the test-mode buttons to present a Visa, Interac or declined card.

## Open items before going live
* Legal review of the merchant agreements and platform-fee terms (the spec requires this before live funds).
* Pin `POS_STRIPE_API_VERSION`. Production refuses test keys and requires a webhook secret.
* Order real readers. Tap to Pay native apps.
