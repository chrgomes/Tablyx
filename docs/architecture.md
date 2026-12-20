# Architecture

## Overview

```
 Browsers / tablets / phones (PWA)            Native shells (Phase 2: Stripe Terminal SDK)
   /admin  back office  ─┐                      iOS Tap to Pay · Android Tap to Pay · readers
   /pos    terminal     ─┼──  HTTPS JSON  ──►  FastAPI modular monolith  ──►  PostgreSQL 16
   /kds    (Phase 3)    ─┤     /api/v1           (one process, domain modules)   (RLS per tenant)
   /order  (Phase 4)    ─┤
   /platform (Phase 8)  ─┘
```

* **Modular monolith.** One deployable API, organised into domain modules under `backend/app/modules/`
  (auth, tenants, locations & taxes, employees & roles, devices, menu, tables, orders, payments, audit).
  Modules talk to each other through service functions, never through each other's routers. Splitting a
  module out later is possible, but not planned for the MVP.
* **One PWA, separate experiences.** `frontend/src/app/{admin,pos}` are lazily loaded shells that share
  `core/` (API client, sessions, models) and `shared/` (UI components). Each experience ships as its own
  chunk. The customer portal (Phase 4) is the main candidate to become a separate build, for branding
  and bundle size.

## Tenant hierarchy

```
Tenant (company / SaaS customer)        ← isolation boundary, subscription
 └─ Restaurant (brand)                  ← menus, products and modifier groups belong to a restaurant
     └─ Location                        ← province → taxes; devices, tables, orders, staff access
         ├─ Devices (POS terminals)
         ├─ Floor areas → Tables
         ├─ Tax rates (GST/HST/PST/QST…) → tax categories
         └─ Orders → items → modifiers; order taxes
Employees + Roles (tenant-wide; access scoped to locations, or "all locations")
```

## Tenant isolation (defence in depth)

1. Every tenant-owned table has `tenant_id` and a PostgreSQL **row-level security** policy:
   `tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid`.
2. The API connects as `pos_app`, which **does not own** the tables, so the policies always apply.
   Migrations run as `pos_owner`.
3. Each request authenticates, then binds its session to the tenant. A SQLAlchemy `after_begin` hook
   runs `set_config('app.tenant_id', …, true)` at the start of every transaction, so commits inside a
   request never lose the tenant context.
4. Without a tenant context a query returns no rows, and writes into another tenant fail inside
   PostgreSQL. Tests cover both cases (`tests/test_isolation.py`).
5. Sign-in starts before the tenant is known. A narrow `SECURITY DEFINER` function
   (`auth_resolve_employee_email`) maps an email to `(employee_id, tenant_id)` only.
6. Rows of another tenant are indistinguishable from missing rows (404).

## Authentication and authorization

| Who | How | Token |
| --- | --- | --- |
| Back office | email + password (argon2id), lockout after 5 failures | 15-min JWT access token in memory; rotating refresh token in an HttpOnly, SameSite=Strict cookie scoped to `/api/v1/auth`. Reusing a rotated token revokes the whole chain. |
| Terminal (device) | registered by a manager signed in on the device | long-lived signed device credential in an HttpOnly cookie. Revocable: its id hash is stored, and disabling the device ends its sessions at once. |
| Staff on a terminal | PIN (4–8 digits) on a registered device | POS-scope JWT bound to the device and its location; auto-lock after 5 idle minutes; per-device PIN lockout. |

* **PINs** are stored as a keyed HMAC (server-side pepper, scoped to the tenant). This keeps them unique
  per tenant and allows an indexed lookup, while a leaked table alone cannot be reversed.
* **Permissions** are codes (`app/core/permissions.py`) grouped into roles. Five system roles are seeded
  per tenant (Owner, Manager, Server, Cashier, Kitchen). Custom roles are supported.
* **Escalation guards:** nobody can grant permissions or all-location access they do not hold. The Owner
  role is immutable, and the last owner-level account cannot be deactivated or demoted.
* **Manager approval:** voids, discounts and transfers need the permission. Without it, the request can
  carry a manager's PIN. The approver is checked server-side and recorded in the audit log.

## Orders

All ordering channels go through `modules/orders/service.py`, so pricing and rules live in one place.

