# Phase 3: Kitchen and Order Fulfillment

Decisions (confirmed with the product owner):
* **Printers:** cloud printers that poll Tablyx over HTTPS: **Star CloudPRNT** and **Epson Server Direct
  Print**, wired or Wi-Fi. Nothing has to be opened on the restaurant's network, and no print bridge app is needed.
  **USB and Bluetooth printers** (added on request) print through a POS terminal or kitchen screen running
  Chrome or Edge: see "Printing through a terminal" below.
* **Pickup alerts:** in-store only. A customer-facing "Now ready" board and a ready status on the POS.
  SMS and email notifications come with online ordering (Phase 4).

| Spec item (section 9) | Status | Where |
| --- | --- | --- |
| Incoming orders, real-time updates | Done | Server-Sent Events (`GET /events`) over PostgreSQL LISTEN/NOTIFY; `/kds` |
| Expo screen: the whole order across stations | Done | A separate **Expo display** device type (`/expo`), kept apart from the line: kitchen displays have no Expo view and cannot hand orders over. One card per order with each station's ticket and status, hand-off (Picked up / Served), rush, "Handed over" list with undo (`GET /kds/expo`) |
| Split screen: two or three stations on one display | Done | **Split** button on `/kds`: equal sections, one bump bar switched between them (see "Split screen" below) |
| Touch screens and bump bars | Done | Touch: tap items, Done, Recall, rush, reprint (44 px targets). Bump bars, keypads and keyboards (USB or Bluetooth, read as key presses): see "Bump bars" below |
| Kitchen ticket creation | Done | `POST /orders/{id}/send` creates one ticket per station (`kitchen/service.py: fire`) |
| Stations: Grill, Fryer, Pantry, Beverage, Dessert, General preparation | Done | station kinds; admin **Kitchen & printers → Stations** |
| Item routing | Done | product rule → category rule → default station; "not sent to kitchen" option; admin **Routing** |
| Preparation timers | Done | per-ticket elapsed timer (server-clock corrected) on the KDS |
| Priority orders | Done | "Rush" on send or later from the POS; priority toggle on the KDS; rush tickets sort first |
| Delayed order alerts | Done | amber/red thresholds per location, late counter in the KDS header, sound on new tickets |
| Item preparation status | Done | tap an item to mark it ready; Start / Done per ticket; POS "Kitchen tickets" view |
| Completed orders and order recall | Done | KDS **Recall** view (last 12 h); recall puts the order back in the kitchen |
| Kitchen performance reporting | Done | `GET /kitchen/performance`; admin **Kitchen performance** (avg, 90th percentile, late, by station / hour / item) |
| Kitchen printer integration (optional) | Done | Star CloudPRNT + Epson SDP endpoints; tickets, void slips, reprints, test page |
| Takeout ready for pickup | Done | order fulfillment status; POS **Ready** button and "Picked up"; `/board` |
| Voids reach the kitchen | Done | voided items are struck on the KDS and a VOID slip prints; voiding an order clears its tickets |

## How it fits together
* **Devices.** A screen is registered in **Devices → Register this device** as a *POS terminal*, a
  *Kitchen display* or a *Pickup board*. Kitchen displays and boards run unattended: the device cookie is
  their credential and no staff PIN is needed. A kitchen display can work tickets but cannot take orders or
  sign staff in. A pickup board is read-only.
* **Tickets.** Sending an order creates a ticket per station with a snapshot of what the cook needs (items,
  modifiers, notes, seat, table or customer, server). Each later send is a new "fire" of the same order.
* **Fulfillment status** on the order is derived from its tickets: `in_kitchen` while any is open, `ready`
  when all are done, `picked_up` after the hand-off. Sending more items puts the order back in the kitchen.
* **Real time.** Writes call `pg_notify` inside their transaction, so a message goes out only if the change
  commits, and it reaches every API process. Messages carry no order data, only "location X changed";
  screens then re-read through the normal authenticated endpoints. Screens also poll slowly as a fallback.
