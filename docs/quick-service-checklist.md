# Quick service, part 1: business types, the counter flow and the Solo plan

Quick service mode is planned in three parts (see the quick service plan doc):
* **Part 1 (this one):** a business type for each location, chosen at sign-up; the counter flow on the POS
  (no tables, take payment, then the order goes to the kitchen, called by number with an optional name, here or to go);
  and the Solo plan for carts and stands.
* **Part 3:** cash-only offline mode on one device ([offline-cash-checklist.md](offline-cash-checklist.md)).
* **Part 2:** food truck extras: stops, event menus, reports by stop ([truck-stops-checklist.md](truck-stops-checklist.md)).

Checked by `tests/test_quick_service.py` (13 tests) and the `e2e/quickservice.mjs` browser walkthrough.

## Business types

| Type | Counter service | Send to the kitchen after payment | Ask for a name | Tables and floor plan | Plan at sign-up |
| --- | --- | --- | --- | --- | --- |
| Restaurant | off | off | off | on | the sign-up plan (`POS_SIGNUP_PLAN`) |
| Quick service / counter | on | on | on (optional) | off | the sign-up plan |
| Food truck | on | on | on (optional) | off | the sign-up plan |
| Food cart or stand | on | on | on (optional) | off | **Solo** (unless a beta invite sets the plan) |

The type only picks starting values (`BUSINESS_TYPE_DEFAULTS` in `app/models/tenancy.py`). Each setting can be changed
on its own in **Locations → Edit → How this location works**. Choosing another type there brings in that type's
defaults, which can be changed before saving; nothing else changes and orders, menus and history are kept. Through
the API, `PATCH /locations/{id}` with `business_type` alone changes only the type; add `"apply_defaults": true` to
reset the four settings to the type's defaults. Existing locations stay restaurants with their behaviour unchanged.

## Solo plan

$39 a month (CAD, before GST/HST): 1 location, 2 devices, 5 staff; the POS, kitchen tickets and reports. Online
ordering and catering are not included (as on Starter). Seeded by migration `f8a9b0c1d2e3` and in `DEFAULT_PLANS`.
To sell it through Stripe Billing, platform staff press **Sync to Stripe** on the plan once.

## Acceptance criteria

| Criterion | Status | Where |
| --- | --- | --- |
| Sign-up asks for the business type and sets up the first location to suit it | Done | Sign-up page; `RegisterTenantIn.business_type`; `create_tenant` |
| The type is per location, changeable at any time, never deleting data | Done | Locations page; `LocationPatch.business_type`, `apply_defaults` |
| Counter POS: opens on a new order, Floor hidden when tables are off, "New order" in the menu bar | Done | `pos-shell.ts`, `PosSession.homeUrl()`; the device's location settings come with `GET /devices/current` |
| Here or to go on counter orders, shown on the POS, kitchen screen, expo, kitchen chit and receipt | Done | `orders.dine_option`, `kitchen_tickets.dine_option` |
| Optional name prompt before payment (Skip or Continue) | Done | `order-screen.ts` `nameDone()` |
| Counter orders go to the kitchen once fully paid; a part payment sends nothing; Send now stays available | Done | `fire_if_paid()` in `payments/service.py`, `send_pending()` in `orders/service.py` |
| After payment the POS shows the order number and opens the next order | Done | `checkoutFinished()` |
| Called by number on the pickup board, with first names if the location turns names on | Already there | Kitchen settings → pickup board |
| Full-service restaurants keep their flow (paying does not send an unsent order) | Done | `test_restaurant_takeout_is_not_sent_by_payment` |
| Solo plan limits: 2 devices, 1 location, no online ordering | Done | `test_solo_plan_limits` |
| Landing page shows Solo and answers "Does it work for a counter, food truck or cart?" | Done | `landing/index.html` |

## Not in part 1

* Offline mode (part 3, [offline-cash-checklist.md](offline-cash-checklist.md)) and truck stops (part 2,
  [truck-stops-checklist.md](truck-stops-checklist.md)), built separately.
* Card payments still need the Stripe test-mode set-up (on hold); counters take cash until then.
