# Quick service, part 2: truck stops, event menus and reports by stop

A food truck sells from a different place each day. With **truck stops**, the owner plans where the truck will be and
when. Online ordering is open only during a stop, pickup orders are collected at the stop's address, a stop can use
its own menu, and reports split sales by stop.

Checked by `tests/test_truck_stops.py` (8 tests) and the `e2e/truck.mjs` browser walkthrough.

## For the owner: running a truck

**Turning it on.** Truck stops are on by default for a food truck, and off for the other business types. To change
it, go to *Locations → Edit → How this location works → Truck stops*. While it is on, the location's weekly opening
hours are not used for online ordering: the stops are the hours.

**Planning the week.** Go to *Stops* in the back office (it appears once a location has truck stops) and choose
*Add stop*. A stop has:
* a place, for example "Ontario Place";
* the address where customers pick up;
* an optional note for customers, for example "By the east gate";
* a date with a start and end time, in the truck's own time zone;
* a menu: the usual one, or an event menu.

Stops at one location cannot overlap, a stop lasts at most 24 hours, and stops can be planned up to 60 days ahead.
*Copy* (or *Go again* on a past stop) fills in the same place for another day. A stop that hasn't started can be
moved or deleted. A stop with orders is kept for the reports, and a stop that is under way can be extended or
ended early.

**Starting a stop on the spot.** When the truck parks somewhere that wasn't planned, tap **No stop** in the POS header
and fill in the place, the address, how long you're staying ("We're at Ontario Place until 8") and the menu. A
planned stop can also be started early from the same dialog. While a stop is running, the header shows its name and
end time. Tap it to see the order count or to **End stop** when you leave. Starting and ending a stop needs the
permission to create orders. A stop also ends by itself at its end time.

**What customers see.** The ordering page shows a **Find us today** panel with the current stop, its address, the
end time and a map link, plus the stops coming up in the next 7 days. Between stops, the panel says the truck isn't
parked anywhere and customers can order ahead for the next stop's times. Checkout says where to pick up, and the
order tracking page shows the pickup address of the stop the order was placed for. Delivery stays off for trucks
unless the owner turns it on in the storefront settings.

**Event menus.** Make the festival menu in *Menus* like any other menu: it can have its own items, or the same items
with festival prices as separate products. Then choose it on the stop. During that stop it replaces the location's
usual menus on the POS and online. Items not on it can't be ordered (`product_unavailable`). Catering orders always
use the usual menus. When the stop ends, the usual menus come back on the POS within a minute, or at once when the stop is ended from the POS.

**Prices at a stop.** In the stop dialog, *Prices at this stop* lists items (or, for items with sizes, each size)
with the price to charge during that stop, next to the usual price. They apply on the POS, online and in the offline
kit while the stop runs, then the usual prices come back. *Go again* copies them with the stop. This works with or
without an event menu, so festival prices no longer need separate products.

**Ordering ahead for a stop.** When the truck has more than one stop coming up, the ordering page has an **Ordering
for** choice. The menu, the prices and the pickup times are those of the chosen stop, and items not sold there are
taken out of the cart (the customer is told which). Without a choice, the pickup time decides: an order for tomorrow
is priced with tomorrow's stop's menu and prices.

**Reports by stop.** *Reports → Sales* has a **By stop** table for any location with stops. For each stop it shows
the orders, net sales, tips, average order and top items, with a total. Sales made outside any stop are under
**No stop**, so the rows add up to the period's net sales. The API also takes `stop_id` to report on a single stop.
Owners and managers who can see labour also get **Labour** and **Labour %** columns: each shift's paid hours and cost
are shared among the stops it overlapped, by clock time; time outside any stop (driving, prep) is under **No stop**.
The labour rows add up to the period's labour cost. A report filtered to one stop, channel or server has no labour
split, because hours are kept per location.

## How it works