* **Printers.** The printer polls `…/api/v1/print/star` or `…/api/v1/print/epson` with HTTP Basic auth
  (printer id + a secret shown once, stored hashed). Jobs are rendered once into a printer-neutral document
  and converted to the printer's format: plain text for Star, ePOS-Print XML for Epson. A job handed out but
  never confirmed is offered again after 90 seconds, up to 3 attempts. The printer's XML reports are parsed
  with `defusedxml`.

## Printing through a terminal (USB and Bluetooth)
A printer of type **USB / Bluetooth** (`protocol: terminal`) is attached to one POS terminal or kitchen screen
(`relay_device_id`) and set to a printer language (`command_set`: ESC/POS, used by Epson and most other brands,
or StarPRNT for Star). The server renders the bytes; the terminal's browser only passes them on.

* **Flow.** A job is queued exactly as for cloud printers, and a `print` event goes out on `GET /events`. The
  terminal claims the job with `POST /device-print/printers/{id}/next`, writes the bytes to the printer and
  reports `POST /device-print/jobs/{id}/result`. Unconfirmed jobs are re-offered after 90 seconds, up to 3
  attempts, as for cloud printers. Every 45 seconds the terminal reports whether the printer is connected, so
  the admin page shows it online or offline. Only the device the printer is attached to can claim its jobs.
* **On the terminal.** A printer button appears in the POS top bar and the kitchen display header. Staff pick
  the printer, choose how it is connected and select it in the browser's device list once; the browser remembers
  the permission and the terminal reconnects on its own after a reload. Printing continues on the POS lock screen.
* **Connections and browser support** (the browser decides this, not Tablyx):

  | Connection | Chrome / Edge on Windows, macOS, Linux, ChromeOS | Chrome on Android | iPad / iPhone (any browser) | Firefox / Safari desktop |
  | --- | --- | --- | --- | --- |
  | USB (WebUSB) | Yes (on Windows the printer must not be claimed by an installed printer driver) | Yes | No | No |
  | Serial: USB-serial adapters and paired Bluetooth "classic" printers (Web Serial) | Yes | Newer versions only (not tested) | No | No |
  | Bluetooth Low Energy (Web Bluetooth) | Yes | Yes | No | No |

  iPad and iPhone cannot drive USB or Bluetooth printers from a web page; use a network printer there, or wait
  for the native app.
* **Limits.** The terminal must be on with the Tablyx page open; tickets queue until it comes back. Bluetooth LE
  printers use vendor-specific services: the common ones are built in (`core/print-relay.ts: BLE_SERVICES`), others
  may need to be added. Text is encoded as Windows-1252 (accented French letters print; characters outside it
  print as `?`).

## Split screen
When two (or three) stations share one display, **Split** on the kitchen screen shows them side by side in
equal sections (halves or thirds), each with its own header (station, open tickets, late count) and the usual
tickets, item ticks, Done, Recall, rush and reprint. An order with items for both stations appears in both
sections and each part is bumped on its own.

* The bump bar controls one section at a time, marked **Controlling**. **Switch to …** in the top bar, the
  **Switch** bump bar key (default X, reassignable and shareable like any other key), or a tap on a section's
  header moves control to the next section. Arrow keys and 1–9 stay inside the controlled section.
* The choice of stations is saved on that screen. If a station is removed or turned off and fewer than two
  remain, the screen goes back to **All**.

## Bump bars and keyboards
Kitchen bump bars act as USB keyboards, so the kitchen display reads their key presses directly: no driver or
app. Numeric keypads and ordinary keyboards work the same way, also over Bluetooth (iPad included).

* A highlighted ticket (Expo: order) moves with the keys; the highlight hides again when the screen is touched.
* Default keys: ← → (and Tab / Shift+Tab) move between tickets, ↑ ↓ between items, Enter bumps, Space ticks
  the selected item, S starts, R recalls the last bumped ticket, U rushes, P reprints, Page Up/Down scrolls,
  V switches between Open and Recall (Expo: Handed over), X switches sections on a split screen, F1
  or ? shows the key help. The numeric
  keypad has Enter, . (tick), 0 (start), − (recall), × (rush), ÷ (reprint) and + (page down). 1–9 jump to the
  Nth ticket on screen.
