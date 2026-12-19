# Phase 7b: KPI depth (operations analytics)

7b extends the 7a KPI engine to the kitchen, the menu, inventory, the dining room and labour. It also tracks order
accuracy (reason codes on voids, and remakes), gives servers a summary of their own shift, and moves the older
staff-performance and food-cost reports to business days. Everything reads the same business-day windows and KPI
definitions as 7a, so the screens and exports agree.

Decisions (follow the Phase 7 plan): live queries, no outside AI service, no guest-count prompt (guest count stays
optional, and figures that depend on it say how much is missing), weighted-average cost. A remake does **not**
change the bill: it fires the item to the kitchen again as a rush and records the extra portion as waste.

| Spec item | Status | Where |
| --- | --- | --- |
| Void reason codes | Done | **POS → tap a sent item → Void**: every reason has a code (customer changed mind, entered in error, made incorrectly, quality, took too long, out of stock, other). Whole-order voids carry the code too. The API accepts `code` on both void endpoints (optional, so older clients keep working) |
| Remakes | Done | **POS → tap a sent item → Remake**: wrong item entered, made incorrectly, quality, long wait, other. Needs `orders.void` or a manager PIN; refused for unsent items, voided orders, and the reasons "changed mind" and "out of stock". Records an `item_remakes` row (append-only), takes the recipe from stock as waste, fires a rush ticket and is audited (`order.item_remade`). Works on closed orders too |
| Order accuracy | Done | Closed orders with no error void and no remake ÷ closed orders. Its completeness is the share of voids after sending that have a reason code ("N voided items have no reason code"). Also **remake rate** (items remade ÷ items sold), **remakes** and **items sold** |
| Kitchen report | Done | **Reports → Kitchen**: ticket times by station (average, 9 in 10 within, late count and %), by item (slowest first, with remakes), by hour fired, remakes by item and reason, every void and remake reason and whether it counts against accuracy |
| Menu engineering | Done | **Reports → Menu engineering** (`analytics.financial`): per item, sold, mix % of its category, net sales, recipe cost (what the sold items took from stock), margin per item, total margin, cost %, quadrant (Star, Plowhorse, Puzzle, Dog) with a suggestion, and a scatter chart. Items without a recipe are left out and listed; the share of sales with a recipe is shown |
| Inventory and food cost | Done | **Reports → Inventory** (`analytics.financial`): usage, waste, count variance and receipts by stock item; waste by reason (remakes grouped); stock value now; items at or below the reorder point; cost-of-goods cards |
| Front of house and tables | Done | **Reports → Front of house**: dine-in checks, covers, table turns per table per day, average time seated, time to first order, time between courses, net sales per cover and per seat-hour, the share of checks with a guest count, and a by-table breakdown with areas |
| Labour, scheduled vs actual | Done | **Reports → Labour** (`analytics.labour`): per employee, scheduled hours (published shifts), actual hours, variance, late starts (more than 5 minutes after the shift start), missed shifts, unscheduled time-clock entries, labour cost and sales per hour; by department; a chart |
| Employee turnover | Done | **Employees → Start date / End date**. Deactivating someone sets the end date to today unless one is given; reactivating clears it. Turnover = people who left in the period ÷ average headcount × 100; the note says how many have no start date (their record's creation date is used) |
| Server shift summary | Done | **POS → your name → My shift today**: your own checks, net sales, average check, tips, guests, items sold, top items, open checks, discounts, voids, remakes and hours for today's business day. No analytics permission is needed; it only ever shows the caller's figures |
| Older reports on business days | Done | `GET /staff/performance` and the inventory food-cost summary (`start_day`/`end_day`) count closed orders on the business day they closed in. **Inventory → Recipes** uses the last 30 business days |
| Exports | Done | The five new reports export to CSV, Excel and PDF from the same table specification the page renders |
| Data completeness on every KPI | Done | Each card and figure carries its note (missing reason codes, missing guest counts, items without recipes, missing hourly rates, missing start dates) |

## How the figures are calculated
* **An error** is a void coded wrong item entered, made incorrectly, quality or long wait, or any remake. "Changed
  mind", "out of stock" and "other" voids are not errors. Voids without a code are not counted as errors; they lower
  the completeness instead.
* **Ticket time** is from the ticket reaching the kitchen to it being bumped; for an item, to the item being marked
  ready (or the ticket bumped). A ticket is late after the location's kitchen setting (12 minutes by default).
* **Menu engineering** is per menu category. Popular = at least 70% of an equal share of the category's items sold.
  Profitable = margin per item at or above the category's weighted average. Suggestions are never applied.
* **Time to first order** = check opened to the first items sent. **Between courses** = from the first send of one
  course to the first send of the next. **Seat-hour sales** = dine-in net sales ÷ (active seats × open hours).
* **Late start**: a clock-in more than 5 minutes after a published shift's start. **Missed shift**: a published
  shift that has ended with no clock-in. Time-clock entries that match no shift are **unscheduled**.
* **Sales per labour hour** shows "—" until at least 15 minutes are on the clock (a few seconds of clocked time made
  the figure meaningless).

## How it works for the restaurant
1. On the POS, choose a reason for every void; use **Remake** when an item has to be made again.
2. **Employees**: fill in start dates (and end dates for people who have left) so turnover is right.
3. **Staff & time → Schedule**: publish shifts so scheduled vs actual and late starts appear.
4. **Inventory → Recipes**: add recipes to the items listed under "Sold without a recipe".
5. **Reports**: Kitchen, Menu engineering, Inventory, Front of house and Labour tabs, each exportable.

## Known limits / to confirm
* Remakes are recorded from open or held checks on the POS screen (the API also accepts closed orders; there is no
  POS button for those yet).
* Menu engineering uses the current recipe list: an item whose recipe was removed drops out, even for earlier sales.
* Table turns count closed dine-in checks on a table; merged or moved checks count once, on their last table.
* Targets, saved views, scheduled reports and the daily email come in **7c**; forecasts and anomalies in **7d**.

## Tests
* Backend: `backend/tests/test_analytics_ops.py` (7 tests: void codes and order accuracy with completeness; a remake
  on a paid order firing a rush ticket, recording waste, leaving the bill and the sales ledger unchanged, needing
  approval and refusing bad reasons and unsent items; `item_remakes` tenant-scoped and append-only; kitchen times by
  station, item and hour with late tickets and the CSV export; menu-engineering quadrants and costs, an item without
  a recipe, financial access; front of house covers, seating time, first order, course gaps and tables; labour
  scheduled vs actual, late, missed and unscheduled shifts, start/end date validation, automatic end dates and
  turnover; the server's own shift; staff performance and food cost on business days). `test_analytics.py` now
  checks order accuracy is tracked.
* Browser: `frontend/e2e/operations.mjs`: on the POS a remake with a manager PIN (bill unchanged) and a coded void,
  payment, **My shift today** matching the API; then the Kitchen, Menu engineering, Inventory, Front of house and
  Labour tabs, the Kitchen CSV and the employee dates; a server is refused the reports.