* **Snapshots:** order lines copy the name, price, modifiers and tax category, so menu edits never change history.
* **Pricing** (`orders/pricing.py`, pure functions, integer cents):
  * Menu prices are tax-exclusive.
  * An order discount is allocated across tax categories by largest remainder.
  * Each tax rate is applied once to its aggregated base and rounded half-up.
* **Concurrency:** mutations take `SELECT … FOR UPDATE` on the order, and `version` is an optimistic-lock
  column (a conflict returns 409).
* **Idempotency:** `client_order_id` is unique per tenant. Retries return the original order; this is
  also the basis for offline sync later.
* **Lifecycle:** `open ⇄ held → closed | voided`. Items go `pending → sent → (voided)`. Pending items can
  be edited freely. Sent items can only be voided, with a reason and permission.
* **Tables:** occupancy is derived from open orders and never stored, so it cannot drift.
* **Payments:** `paid_cents`, `tip_cents`, `refunded_cents` and `payment_status` are derived by the payment
  module from succeeded payments; nothing else writes them. An order closes by itself once it is fully paid
  and nothing is waiting to be sent. Discounts or voids that would bring the total below what was paid are
  refused (`total_below_paid`): refund first.

## Canadian tax

Each tenant gets three tax categories (prepared food & beverages, alcohol, zero-rated/exempt). Each new
location gets its province's default rates, flagged `needs_review`:

* GST 5%; HST: ON 13%, NS 14%, NB/NL/PE 15%
* QC: GST + QST 9.975%
* BC: GST + PST 10% (alcohol only)
* MB: GST + RST 7%
* SK: GST + PST 6% (food) + LCT 10% (alcohol)

Owners or their accountants confirm or edit the rates in the back office. Rules that are not flat rates
are documented but not automated yet, for example Ontario's point-of-sale rebate on prepared food of
$4 or less.

## Payments (Phase 2)

**Merchant model: Stripe Connect, direct charges.** Each restaurant has its own connected Stripe account
(full Stripe Dashboard, Stripe-collected verification). The restaurant is the merchant of record. Card sales
settle straight to its bank account, and it pays Stripe's fees. The platform never holds restaurant funds.
An optional platform fee per card payment (`platform_fee_bps` + `platform_fee_fixed_cents` on the merchant
account) is taken as a Stripe application fee. It is set by the platform, never by the tenant, and refunds
return it proportionally. Onboarding uses Stripe-hosted account links, so identity and bank details never
reach this system.

**Card-present: Stripe Terminal smart readers, server-driven.** The backend creates a PaymentIntent on the
restaurant's account (`card_present` + `interac_present`, automatic capture) and tells the reader to collect
it. The POS never handles card data. It polls `POST /payments/{id}/sync`, which asks Stripe for the
payment's real state (PaymentIntent and reader action). Signed webhooks do the same server-side. Tap to Pay
on iPhone and Android needs the native apps (a later step, run on real devices). Browser NFC cannot accept
cards and is not used.

**Rules**
* A card payment succeeds only when Stripe says so. Webhook payloads are treated as hints, and the object is
  re-read from Stripe before anything changes. Cash is recorded by staff at once.
* Every provider call carries an idempotency key derived from our record id (`pay-{id}-intent`,
  `ref-{id}`), and terminals send `client_payment_id` / `client_refund_id`, so retries never double-charge.
* A payment row is one attempt. Declined, failed or cancelled attempts stay on record, and a retry is a
  new payment. Every state change writes a `payment_events` row. The runtime database role may only
  INSERT and SELECT that table, and may not delete payments or refunds.
* The reader is reserved while a payment is in flight, and in-flight amounts count against the balance, so
  an order cannot be over-collected. A payment the reader drops or the customer abandons is failed or
  cancelled (`card_payment_timeout_seconds`).
* Refunds need `payments.refund` or a manager PIN. Interac debit refunds must be done in person, so they
  run on a reader with the customer's card (`refund_payment`). Other cards are refunded through the API.
  A refund reduces the bill part of a payment first, then its tip.
* Tips are chosen on the POS screen (presets per location plus custom) and charged with the payment.
* Cash rounding: Canada has no pennies, so a cash payment's total (amount + tip) is rounded to the nearest 5¢
  (1–2¢ down, 3–4¢ up, 6–7¢ down, 8–9¢ up). The payment still settles `amount_cents` on the bill; the
  difference is stored in `rounding_cents` (−2 to +2) and the drawer receives the rounded cash. Cash refunds are
  rounded the same way. Card and online payments are never rounded.
