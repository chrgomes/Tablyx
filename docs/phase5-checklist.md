# Phase 5: Catering Management

Decisions (confirmed with the product owner):
* **Intake:** staff create catering orders in the back office; customers can also send a **request** from the
  restaurant's page (`/order/<slug>/catering`), which staff turn into a quote.
* **Deposits and balances:** taken **online** from the customer's quote link (Stripe Payment Element on the
  restaurant's connected account; built now, **tested later**) or **in person** at the POS (cash, card terminal).
* **Quotes:** a private customer link (`/catering/<token>`) to view, download (PDF), accept and pay, plus PDF
  quotes and invoices; emailed through the Phase 4 email channel (**tested later** with SMTP).
* **Cancellation:** tiered by notice, editable per location. Default: 7+ days full refund, 3–7 days the deposit
  is kept, under 72 hours the full amount is due. The customer agrees to the policy when accepting; that copy
  is what applies, even if the location changes its policy later.

| Spec item | Status | Where |
| --- | --- | --- |
| Dedicated catering workflow | Done | back office **Catering** (list, editor, packages & settings, production); POS **Catering** tab |
| Catering packages | Done | per person or per tray (serves N), minimum quantity, dietary tags, items (linked to menu items or free text) |
| Bulk / large-quantity ordering | Done | quantities up to 10 000; packages expand to component quantities for the kitchen |
| Event dates, delivery dates | Done | event start and serve/pickup/delivery time; ready time = delivery time − travel minutes |
| Delivery addresses | Done | per event; fee from settings, editable per order |
| Customer contact information | Done | name, email, phone (normalised), company |
| Event instructions | Done | on the quote, the customer page and the production schedule |
| Custom menus | Done | mix packages, regular menu items (with variants/modifiers) and custom priced lines; discount |
| Special dietary requirements | Done | guest counts by need (vegetarian, vegan, gluten-free, dairy-free, nut-free, halal, kosher) + allergy notes; printed on kitchen tickets |
| Catering quotations | Done | versioned quotes with expiry; editing a sent quote returns it to draft for a new version; PDF |
| Deposits | Done | % per location, editable per order; fixed when the quote is accepted; paying it confirms the order |
| Partial payments | Done | any amount at the POS (deposit / balance presets) or online (deposit or balance) |
| Remaining balances, payment deadlines | Done | balance due N days before; overdue flag; one email reminder 2 days before the deadline |
| Order confirmation | Done | automatic on deposit (or when none is required); manager can confirm without deposit; email |
| Catering production schedules | Done | **Production** page per day: events with times, delivery, dietary needs, and a prep list added up by station; printable. Kitchen tickets go out *production lead* minutes before ready time (or "Start production now") |
| Catering order status | Done | draft → quoted → accepted → confirmed → in production → ready → completed; cancelled / declined / expired |
| Advance scheduling | Done | minimum notice and maximum days ahead for requests; any date for staff |
| Configurable cancellation policies | Done | tiers by hours of notice: full refund / keep deposit / keep % / full amount due; staff may keep less |
| All channels feed the central order engine | Done | each event owns an ordinary order (`channel = catering`): same pricing, taxes, payments, refunds, kitchen and takeout display (Catering lane) |

## How it works for the restaurant
1. **Catering → Packages & settings**: turn catering on, set deposit %, notice, policy and terms; add packages.
2. A request arrives (email to the address in settings, and in **Catering → Requests**), or staff create one.
3. Open it, build the menu, adjust details, **Send quote**. The customer gets the private link.
4. The customer accepts (typing their name) and pays the deposit online, or pays at the counter: POS **Catering**
   tab → the order → **Deposit**. Phone acceptance: **Record acceptance**.
5. Paid deposit → **Confirmed**; the kitchen gets the tickets at the scheduled time; the order shows in the
   takeout display's **Catering** lane for hand-off; collect the balance at the POS or online.
6. **Cancel…** shows what the policy keeps, what is refunded to an online card automatically, and what to refund
   at the POS (cash / terminal). The order then holds only a "Cancellation charge" line.

## Known limits / to confirm
* **Accountant to confirm:** the cancellation charge is recorded with the *exempt* tax category (treated as
  liquidated damages, not a supply of food); the catering delivery fee follows the Phase 4 rule (taxed in
  proportion to the items). Both may differ by province.
* Online payments (Stripe) and emails (SMTP) are covered by automated tests against stand-ins only. Emails
  carry the link to the quote; the PDF is downloaded from the page (not attached).
* Date and time fields in the back office use the browser's time zone; PDFs and emails use the location's.
  Staff working in another time zone than the restaurant should keep this in mind.
* E-transfer and cheque are not payment methods yet; record them by confirming without a deposit.
* Once tickets have gone to the kitchen, the menu is locked (cancel or adjust at the POS).

## Tests
* Backend: `backend/tests/test_catering.py` (21 tests): settings validation and permissions, packages,
  pricing of packages / products / custom lines with delivery and HST, listing and POS visibility, quote link,
  acceptance, partial and full deposit at the POS, policy snapshot, quote versions and expiry, no-deposit
  confirmation, production schedule and component kitchen tickets, takeout lane, each cancellation tier
  (cash refund at the POS voids the order; deposit kept; full amount owed; staff waiver), decline, online
  deposit and automatic card refund on cancellation, payment read-back without webhook, balance reminders,
  customer requests (minimums, notice, idempotency, notification), tenant isolation.
* Browser: `frontend/e2e/catering.mjs`: settings and a package, a customer request, staff quote with a custom
  line, customer acceptance, cash deposit at the POS, confirmation, production schedule, cancellation preview.
