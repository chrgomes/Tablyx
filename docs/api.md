# API contract (v1)

The authoritative schema is [`openapi.json`](openapi.json), generated from the code. While the API runs in
non-production mode, interactive docs are served at `/api/v1/docs`. To regenerate the schema:

```bash
cd backend && python -c "import json; from app.main import app; json.dump(app.openapi(), open('../docs/openapi.json','w'), indent=1)"
```

Auth column: **anon** = public; **cookie** = device or refresh cookie; **any** = any signed-in user;
**perm** = permission code; **POS** = PIN session on a registered terminal.

| Area | Endpoint | Auth |
| --- | --- | --- |
| Auth | `POST /auth/register` (sign-up: tenant, restaurant, location, owner) | anon |
| | `POST /auth/login` · `POST /auth/refresh` · `POST /auth/logout` | anon / cookie |
| | `POST /auth/pin-login` | device cookie |
| | `GET /auth/me` | any |
| Tenant | `GET/PATCH /tenant` · `GET/POST /restaurants` · `GET/PATCH /restaurants/{id}` | any / `tenant.manage` |
| Locations | `GET/POST /locations` · `GET/PATCH /locations/{id}` | any / `locations.manage` |
| Taxes | `GET/POST /tax-categories` · `PATCH/DELETE /tax-categories/{id}` | any / `taxes.manage` |
| | `GET/POST /locations/{id}/tax-rates` · `PATCH/DELETE /tax-rates/{id}` | any / `taxes.manage` |
| Staff | `GET /permissions` · `GET/POST /roles` · `PATCH/DELETE /roles/{id}` | any / `roles.manage` |
| | `GET/POST /employees` · `GET/PATCH /employees/{id}` · `PUT/DELETE /employees/{id}/pin` | `employees.manage` |
| Devices | `POST /devices/register` (sets device cookie) · `GET /devices` · `GET/PATCH /devices/{id}` · `POST /devices/{id}/revoke` | `devices.manage` |
| | `GET /devices/current` · `POST /devices/current/heartbeat` · `POST /devices/current/forget` | device cookie |
| Menu | `GET/POST /menus` · `GET/PATCH/DELETE /menus/{id}` · `POST /menus/{id}/categories` · `PATCH/DELETE /categories/{id}` | any / `menu.manage` |
| | `GET/POST /products` · `GET/PATCH/DELETE /products/{id}` | any / `menu.manage` |
| | `GET/POST /modifier-groups` · `GET/PATCH/DELETE /modifier-groups/{id}` | any / `menu.manage` |
| Floor | `GET/POST /locations/{id}/floor-areas` · `PATCH/DELETE /floor-areas/{id}` | any / `tables.manage` |
| | `GET/POST /locations/{id}/tables` · `PUT /locations/{id}/tables/layout` · `PATCH/DELETE /tables/{id}` | any / `tables.manage` |
| POS | `GET /pos/menu` · `GET /pos/tables` · `GET /pos/floor-areas` · `GET /pos/staff` | POS |
| Online (back office) | `GET/PUT /locations/{id}/storefront` · `GET /locations/{id}/table-qr` · `POST /tables/{id}/qr/rotate` · `GET /tables/{id}/qr.svg` | `online.manage` |
| | `GET/POST /promo-codes` · `PUT/DELETE /promo-codes/{id}` · `GET /locations/{id}/notifications` | `online.manage` |
| | `GET /locations/{id}/delivery-integrations` · `PUT/DELETE …/delivery-integrations/{provider}` · `POST …/{provider}/test` | `online.manage` |
| Online (POS) | `GET /online-orders?view=active\|scheduled\|done` · `POST /online-orders/{id}/accept` · `/reject` · `/fire-now` | POS |
| | `POST /online-orders/{id}/delivery/retry` · `/cancel` · `/own` · `/sync` · `/status` | POS |
| | `GET /assistance` · `POST /assistance/{id}/done` · `POST /tables/{id}/qr-session` · `/qr-session/close` · `POST /locations/{id}/storefront/pause` | POS |
| Customer portal | `GET /public/stores/{slug}` · `/menu` · `/slots` · `POST /public/stores/{slug}/quote` · `/checkout` (idempotent on `client_order_id`) | anon |
| | `GET /public/track/{token}` · `POST /public/track/{token}/pay` · `/cancel` | tracking token |
| | `POST /public/stores/{slug}/account/register` · `/login` · `GET/PATCH /public/stores/{slug}/account` · `GET …/account/orders` | anon / customer token |
| QR tables | `GET /public/tables/{code}` · `/menu` · `POST /public/tables/{code}/session` | anon |
| | `GET /public/tables/{code}/order` · `POST …/items` · `/assist` · `/pay` · `GET …/payments/{id}` | `X-Table-Session` |
| Webhooks | `POST /webhooks/delivery/{integration_id}` (Uber / DoorDash, verified) | signature |
| Orders | `GET /orders` (filters, paginated) · `GET /orders/{id}` | any (own orders unless `orders.view_all`) |
| | `POST /orders` (idempotent on `client_order_id`) · `PATCH /orders/{id}` | POS + `orders.create` |
| | `POST /orders/{id}/items` · `PATCH/DELETE /orders/{id}/items/{item}` (pending items only) | POS |
| | `POST /orders/{id}/items/{item}/void` | POS + `orders.void` or approval |
| | `POST /orders/{id}/send` · `/hold` · `/resume` · `/close` | POS |
| | `POST /orders/{id}/discount` · `/discount/remove` | POS + `orders.discount` or approval |
| | `POST /orders/{id}/transfer` | POS + `orders.transfer` or approval |
| | `POST /orders/{id}/void` | POS + `orders.void` or approval |
| Payments setup | `GET /restaurants/{id}/payments-status` | any |
| | `POST /restaurants/{id}/merchant-account` · `/onboarding-link` · `/sync` (Stripe Connect) | `tenant.manage` |
| | `GET/PATCH /locations/{id}/payment-settings` (cash/card on/off, tips, receipt text) | any / `payments.manage` |
| | `GET/POST /readers` · `PATCH/DELETE /readers/{id}` · `POST /readers/{id}/sync` | any / `payments.manage` |
| | `PUT /devices/{id}/default-reader` | `payments.manage` |
| Taking payments | `GET /pos/payments/config` | POS |
| | `POST /orders/{id}/payments` (cash or card; idempotent on `client_payment_id`) | POS + `payments.take` |
| | `GET /orders/{id}/payments` · `POST /orders/{id}/split` · `GET /orders/{id}/receipt` | any (orders they can see) |
| | `POST /payments/{id}/sync` (ask Stripe for the real state) | any |
| | `POST /payments/{id}/cancel` · `POST /payments/{id}/simulate` (test mode, simulated reader only) | POS + `payments.take` |
| Refunds | `POST /payments/{id}/refunds` · `POST /refunds/{id}/sync` | `payments.refund` or approval |
| History | `GET /payments` (filters, totals) · `GET /payments/{id}` · `GET /payments/{id}/events` | `payments.view` |
| | `POST /payments/reconcile?location_id=` | `payments.manage` |
| Webhooks | `POST /webhooks/stripe` (Stripe-Signature verified) | Stripe |
| Kitchen screens | `GET /kds/config` (includes `device_role`) · `GET /kds/tickets?view=active\|done&station_id=` | kitchen, expo or takeout display (device cookie) |
| | `PUT /kds/keys` (bump bar layout for all kitchen screens at the location) | kitchen or expo display |
| | `GET /kds/expo?view=active\|done` | expo display only |
| | `GET /kds/takeout?view=active\|done` (pickup and delivery orders by lane, plus upcoming scheduled orders) | takeout display only |
| | `POST /kds/orders/{id}/picked-up` · `/undo-pickup` · `/rush` | expo display, or takeout display for its own orders |
| | `POST /kds/tickets/{id}/start` · `/bump` · `/recall` · `/priority` · `/reprint` · `/items/{item}/toggle` | kitchen display |
| | `GET /board` (pickup board: preparing and ready order numbers) | pickup board or kitchen display |
| | `GET /events` (Server-Sent Events: `kitchen`, `orders`) | any registered device |
| Fulfillment | `GET /orders/{id}/tickets` · `GET /pos/kitchen/ready` | `pos.access` / POS |
| | `POST /orders/{id}/send` (body `{"rush": true}` optional) · `POST /orders/{id}/rush` · `POST /orders/{id}/picked-up` | POS + `orders.create` |
| Kitchen set-up | `PUT/DELETE /locations/{id}/kitchen-keys` (shared bump bar layout) | `kitchen.manage` |
| | `GET/PUT /locations/{id}/kitchen-settings` · `GET/PUT /locations/{id}/kitchen-routes` | `kitchen.manage` |
| | `GET/POST /kitchen-stations` · `PATCH/DELETE /kitchen-stations/{id}` | `kitchen.manage` |
| | `GET/POST /kitchen-printers` · `PATCH/DELETE /kitchen-printers/{id}` · `POST /kitchen-printers/{id}/rotate-secret` · `/test` · `GET /kitchen-printers/{id}/jobs` | `kitchen.manage` |
| | `GET /kitchen/performance?location_id=&since=&until=` | `kitchen.manage` |
| Printers through a terminal | `GET /device-print/printers` · `POST /device-print/printers/{id}/status` · `POST /device-print/printers/{id}/next` (204 when empty) · `POST /device-print/jobs/{id}/result` | POS or kitchen device the printer is attached to |
| Cloud printers | `POST/GET/DELETE /print/star` (Star CloudPRNT) · `POST /print/epson` (Epson Server Direct Print) | printer (HTTP Basic) |
| Catering | `GET/PUT /locations/{id}/catering-settings` | `catering.manage` |
| | `GET /catering/packages?restaurant_id=` · `POST /catering/packages` · `PUT/DELETE /catering/packages/{id}` | any staff (read) · `catering.manage` |
| | `GET /catering/events?location_id=&view=upcoming\|requests\|past&q=` · `POST /catering/events` · `GET/PATCH /catering/events/{id}` · `PUT /catering/events/{id}/lines` | `catering.manage` |
| | `POST /catering/events/{id}/send-quote` · `/accept` · `/confirm` · `/decline` · `/cancel` · `/send-to-kitchen` · `GET /catering/events/{id}/cancel-preview?keep_cents=` | `catering.manage` |
| | `GET /catering/events/{id}/quote.pdf` · `/invoice.pdf` · `GET /catering/production?location_id=&date=` | `catering.manage` |
| | `GET /pos/catering` (orders to take a deposit or balance on) | POS + `payments.take` |
| Catering (customer) | `GET /public/stores/{slug}/catering` · `POST /public/stores/{slug}/catering/requests` | anon (rate-limited) |
| | `GET /public/catering/{token}` · `/document.pdf` · `/cancel-preview` · `POST .../accept` · `/pay` · `/cancel` | holder of the private link |
| Inventory | `GET/POST /inventory/items` · `GET/PATCH/DELETE /inventory/items/{id}` · `PUT /inventory/items/{id}/levels/{location_id}` | `inventory.count` (read) · `inventory.manage` |
| | `GET /inventory/movements` · `POST /inventory/adjustments` · `/waste` · `/receive` | `inventory.manage` (read: `inventory.count`) |
| | `POST /inventory/counts` (stock count) | `inventory.count` or `inventory.manage` |
| | `GET/PUT /inventory/recipes/products/{id}` · `GET/PUT /inventory/recipes/modifiers/{id}` | `inventory.manage` |
| | `GET /inventory/food-cost/products` · `/food-cost/summary` · `/valuation` | `inventory.manage` |
| | `GET/POST /inventory/suppliers` · `PATCH/DELETE /inventory/suppliers/{id}` | `inventory.manage` |
| | `GET /inventory/purchase-orders` · `/suggest` · `POST /inventory/purchase-orders` · `GET/PATCH …/{id}` · `POST …/{id}/send` · `/receive` · `/cancel` | `inventory.manage` |
| Customers | `GET /customers?q=&segment=&tag=&sort=` (paged) · `GET /customers/segments` · `GET /customers/export.csv` (consented only, audited) | `customers.manage` or `online.manage` |
| | `POST /customers` · `GET/PATCH/DELETE /customers/{id}` · `GET /customers/{id}/orders` | `customers.manage` |
| | `GET/POST /customers/{id}/addresses` · `PUT/DELETE …/addresses/{aid}` · `GET/POST /customers/{id}/notes` · `PATCH/DELETE …/notes/{nid}` | `customers.manage` |
| Loyalty | `GET/PUT /loyalty/program` · `GET /customers/{id}/loyalty` · `POST /customers/{id}/loyalty/adjust` | `customers.manage` |
| Customers (POS) | `GET /pos/customers?q=` · `GET /pos/customers/{id}` · `POST /pos/customers` | POS + `customers.view` |
| | `POST /orders/{id}/customer` · `POST /orders/{id}/loyalty/redeem` · `POST /orders/{id}/promo` | POS + `orders.create` |
| Staff time | `GET/PUT /locations/{id}/staff-settings` | `staff.manage` |
| | `GET /pos/clock` · `POST /pos/clock/in` · `/out` · `/break/start` · `/break/end` · `GET /pos/shifts` | POS |
| | `GET /staff/timesheets` · `POST /staff/time-entries` · `PATCH/DELETE /staff/time-entries/{id}` (audited) | `staff.manage` |
| | `GET/POST /staff/shifts` · `PATCH/DELETE /staff/shifts/{id}` · `POST /staff/shifts/publish` | `staff.manage` |
| | `GET /staff/tips` · `GET /staff/performance` | `staff.manage` |
| Cash drawers | `GET /pos/drawer` (blind unless `cash.manage`) · `POST /pos/drawer/open` · `/close` | POS + `cash.drawer` |
| | `POST /pos/drawer/cash` (pay in; pay out and tip out need `cash.manage` or approval) | POS + `cash.drawer` |
| | `GET /cash-drawers` · `POST /cash-drawers/{id}/close` · `GET /cash-drawers/over-short` | `cash.manage` |
| Analytics | `GET /analytics/kpis` (definitions) · `GET /analytics/today?location_id=` | `analytics.view` |
| | `GET /analytics/dashboard` · `GET /analytics/sales` with `location_id` (repeatable; none = all), `period`, `start`, `end`, `compare` (`previous`, `last_year`, `custom`, `none`), `compare_start`, `compare_end`, `channel` (repeatable), `employee_id` | `analytics.view` (several locations: `analytics.compare`; `employee_id`: `analytics.labour`) |
| | `GET /analytics/financial` (same query) | `analytics.financial` |
| | `GET /analytics/export?report=dashboard\|sales\|financial&format=csv\|xlsx\|pdf` (same query; audited) | `analytics.export` (+ the report's own permission) |
| | `GET /analytics/kitchen` · `GET /analytics/front-of-house` (same query): `{totals, summary, tables}` | `analytics.view` |
| | `GET /analytics/menu` · `GET /analytics/inventory` (same query) | `analytics.financial` |
| | `GET /analytics/labour` (same query) | `analytics.labour` |
| | `GET /analytics/export?report=…\|kitchen\|menu\|inventory\|front_of_house\|labour` | `analytics.export` (+ the report's own permission) |
| | `GET /analytics/my-shift` (the caller's own figures for today's business day) | POS session, no analytics permission |
| | `GET /analytics/locations` (same query): each location side by side and combined · `export?report=locations` | `analytics.compare` |
| Analytics settings (7c) | `GET /analytics/targets` · `GET /analytics/targets/history?kpi_key=` | `analytics.view` |
| | `PUT /analytics/targets` `{kpi_key, location_id?, value}` · `DELETE /analytics/targets/{id}` (audited, old and new values) | `analytics.manage` |
| | `PUT /analytics/kpi-settings` `{items: [{kpi_key, label, hidden, position}]}` (labels everywhere; hidden and order on dashboards) | `analytics.manage` |
| | `GET/PUT /analytics/preferences` `{cards, filters}` (the caller's own) | `analytics.view` |
| | `GET/POST /analytics/saved-reports` · `PUT/DELETE /analytics/saved-reports/{id}` (own; shared ones read-only to others) | `analytics.view` + the report's permissions |
| | `POST /analytics/schedules` `{saved_report_id, frequency, weekday, day_of_month, send_hour, format, recipient_ids}` · `PUT/DELETE /analytics/schedules/{id}` · `POST /analytics/schedules/{id}/send-now` · `GET /analytics/recipients` | `analytics.view` (a file: `analytics.export`; other recipients: `analytics.manage`) |
| | `GET/POST /analytics/comparison-periods` · `DELETE /analytics/comparison-periods/{id}` | `analytics.view` |
| | `GET /analytics/marketing-spend` · `PUT /analytics/marketing-spend` `{location_id, month, amount_cents, note}` · `DELETE /analytics/marketing-spend/{id}` | `analytics.financial` (changes: + `analytics.manage`) |
| | `GET /analytics/alert-rules` · `POST /analytics/alert-rules` · `PUT/DELETE /analytics/alert-rules/{id}` | `analytics.view` · changes: `analytics.manage` |
| | `GET /analytics/alerts?status=open\|unacknowledged\|all&location_id=` · `POST /analytics/alerts/{id}/acknowledge` | `analytics.view` + location access |
| | `GET /analytics/measurements?location_id=&kpi_key=&start=&end=` (stored day-close values) | `analytics.view` + the KPI's permission |
| Insights & forecasts (7d) | `GET /analytics/forecast/sales?location_id=&days=` (1–28; ranges, back-test against "same day last week", stored day-ahead accuracy) | `analytics.view` + location access |
| | `GET /analytics/forecast/staffing?location_id=&day=` (suggested vs scheduled hours per day and per hour) | `analytics.labour` |
| | `GET /analytics/forecast/inventory?location_id=&days=` (usage forecast, days of cover, suggested order; never creates a purchase order) | `analytics.view` + (`analytics.financial` or `inventory.manage`; costs only with `analytics.financial`) |
| | `GET /analytics/forecast/export?location_id=&kind=sales\|staffing\|inventory&format=csv\|xlsx\|pdf` (audited) | `analytics.export` + the forecast's own permission |
| | `GET /analytics/insights?location_id=` (patterns with their data, the last business day in words, day-close anomalies of the last 14 days; each shown only with its permission) | `analytics.view` |
| | `GET /analytics/insights/anomalies?location_id=&include_acknowledged=&days=` · `POST /analytics/insights/{id}/acknowledge` (audited) | `analytics.view` + location access + the KPI's permission |
| Customer analytics (7d) | `GET /analytics/customers` (report query): new and returning, repeat rate, retention, visits, spend, spend to date, loyalty, promo codes, completeness · `export?report=customers` | `analytics.customers` |
| Order accuracy | `code` on `POST /orders/{id}/items/{item}/void` and `POST /orders/{id}/void` · `POST /orders/{id}/items/{item}/remake` `{code, note, approval}` (sent items; codes `wrong_item_entered`, `made_incorrectly`, `quality`, `long_wait`, `other`) | POS: `orders.void` or a manager PIN |
| Settings for analytics | `business_hours` on `POST/PATCH /locations` · `sales_class` on categories and products · `department` on roles · `GET /roles/templates` | `locations.manage` · `menu.manage` · `roles.manage` |
| | `hourly_rate_cents` on `POST/PATCH /employees` (returned only with `analytics.labour`) | `employees.manage` + `analytics.labour` |
| | `hired_on`, `ended_on` (dates) on `POST/PATCH /employees`; deactivating sets `ended_on` to today unless given, reactivating clears it | `employees.manage` |
| | `GET /inventory/food-cost/summary` takes `start_day`/`end_day` (business days, inclusive) or `start`/`end` (times) | `inventory.manage` |
| Plan (8a) | `GET /subscription` (plan, features, limits with usage, status, the active plans, `beta_until`) | any signed-in user |
| Feedback (8a.1) | `POST /feedback` `{message (3–4000), page}` → `{id, created_at}`. Admin and POS; not kitchen screens or boards (`feedback_needs_person`). 10 per person per 10 minutes | any signed-in person |
| Sign-up (8a.1) | `GET /auth/signup` → `{mode: invite\|open}` · `GET /auth/invites/{token}` → `{email, plan_code, plan_name, free_until, expires_at}` · `invite` on `POST /auth/register` | anon |
| Audit | `GET /audit-logs` | `audit.view` |
| Health | `GET /health` | anon |

**Plans (8a):** adding a location, device or employee (or reactivating one) over the plan's limit returns 403
`plan_limit` with `details: {kind, used, allowed, plan}`. Using a feature outside the plan returns 403
`feature_not_in_plan` with `details: {feature}`. The public store and catering pages of such a tenant return 404.

## Platform API (8a)

Tablyx staff only. These routes take platform tokens (`typ: platform`), never restaurant tokens, and the other way
round. Every change takes a `reason` of at least 5 characters and is written to the platform audit log.

| Area | Endpoints | Platform permission |
| --- | --- | --- |
| Sign-in | `POST /platform/auth/login` `{email, password}` → `{status: setup_required\|code_required, challenge_token, otpauth_uri, qr_image, secret}` · `POST /platform/auth/setup` `{challenge_token, code}` → token and 10 recovery codes (once) · `POST /platform/auth/verify` · `POST /platform/auth/recover` (recovery code, used up) · `POST /platform/auth/refresh` · `POST /platform/auth/logout` (all sessions) · `GET /platform/auth/me` · `POST /platform/auth/password` | — |
| Tenants | `GET /platform/overview` · `GET /platform/tenants?q=&status=&plan=&attention=&beta=` · `GET /platform/tenants/{id}` (audited as a view) | `tenants.view` |
| | `POST /platform/tenants/{id}/notes` `{body}` | `tenants.notes` |
| | `POST /platform/tenants/{id}/plan` `{plan_code, reason}` (returns `over_limits`) · `POST /platform/tenants/{id}/overrides` `{kind: locations\|devices\|staff\|feature, amount\|feature, ends_on, reason}` · `POST /platform/tenants/{id}/overrides/{oid}/end` `{reason}` | `tenants.plan` |
| | `POST /platform/tenants/{id}/suspend` · `POST /platform/tenants/{id}/reactivate` `{reason}` · `POST /platform/tenants` (onboard; returns the owner's temporary password once) | `tenants.status` |
| Plans | `GET /platform/plans` (with tenant counts and the feature list) · `POST /platform/plans` · `PUT /platform/plans/{code}` | view: `tenants.view` · changes: `plans.manage` |
| Staff | `GET/POST /platform/staff` · `PATCH /platform/staff/{id}` `{name, role, is_active}` · `POST /platform/staff/{id}/reset-two-step` `{reason}` | `staff.manage` |
| Audit | `GET /platform/audit?tenant_id=&action=&before=&limit=` | `audit.view` |
| Beta invites (8a.1) | `GET /platform/invites?status=pending\|used\|expired\|revoked` · `POST /platform/invites` `{email, plan_code, free_until, valid_days, note}` (returns `token` once) · `POST /platform/invites/{id}/revoke` `{reason}` | `invites.manage` |
| Beta and feedback (8a.1) | `POST /platform/tenants/{id}/beta` `{beta_until\|null, reason}` | `tenants.plan` |
| | `GET /platform/feedback?open=&limit=` | `tenants.view` |
| | `POST /platform/tenants/{id}/feedback/{fid}/handled` | `tenants.notes` |
| Billing (8b) | `GET /platform/invoices?status=open\|paid\|void\|uncollectible&limit=` · `GET /platform/tenants?billing=trialing\|active\|past_due\|read_only\|beta` · the tenant detail has `billing` and `invoices` | `tenants.view` |
| | `POST /platform/tenants/{id}/invoices` `{period_start, period_end?, subtotal_cents?, description?, paid?: {method: etransfer\|cheque\|card\|other, reference, paid_on?}}` · `POST /platform/tenants/{id}/invoices/{iid}/paid` `{method, reference, paid_on?}` · `POST /platform/tenants/{id}/invoices/{iid}/void` `{reason}` · `POST /platform/tenants/{id}/trial` `{trial_ends_on, reason}` · `POST /platform/tenants/{id}/billing-province` `{province, reason}` (each returns `{billing, invoices}`) | `billing.manage` |
| | `POST /platform/plans/{code}/stripe-sync` (Stripe product and monthly prices) | `plans.manage` |

Sign-in errors: `invalid_credentials`, `invalid_code`, `challenge_expired` (5 minutes), `account_locked`,
`encryption_unavailable` (no `POS_DATA_ENCRYPTION_KEY`). Session errors: `token_expired`, `session_ended`.
Staff errors: `last_owner`, `self_change`, `email_taken`.
Billing errors: `invoice_not_open`, `invoice_on_stripe` (paid through Stripe, not by hand), `not_on_trial`,
`invalid_date`, `plan_not_synced`, `billing_unavailable` (no Stripe key).

## Billing (Phase 8b)

| Endpoint | Notes |
| --- | --- |
| `GET /subscription` | Adds `billing`: `state` (`beta`, `trialing`, `active`, `past_due`, `read_only`), `reason`, `days_left`, trial, grace and paid-through dates, `message`, `monthly_cents` with `taxes`, `online_payment`, `test_mode`; and `online_payment` per plan. Any signed-in user |
| `GET /auth/me` | Adds `billing` (state, reason, days left, dates, `read_only`, `message`) for the banners |
| `GET /subscription/invoices` | The tenant's Tablyx invoices. `subscription.manage` |
| `POST /subscription/checkout` `{plan_code?}` | Stripe Checkout for the plan (optionally moving to another plan first) → `{url}`. 409 `already_subscribed` once paying through Stripe. `subscription.manage` |
| `POST /subscription/portal` | The Stripe customer portal → `{url}`. 409 `no_stripe_customer`. `subscription.manage` |
| `POST /billing/stripe/webhook` | Stripe only, signed with `POS_STRIPE_BILLING_WEBHOOK_SECRET` (404 when unset, 400 `invalid_signature`). → `{received, result: processed\|duplicate\|ignored\|failed}` |

## Usage, reports and support access (Phase 8c)

| Endpoint | Notes |
| --- | --- |
| `GET /support-access` | The active grant, the last 20 grants, and support's views grouped by page (`page`, `reads`, `staff`, `first_at`, `created_at`), newest first. `support.grant` |
| `POST /support-access` `{hours: 1\|24\|72, note?}` | Grants read-only access until now + hours; ends the active grant. 201. `support.grant` |
| `POST /support-access/{id}/end` | Ends a grant now. 409 `grant_ended`. `support.grant` |
| `GET /auth/me` (support view) | `scope: "support"`, `employee_id: null`, `role_name: "Support (read-only)"`, and `support` (`grant_id`, `until`, `staff_name`) |
| `POST /platform/support/{tenant_id}/session` | → `{token, expires_at, minutes, tenant, grant}`; at most 60 minutes, never past the grant. 403 `no_support_grant`. Platform `support.access` |
| `GET /platform/support/grants?active=` | Grants across restaurants with the number of pages viewed. Platform `support.access` |
| `GET /platform/reports/summary?months=` | Status, plans, sign-ups, trial conversion, MRR, cancellations, largest restaurants. Platform `reports.view` |
| `GET /platform/reports/{report}.csv?months=` | `status`, `plans`, `signups`, `trials`, `mrr`, `cancellations`, `largest`. Audited (`platform.report_exported`). Platform `reports.view` |
| `GET /platform/tenants/{id}` | Adds `support_grant` (the active grant or null) and `usage_history` (nightly counts, last 30 days) |

**Support token:** sent as `Authorization: Bearer` to the restaurant's own API. Only GET and HEAD: any other method
returns 403 `support_read_only`, and so does a GET that would write. When the grant ends or expires, or the platform
user is deactivated or signed out, requests return 401 `support_ended`. Optional header `X-Support-Page` (a path
under `/admin`) groups the owner's view list by page. Tenant flags in the portal add `near_locations_limit`,
`near_devices_limit` and `near_staff_limit` (80% of a limit).

**Read-only:** creating an order (any channel) or a catering event returns 403 `account_read_only` with
`details.reason` (`trial_ended`, `payment_failed`, `subscription_ended`, `period_ended`). The public store reports
`accepting_orders: false`; its checkout returns `store_paused`, and a QR table without an open order `qr_disabled`.

**Beta sign-up (8a.1):** `POST /auth/register` without `invite` while `POS_SIGNUP_MODE=invite` returns 403
`invite_required`. A used, expired, withdrawn or unknown invite returns 404 `invite_invalid`; an invite for another
email returns 403 `invite_email_mismatch`. Withdrawing an invite that is not pending returns 400 `invite_not_pending`.

**Approval:** endpoints marked "or approval" accept `"approval": {"pin": "…"}`. Without the permission or
a valid approval, they return 403 with code `approval_required` or `approval_invalid`.

**On the clock:** when a location requires it, order and payment endpoints on the POS return 403 with code
`clock_in_required` or `on_break`. Cash payments and cash refunds return 409 `drawer_closed` when the location
requires a cash drawer and none is open on the till.

**Analytics errors:** `location_required` (400) when no location is given without `analytics.compare`;
`invalid_period` (400) for an unknown, inverted, future or over-a-year range. Money is in cents; percentages have
one decimal; a KPI whose inputs are missing has `value: null` and a `note`. Remake errors: `item_not_sent` (409), `order_not_editable` (409, voided
orders), `invalid_remake_reason` (400). Employee dates: `invalid_dates` (400) when the end is before the start.

## Quick service (part 1)

* `POST /auth/register` takes `business_type`: `restaurant` (default), `quick_service`, `food_truck` or `food_cart`.
  It sets up the first location with that type's settings; a food cart signs up on the Solo plan unless an invite
  sets the plan.
* Locations carry `business_type`, `counter_mode`, `fire_after_payment`, `ask_customer_name` and `show_floor`.
  `POST /locations` fills unset settings from the type. `PATCH /locations/{id}` changes only what it is sent; with
  `business_type` and `"apply_defaults": true` it resets the four settings to the type's defaults first.
* `GET /devices/current` includes `location` (the type and the four settings) so the POS can lay itself out.
* Orders take `dine_option` (`here` or `to_go`) on create and patch, for takeout (counter) orders only
  (`invalid_dine_option` otherwise). It is copied onto kitchen tickets and shown on receipts.
* At a location with `fire_after_payment`, a takeout order's pending items are sent to the kitchen when a payment
  brings its balance to zero (audited as `order.sent` with `after_payment`). `POST /orders/{id}/send` still works.

## Quick service (part 2): truck stops

See [truck-stops-checklist.md](truck-stops-checklist.md) for the behaviour.

* Locations carry `truck_stops` (default on for `food_truck`). `GET /devices/current` includes `location.truck_stops`.
* `GET /locations/{id}/stops?start=&end=` (default: two weeks back to 60 days ahead) and `POST /locations/{id}/stops`
  (`locations.manage`): a stop is
  `{place_name, address?, notes?, starts_at, ends_at, menu_id?}`. Responses add `status` (`upcoming`, `current`,
  `ended`), `menu_name` and `orders`. `PATCH /stops/{id}`, `POST /stops/{id}/end`, `DELETE /stops/{id}` (204).
  Errors: `stops_off`, `stop_window`, `stop_too_long` (over 24 h), `stop_in_past`, `stop_too_far` (over 60 days
  ahead), `409 stop_overlap`, `invalid_menu`, `stop_started` (moving the start of, or deleting, a running stop),
  `stop_over`, `409 stop_has_orders`, `stop_not_started`.
* POS (PIN session): `GET /pos/stops` (`pos.access`) returns `{enabled, current, upcoming, menus}`.
  `POST /pos/stops/start` (`orders.create`) takes `{stop_id}` to start a planned stop now, or
  `{place_name, address?, notes?, ends_at, menu_id?}` (`409 stop_running` when one is running).
  `POST /pos/stops/end` ends the current one (`no_stop`).
* Prices at a stop: `prices: [{product_id, variant_id?, price_cents}]` on `POST /locations/{id}/stops` and
  `PATCH /stops/{id}` (replaces the list). Stops return `prices` with `product_name`, `variant_name` and
  `usual_cents`. Errors: `duplicate_price`, `invalid_product`, `variant_required` (items with sizes are priced per
  size), `variant_unavailable`.
* Ordering ahead: public stops carry `id`. `GET /public/stores/{slug}/menu?stop_id=` and `/slots?stop_id=` return
  that stop's menu, prices and pickup times; quote and checkout take `stop_id`. Checkout prices the order with the
  menu and prices of the stop covering the pickup time, and refuses a time outside the chosen stop
  (`time_unavailable`). A stop that is over: `stop_not_found`.
* `GET /analytics/sales` `by_stop` rows add `labour_hours`, `labour_cents` and `labour_percent` (null without
  `analytics.labour` or when the report is filtered).
* With stops on, the stop windows replace the storefront's weekly hours for `is_open` and the pickup slots, and a
  stop's `menu_id` replaces the location's menus (the POS: the current stop's; online: the current or next stop's).
  Orders carry `truck_stop_id`: the stop when a POS order is created, the stop covering an online order's pickup time,
  or the stop covering an offline sale's time.
* `GET /public/stores/{slug}` adds `stops_mode`, `current_stop`, `upcoming_stops` (7 days) and `pickup_address`;
  the tracking response adds `pickup_address` for pickup orders.
* Reports take `stop_id`. `GET /analytics/sales` adds `by_stop` (stop, window, orders, net, tips, average, items,
  top items; "No stop" last) for a location with stops. The rows add up to net sales.

## Quick service (part 3): offline cash mode

See [offline-cash-checklist.md](offline-cash-checklist.md) for the behaviour.

* Locations carry `offline_cash` (needs `counter_mode`; turning counter service off turns it off). Devices carry
  `offline_enabled`, at most one per location, POS devices only; `PATCH /devices/{id}` with `offline_enabled` moves
  the role and revokes the other tablets' kits. `GET /devices/current` includes `location.offline_cash`.
* `POST /pos/offline/kit` (PIN session on the offline tablet, `pos.access`), body `{kit_id?, next_number?}`: returns
  the offline kit (menu, `tax_rates`, `staff` without PINs, `receipt`, `kitchen`, `drawer`, the number block
  `number_start`..`number_end`, `valid_until` = 72 hours, `server_time`). With the previous kit and its next number
  it keeps the block while at least 100 numbers are left. Errors: `offline_off`, `offline_not_this_device`.
* `POST /pos/offline/sync` (device cookie; works while the POS is locked), body `{kit_id, events: [...]}` (1–50),
  each event `order`, `drawer_open` or `drawer_close` with the tablet's own `id`. Each result is `saved`,
  `duplicate` or `rejected` (with `code`; `retry` means send it again). Orders come back with `order_number` and any
  `note`. `409 offline_kit_unknown` when the kit is not this tablet's.
* `GET /locations/{id}/offline` (`devices.manage`): the offline tablet, its current kit and the latest uploads.
* Orders carry `synced_at` and `sync_note` (null for orders taken online).
* `GET /locations/{id}/offline` also lists `flagged_orders` (offline sales with a `sync_note`, last 30 days) and
  `receipt_emails` (receipt emails taken on the tablet, with status `queued`, `sent`, `failed` or `skipped`).
* Receipts: an `order` event may carry `receipt_token` (22–64 URL-safe characters; the order stores its SHA-256).
  A `receipt_email` event `{id, order_id (the sale's client id), email, receipt_token?}` queues an email receipt for
  a sale that has uploaded (`order_not_found` otherwise; the result's `note` says when email is not set up).
  `GET /public/receipts/{token}` (no sign-in) returns the receipt of an uploaded offline sale, without ids, staff or
  card details (`404 receipt_not_found`).

## Café features

See [cafe-checklist.md](cafe-checklist.md).

* Cup labels: `label_printer_id` on `POST /kitchen-stations` and `PATCH /kitchen-stations/{id}` (a printer at the same
  location, or null; `invalid_printer`). Sending items to such a station queues one print job of kind `label` per cup
  on that printer, besides the station's ticket.
* Meal deals: modifiers take `product_id` (the item the choice makes; `invalid_product`, `nested_deal`). An order
  line for a product with such choices is billed once and stores `components` (`product_id`, `name`, `quantity`,
  `modifiers`, `deal`); the kitchen gets a ticket item per component.
* Customer displays: device role `customer_display`; `PATCH /devices/{id}` takes `paired_pos_id` (a POS terminal at
  the same location; `wrong_device_role`, `invalid_pos`) or `unpair: true`. The till sends
  `PUT /pos/display {order_id, stage: idle|order|paying|done, change_cents}` (204; `invalid_order`), which raises the
  live event `display`. `GET /display/current` (customer display or POS device) returns `{restaurant_name,
  location_name, paired, pos_name, stage, order, change_cents, server_time}`; `order` has the lines, subtotal, discount,
  taxes, tip, total, paid and balance. A finished sale shows for 30 seconds.
* Gift cards: `POST /orders/{id}/gift-cards {amount_cents (500-50000), code?}` (POS) adds a line `Gift card ···1234`
  (not taxed, not discounted, never sent to the kitchen) and returns `{order, gift_card_id, last4, code}`; `code` is
  a new 16-digit number, returned only when none was given (`gift_card_exists`, `gift_card_code`,
  `exempt_category_missing`). The card becomes active when the order is fully paid; voiding its line before then
  cancels it (`gift_card_active` after). Orders carry `gift_card_cents` and items `gift_card_id`.
  `POST /pos/gift-cards/check {code}` returns `{last4, status: active|disabled|unknown, balance_cents}`.
  Spend with `POST /orders/{id}/payments {method: "gift_card", gift_card_code, amount_cents}` (no tip; succeeds at
  once; `gift_card_invalid`, `gift_card_insufficient` with `balance_cents`, `tip_not_allowed`,
  `gift_card_for_gift_card`). Refunding such a payment puts the amount back on the card. A refund that would take
  back money paid for an active card is refused (`gift_card_sold`, with `held_cents`): disable the card first.
  Back office (`payments.view`): `GET /gift-cards?q=<last 4>&status=` returns `{cards, outstanding_cents,
  active_count, sold_cents, redeemed_cents}`; `GET /gift-cards/{id}` adds `events`. `payments.refund`:
  `POST /gift-cards/{id}/disable` and `/enable` `{note?}` (`gift_card_not_issued`, `gift_card_refunded`).
  Reports take gift cards out of gross and net sales and item sales; the sales report adds `gift_cards_sold`.

