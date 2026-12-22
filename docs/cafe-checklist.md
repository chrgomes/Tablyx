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

