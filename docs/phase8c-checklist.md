# Phase 8c: usage, platform reports and support access

Phase 8 (SaaS super-administration, spec section 15) comes in three parts:
* **8a:** the platform portal and its staff accounts, tenants, plans, feature entitlements and limits.
* **8b:** trials, read-only accounts, invoices, billing by hand, and Stripe Billing in test mode.
* **8c (this one):** nightly usage counts, platform reports with CSV exports, and support access that the restaurant
  grants, read-only and audited.

Checked by `tests/test_support_8c.py` (14 tests) and the `e2e/support8c.mjs` browser walkthrough.

## To confirm

These were chosen to get going. Each is one constant.

| Item | Chosen | Where |
| --- | --- | --- |
| Grant lengths | 1, 24 or 72 hours | `HOURS` in `modules/platform/support.py` |
| One support session | Up to 60 minutes, never past the grant; open it again from the portal for more | `SESSION_MINUTES` |
| The same page or data read again | One audit entry per 5 minutes | `VIEW_DEDUPE_SECONDS` |
| "Near a limit" | 80% or more of a limit of 5 or more (smaller limits go straight to "at the limit") | `NEAR_LIMIT` in `modules/platform/router.py` |
| Usage day | UTC calendar day; yesterday is counted once it has ended | `modules/platform/usage.py` |
| Who sees reports | Platform owner and billing roles (`reports.view`) | `PERMS` in `modules/platform/auth.py` |
| Who opens support views | Platform owner and support roles (`support.access`) | same |

## Acceptance criteria

| Criterion | Status | Where |
| --- | --- | --- |
| Nightly usage counts are stored per tenant; the portal home flags tenants near a limit or inactive for 14 days | Done | `tenant_usage_daily`, filled by `platform_snapshot_usage(day)` from the worker. Flags `near_*_limit`, `at_*_limit`, `over_limit` and `inactive` on the home page and the Restaurants list (Needs attention). The restaurant page shows the 30-day trend |
| Platform reports (status, plans, sign-ups, trial conversion, recurring revenue, cancellations) show and export to CSV | Done | Portal → **Usage & reports**; `GET /platform/reports/summary`, `GET /platform/reports/{report}.csv`. Each export is audited |
| Without a grant support cannot open tenant data; with one it can read, every write is refused, and access ends when the grant expires or the owner ends it | Done | `POST /platform/support/{tenant}/session` needs an active grant (403 `no_support_grant`). Support tokens allow only GET/HEAD (403 `support_read_only`) and the database transaction is read-only too. Every request checks the grant, so ending or expiry takes effect at once (401 `support_ended`) |
| Every support view is listed for the owner and in the platform audit log | Done | Settings → **Support access** lists each page with the data read there; `support.viewed` in the tenant audit log and the platform audit log, plus `support.granted`, `support.ended` and `support.session_started` |

## Support access

1. The owner (or a role given `support.grant`; only Owner has it by default) opens **Support access** in the back
   office, picks 1, 24 or 72 hours, adds an optional note and grants access. A new grant ends the one before it.
2. Tablyx staff with `support.access` see the grant on the portal's **Support access** page and on the restaurant's
   page, and choose **Open support view**. The admin app opens in a new tab with a yellow banner: "Support view
   (read-only)", the staff name and the end time. The POS and feedback buttons are hidden.
3. Support sees the back office as the Owner would, except Support access itself. Saving anything shows "Support view
   is read-only". Plan limits still apply (pages outside the plan stay hidden).
4. The owner's page lists who looked, which pages, which data each page read, and when. **End access now** ends it;
   the support tab shows "Support view ended" at its next request.

Without a grant, the portal shows only platform facts: name, plan, status, usage counts, invoices and notes.

### How the read-only view is enforced
* The support token (`typ` "support") holds the tenant, the grant and the platform user. It is not an access token:
  it is refused by the platform API and is never refreshed. It travels in the URL fragment (never sent to a server)
  and the support tab keeps it in memory only.
* Each request: the method must be GET or HEAD; the platform user must be active and not signed out; the grant must
  belong to that tenant, not be ended and not be past its end. The request then runs under the tenant's row-level
  security like any other.
* The request's database session is set to `transaction_read_only`, so a GET that would write (a default settings
  row, say) is refused by PostgreSQL and returned as 403 `support_read_only`.
* The view is written to both audit logs in a separate session, before the page's data is returned. If that write
  fails, the request fails.
* The admin app sends the page it is on (`X-Support-Page`) so the owner's list groups data reads by page. Every read is
  stored with its API path whatever the header says.

## Usage counts

Each night (UTC) the worker writes one row per tenant for the day that ended: active locations, active devices, active
staff, orders created that day and in the 30 days to it, closed sales (order totals) for both, the last order and the
last staff sign-in. Counts only: no customer or order records leave the tenant. A day can be counted again (the row is
replaced).

## Reports

| Report | Definition |
| --- | --- |
| By status | Restaurants by status (trial, active, suspended, cancelled) |
| By plan | All, live (not suspended or cancelled) and paying restaurants per plan |
| Sign-ups | New restaurants per month, and how many were beta testers |
| Trial conversion | Restaurants that started on a trial (beta testers and accounts from before trials are left out): converted (active or past due, paid by hand or through Stripe), still on trial, lapsed. The rate is converted ÷ (converted + lapsed) |
| Recurring revenue | For each month, the paid Tablyx invoice subtotals (before tax) whose period covers the month's last day (today for this month), one invoice per restaurant |
| Cancellations | Stripe subscriptions ended (`billing.subscription_ended`) and suspensions per month, and restaurants cancelled now |
| Largest | Restaurants by orders in the last 30 days, with sales from the latest nightly counts |

Revenue comes from Tablyx's own invoices, so it is complete only once billing is live (the Stripe hold).
CSV files start with a byte-order mark for Excel, and cells that start with `=`, `+`, `-` or `@` are quoted so a
spreadsheet does not run them as formulas.

## Data
* `tenant_usage_daily` (platform data, no RLS; the runtime role can only read it): `day`, `tenant_id` and the counts.
* `support_grants` (tenant data, RLS): granted by, hours, until, note, ended at and by.
* Functions (SECURITY DEFINER): `platform_snapshot_usage(day)`, `platform_support_grants(max_rows)` (grants across
  tenants with the number of pages viewed), `platform_revenue_months(n)`.
* Roles: Owner gains `support.grant` (existing Owner roles are updated by the migration).

## Permissions
* Restaurant: `support.grant` (Owner): Support access page, grant and end.
* Platform: `support.access` (owner, support): the Support access page and support sessions. `reports.view` (owner,
  billing): Usage & reports and the CSV exports. Without `support.access` the restaurant page still shows the grant.

## Known limits
* Support views cover the back office (`/admin`). The POS, kitchen screens and boards use device sign-in and are not
  part of a support view.
* Pages show their data as of when they were opened (the back office has no live updates).
* The usage counts begin the night after this phase is deployed; there is no back-fill of earlier days (a day can be
  counted by hand with `SELECT platform_snapshot_usage('2026-12-01')` as the schema owner or the app role).