* Split bills are quotes (`POST /orders/{id}/split`): even shares, per seat (each seat's items with their
  share of discount and tax, evened so they add up exactly), or selected items. Each share is then paid as
  a normal payment.
* Receipts carry the GST/HST (and QST) registration numbers, and for cards the EMV fields Stripe returns:
  application name, AID, authorization code and entry mode.
* Webhooks (`POST /webhooks/stripe`, a Connect endpoint) are de-duplicated in `webhook_events`, which holds
  ids and types only. A SECURITY DEFINER function `payments_resolve_tenant` maps a Stripe object id to its
  tenant, and the work then runs under that tenant's RLS context.
* No Stripe key configured means card payments are unavailable, with a clear reason. Nothing is simulated.
  In test mode, Stripe's own simulated reader (`simulated-wpe`) and test cards can be used from the POS.

**Reconciliation.** `POST /payments/reconcile` re-checks every in-flight card payment and pending refund at
a location with Stripe. Payout-level settlement reports come with reporting (Phase 7).

## Kitchen and fulfillment (Phase 3)

**Model.** `kitchen_stations` (per location, one default catch-all, optional printer), `kitchen_routes`
(product or category → station, or NULL for "not sent to the kitchen"), `kitchen_tickets` (one per station
per send, with snapshots of the order details) and `kitchen_ticket_items`, `kitchen_settings` (timer
thresholds and board options per location), `kitchen_printers` and `print_jobs`. Orders gain
`fulfillment_status`, `is_rush`, `ready_at` and `picked_up_at`. All tables are tenant-scoped under RLS.

**Device-only screens.** Kitchen displays (`kds`), expo displays (`expo`), takeout displays (`takeout`) and pickup boards (`display`)
authenticate with the device cookie alone (scope `device`, no employee). Their actions are audited against the device. They cannot use
PIN login, and the board endpoints are read-only. Expo is kept apart from the line: only an `expo` device may
hand orders over, undo a hand-off or rush a whole order; both kinds of kitchen screen run the same `/kds` app,
which shows the expo board or the station tickets by the role `GET /kds/config` reports. A `takeout` device runs
the same app and shows only orders that leave the building (`channel` not `dine_in`/`qr`): `GET /kds/takeout`
returns them with a lane (`counter`, `online`, `delivery`), due time, balance to collect and delivery status, plus
accepted scheduled orders not yet fired. It may hand over, undo and rush those orders only (dine-in orders answer 404).

**Real time.** `kitchen/realtime.py` sends `pg_notify('tablyx_events', {loc, topic})` inside the writing
transaction. One LISTEN connection per API process fans out to open `GET /events` streams for that location.
Streams end every 10 minutes so a revoked device is noticed when it reconnects. Clients also poll as a
fallback.

**Cloud printers.** Printers poll without a tenant. The SECURITY DEFINER function `kitchen_printer_tenant`
maps a printer id to its tenant only, then the secret is checked (constant-time compare) and the request
runs under RLS. Job claims use `FOR UPDATE SKIP LOCKED`.

**Bump bars.** Bump bars are read as keyboard input on the kitchen display (`core/bump-bar.ts`: key ids
are physical key codes plus modifiers, so they do not depend on the keyboard language). The key layout is
shared per location (`kitchen_settings.bump_keys`, validated against the known actions), and a screen may keep
its own layout in local storage until a newer shared layout arrives. Changes reach screens through a `config`
event on the stream, which also makes screens reload stations and timers.

**Printers through a terminal.** USB and Bluetooth printers (`protocol = terminal`) are attached to a POS or
kitchen device (`relay_device_id`). The server renders ESC/POS or StarPRNT bytes (`printing.py`) and that device's
browser claims and relays them (`/device-print/*`, `frontend/src/app/core/print-relay.ts`) over WebUSB, Web
Serial or Web Bluetooth. These requests use the device cookie and normal RLS; a device can only claim jobs of
printers attached to it. A `print` topic on the event stream wakes the terminal when a job is queued.

## Online ordering (Phase 4)

