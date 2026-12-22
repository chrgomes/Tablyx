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
