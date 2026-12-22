# Quick service, part 3: cash-only offline mode on one tablet

When the internet drops, one tablet per location keeps taking **cash** orders for up to 72 hours, prints what it can,
and uploads every sale when the connection is back. Card payments are never taken offline: Tablyx does not build its
own offline card mechanism (spec rule), and Stripe's supported offline mode for its readers is a separate,
provider-run feature that is not part of this work.

Checked by `tests/test_offline_cash.py` (10 tests) and the `e2e/offline.mjs` browser walkthrough, which cuts the
network on the tablet.

## For the owner

**Turning it on.** *Locations → Edit → How this location works → Offline cash mode*. It is on by default for a cart or
stand and off for the other types, and it needs counter service. Then choose the tablet in *Devices* with the
**Offline tablet** switch; there is one per location. The first POS tablet registered at a location that has offline
cash becomes the offline tablet by itself. Choosing another tablet moves the role; anything the old tablet has not
uploaded yet is still accepted from it.

**Getting ready.** The tablet gets ready by itself whenever someone signs in on it with their PIN while it is online.
It downloads the menu, prices, tax rates, who may sell, the receipt details, where kitchen tickets print, and a block
of 300 order numbers of its own (the *offline kit*). The kit is refreshed every 6 hours while the tablet is in use.
The browser keeps a copy of the POS app, so the POS opens with no connection. Install it as an app
(*Add to Home screen* or *Install app*) so it also opens after the tablet restarts.

**Who can sign in offline.** PINs never leave Tablyx. A person can sign in offline only if they have signed in on
*this* tablet at least once while it was online. The tablet then keeps a one-way PBKDF2 hash of their PIN (random
salt, 120,000 rounds). They also need POS access, order and payment permissions and access to the location. After 5
wrong PINs, sign-in is locked for 5 minutes. Someone removed from staff loses offline sign-in at the next kit.

**Selling offline.** The POS switches to the offline screen by itself:
* It shows "Offline · cash only" and "N not yet synced" at all times. The banner turns red when sales have waited more
  than a day to upload or when fewer than 12 hours are left.
* The menu, here or to go, the optional name, GST/HST, 5-cent cash rounding, change and quick cash buttons all work
  as they do online. Prices and taxes follow the same rules as the server.
* The drawer opens with a float and closes with a blind count; over or short shows after the count. If the location
  requires an open drawer for cash, sales wait until one is open.
* A sale is never lost if the connection returns part-way through it: the offline screen stays until it is finished.
* Kitchen tickets print on station printers connected to this tablet over USB, serial or Bluetooth (the
  *terminal printer* setup). Network and cloud printers cannot be reached offline, so the POS says to call the order
  to the kitchen. Receipts print on a connected thermal printer, or through the browser's print dialog.
