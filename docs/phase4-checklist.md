# Phase 4: Online, Mobile and QR Ordering

Decisions (confirmed with the product owner):
* **Online payments:** real Stripe integration (Payment Element: cards, Apple Pay, Google Pay) on the
  restaurant's connected account. Built now, **tested later** with Stripe test keys. Until then customers pay
  in store / to the restaurant's driver / at the table.
* **Delivery:** the restaurant's own drivers, or **Uber Direct** and **DoorDash Drive** (courier booked from
  the restaurant's own account). Couriers are **tested later** with sandbox credentials.
  **SkipTheDishes** has no public delivery API (partner access only), so it is not offered. Taking orders
  *from* the DoorDash / Uber Eats / Skip marketplaces is Phase 9.
* **Customer messages:** email (any SMTP server) and SMS (Twilio). Built now, **tested later**; until a
  channel is configured its messages are logged as "skipped", never pretended to be sent.
* **Address:** temporary portal address `/order/<slug>`; a subdomain or custom domain comes with Phase 8,
  with redirects from the old links.

| Spec item | Status | Where |
| --- | --- | --- |
| Restaurant-branded pages | Done | name, description, colour, logo, banner per location; `/order/<slug>` |
| Digital menus | Done | the location's live POS menu (same products, prices, availability) |
| Shopping cart, product modifiers | Done | cart kept in the browser; the POS product dialog (sizes, required/optional modifiers, notes) |
| Customer accounts | Done | sign up / sign in per restaurant company (Argon2id, lockout after 8 failures), details, saved address |
| Guest checkout | Done | name + email (phone for delivery) |
| Online payments | Built, **not yet tested with Stripe** | `PaymentIntent` on the connected account with the platform fee; webhook + read-back; tips |
| Pickup scheduling | Done | ASAP or a time slot from opening hours, prep time, slot length, days ahead, per-slot limit |
| Delivery scheduling | Done | same, plus travel time; fee, minimum order, postal areas served |
| Order tracking | Done | private link `/order/<slug>/track/<token>`; live stage, courier, cancel before acceptance, pay later |
| Order history | Done | account → past orders with **Reorder** |
| Promotional codes | Done | percent (optional cap) or dollar amount; minimum, dates, total and per-customer limits, pickup/delivery, locations |
| QR code per table | Done | admin **Online ordering → Table QR codes**: printable codes, issue a new code (old one stops at once) |
| Scan, menu, customise, submit | Done | `/t/<token>`: guests at a table share one bill; each round goes to the kitchen or waits for the server to send |
| Pay online at the table | Built, **not yet tested with Stripe** | pay the balance with a tip |
| Request assistance | Done | "Call my server" / "Bring the bill" → POS **Tables** alert |
| Every QR order tied to restaurant, location and table | Done | the table's code resolves to all three; orders are `channel = qr` with `table_id` |
| No orders on invalid or expired table sessions | Done | a session token bound to the table, checked on every request; closes after inactivity, when the bill is closed, or by staff |

## How it works for the restaurant
* **Back office → Online ordering** (permission `online.manage`, given to Owner and Manager):
  settings (on/off, address, branding, hours, prep time, accept automatically or by staff, payment options,
  delivery, QR options, messages), table QR codes, promo codes, couriers, customer accounts, message log.
* **POS → Online**: new orders (red count in the top bar, alert toast), accept with a ready time or reject
  with a reason (a paid order is refunded in full), scheduled orders (**Start now** sends one early),
  deliveries (own driver: *Out for delivery* / *Delivered*; courier: status, retry, cancel, deliver
  ourselves), **Pause 30 min** when busy.
* **POS → Tables** alert: guests asking for a server or the bill. **Floor → table → Guests order by QR**
  opens a table when QR ordering is set to "a server opens the table first".