| Piece | Where |
| --- | --- |
| Stops: place, address, notes, window, event menu; no overlaps (the location row is locked while checking) | `truck_stops` table, `app/modules/stops/service.py` |
| The location switch (default on for `food_truck`) | `locations.truck_stops`, `BUSINESS_TYPE_DEFAULTS` |
| Online hours come from the stop windows when the switch is on | `online/hours.py` (`stops=`), `online/public.py: _stop_windows` |
| Event menu replaces the location's menus: the POS uses the current stop's; online uses the current or next stop's | `menu/catalog.py: _event_menu`, `stops.service.menu_for` |
| Orders are tagged with their stop: POS orders when created, online orders by the stop covering the pickup time, offline orders by the stop covering their sale time | `orders.truck_stop_id`, `stops.service.stamp` |
| Pickup address on the store, the checkout and the tracking page | `stops.service.pickup_address`, `PublicStoreOut.pickup_address`, `TrackOut.pickup_address` |
| Reports by stop (same net sales as the totals, plus tips and top items), `stop_id` filter | `analytics/facts.py` (`by_stop`, `stop_items`), `analytics/service.py: _stops` |
| Prices at a stop: product or size price, replacing the usual one while the stop runs (POS, online, offline kit and the offline price check) | `truck_stop_prices` (migration `d2e3f4a5b6c7`), `stops.service.set_prices` / `prices_at`, `menu/catalog.py: selling`, `price_for_location(prices=)` |
| Ordering ahead for a chosen stop: menu, prices, pickup times; checkout prices the order at the stop it is collected at | `GET /public/stores/{slug}/menu?stop_id=`, `/slots?stop_id=`, `stop_id` on quote and checkout, `stops.service.selling_stop` |
| Labour by stop: paid hours and cost shared by clock-time overlap | `analytics/facts.py: _split_by_stop`, `labour_by_stop` |
| Back office | `frontend/src/app/admin/pages/stops.ts`, the switch in `locations.ts`, the table in `reports.ts` |
| POS | `frontend/src/app/pos/stop-button.ts` |
| Ordering page | `frontend/src/app/portal/menu-page.ts` (Find us today), `checkout-page.ts`, `track-page.ts` |
| Truck time zone for entering and showing stop times | `frontend/src/app/core/zoned.ts` |

Migration `b0c1d2e3f4a5` adds `truck_stops` with row-level security, `orders.truck_stop_id`, and
`locations.truck_stops`, and turns stops on for existing food trucks. Stop changes are audited as `stop.created`,
`stop.updated`, `stop.started`, `stop.ended` and `stop.deleted`.

## Acceptance criteria

| Criterion | Status | Where |
| --- | --- | --- |
| A truck stop opens and closes online ordering at its times | Done | `test_ordering_is_closed_without_a_stop_and_follows_the_stop`, `test_pos_starts_and_ends_a_stop_and_orders_are_tagged`; walkthrough (closed, start on the POS, open, end, closed) |
| Pickup orders show that stop's address | Done | `test_ordering_is_closed_without_a_stop_and_follows_the_stop`; walkthrough (checkout and tracking page) |
| Reports split sales by stop and add up to the day's total | Done | `test_reports_split_sales_by_stop_and_add_up`, `test_offline_sales_are_tagged_with_their_stop`; walkthrough (API and the Reports table) |
| A stop can use a different menu (existing menus, no new menu system) | Done | `test_event_menu_replaces_the_menu_during_its_stop`; walkthrough (Festival menu on the POS and online) |
| Start or end a stop from the POS, with the current stop in the header | Done | `test_pos_starts_and_ends_a_stop_and_orders_are_tagged`; walkthrough |
| Delivery off by default for trucks | Done | the storefront's `delivery_enabled` defaults to off (unchanged) |
| A stop can have its own prices, on the POS and online | Done | `test_stop_prices_apply_on_the_pos_and_online_while_the_stop_runs`; walkthrough (market price for fries) |
| Ordering ahead uses the chosen stop's menu, prices and pickup times | Done | `test_ordering_ahead_uses_the_chosen_stops_menu_prices_and_times`; walkthrough (order for tomorrow's market) |
| Labour cost split by stop, adding up to the total | Done | `test_labour_is_split_by_stop`; walkthrough (Labour columns) |
| Other business types are unaffected | Done | `test_trucks_sell_from_stops_and_others_do_not`, `test_restaurant_reports_have_no_stop_breakdown`; the full suite and the earlier walkthroughs pass |

## Not done / limits

* Labour by stop shares each shift by clock time. It does not know who worked where if two stops overlap a shift
  (stops never overlap each other, so this only splits a shift across consecutive stops).
* Stop prices set an item's or a size's price. Modifier prices stay the same at every stop.
* Stop locations are typed in. There is no map picker or GPS. The *Map* link opens a search for the place and address.
* An offline tablet tags each sale with the stop covering its sale time when the sale uploads. It can't start or
  end a stop while offline.
