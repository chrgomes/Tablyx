# Café features

Cafés use the **Quick service** business type (counter ordering, order numbers, names to call). This document covers
the features added for coffee shops. Each part has its own section.

## Cup labels

**What it does.** A station can have a **label printer** as well as (or instead of) its ticket printer. Each cup or
item the station makes gets its own sticker: an order of two lattes prints two labels, "1 of 2" and "2 of 2". A label
shows:

* the order number and the name to call (or the table),
* the item and its size,
* its options (one per line) and the note,
* "1 of 2", the time it was sent, and HERE or TO GO when the counter asked.

**Setting it up.** *Kitchen & printers → Printers → Add printer* adds the label printer like any other printer (Star
CloudPRNT, Epson Server Direct Print, or a USB/Bluetooth printer through a POS or kitchen screen). Choose 58 mm for
narrow label rolls. Then *Stations → Edit* the station that makes drinks (for example a **Bar** station that the
Drinks category is routed to) and pick the printer under **Cup labels**. The printer list shows "Bar (cup labels)".

**How it prints.** Labels go out when the station's items are sent, through every channel (POS, online, QR, kiosk,
catering, offline sales once synced): the same moment the kitchen ticket is created. Each label is its own print job
(kind `label`), so a printer that cuts or peels between jobs gives one sticker per cup. Label jobs show in the
printer's *Jobs* list and retry like tickets.

**Printers.** Labels are plain text in the printer-neutral document used for tickets, so they work on receipt-style
label printers that speak Star CloudPRNT, Epson ePOS or ESC/POS / StarPRNT (for example a Star mC-Label or TSP100IV SK
with liner-free stickers, or an Epson TM-L100). Printers that only take their own label language (ZPL, for example)
are not supported.

| Item | Where |
|---|---|
| Station label printer | `kitchen_stations.label_printer_id` (migration `e3f4a5b6c7d8`), `label_printer_id` on `POST/PATCH /kitchen-stations` (error `invalid_printer` for a printer of another location) |
| One label per cup | `kitchen/printing.py: label_documents`, `kitchen/service.py: _queue_labels` (called from `fire`) |
| Admin | *Kitchen & printers*: Cup labels column and field on stations; printer list names the stations it labels for |

| Acceptance | Status | Evidence |
|---|---|---|
| A station's label printer prints a sticker per cup, with number, name, item, size, options and note | Done | `test_cup_labels_print_one_sticker_per_cup`; walkthrough `e2e/cafe.mjs` |
| Items for other stations print no label | Done | same test (the burger) |
| A printer from another location is refused | Done | same test |
| Without a label printer nothing changes | Done | same test; existing kitchen tests |

**Limits.** Labels are not reprinted when a ticket is reprinted from the kitchen screen; reprint the ticket for a
spoiled drink, or remake it. A void does not print a "void" label.

## Meal deals (combos)