* **Takeout display** (a separate kitchen screen type, `/takeout`; register a screen under **Devices** as
  *Takeout display*): pickup and delivery orders only, never dine-in or QR table orders. One card per order with
  every station's part, its lane (Counter takeout rung in at the POS, Online pickup, Delivery), when it is due
  (amber 5 minutes before, red once late), the amount still to collect (or *Paid*), the courier or own driver and
  its status, and **Picked up** / **To driver** / **To courier** once every station is done (undo from *Handed over*).
  Scheduled orders not yet in the kitchen show in a *Scheduled* strip. Lane buttons show one lane; **Split** shows
  two or three lanes side by side in equal parts (Pickup | Delivery by default; or Counter | Online pickup |
  Delivery). The bump bar controls one lane at a time: **X** (or **Switch**, or tapping a lane's header) moves it.
  The takeout screen may also mark a station's part done and rush an order; it cannot touch dine-in orders.
* Accepted orders become ordinary orders: kitchen tickets, expo, pickup board, payments, receipts and reports
  treat them like any other. Scheduled orders reach the kitchen at *promised time − prep (− travel)*.

## Turning on the parts that need accounts (later)
All settings are server environment variables (`POS_…`); never paste keys into chat or commit them.
* **Online payments:** `POS_STRIPE_SECRET_KEY` (Phase 2) and `POS_STRIPE_PUBLISHABLE_KEY` (`pk_test_…`
  for testing; production refuses a test key). The restaurant's Stripe account must be connected
  (**Payments**). Webhook events `payment_intent.*` go to the existing Stripe webhook endpoint.
  Test: card `4242 4242 4242 4242`, any future date, any CVC; declined `4000 0000 0000 0002`.
* **Couriers:** set `POS_DATA_ENCRYPTION_KEY` (a Fernet key) first. Then in **Online ordering → Couriers**
  enter the restaurant's sandbox credentials (Uber Direct: customer id, client id, client secret, webhook
  signing key; DoorDash Drive: developer id, key id, signing secret, webhook token), **Test connection**, and
  register the shown webhook URL in the provider's dashboard. Uber sandbox deliveries use Uber's robot courier.
* **Email:** `POS_SMTP_HOST`, `POS_SMTP_PORT`, `POS_SMTP_USERNAME`, `POS_SMTP_PASSWORD`, `POS_SMTP_FROM`.
* **SMS:** `POS_TWILIO_ACCOUNT_SID`, `POS_TWILIO_AUTH_TOKEN` and `POS_TWILIO_FROM_NUMBER` (or
  `POS_TWILIO_MESSAGING_SERVICE_SID`). Customers opt in at checkout. Canadian A2P rules apply to the sender.

## Known limits / to confirm
* Stripe online payments, Uber Direct, DoorDash Drive, Twilio and SMTP are covered by automated tests
  against stand-ins only; each needs a run against its real test environment.
* The delivery fee is taxed in proportion to the items' tax categories (so an all-food order's fee carries
  the food tax). **Have the accountant confirm** this treatment per province.
* The per-slot limit counts scheduled orders only; ASAP orders are not counted against a slot.
* Background work (scheduled orders, unpaid-order expiry after 30 min, courier booking and follow-up, sending
  messages) runs inside the API process every 15 s (`POS_JOBS_ENABLED`, `POS_JOBS_INTERVAL_SECONDS`); safe
  with several processes. A separate worker process can come with Phase 8.
* Portal address is temporary (`/order/<slug>`); custom domains in Phase 8.

## Tests
* Backend: `backend/tests/test_online.py` (25 tests): storefront settings and permissions, quotes,
  checkout (pay in store and online via the Stripe test double, webhook and read-back), idempotency,
  auto/manual accept, reject with refund, scheduling and release, unpaid expiry, promo codes, own-driver
  delivery with taxed fee, Uber Direct via a mocked HTTP transport (booking, signed webhook, read-back),
  customer accounts and lockout, QR sessions (rounds, shared bill, assistance, expiry, rotation, staff mode,
  table binding, paying), messages skipped vs sent, tenant isolation, takeout display lanes and scheduled
  orders; `test_pricing.py` (fee tax); `test_kitchen.py` (takeout display: dine-in kept off, hand-off, rush,
  undo, roles).
* Browser: `frontend/e2e/online.mjs`: settings, promo code, QR codes, phone ordering with a promo, POS
  accept, tracking, delivery area check and rejection, QR table ordering and a server call.
  `frontend/e2e/takeout.mjs`: registers a Takeout display, then counter / online / delivery / scheduled and
  dine-in orders; lanes, even split screens (two and three lanes), switching control with X, station done,
  hand-off and undo.
