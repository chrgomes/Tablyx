# Phase 7a: KPI dashboard and reports (core)

Phase 7 is planned in four parts (see the Phase 7 planning document). 7a is the core: one KPI engine, the live
**Today** dashboard, the **Reports** page with charts and comparisons, exports, and the settings the figures depend on.

Decisions (confirmed with the product owner):
* **Business day:** a sale belongs to the business day whose opening precedes it. Default hours are Monday to
  Thursday and Sunday 11:30 AM to 10 PM, Friday and Saturday 11:30 AM to midnight, so a 12:15 AM Saturday sale counts
  toward Friday. Hours are set per location.
* **Charts:** Chart.js (interactive), loaded only on the pages that draw a chart.
* **Today replaces Overview** as the back-office home page.
* **Food cost** uses the Phase 6 weighted-average cost.
* **Calculation:** live queries on the operational tables (no copy of the data); summary tables come with the
  scheduled worker in 7c.
* **Access:** owners see every location and the combined view; managers see their assigned locations; servers see no
  analytics in 7a (their shift summary comes in 7b).
* Dropped: an outside AI service, a guest-count prompt on the POS (guest count stays optional), operating-expense entry.

| Spec item | Status | Where |
| --- | --- | --- |
| One KPI definition used everywhere | Done | `backend/app/modules/analytics/kpis.py`: label, formula, unit, which direction is good, permission and data completeness; cards, tables and exports all read it. `GET /analytics/kpis` lists the definitions a user may see |
| Primary KPIs | Done | gross sales, net sales, transactions, guests, average transaction, average spend per guest, food cost %, labour cost %, prime cost %, gross profit (estimate), average kitchen ticket time; order accuracy shown as "Not tracked yet" until 7b |
| Business days per location | Done | **Locations & taxes → Edit**: business hours per weekday (closed days, closes past midnight, DST-safe) |
| Period presets and comparisons | Done | today, yesterday, this/last week, last 7/14/30 days, this/last month, this quarter, this year, custom (up to a year); compare with the previous period, the same period last year (same weekdays for day ranges) or custom dates. A period that includes today is compared at the same time of day |
| KPI cards | Done | value, previous value, change %, good/bad indicator, target (shown as "—" until targets arrive in 7c), formula on hover, completeness note, link to the records |
| Live Today dashboard | Done | **Today**: six cards against the same weekday last week at the same time, sales by hour, needs attention (low stock, voids, refunds, open drawers, late tickets, long breaks), right now (open checks, tables, staff), kitchen by station, channels, top items, coming up (online orders, catering). Refreshes every 30 seconds |
| Sales reports | Done | **Reports → Overview / Sales**: by business day, by hour (average per open day), by channel, by category, by sales class (food / beverage / alcohol / other), every item, payment methods, by server, by location |
| Financial summary | Done | **Reports → Financial**: tax, tips, fees, discounts, refunds, voids, cost of goods (estimate), waste, gross profit and margin (estimates), labour cost and hours, labour by department, prime cost |
| Filters | Done | location (or all combined, with `analytics.compare`), channel, server (`analytics.labour`). Cost and labour figures are hidden under a channel or server filter because they are not recorded per channel |
| Multi-location | Done | owners (or a role with `analytics.compare`) can combine locations; a by-location table appears |
| Exports | Done | CSV (UTF-8, opens in Excel), Excel (a sheet per section, number formats) and PDF, of exactly the figures on screen; every export is audited (`analytics.exported`) |
| Sales classes | Done | **Menus → category** and **Products** (a product can override its category). The migration classes existing alcohol-taxed products as alcohol and drink categories as beverage |
| Departments | Done | **Roles**: front of house, back of house, management, used for labour by department |
| Role templates | Done | **Roles → Add role → Start from a template**: General manager, Assistant manager, Kitchen manager, Multi-location admin |
| Hourly rates | Done | **Employees**: hourly rate, visible and editable only with `analytics.labour`; the amount is kept out of the audit log |
| Permissions | Done | `analytics.view`, `analytics.financial`, `analytics.labour`, `analytics.export`, `analytics.compare`; the Owner and Manager roles get all five |

## How the figures are calculated
* **Gross sales** = item sales (subtotal) on orders **closed** in the period. Tax, tips and delivery fees are not
  sales. **Net sales** = gross − discounts − the sales part of refunds. A refund counts on the day it succeeded;
  its sales part is `amount × (subtotal − discount) ÷ (total + tip)`, so tax and tips are taken out in proportion.
* **Item and class sales** spread an order's discount over its lines by value. Refunds are not attributed to items,
  so item and class sales add up to gross − discounts.
* **Voided items** are items voided after they were sent to the kitchen; voided orders are counted separately.
* **Labour cost** = hours on the time clock (minus unpaid breaks) × the employee's hourly rate, before payroll
  taxes and benefits. With no hours in the period, labour and prime cost show "—", not 0%.
* **Cost of goods** = recipe usage of items sold + waste ± stock-count variance and manual corrections, at
  weighted-average cost; **food cost %** uses the recipe cost of food items over food sales. These are
  operational estimates, not accounting figures; operating expenses are not recorded, so net profit is not shown.
* **Average kitchen ticket time** is from a ticket reaching the kitchen to being bumped done.

## How it works for the restaurant
1. **Locations & taxes → Edit**: check the business hours (they decide which day a late sale belongs to).
2. **Menus** and **Products**: check that drinks and alcohol are classed correctly.
3. **Employees**: enter hourly rates so labour cost appears; **Roles**: set each role's department.
4. **Today** for the shift in progress; **Reports** for any period, with comparisons and exports.

## Known limits / to confirm
* Targets, saved views, scheduled reports and the daily email to the owner come in **7c** (with a scheduled
  worker and summary tables); forecasts and anomaly detection in **7d**.
* Order accuracy needs remake and error reasons on voids (7b). *Done in 7b.*
* Older reports (staff performance, inventory food-cost summary) still use calendar days; they move to the
  business-day engine in 7b. *Done in 7b.*
* Changing a location's business hours changes how past sales are grouped (figures are calculated live).
* Labour cost leaves out payroll taxes, benefits and salaried staff.
* Implemented differently from the plan: business hours are a column on `locations` (not a separate table); KPI
  definitions live in code (the stored `kpi_definitions`, measurements, preferences and comparison tables come with
  7c); the Kitchen manager template has no financial access and the Assistant manager template has no labour
  access; there is no department filter on sales (servers are filtered by employee).

## Tests
* Backend: `backend/tests/test_analytics.py` (14 tests: business days at 11:29/11:30/12:15 AM, closed days and late
  closes, a DST change, hours validation; period and comparison maths; every sales formula checked against real
  orders with a discount, a refund, a voided item and a voided order; channel and class breakdowns; a sale moved to
  12:15 AM Saturday landing on Friday and a custom comparison; labour cost, missing hourly rates and departments;
  pay-rate visibility; CSV and Excel exports matching the report and audited; the Today endpoint; a server refused,
  a role without financial access getting no cost cards, a manager refused another location, the owner's combined
  view, another tenant's data never returned; business-hours validation, role templates and departments).
* Browser: `frontend/e2e/analytics.mjs`: three POS sales and a refund, then Today's net sales match the API, the
  Reports page charts, a channel filter hiding costs, the Sales tab, a CSV export with the same net sales, the
  Financial tab, the business-hours editor and a role template; a server is refused.