**What it does.** A meal deal such as "Coffee & muffin $7.50" is a product with choice groups ("Pick a drink", "Pick
a pastry"). In *Modifiers*, each choice can be set to **Makes** an item: choosing "Latte" in the deal means a latte is
made. The deal is billed as **one line** at its price plus any price changes of the choices (a large latte +$0.75,
oat milk +$0.50). Behind the bill, each item the deal makes:

* goes to its own station (the latte to the bar, the muffin to the counter), by the usual routing,
* gets its own cup label when that station has a label printer,
* takes its own recipe out of stock,
* carries the options chosen after it: in a deal whose groups are *Pick a drink*, *Milk*, *Pick a pastry*, oat milk goes
  with the drink. Options before any item go with the first item.

Kitchen screens and labels show the deal name under each item, "(Coffee & muffin)". Changing the quantity of a deal
that has not been sent changes each item's quantity. Deals sold on the offline tablet get the same split when they
are uploaded. Reports count the deal as the item sold.

**Setting it up.** *Modifiers → New group*: "Pick a drink", minimum 1, options "Latte" (*Makes*: Latte), "Large
latte" (*Makes*: Latte, +$0.75). Then *Products → New product*: "Coffee & muffin", $7.50, with the groups in order, and
put it on a menu. A deal cannot be a choice in another deal.

| Item | Where |
|---|---|
| A choice that makes an item | `modifiers.product_id` (migration `f4a5b6c7d8e9`), `product_id` on modifiers in `POST/PATCH /modifier-groups` (errors `invalid_product`, `nested_deal`) |
| One bill line; items for the kitchen | `orders/service.py: deal_components` (stored in `order_items.components`, as catering packages are), called from `build_item` and offline `save_order`; quantity patch updates them |
| Kitchen and labels | `kitchen/service.py: fire` (component tickets carry their options and the deal name) |
| Admin | *Modifiers*: Makes column, "makes Latte" badges, help text |

| Acceptance | Status | Evidence |
|---|---|---|
| A deal is one line priced with its choices | Done | `test_meal_deals_bill_one_line_and_send_each_item_to_its_station`; walkthrough |
| Each item goes to its station with its options and the deal name | Done | same test |
| Cup labels print for the drinks in a deal only | Done | same test; walkthrough (no label for the muffin) |
| Options follow the item chosen before them | Done | `test_deal_components_follow_the_choice_order` |
| Nested deals and unknown products are refused | Done | first test |

**Limits.** The deal's items are made as chosen: their own required options (a burger's doneness) are not asked;
add those as groups of the deal. A choice whose item is sold out or not on the location's menu can still be chosen;
turn the choice off in *Modifiers*. The kitchen screen shows the items, but the POS cart and receipts show the deal
with its choices.

## Customer display

**What it does.** A screen facing the customer at the counter shows the order the till is ringing up, line by line,
with the subtotal, discount, each tax and the total. When the cashier starts payment it says *Ready for payment*;
once paid it says *Thank you, Sam!* with the cash change to hand back, for 30 seconds, then a welcome screen with the
café's name. The screen reads the order from Tablyx, so it shows exactly what is billed (voided items leave it).

**Two ways to set it up.**

* **A second tablet or screen.** On it, sign in to the back office, *Devices → Register this device*, and choose
  **Customer display**. Then, in *Devices*, pick the till under **Shows the order of**. The screen opens at `/display`
  and follows that till only.
* **A second monitor on the till's computer.** On the POS, the screen button in the top bar opens the customer
  display in its own window; drag it to the monitor facing the customer and make it full screen. It follows that
  till; no pairing is needed.

**How it updates.** The till tells Tablyx which order it is showing and at what stage (`order`, `paying`, `done`,
`idle`) as the order changes; the display hears it through the same live channel as kitchen screens, and checks
every 10 seconds in case a message is missed. A failure to update the display never stops the sale.

