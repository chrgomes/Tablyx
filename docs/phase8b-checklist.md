# Phase 8b: trials, read-only accounts and billing

Phase 8 (SaaS super-administration, spec section 15) comes in three parts:
* **8a:** the platform portal and its staff accounts, tenants, plans, feature entitlements and limits.
* **8b (this one):** trials, read-only accounts, invoices, billing by hand, and Stripe Billing in test mode.
* **8c:** usage monitoring, platform reporting, consent-based support access and the full audit views.

**Gate: "a trial runs out, the account goes read-only, a payment reactivates it"**: met for billing by hand. The Stripe
flow passes its tests with recorded test-mode payloads; **a live Stripe test-mode run waits for the Stripe hold to
lift** (with the legal review of Stripe Connect, per the spec).
* Checked by `tests/test_billing_8b.py` (15 tests) and the `e2e/billing8b.mjs` browser walkthrough.

## To confirm

These were chosen to get going. Each is one constant or table in `modules/platform/billing.py`.

| Item | Chosen | Note |
| --- | --- | --- |
| Grace after a failed payment, or after a hand-paid period ends | 7 days (`GRACE_DAYS`) | Then read-only |
| Tax on Tablyx invoices | GST 5% or HST (ON 13%, NS 14%, NB/NL/PE 15%) by the restaurant's province (`GST_HST_BPS`). PST and QST are not charged | **Confirm with the accountant** (place of supply, registration) before invoicing for real, or switch to Stripe Tax |
| Beta testers | Free until `beta_until`. Their trial runs at least to the day after, so they are never read-only before that date | |
| Trial reminders | 4 days and 1 day before the end (days 10 and 13 of 14), by email to the owner | The email provider test is on hold; without SMTP the message is recorded as skipped |
| Tenants from before 8b | Active with no end date (beta testers: trialing from their sign-up date, so the beta date still applies) | |

## Acceptance criteria

| Criterion | Status | Where |
| --- | --- | --- |
| A new sign-up starts a 14-day trial, sees the days left, and gets reminders on days 10 and 13 | Done | `create_tenant` starts the trial (sign-up and portal onboarding). The admin app shows "Free trial: N days left" with **Choose a plan**. The billing job emails the owner once per reminder |
| At trial end with no plan, the tenant becomes read-only: new orders are refused on every channel; open orders can be finished; reports and exports work | Done | `billing.ensure_can_take_orders` in order creation (POS, takeout, QR, online, delivery apps) and catering (staff and public requests): 403 `account_read_only`. The online store shows as not accepting orders and checkout returns `store_paused`; a QR table with no open order returns `qr_disabled`. Items, payments, closing, refunds, sign-in, reports and exports are untouched |
| A manual "mark paid" moves a read-only or past-due tenant to Active and is audited | Done | Portal: restaurant page → **Billing** → **Record a payment** (an invoice and its payment in one step) or **New invoice** then **Mark paid**. Audited as `billing.invoice_created` and `billing.marked_paid` with the reference |
| The Stripe Billing flow (checkout, customer portal, webhooks) passes tests with recorded Stripe test-mode payloads, including bad signatures and repeated events | Done (live test on hold) | `POST /subscription/checkout`, `POST /subscription/portal`, `POST /billing/stripe/webhook`. Tests sign recorded payloads with a test secret: bad and missing signatures (400), repeats (`duplicate`), late older events (`ignored`), unknown customers |
| A failed payment moves the tenant to Past due, then to Read-only after 7 days | Done | `invoice.payment_failed` (and a Stripe subscription status of `past_due`) starts 7 days of grace, counted from the first failure; Stripe's retries do not reset it. `invoice.paid` makes it active again |
| The owner sees their invoices on a Billing page | Done | `/admin/billing` (permission `subscription.manage`, Owner only): state, monthly price with GST/HST, pay by card (when Stripe is on) or the e-transfer note, the Stripe billing portal, and invoices with Stripe's page and PDF |

## Billing states

The state is worked out from the stored dates on every request, so access never waits for the background job. The job
(in the worker, about once a minute) stores the change, writes the platform audit log and sends the email.

