# Phase 6: Inventory, Customer Management and Employee Management

Decisions (confirmed with the product owner):
* **Stock deduction:** when an item is **sent to the kitchen**. Voiding it before the kitchen starts it returns
  the stock; voiding it after it was made records waste.
* **Loyalty:** a **visit-based stamp card**: one stamp per paid visit (optional minimum spend), at the POS and for
  signed-in online customers; the reward is applied as a discount.
* **Tips:** credited **per employee** (the server on the order), with an **optional daily pool** weighted by hours ×
  role weight; reported per pay period.
* **Time and cash:** **clock-in required** (configurable per location) and a **cash drawer per till** (float,
  pay-ins/outs, blind count, over/short per employee).

| Spec item | Status | Where |
| --- | --- | --- |
| Ingredient / stock items, units | Done | **Inventory → Stock**: stock unit (g, kg, lb, oz, mL, L, fl oz, each), purchase unit and pack size, SKU, category |
| Stock levels per location | Done | on hand, low-stock alert point, par level; "Low" badge and filter; live updates |
| Recipes and automatic deduction | Done | **Recipes & food cost**: per product, per variant and per modifier, in any compatible unit; deducted when sent to the kitchen from every channel |
| Waste tracking | Done | waste entries with reason; items voided after they were made are recorded as waste automatically |
| Stock counts and adjustments | Done | count sheet (variance recorded as a "count" movement); adjustments with a reason; kitchen role can count |
| Stock history | Done | append-only ledger with value and on-hand after, filter by item and type |
| Suppliers | Done | contact, account number, lead time, notes |
| Purchase orders and receiving | Done | draft → sent → partly received → received; suggestions from items below the alert point (to par); receiving at invoice price updates the average cost |
| Food cost | Done | recipe cost per product, food-cost %, summary over a period (sales vs. recipe cost), stock valuation by category |
| Customer profiles | Done | **Customers**: contact, birthday, tags, dietary needs, preferences, addresses, notes (pinned notes show on the POS), order history |
| Customer created at the POS | Done | from the order ticket: search by name/phone/email or quick add, with verbal consent checkbox |
| Visit history and statistics | Done | visits, spend, average order, visits per month, first/last visit |
| Segments | Done | new, regulars, top spenders, lapsed, no visits, birthday this month, reward ready, marketing consent, online account |
| Marketing consent (CASL) | Done | recorded with time and source; CSV export of consented customers only (audited) |
| Loyalty program | Done | stamp card settings (stamps needed, minimum spend, reward: free item / amount / percent, channels); manual adjustments (audited) |
| Redeem at the POS and online | Done | POS **Use reward** button on the ticket; "Use my reward" switch at online checkout for signed-in customers |
| Promo codes at the POS | Done | in the Discount dialog (codes enabled for the "pos" channel) |
| Clock in / out, breaks | Done | POS name button: clock in, start/end break, clock out with declared cash tips; banner when clock-in is required |
| Timesheets | Done | **Staff & time → Timesheets**: hours, scheduled hours, labour cost by employee; managers add missed shifts and correct entries (audited); entries open too long are flagged |
| Scheduling | Done | weekly schedule, draft and publish; overlap check; employees see their next shift on the POS |
| Tips | Done | per employee (card and cash), optional pool by hours × role weight, payable per pay period |
| Employee performance | Done | orders, net sales, average check, guests, items, discounts, voids, tips, hours, sales per hour |
| Cash drawer management | Done | POS **Drawer**: open with float, pay in, pay out / tip out (manager approval), blind count by denomination, over/short; back office report per till and per employee; manager can close a drawer left open |
| Permissions | Done | `inventory.manage`, `inventory.count`, `customers.view`, `customers.manage`, `staff.manage`, `cash.drawer`, `cash.manage` |

## How it works for the restaurant
1. **Staff & time → Settings**: turn on "must be clocked in" and "cash payments need an open drawer"; set the
   float, pay period and tip pooling.
2. **Inventory**: add stock items and their levels, then **Recipes & food cost** to say what each menu item uses.
   Receive deliveries directly or through a purchase order.
3. **Customers → Loyalty program**: turn on the stamp card and choose the reward.
4. On the POS: tap your name → **Clock in**; open **Drawer** with the float; on an order, **Add customer**;
   when a reward is ready, **Use reward**. At the end of the shift: **Drawer → Count & close**, then clock out.
5. In the back office: timesheets, tips and over/short for payroll; stock history and food cost.

## Known limits / to confirm
* **Cash rounding:** cash totals are rounded to the nearest 5¢ (added after this phase), so drawers expect
  amounts in nickels. The count screen's "Rolls $" field is for rolled coins.
* Clock-in and the drawer requirement are **off by default** for existing locations; turn them on per location.
* Stock can go negative (the kitchen is never blocked by stock); negative stock shows as low.
* Payroll export (to a payroll provider) and statutory holiday rules are not included; timesheets and tips are
  report-only.
* Inventory transfers between locations are not built yet (record them as adjustments at each location).

## Tests
* Backend: `backend/tests/test_inventory.py` (8 tests: units and recipe validation, deduction on send, restock
  vs. waste on void, order void, low-stock alerts / counts / adjustments / waste, purchase-order receiving and
  average cost, food-cost reports, per-location stock), `backend/tests/test_customers.py` (6 tests: POS lookup,
  quick add, attach and stats; profiles, notes, addresses, segments and export; stamps earned, redeemed, released
  and reversed on refund; reward returned on void; online sign-up claiming a profile and using a reward; promo code
  at the POS), `backend/tests/test_staff.py` (4 tests: clock in/out, breaks and enforcement; timesheet edits and
  schedule; tips per employee and pooled; cash drawer blind count and over/short).
* Browser: `frontend/e2e/phase6.mjs`: clock-in requirement, drawer open and pay-out with manager PIN, new customer
  on a POS order, stock deducted on send, cash payment and stamp, reward redemption, blind count $5 short,
  clock-out, and the back-office inventory, customer, timesheet, tips, drawer and settings screens. Run it against
  the demo data (`backend/scripts/seed_demo.py`, or `backend/scripts/reset_demo.py --yes` for a fresh demo).