| Item | Where |
|---|---|
| Device role and pairing | `DeviceRole.CUSTOMER_DISPLAY`, `devices.paired_pos_id`; `paired_pos_id` / `unpair` on `PATCH /devices/{id}` (errors `wrong_device_role`, `invalid_pos`); moving a display to another location unpairs it |
| What a till shows | `customer_display_states` (migration `a5b6c7d8e9f0`, row-level security), `PUT /pos/display` (`invalid_order` for another location's order), live topic `display` |
| What the screen shows | `GET /display/current` (a customer display, or a till reading its own) |
| Frontend | `/display` (`board/customer-display.ts`), POS `pos/customer-display.ts` (called from the order screen and checkout), *Devices* pairing |

| Acceptance | Status | Evidence |
|---|---|---|
| A paired display shows the till's order, taxes and total, read from the server | Done | `test_customer_display_follows_its_pos`; walkthrough |
| Voided items leave the display; another till's orders do not reach it | Done | same test |
| Paying, then thank-you with change, then welcome | Done | same test; walkthrough (the thank-you stays while the next order starts) |
| Only displays pair, only with a till at their location; other roles and other tenants are refused | Done | same test |
| A till can show its own display in a second window | Done | same test |

**Limits.** One till per display. The display shows totals, not a tip prompt: tips are chosen on the card reader or
the till. Card readers show their own screen during card payment.

## Gift cards

**What it does.** The café sells gift cards at the counter and takes them as payment at any of its locations.

* **Selling.** On the POS, *Gift card* (on an empty order, *Sell a gift card*) adds a card of $5 to $500 to the order.
  For a printed card, scan or type its number; otherwise Tablyx makes a 16-digit number and shows it once, to write
  on the card or the receipt. The line is not taxed or discounted and never goes to the kitchen. The card can be
  spent once the order is fully paid; voiding its line before then cancels it.
* **Spending.** At checkout, *Gift card*: scan or type the number, *Check* shows the balance, and *Pay* takes up to
  the balance; the rest is paid another way (a split). Tips cannot go on a gift card, and gift cards cannot pay for
  gift cards.
* **Refunds.** Refunding a gift card payment puts the amount back on the card at once. Money paid *for* a card that
  is still active cannot be refunded: a manager first stops the card in *Gift cards* (once the customer hands it
  back), then refunds the order.
* **Back office.** *Gift cards* lists every card with its balance and where it was sold, what is owed on active
  cards (a liability, not income), and each card's history. A manager can stop a lost card and turn it back on; its
  balance is kept.
* **Reports.** The value of a card is not a sale when it is sold: sales count when it is spent, as the items bought.
  The sales report shows *Gift cards sold* separately; payments show *Gift card* as a method.

**Security.** Tablyx keeps only a hash of each card number (salted with the business) and its last 4 characters. Who
holds the number can spend the card, as with cash: the number is shown once, and the back office shows only the last
4. Every change of balance is a row in `gift_card_events`, which the app can add to but not change or delete. A
card's balance is locked while a payment is taken, so two tills cannot spend the same balance.

| Item | Where |
|---|---|
| Data | `gift_cards`, `gift_card_events` (append-only), `order_items.gift_card_id`, `orders.gift_card_cents`, `payments.gift_card_id`, `PaymentMethod.GIFT_CARD` (migration `b6c7d8e9f0a1`, row-level security) |
| Rules | `app/modules/giftcards/service.py` (sell, activate when paid, spend, refund to the card, stop) |
| API | `POST /orders/{id}/gift-cards`, `POST /pos/gift-cards/check`, `method: gift_card` on `POST /orders/{id}/payments`, `GET /gift-cards`, `GET /gift-cards/{id}`, `POST /gift-cards/{id}/disable`, `/enable` |
| Pricing and reports | `orders.service.recalculate` keeps gift cards out of tax and discounts; `analytics/facts.py` takes them out of sales; KPI `gift_cards_sold` |
| Frontend | POS order screen (*Gift card* dialog), checkout (*Gift card* step), back office *Gift cards* (`admin/pages/gift-cards.ts`) |

| Acceptance | Status | Evidence |
|---|---|---|
| A card is sold untaxed and undiscounted, and becomes active only when paid | Done | `test_gift_card_life`; walkthrough |
| A voided line cancels an unpaid card; a number cannot be sold twice | Done | same test |
| Spending: at most the balance, no tips, not for gift cards; a stopped card cannot be spent | Done | same test; walkthrough |
| Refunding a gift card payment restores the balance; the sale of an active card cannot be refunded | Done | same test |
| Back office: owed total, history, stop and turn back on | Done | same test; walkthrough |
| Reports: cards sold are not sales; spending is | Done | same test |
| Other businesses cannot see or use a card | Done | same test (row-level security) |

**Limits.**

* Gift cards are for the POS only: online ordering, catering and the offline till do not take them yet.
* No expiry and no fees, as Ontario's Consumer Protection Act requires (and most provinces have similar rules). The
  owner should still confirm the rules where they operate, and how their accountant wants unspent balances reported.
* Loyalty: the value of gift cards on an order does not count towards a stamp's minimum spend; a visit paid with a
  gift card earns its stamp as usual.
* Cards cannot be reloaded; sell a new one.