| State | Meaning | Orders | Banner (admin app; the POS shows only past due and read-only) |
| --- | --- | --- | --- |
| `beta` | A beta tester before `beta_until` | Yes | None |
| `trialing` | 14-day trial | Yes | Free trial: N days left |
| `active` | Paid (Stripe subscription, or by hand through `paid_through`), or from before 8b | Yes | None |
| `past_due` | A payment failed, or a hand-paid period ended | Yes, for 7 days | Pay within N days |
| `read_only` | Trial ended, grace ended, or the Stripe subscription ended, was unpaid or paused | **No new orders** | Read-only, with the reason |

Suspension (8a) is separate and stronger: it stops sign-in too.

## Billing by hand (until the Stripe hold lifts)

1. The owner's Billing page says to pay by Interac e-Transfer or cheque.
2. In the portal, open the restaurant → **Billing** → **Record a payment**. The period starts today by default and
   runs one month; the amount defaults to the plan's price plus extra locations; GST/HST is added by province
   (**Tax province** changes it, audited).
3. The restaurant is active through the end of the period. When it ends without a new payment it becomes past due,
   then read-only after 7 days.
4. **Extend trial** (a trial, or a trial that has ended) sets a new end date, with a reason.
5. **Invoices** (portal menu) lists every invoice, with the open total.

Invoice numbers are `TBX-000001` onward (a database sequence). Stripe invoices are stored under the same numbering
with Stripe's hosted page and PDF links.

## Stripe Billing (test mode, when the hold lifts)

Tablyx never sees card details: Checkout and the customer portal are Stripe's pages.
1. Set `POS_STRIPE_SECRET_KEY=sk_test_...` and `POS_STRIPE_BILLING_WEBHOOK_SECRET=whsec_...` (a separate endpoint
   from the Connect one), and `POS_PUBLIC_APP_URL` for the return links.
2. In the Stripe dashboard (test mode), add a webhook endpoint `https://<host>/api/v1/billing/stripe/webhook` with
   the events `checkout.session.completed`, `invoice.paid`, `invoice.payment_failed`, `invoice.finalized`,
   `invoice.updated`, `invoice.voided`, `customer.subscription.created`, `customer.subscription.updated` and
   `customer.subscription.deleted`. Turn on the customer portal.
3. Portal → **Plans** → **Sync to Stripe** for each plan. This makes a product and monthly CAD prices (base, and per
   extra location). After a price change, sync again: Stripe prices cannot change, so a new one is made for new
   subscriptions.
4. The owner opens **Billing** → **Pay by card**, pays with a test card (4242 4242 4242 4242), and comes back. The
   webhook links the subscription, stores the invoice and makes the account active.
5. To try a failure: a test card that declines on renewal, or **Stripe → Subscriptions → Update** to a past due
   state. Check past due, then read-only after the grace.

Without the keys, Checkout and the portal return 409 `billing_unavailable` and the webhook returns 404.

## Data
* `tenant_subscriptions` (tenant data, RLS): state, reason, trial end, grace end, `paid_through`, tax province, Stripe
  customer and subscription ids and status, period end, last Stripe event time (for ordering), reminders sent.
* `subscription_invoices` (tenant data, RLS): number, status (open, paid, void, uncollectible), period, plan,
  subtotal, tax lines, total, province, payment (`stripe` or `manual`, method, reference), Stripe links.
* `billing_events` (platform data): each Stripe event id once, with its result, so a repeat changes nothing.
* `plans` gains `stripe_product_id`, `stripe_price_id`, `stripe_extra_location_price_id`.
* Functions: `platform_invoices()` (all invoices, for the portal), `billing_resolve_tenant()` (a Stripe customer to its
  tenant), `billing_tenants()` (for the job; skips suspended and cancelled). `platform_tenant_overview()` gains the
  billing columns for the list filters and flags (`trial_ending`, `past_due`, `read_only`).

## Permissions
* Restaurant: `subscription.manage` (Owner): Billing page, invoices, Checkout, the Stripe portal.
* Platform: `billing.manage` (owner, billing): invoices, payments, voids, trials, tax province. Plan sync needs
  `plans.manage`. Support staff can see billing but change nothing.