* On the Expo display the same keys move between orders and stations; Enter hands the selected order over (only when it is
  ready; otherwise the screen says how many stations are still cooking), Space marks the selected station
  done, R undoes the last hand-off.
* Every key can be changed on the screen (keyboard button in the header → **Add key**, then press the bump bar
  button). **Apply to all kitchen screens** saves the layout for the location (`PUT /kds/keys`); every kitchen
  screen there switches to it straight away (a `config` event), including screens that had their own layout.
  A change made on one screen afterwards stays on that screen (its own layout, kept in its browser) until the
  next "apply to all"; **Use the shared layout** drops it. The back office shows who set the shared layout and
  can put every screen back on the default (**Kitchen & printers → Timers & board**).
* A held button bumps once (key repeat is ignored for bump and recall). Keys are ignored while a dialog is open.
* Old serial-only (RS-232) bump bars are not supported. No physical bump bar was tested; the key handling is
  covered by the browser walkthrough.

## Popups on kitchen screens
* Line kitchen displays show no popup notifications. A reprint turns the ticket's printer button green (sent) or
  red ("No printer"); a recalled ticket comes back marked RECALLED; after a failed action the board reloads to
  the server's state. Errors in the bump bar dialog show inside the dialog.
* The Expo display keeps its popups: order handed over, back on expo, "not ready: N stations still cooking".

## Verification
* `pytest`: 93 pass and 2 live Stripe tests are skipped. 25 of them are kitchen tests: routing precedence;
  the full KDS flow (start, item ready, bump, ready board, names setting, recall, pickup, re-fire); the expo
  view (whole orders, rush first, station progress, hand-off only when ready, undo, rush from expo, expo-only order actions refused to line screens, device roles,
  tenant isolation); the shared bump bar layout (applied from a screen, seen by the others, replaced and reset in
  the back office, validated, limited to kitchen screens and to the restaurant); rush
  ordering; voids; device roles; tenant isolation for tickets and printers; station admin rules; Star
  CloudPRNT (poll, fetch, confirm, failure retry, reprint, secret rotation, 58 mm width, old firmware
  without tokens, stale claims); Epson Server Direct Print (GetRequest, SetResponse, and an XML entity bomb
  that is refused); void slips and test prints; the performance report; the notification hub; terminal
  printers (set-up rules, relay claim/print/confirm, failure retry, status reporting, only the attached device
  may claim, tenant isolation); and the ESC/POS and StarPRNT byte output.
* The SSE stream was checked against a running server: a kitchen settings change reached a registered
  kitchen display through PostgreSQL NOTIFY.
* `e2e/smoke.mjs` runs four browsers (POS, kitchen display, expo display, pickup board). It checks the Kitchen admin
  pages and printer set-up, routing on the KDS (burger to Grill, coffee to Bar, lager not sent), a rush
  takeout order, keyboard control (number key selects, Space ticks an item, Enter on the expo display warns that the
  order is not ready, a Fryer | Pastry split screen in even halves with control moved by the Switch key and
  button, reassigning a key, applying the layout to all screens, and a back-office reset reaching
  the running kitchen screen), the expo display's view of it (both stations; line screens show no Expo view, hand-off locked until ready), item ticking, bump, recall
  and re-bump, the order appearing as ready on the board and the POS, the pickup and the expo "Handed over"
  list, a USB/Bluetooth printer attached to the kitchen display, and the Kitchen performance page.

## Known limits and next steps
* **No physical printer was tested.** The protocols follow Star's and Epson's published specifications
  and are covered by tests, but a run on a real Star mC-Print/TSP100IV and an Epson TM-m30, and on a USB and a
  Bluetooth printer through a terminal, should be done before go-live. The browser side of the terminal relay
  (WebUSB, Web Serial, Web Bluetooth) cannot be exercised by automated tests; only its server side is. Printers need the API on public **HTTPS** (`POS_PUBLIC_API_URL`).
* Plain text on Star printers has no bold or large type (large lines are upper-cased). Star's markup
  format could be added later.
* Course firing ("hold mains until starters are done") is not built: everything pending is sent at once.
* Performance reporting covers ticket times. Item-level prep times and labour data come with Phase 7.
* SMS/email "your order is ready" messages: Phase 4.