**Model.** `storefronts` (one per location: slug, branding, hours, ordering, payment, delivery, QR and message
options), `customers` (per tenant, Argon2id passwords), `promo_codes` and `promo_redemptions`, `table_sessions`
(at most one open per table) and `assistance_requests`, `delivery_integrations` (credentials Fernet-encrypted
with `POS_DATA_ENCRYPTION_KEY`, never returned) and `deliveries`, and `notifications` (outbox; no deletes).
Orders gain `online_state` (awaiting_payment → received → accepted, or rejected / canceled),
`fulfillment_type`, customer contact, `scheduled_for` / `promised_at` / `fire_at`, delivery address and fee,
promo code and `tracking_hash`. Tables gain `qr_token`. All under RLS.

**Public requests.** The portal and QR pages have no staff session. A public identifier is mapped to its
tenant by a narrow SECURITY DEFINER function (`storefront_resolve`, `table_qr_resolve`,
`order_track_resolve`, `delivery_integration_tenant`), then the request runs under that tenant's RLS like
any other. Tracking links carry an HMAC of the order id; only its SHA-256 is stored. QR guests get a
short-lived signed token naming the table and session, re-checked against the open session on every call.
Customer tokens name their tenant and a version (sign out everywhere). Checkout, joining a table and sign-up
are rate-limited.

**Same order, same rules.** Customer orders are built with the POS code (`orders.service.build_item`,
`recalculate`), so prices, modifiers, taxes and discounts match the POS exactly; a promo code becomes the
order's discount. The delivery fee is added to the taxable base in proportion to the items' tax categories.
Quotes are priced the same way and rolled back. Accepting an order sends it to the kitchen through
`kitchen.fire`, now or at `fire_at`.

**Payments.** An online order is saved as `awaiting_payment`, then a `card_online` payment and a Stripe
PaymentIntent are created on the restaurant's connected account (idempotent per order). The browser confirms
it with Stripe's Payment Element; the webhook (or the tracking page's read-back) moves the payment to
succeeded, which submits the order. Unpaid orders are cancelled after `POS_ONLINE_PAYMENT_MINUTES`.
Rejecting a paid order refunds it in full.

**Couriers.** `online/couriers.py` implements Uber Direct (OAuth client credentials) and DoorDash Drive (JWT
signed with the developer's secret) behind one interface. A courier is booked when the order reaches the
kitchen; status comes from webhooks (verified, then read back from the provider) and polling.

**Background jobs.** `online/jobs.py` runs in the API process: `online_due_tenants()` lists tenants with due
work, and each is handled in its own RLS-scoped session; rows are claimed with `SKIP LOCKED`.

## Catering (Phase 5)

**Model.** `catering_settings` (per location: deposit %, notice, quote validity, production lead time, delivery,
cancellation policy as JSON tiers, terms), `catering_packages` and `catering_package_items` (per restaurant),
and `catering_events` (per location, one per order: status, event and serve times, guests, contact, dietary
counts and notes, deposit, balance deadline, quote version and expiry, acceptance, the **policy snapshot** taken
at acceptance, cancellation). Order lines gain `catering_package_id` and `components` (the package's items times
the quantity). All under RLS; events cannot be deleted.

**One engine.** Every event owns an ordinary order with `channel = catering`. Lines are priced by the POS code
(`build_item`, `recalculate`), payments are ordinary payments (cash, terminal, or `card_online` from the quote
page), refunds are ordinary refunds. The payment service calls back into catering when a payment succeeds
(deposit met → confirmed) or a refund settles (a cancelled event's charge comes down). Kitchen tickets come from
`kitchen.fire`; a package line becomes one ticket line per component, routed by the component's menu item.

**Customer link.** `/catering/<token>`: the token is an HMAC of the event id; only its SHA-256 is stored and
`catering_resolve()` maps it to the tenant. Staff drafts are not visible until a quote is sent.

**Cancellation.** The tier for the hours of notice decides what is kept (`none`, `deposit`, `percent`, `all`).
Online card payments above that are refunded at once (newest first); the rest is refunded at the POS. The
order's lines are voided and replaced by a "Cancellation charge" equal to what is kept (or what is still paid,
until the in-person refunds are made), so the order closes, stays open for what is owed, or is voided.

**Jobs.** `catering_due_tenants()` adds tenants with quotes to expire, confirmed events due in the kitchen, and
balance reminders to send; they run in the Phase 4 job loop.

## Inventory, customers and staff (Phase 6)

**Inventory model.** `inventory_items` (per tenant: stock unit, purchase unit and pack size, weighted-average cost
in fractional cents, default supplier), `inventory_stock` (per item and location: on hand, reorder point, par
level, low-stock flag), `recipe_lines` (per product, per variant or per modifier, in any unit compatible with the
item's), `stock_movements` (append-only ledger: sale, sale return, waste, adjustment, receive, count; quantity,
value and on-hand after), `suppliers`, `purchase_orders` and `purchase_order_lines`. The ledger, the loyalty events
and the cash drawer movements are append-only: the app role has no UPDATE or DELETE on them.

**Deduction follows the kitchen.** `kitchen.fire` (every channel: POS, online, QR tables, catering) deducts the
recipe of each item it sends, before printing. `item_voided` returns the stock if no ticket was started for the
item, otherwise records it as waste; `order_voided` does the same for the whole order. Variant recipe lines replace
the product's general line for the same item; modifier recipes add to it; catering packages deduct their
components. Receiving (directly or from a purchase order) updates the weighted-average cost. Stock can go below
zero (the kitchen is never blocked); a live `inventory` event updates open screens.

**Customers.** One `customers` table serves online accounts (Phase 4) and profiles created at the POS or in the
back office (no password). Visit statistics (count, spend, first and last visit) are recomputed from paid orders
whenever an attached order's payment status changes. Segments are queries (new, regulars, top 10% spenders,
lapsed, birthday this month, reward ready, marketing consent, online account). Marketing consent is recorded with
its time and source (CASL); the CSV export contains consented customers only and is audited. Claiming a
passwordless profile when signing up online does not reveal earlier orders: an account sees online orders placed
since `account_created_at`.

