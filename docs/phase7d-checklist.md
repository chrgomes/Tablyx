# Phase 7d: forecasts, business insights and customer analytics

7d completes Phase 7. It covers sales, staffing and inventory demand forecasts, business insights and day-close
anomalies that explain the data behind them, and customer analytics (addendum section 11, which no earlier
sub-phase covered).

Decisions (follow the Phase 7 plan):
* Plain statistics calculated in the platform. No outside AI service; nothing leaves Tablyx.
* Live queries for reports.
* Suggestions are never applied. No code path in 7d changes a price, a schedule, a purchase order or a setting.
* Estimates are labelled as estimates.

**Gate: "forecasts back-tested on past data; all 15 acceptance criteria pass"**: met.
* The forecast is back-tested over 28 days against "same day last week", in tests and on the Sales forecast page,
  which always shows both errors. On 60 synthetic noisy histories it has a smaller average error and wins in at
  least 80% of them (`test_method_beats_same_day_last_week`).
* The 28-day back-test can still favour the simple baseline now and then. The page says so when that happens.

## Addendum section 12 (business intelligence)

| Capability | Status | Where |
| --- | --- | --- |
| Daily business performance summary | Done | Insights tab: the last business day in words against the same weekday a week before. The daily summary email (7c) now includes the day's unusual results |
| Sales trend identification | Done | Insight "Sales up/down N% over the last 4 weeks" (28 vs 28 days, at least ±10%) |
| Food cost anomaly detection | Done | Day close: food cost % against the previous 28 closed days (robust z ≥ 3 and ≥ 3 points). Live: cost of goods % against the previous 28 days. It names the largest driver: higher ingredient consumption (recipe usage), waste, or inventory variance |
| Labour cost anomaly detection | Done | Day close: labour cost % (≥ 5 points), with labour hours and net sales against usual. Live: 28 vs 28 days |
| Inventory waste analysis | Done | Insight when waste rises ≥ 25% (and at least $50), or when three items make up most of it, naming them |
| Menu profitability recommendations | Done | Insights from the menu engineering quadrants (7b): popular items with below-average margins (review price or portion cost) and slow, low-margin items. Prices are never changed |
| Sales forecasting | Done | **Insights & forecasts → Sales forecast**: 14 business days with a low–high range, the chart with the last 4 weeks, the back-test, and the accuracy of stored day-ahead forecasts (`analytics_forecasts`) |
| Staffing forecasts | Done | **Staffing**: suggested labour hours (forecast ÷ the sales-per-labour-hour target, or the last 28 days' actual) against published shifts, per day for 7 days and per hour for a chosen day |
| Inventory demand forecasting | Done | **Inventory demand**: usage per dollar of sales × forecast sales over the supplier's lead time + 7 days. Shows days of cover, run-out and reorder-point dates, and a suggested order in stock and purchase units. No purchase order is created |
| Performance comparisons | Done | Every insight compares with a stated baseline (previous 28 days, same weekday, colleagues). The locations comparison and period comparisons are in Reports (7a/7c) |
| Unusual transaction patterns | Done | Voids, discounts (not loyalty rewards) and refunds per employee as a share of the sales they served, against the colleagues' median (at least 2× and a minimum gap, 3+ events, last 14 days). Worded as "a pattern to review, not a finding of wrongdoing". Needs `analytics.labour` |
| Operational bottlenecks | Done | Menu items over-represented in late kitchen tickets ("Three menu items account for a disproportionate share of kitchen delays"), and station-hours late on ≥ 40% of tickets |
| Explain the data; never modify settings | Done | Every insight carries its figures (`evidence`), its comparison and a link to the report. There is no write path, and the page says so at the top |

## Addendum section 11 (customer analytics)

**Reports → Customers** (new permission `analytics.customers`, given to the Owner and Manager roles and the
Multi-location admin template). CSV, Excel and PDF export.

| KPI | Status |
| --- | --- |
| New vs returning customers, by week | Done (new = first paid order ever, any location) |
| Repeat customer rate | Done (2+ orders in the period) |
| Retention rate | Done (customers of the comparison period who came back) |
| Visit frequency | Done (visits per customer, and a 1 / 2 / 3–4 / 5+ table) |
| Average customer spend | Done |
| Customer lifetime value | Done as **spend to date** (historical, all locations). It is labelled "not a prediction" |
| Loyalty participation and redemption rate | Done (stamp-card members; rewards redeemed ÷ earned) |
| Promotion conversion | Partial: **promo code use** (share of orders). Conversion needs promotion views, which are not tracked |
| Customer acquisition cost | Done in 7c |
| Satisfaction, review rating, complaint rate, feedback trends | Not tracked: Tablyx has no customer feedback yet. Shown as "Not tracked" |

Data completeness: the share of orders with a customer attached is shown. Below 50% there is a note that the figures
describe only those orders.

## The 15 acceptance criteria (addendum)

| # | Criterion | Status | Evidence |
| --- | --- | --- | --- |
| 1 | Integrate into the existing Tablyx application | Pass | One app, one login and one permission system. Analytics is a module of the FastAPI monolith over the same tables; the pages are in the admin shell. All earlier walkthroughs still pass |
| 2 | Use actual POS and operational data | Pass | Every figure is read from orders, payments, refunds, kitchen tickets, time entries, shifts, the stock ledger and loyalty events. There are no sample or simulated figures in the product (`test_formulas_match_the_orders`) |
| 3 | Calculate KPIs consistently | Pass | One KPI engine (`facts` → `kpis`) feeds dashboards, reports, exports, alerts, the daily summary and the forecasts. Forecast history uses the Net sales KPI's own functions (`test_exports_match_the_report`, `test_sales_forecast_api_with_history_and_without`) |
| 4 | Historical and current-period reporting | Pass | Today live; presets from today to this year and custom ranges; comparisons with the previous period, last year or saved periods; stored day-close values and forecasts (`test_periods_and_comparisons`) |
| 5 | Configurable KPI targets | Pass | 7c targets per location or all, audited (`test_targets_scale_per_business_day_and_are_audited`) |
| 6 | Role-based dashboard permissions | Pass | `analytics.view / financial / labour / export / compare / manage / customers`. Each insight shows only with its permission (`test_server_has_no_analytics_and_kpis_respect_permissions`, `test_transaction_patterns_by_employee`, `test_customer_analytics`) |
| 7 | Multiple restaurant locations | Pass | Owners see all locations, managers their assigned ones. Locations comparison; forecasts and insights per location (`test_manager_only_sees_assigned_locations`, `test_tenant_isolation_and_location_access`) |
| 8 | Interactive charts and drill-down reports | Pass | Chart.js charts with tooltips (sales and forecast band, staffing by hour, menu map, customers by week). KPI cards and insights link to the records or the report behind them |
| 9 | Exportable reports | Pass | CSV, Excel and PDF for every report, the customers report and the three forecasts; exports are audited |
| 10 | Mobile and desktop interfaces | Pass | Responsive Bootstrap layouts. The 7d walkthrough opens Insights, Sales forecast and Customers on a 390 px phone screen and checks there is no sideways scrolling (wide tables scroll inside their own box) |
| 11 | Identify missing or incomplete source data | Pass | Completeness % and notes on cards (missing recipes, hourly rates, marketing spend, guest counts). "Not enough history" on forecasts; rough ranges flagged; the share of orders with a customer; untracked KPIs labelled |
| 12 | Avoid presenting estimates as verified financial results | Pass | Costs, margins and gross profit say "estimate". Forecasts show ranges and "Estimates, not results"; spend to date says "not a prediction"; exports carry the same wording |
| 13 | Prevent cross-tenant data exposure | Pass | PostgreSQL row-level security on every table, including the new `analytics_insights` and `analytics_forecasts`, plus location checks (`test_other_tenants_data_never_leaks`, `test_settings_and_alerts_are_isolated_between_tenants`, `test_tenant_isolation_and_location_access`) |
| 14 | Acceptable dashboard loading performance | Pass | Ten weeks at about 40 orders a day: sales forecast, staffing, inventory demand and insights together load in about 1 s in tests (`test_forecasts_and_insights_respond_quickly`; each page must load in under 2 s) |
| 15 | Preserve existing platform functionality | Pass | Full backend suite and all nine browser walkthroughs (smoke, online, catering, takeout, phase 6, analytics, operations, 7c, 7d) pass; the migration upgrades and downgrades cleanly |

## How it works for the restaurant
1. **Insights & forecasts → Insights**: what stood out, with the numbers behind it and a link to the report.
   Unusual days also appear on **Today → Needs attention** until someone acknowledges them.
2. **Sales forecast**: the next two weeks with a range. "How good is it?" shows how the forecast did against simply
   repeating last week. Holidays and local events are not known to the forecast: adjust for them yourself.
3. **Staffing**: set a sales-per-labour-hour target under **Analytics settings → Targets** to get suggested hours,
   then compare them with the published schedule.
4. **Inventory demand**: what to order first and roughly how much. Place orders under **Inventory** as usual.
5. **Reports → Customers**: new and returning customers, retention and loyalty. Attach customers to more orders for
   fuller figures.

## Limits (by design or for later)
* No outside AI service and no free-text "AI" summaries; insights are rules with their thresholds documented above.
* Forecasts do not know holidays, weather or events. Accuracy of stored day-ahead forecasts builds up from now on.
* Customer feedback, reviews and complaints need a feedback module (a future module in the plan).
* On hold, as before: Stripe test-mode run, legal review, real email/SMS provider and delivery-app tests.
