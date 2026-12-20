# Phase 8a: platform portal, plans, entitlements and limits

Phase 8 (SaaS super-administration, spec section 15) comes in three parts:
* **8a (this one):** the platform portal and its staff accounts, tenants, plans, feature entitlements and limits.
* **8b:** trials, Stripe Billing in test mode and invoices.
* **8c:** usage monitoring, platform reporting, consent-based support access and the full audit views.

Decisions (from the Phase 8 plan):
* **Platform staff have their own accounts.** They are not restaurant employees, and their sign-in is separate, at
  `/platform`. Two-step sign-in with an authenticator app is required. Every action is recorded.
* **Three plans.** Starter (individual restaurants), Growth (growing businesses) and Group (restaurant groups).
  Prices are placeholders and can be edited in the portal.
* **Limits block adding, never remove.** Over a limit, everything already there keeps working; only adding more is
  refused, with a link to the plans.
* Existing tenants and the demo account start on Group. New sign-ups start on Growth (`POS_SIGNUP_PLAN`).
* The logo and colours (navy `#03112B`, orange `#EA7F33`) are used on the portal and on the restaurant sign-in and
  sign-up pages. White text on orange is too faint to read, so orange buttons carry navy text.

**Gate: "portal, plans and limits work end to end; nothing is removed on a downgrade"**: met.
* Checked by `tests/test_platform_8a.py` (15 tests) and the `e2e/platform8a.mjs` browser walkthrough.

## Spec section 15

| Item | Status | Where |
| --- | --- | --- |
| Separate platform administration portal | Done | `/platform` has its own shell, accounts, tokens (`typ: platform`) and rate limiter. Restaurant tokens are refused there, and platform tokens are refused everywhere else |
| Tenant registration | Done | Self sign-up at `/admin/register` (now on the Growth plan). Platform staff can also set a tenant up |
| Restaurant onboarding | Done | **Restaurants → Set up a restaurant**: company, first location, owner and plan, with a reason. The owner's temporary password is shown once |
| Restaurant groups, multiple locations | Done | Existing model (tenant → restaurants → locations). The Group plan has unlimited locations, priced per location after 3 |
| Subscription plans | Done | **Plans** page: price, extra-location price, limits and features. Edits apply at once. Plans are retired, never deleted |
| Feature entitlements | Done | Online ordering, catering, advanced analytics (alerts, schedules, insights, forecasts), multi-location comparison and custom roles. A missing feature withholds its permissions, so the admin app hides the area and the API refuses it (`feature_not_in_plan`). The public store and catering pages return 404 |
| Device limits | Done | Registering a device over the limit is refused (`plan_limit`). Group plans count devices per location |
| User limits | Done | Adding or reactivating an employee over the staff limit is refused. Locations work the same way |
| Tenant suspension and activation | Done | Suspend and reactivate, each with a reason. Suspension stops sign-in, existing sessions, terminals, kitchen screens and online ordering. Reactivating restores the previous status. Nothing is deleted |
| Extra allowances | Done | Per tenant: more locations, devices or staff, or one feature, optionally until a date. They can be ended early, with a reason |
| Audit logging | Done | `platform_audit_log` is append-only (the app role can only insert and read). It records sign-ins, failed codes, tenant views, every change with its reason, plans and staff. The audit page and the tenant page's activity table are for platform owners |
| Support administration | Partly (8c) | Staff roles (owner, support, billing) and internal notes per tenant. Consent-based, read-only, time-limited support access comes in 8c |
| Usage monitoring | Partly (8c) | Locations, devices, staff, orders in 30 days and last order per tenant, with flags (at a limit, over a limit, no orders in 14 days). Trends come in 8c |
| Platform reporting | Partly (8c) | Home page counts by status and plan, plus the "needs attention" list. Reports come in 8c |
| Trial accounts | Done in 8b | 14-day trial, reminders, then read-only. See `phase8b-checklist.md` |
| Subscription billing | Done in 8b | Invoices and payments by hand; Stripe Billing in test mode (live test on hold). See `phase8b-checklist.md` |

## Platform roles

| Permission | Owner | Billing | Support |
| --- | --- | --- | --- |
| View restaurants, add notes | ✓ | ✓ | ✓ |
| Change plan, extra allowances, edit plans | ✓ | ✓ | |
| Suspend, reactivate, set up a restaurant | ✓ | | |
| Platform staff, audit log | ✓ | | |

The last active owner cannot be deactivated or demoted, and nobody can change their own role.

## Sign-in security
* Password, then an RFC 6238 code from an authenticator app.
  * The first sign-in shows a QR code and the key, then 10 one-time recovery codes, shown once.
  * The key is encrypted at rest. This needs `POS_DATA_ENCRYPTION_KEY`; without it, setup is refused.
* Each code works once.
* Failed passwords and codes lock the account the same way restaurant sign-in does.
* The session lasts 30 minutes (`POS_PLATFORM_SESSION_MINUTES`).
  * It is renewed only while someone is using the portal.
  * The token is kept only in memory, so a reload asks for the password and code again.
* Signing out, a password change, a two-step reset, a role change or deactivation ends every session of that user.
* Lost phone: an owner uses **Platform staff → Reset two-step**, and the user sets the app up again.

## Restaurant side
* **Plan & limits** (`/admin/plan`, `GET /subscription`) shows:
  * the current plan;
  * usage bars;
  * included and locked features;
  * the other plans.
* Until 8b, plan changes are made by Tablyx.
* Navigation hides Insights and Alerts without advanced analytics. A direct link goes to the plan page, with the
  missing feature named.
* Analytics settings hides the alert and schedule tabs without advanced analytics.
* A refused add (`plan_limit`, `feature_not_in_plan`) shows a toast with a **See plans** link.

## Set up
* Platform staff accounts: `python scripts/create_platform_admin.py --email … --name … --role owner`. It asks for a
  password of 12 characters or more.
  * The demo reset creates `platform@example.com` / `demo-platform-pass`.
  * Two-step sign-in is set up at the first sign-in.
* Set `POS_DATA_ENCRYPTION_KEY` (a Fernet key) on any server that runs the portal.

## Known limits and open items
* GST/HST on Tablyx's own invoices: for the accountant, before 8b goes live.
* The 7-day grace after a failed payment and Growth for new trials are assumptions, to confirm in 8b.
* Prices are placeholders.