* **Receipts without paper.** The paid screen shows a **QR code**. The customer scans it with their phone camera and
  the receipt opens on their phone straight away: the receipt travels inside the link, so neither the tablet nor
  Tablyx needs to be online (the customer's phone uses its own data to open the page). Once the sale uploads, the
  same link shows the copy on file with the business. The cashier can also type the customer's **email address**;
  the receipt is emailed once the tablet is back online. *Recent* brings back the QR code and the email field for an
  earlier sale.
* **Not available offline:** card payments and refunds, online and QR ordering, loyalty, live reports, the kitchen
  screens and back-office changes.

**The Offline tablet page** (back office, shown when a location uses offline cash mode) shows which tablet sells
offline, its last upload and how many offline sales came in over 7 days, how long it can keep selling offline and
its order numbers, the sales kept with a note in the last 30 days (open one to see it in full), the receipt emails
taken on the tablet and whether each was sent, and each upload with anything refused. It needs the *Manage devices*
permission and is on every plan.

**Limits.** After 72 hours without a new kit, or once the 300 numbers are used up, the tablet stops new sales and
says why. Sales already made are kept until they upload.

**When the connection is back.** Sales upload by themselves, oldest first. While anything is waiting, the POS shows
"N offline orders waiting to upload" with an *Upload now* button. Each sale is saved once, even if an upload is cut
off and sent again. In Tablyx an offline order:
* is a closed takeout order with a cash payment dated when it was sold;
* counts toward that business day's reports (a day already closed is measured again);
* takes its ingredients from stock;
* adds its cash to the drawer it was taken in;
* is marked as synced, with the time it arrived.

The tablet's numbers are its own, so two devices never give out the same number. A sale keeps the price that was
charged. When something did not match, Tablyx saves the sale anyway and writes a **sync note** on it, for example:
* a price changed in the meantime;
* an item was deleted;
* the totals differ from the server's;
* an order number was already taken;
* the sale was made after the 72 hours.

Offline orders do not appear on the kitchen screens, since they were served already.

`GET /locations/{id}/offline` shows the offline tablet, its current kit and the last uploads (for the back office;
the screen for it is not built yet).

## How it works

| Piece | Where |
| --- | --- |
| Location switch, one offline tablet per location (unique partial index), first-tablet default, revoking kits on change | `locations.offline_cash`, `devices.offline_enabled`, `app/modules/devices/router.py` |
| Offline kit: menu, rates, sellers (never PINs), receipt, kitchen plan, a reserved block of order numbers, 72 h validity | `offline_kits`, `app/modules/offline/service.py: issue_kit` |
| Upload: up to 50 events per call, each saved in its own transaction, identified by the tablet's ids | `POST /pos/offline/sync`, `offline_syncs`, `save_order`, `open_drawer`, `close_drawer` |
| Idempotency | the order's client id, `offline:<payment id>` as the payment's idempotency key, `cash_drawer_sessions.client_session_id` unique per tenant |
| App copy for offline start | `frontend/public/sw.js` (never stores `/api`), `manifest.webmanifest`, registered on `/pos` |
| Kit, PIN checks, outbox (IndexedDB), sync, price and tax rules | `frontend/src/app/core/offline.ts` |
| Offline screen | `frontend/src/app/pos/offline-pos.ts`, switched in by `pos-shell.ts` |
| ESC/POS and StarPRNT tickets and receipts from the tablet | `frontend/src/app/core/ticket-print.ts`, `PrintRelay.printBytes` |

The upload is authenticated by the tablet's device credential (HttpOnly cookie), so it also runs while the POS is
locked. The kit must belong to the calling tablet (`offline_kit_unknown` otherwise). Migration `a9b0c1d2e3f4` adds the
tables with row-level security; `offline_syncs` is append-only for the app role.

**Receipts.** Each sale gets a random receipt code on the tablet (128 bits), sent with the sale as `receipt_token`;
the order keeps only its SHA-256 (`orders.receipt_hash`, migration `c1d2e3f4a5b6`). The QR link is
`<app>/r/<code>#<receipt>`: the part after `#` holds the receipt (business, items, taxes, totals, cash and change; no
ids or staff) and is never sent to a server by the browser. `GET /public/receipts/{code}` returns the copy on file
once the sale has uploaded, found through `order_receipt_resolve()` like order tracking. An email address goes up as
its own `receipt_email` event, queued after the sale, and the receipt is put in the customer messages outbox
(`notifications`, kind `receipt`) with a link to the same receipt. It is sent by the worker when email (SMTP) is set
up on the server, and recorded as skipped when it is not. Files: `app/modules/offline/receipts.py`,
`frontend/src/app/core/receipt-link.ts` (encoding and the QR code, drawn on the tablet with `qrcode-generator`),
`frontend/src/app/portal/receipt-page.ts`.

## Acceptance criteria

| Criterion | Status | Where |
| --- | --- | --- |
| With the network cut, the tablet takes cash orders, prints and closes the drawer; no card button | Done | `e2e/offline.mjs` (cut network, reload, PIN, drawer, two sales, blind close); printing to tablet-connected printers (not testable without hardware) |
| On reconnect, every offline order appears once in reports and inventory, even when an upload is retried | Done | `test_a_day_offline_uploads_once_even_when_retried`, `test_offline_sales_reach_stock_and_reports`; the walkthrough re-sends every upload and gets only duplicates |
| A tablet past 72 hours without a sync stops new sales and says why | Done | `OfflineService.cannotSell`; walkthrough step; the server flags late sales (`test_sale_after_the_72_hour_limit_is_kept_and_flagged`) |
| A sale keeps the price paid; the owner sees a note if prices changed | Done | `sync_note`, `test_sale_is_kept_as_sold_with_notes_when_things_changed` |
| One device per location | Done | `uq_devices_offline_location`, `test_one_offline_tablet_per_location` |
| The owner sees the offline tablet, its uploads, sales kept with a note and receipt emails, on every plan | Done | `test_sale_is_kept_as_sold_with_notes_when_things_changed`, `test_email_receipt_is_sent_after_the_sale_uploads`; walkthrough (Offline tablet page) |
| Offline receipt by QR code: opens on the customer's phone while the tablet is offline, then shows the copy on file | Done | `test_qr_receipt_finds_the_sale_once_it_uploads`; walkthrough (QR link opened on a phone before and after the upload) |
| Email receipt taken offline, sent once the sale uploads (skipped, not faked, when email is not set up) | Done | `test_email_receipt_is_sent_after_the_sale_uploads` (local SMTP server), `test_email_receipt_without_email_set_up_is_recorded_as_skipped`, `test_email_receipt_needs_its_sale_and_a_real_address`; walkthrough |

## Not done / limits

* Printing from the tablet was checked by building the bytes; it was not tried on a real printer here.
* Offline receipts printed in the browser use the same layout as online receipts. Thermal receipts use the kitchen
  ticket format with prices.
* Receipt emails are not sent until email (SMTP) is set up on the server; until then they are recorded as skipped.
  Text-message receipts are not offered.
* A very long order (about 30 or more items) does not fit in a QR code: the QR code then holds only the link, which
  shows the receipt once the sale has uploaded.
* NFC was considered and not used: browsers cannot send data to a phone over NFC.
* If the browser's storage is cleared, sales not yet uploaded are lost. The tablet should be installed as an app and
  not used in private browsing.