**Stamp card.** `loyalty_programs` (one per tenant), `loyalty_accounts` (per customer) and `loyalty_events`.
`payments.recompute_order` calls `customers.payment_changed`: an order that becomes paid earns one stamp (once:
a unique index on earn events per order) if it meets the minimum spend and its channel is enabled; a refunded
order takes it back. Every N stamps make a reward, applied as an order discount (a free item from the reward list,
an amount or a percent) at the POS or at online checkout; voiding, rejecting or removing the discount gives it
back.

**Time and tips.** `staff_settings` (per location), `time_entries` (one open entry per employee), `time_breaks`,
`shifts`. `require_pos` checks the clock for order and payment permissions when the location requires it. Tips
are credited to the order's server (or the employee who took the payment). With pooling on, each local day's tips
are shared by hours worked times the role's weight (largest remainder, so cents add up). Pay periods come from an
anchor date and a length.

**Cash drawers.** `cash_drawer_sessions` (one open per POS device) and `cash_drawer_movements` (cash sales and
refunds, pay-ins, pay-outs, tip-outs). The payment service checks for an open drawer before taking cash (when
required) and records the movement after. Closing is a blind count: staff enter what they counted; the expected
amount and the over/short appear afterwards and on the manager's report per employee.

## Analytics (Phase 7a)

**One engine.** `app/modules/analytics` has four layers: `business_day` (a location's business hours: which business
day a moment belongs to, the UTC bounds of a range of business days, reporting periods and comparison periods),
`facts` (collects the raw totals for a set of location windows in a few grouped queries on the operational tables:
closed orders, items, refunds, voids, payments, time entries, stock movements and kitchen tickets), `kpis` (every
KPI defined once over those facts: label, formula, unit, better direction, permission, completeness) and `service`
/ `today` / `exports` (shape the facts into the dashboard, reports and files). The dashboard, the report tables and
the CSV, Excel and PDF exports all read the same `kpis` cards, so they cannot disagree.

**Business days.** `locations.business_hours` (JSONB, weekday → `[open, close]` or null) defines each day. A day
starts at its opening (on a closed day, at midnight or when the previous day's late hours end); anything before the
next opening belongs to it. Sales are placed by `orders.closed_at`, refunds by `succeeded_at`, voids by `voided_at`,
labour by `clock_in_at`. Times are converted with the location's time zone, so DST days have 23 or 25 hours.

**Live queries.** Figures are calculated on request (with `ix_orders_location_closed`); nothing is copied. A period
that includes the day in progress is compared at the same elapsed time of day. Summary tables, targets and
scheduled reports arrive with the worker in 7c.

**Classes and departments.** `menu_categories.sales_class` and an optional `products.sales_class` override split
sales into food, beverage, alcohol and other; `roles.department` groups labour.

**Access.** `analytics.view` (dashboard and sales), `analytics.financial` (cost, margin and labour-cost KPIs and the
financial report), `analytics.labour` (by-server figures, labour by department, hourly rates), `analytics.export`,
`analytics.compare` (several or all locations combined). KPIs a user may not see are left out of the response, not
sent empty; locations are checked with the same per-location rules as the rest of the API, and row-level security
keeps every query inside the tenant.

## Operations analytics (Phase 7b)

**Same engine, more facts.** `analytics/operations.py` builds the Kitchen, Menu engineering, Inventory, Front of house
and Labour reports over the same business-day windows (`service.run`) and KPI cards as 7a. Each report returns KPI
cards, summary figures and tables that describe their own columns (`{key, label, unit}`); the Reports page renders
them generically and `exports.sections` writes the same tables to CSV, Excel and PDF.

**Order accuracy.** `order_items.void_code` (a `VoidCode`) records why an item was voided; `item_remakes`
(append-only: the app role may only SELECT and INSERT; tenant RLS) records each item made again. A remake fires a rush
kitchen ticket without a sale deduction (`kitchen.fire(..., deduct=False)`) and takes the recipe from stock as
`waste` (`inventory.waste_for_remake`), so the bill, sales and theoretical food cost are unchanged while actual cost
of goods rises. `facts._accuracy` counts closed orders with an error-coded void or a remake; the completeness of
the KPI is the share of voids after sending that carry a code.

**Course timing** comes from `order_items.sent_at` grouped by order and course (no extra column). **Turnover** uses
`employees.hired_on` / `ended_on` (dates; deactivation fills `ended_on` with the local date).

**The server's shift.** `GET /analytics/my-shift` runs the same `facts.collect` with the caller as the server filter
over today's business day at the terminal's location; it needs a POS session but no analytics permission.

**Older reports.** Staff performance and the food-cost summary now count closed orders by `closed_at` within
business-day bounds, like the analytics engine.

## Targets, alerts and schedules (Phase 7c)

**Layout.** `analytics/targets.py` loads the tenant's `kpi_settings` (label, hidden, position) and `kpi_targets`
once per request into `Run.layout`. Every KPI card gets the label, the target (additive KPIs, from `kpis.ADDITIVE`,
are per open business day: summed over locations × business days) and `target_status`. Dashboards also drop hidden
KPIs and follow the order. `dashboard_preferences.cards` picks a user's overview cards.

**Day close.** `analytics/closing.py`, run by `analytics/jobs.py` from the worker loop (`online/jobs.loop`, about once a
minute, tenants from the SECURITY DEFINER function `analytics_tenants()`, each under its own RLS):
* A business day closes at the window's end + 2 h. `facts.collect` runs for that day, every tracked KPI's value
  (and completeness) goes to `kpi_measurements`, and `analytics_day_closes` records it.
* After the next business day begins the day is recomputed once (`final`).
* Days the location is closed are recorded without values. Up to 14 days are caught up.

**Alerts.** `analytics/alerts.evaluate` applies one value to a rule at a location. A partial unique index on
`kpi_alert_events (rule_id, location_id) WHERE resolved_at IS NULL` enforces one open alert per rule and location,
which is the "fires once per breach" guarantee. Back within the level resolves it; no value changes nothing. Day-close
rules see the latest closed day; live rules see today so far every 5 minutes (`checked_at`). Live alerts resolve when
a new business day starts. Events are never deleted: the app role has no DELETE on `kpi_alert_events`.

**Email.** Alerts and scheduled reports add rows to the existing `notifications` outbox (`kind` = `kpi_alert` /
`scheduled_report`). A report file goes in `attachment` / `attachment_name` / `attachment_type`. `notify.send_due` sends
them with SMTP (STARTTLS and login per settings), retrying with backoff. Without SMTP settings the row is **skipped**.

**Schedules.** `analytics/scheduled.py`:
* `run_due` claims due `report_schedules` with `SKIP LOCKED` and builds the saved report as its creator
  (`load_principal`, admin scope), with their permissions and locations at send time.
* Daily = yesterday, weekly = last week, monthly = last month.
* It renders the file with `exports.FORMATS` and queues one email per eligible recipient (active, email address, the
  report's permissions, every location). Files go only to recipients with `analytics.export`.
* `next_run_at` is the next `send_hour` in the first location's time zone. Failures are recorded in `last_error` and
  the schedule moves on.

**Locations comparison and marketing.** `scheduled.locations` collects facts per location and once combined, in the
self-describing table shape, so the page and the exports render it generically. `facts._marketing` spreads
`marketing_spend` (one row per location and calendar month) over the window's local days and counts new customers
(first closed order in the window, at that location) for `customer_acquisition_cost`.

## Insights, forecasts and customer analytics (Phase 7d)

Plain statistics calculated in the platform: no outside AI service, no data leaves Tablyx. Everything is advice. No
code path in 7d writes to prices, schedules, purchase orders or settings.

**Forecasts** (`analytics/forecast.py`):
* `history` reads net sales per open business day with the same functions as the Net sales KPI (`facts._sales`,
  `facts._refunds`), plus sales per weekday and local hour.
* `predict` is a recency-weighted (0.8ⁱ) average of the same weekday over the last 8 weeks. Each value is first
  clipped to 50–150% of their median. It needs at least 3 past same weekdays, otherwise it returns nothing.
* `backtest` forecasts each of the last 28 open days from the days before it. It compares the error (Σ|a−f| ÷ Σa)
  with "same day last week", and the 10th/90th percentiles of relative errors give the range (±30% with fewer than
  8 days).
* At each day close `store` writes the next 7 days into `analytics_forecasts`, overwriting until the day begins. So
  the row left for a day is the forecast made the day before. `accuracy` compares those rows with the stored
  `net_sales` measurement.
* Staffing: forecast ÷ the `sales_per_labour_hour` target (or the last 28 days' actual), against published `shifts`.
* Inventory: usage per dollar of sales (sale stock movements, 28 days) × forecast sales, against on-hand, reorder
  point and the supplier's lead time.

**Insights** (`analytics/insights.py`):
* Day-close anomalies: `closing.close_location` calls `detect` for the latest closed day. Each watched KPI is compared
  with the previous 28 closed days in `kpi_measurements` (net sales: the same weekday, 8 weeks). It is flagged when
  |x − median| ≥ 3 × 1.4826 × MAD **and** at least a minimum difference. Flags are stored once per location, day and
  KPI (`uq_analytics_insights_day`), with the KPI's permission. The app role cannot delete them. They appear on
  Today and in the daily summary until acknowledged.
* `live` works out patterns per request:
  * sales trend (28 vs 28 days);
  * weekday pattern, consistent in at least 75% of weeks, with its daypart;
  * cost of goods and labour % against the previous 28 days, with the largest driver (recipe usage, waste or
    inventory variance);
  * waste;
  * kitchen bottlenecks (items over-represented in late tickets; station-hours late ≥ 40%);
  * voids, discounts and refunds per employee as a share of the sales they served, against the colleagues' median;
  * stock running out at forecast usage;
  * menu engineering plowhorses and dogs.
* Each check runs only if the caller has its permission.

**Customers** (`analytics/customers.py`): orders with a `customer_id` in the report's windows. New = first closed order
ever (any location) inside the window, the same rule as the `new_customers` KPI. Retention uses the comparison
period. Loyalty comes from `loyalty_accounts` and `loyalty_events`, promo codes from `promo_redemptions`.
Satisfaction, reviews and complaints have no source table and are reported as not tracked.

`analytics_insights` and `analytics_forecasts` have RLS (`tenant_id = app_current_tenant()`). Day closes now look back
56 days, so new installs build the 8-week baseline.

## Platform administration (Phase 8a)

The platform portal (`/platform`) is for Tablyx staff. It sits outside the tenant model:
* `platform_users` hold their own accounts, roles (owner, support, billing), encrypted authenticator keys, hashed
  recovery codes and a `session_epoch` that ends every session when bumped.
* `plans` is the catalogue: price, limits, `features` (JSONB). `tenants.plan_code` references it.
* `tenant_overrides` (extra allowances) and `tenant_notes` are tenant data with RLS. The portal reads a tenant's rows
  by binding that tenant (`set_tenant`) for the request, the same way restaurant requests do.
* `platform_tenant_overview()` is a `SECURITY DEFINER` function that returns one summary row per tenant (owner,
  usage counts, orders in 30 days, extra allowances). It is the only cross-tenant read. Only the app role can execute it.
* `platform_audit_log` is append-only for the app role (SELECT and INSERT only).

**Entitlements** (`modules/platform/entitlements.py`): a tenant's features are its plan's, plus active feature
overrides. A missing feature withholds its permissions when the principal is loaded (`deps.load_principal`), so
existing permission checks and the admin app's menus hide the area with no new code. Features without a permission of
their own (advanced analytics) are checked by `require_feature` on their routes. The background jobs (day close,
scheduled reports) skip them too. Limits are counted live (active locations, active devices, active employees) by
`check_limit` before anything is added or reactivated. Nothing ever removes what a tenant already has.

**Suspension** sets the tenant's status. The existing status checks then refuse sign-in, every token of the tenant,
device sessions (POS, kitchen screens) and the public store. The previous status is kept to restore on reactivation.

**Beta (8a.1):** sign-up is invite-only while `signup_mode` is `invite`. `beta_invites` (platform data) stores only a
SHA-256 hash of each invite token. Sign-up locks the invite row and marks it used in the same transaction that creates
the tenant, which gets the invite's plan and `beta_until`. `tenant_feedback` is tenant data with RLS; the portal reads
it across tenants through the `platform_feedback()` `SECURITY DEFINER` function.

## Billing (Phase 8b)

`tenant_subscriptions` holds one row per tenant (RLS). `billing.status()` is a pure function of that row, the tenant's
`beta_until` and the time, so every request sees the right state without waiting for a job: a trial past its end, a
grace period past its end, or a hand-paid period past `paid_through` + 7 days is read-only at once.
`billing.ensure_can_take_orders()` is called where orders and catering events are created; nothing else is blocked.
The worker's `billing_due()` (about once a minute) runs `billing.run_all()` over `billing_tenants()`: it sends the
trial reminders (each once, keyed in `reminders_sent`), stores read-only and past-due changes, audits them in the
platform log (actor "billing") and emails the owner through the existing outbox.

Stripe Billing (`modules/platform/billing_stripe.py`) is one webhook. The signature is verified on the raw body, then
the payload itself is applied (no re-read from Stripe), which is what lets recorded test-mode payloads drive the tests.
`billing_events` stores every event id first (`ON CONFLICT DO NOTHING`), so a repeat returns `duplicate`. The tenant
comes from the metadata (`tenant_id`, set on Checkout and the subscription) or from the customer id through
`billing_resolve_tenant()`. Events older than the last one applied (`last_stripe_event_at`) do not change the state.
Tablyx invoices (`subscription_invoices`) come from Stripe invoices or are made by hand in the portal; GST/HST is
worked out by province from the table in `billing.py`.

## Usage, reports and support access (Phase 8c)

Usage counts are platform data: `tenant_usage_daily` holds one row per tenant per UTC day, written only by the
SECURITY DEFINER function `platform_snapshot_usage(day)` (counts, sums and timestamps; never records). The worker's
`usage.due()` checks every ten minutes and counts yesterday once. Reports (`modules/platform/reports.py`) are built
from `platform_tenant_overview()`, `platform_revenue_months()` (paid invoices) and the platform audit log.

Support access keeps the tenant boundary: support reads a restaurant through the restaurant's own API, under its
row-level security, never through a cross-tenant query. `support_grants` is tenant data (RLS). `deps.get_ctx` tries a
normal access token first and then a support token (`modules/platform/support.py`), which yields a `Principal` with
scope `support`, no employee, the Owner's permissions minus `support.grant`, and the plan's features. Three layers
keep it read-only: the method check (GET/HEAD only), the grant check on every request, and a read-only database
transaction (`set_read_only`, re-applied by the `after_begin` hook; PostgreSQL error 25006 maps to 403
`support_read_only`). Each view is written to `audit_logs` and `platform_audit_log` in its own committed session
before the data is returned, deduplicated per grant, page and path for five minutes.

## Audit

`audit_logs` is append-only (the runtime role has no UPDATE or DELETE grant). Each audit row is written
in the same transaction as the change it records. Logged events include sign-ins, failed sign-ins and
PIN attempts, staff and role changes, device registration and revocation, menu changes, item and order
voids, discounts, transfers and closes.

## Security headers and transport

* HSTS (when secure cookies are on), `X-Content-Type-Options`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on API responses.
* CORS is restricted to configured origins.
* Production refuses to start with development secrets or with insecure cookies.
* Rate limiting on sign-in, PIN and sign-up is in-process. Use a shared store such as Redis when running
  more than one instance.
