"""Kitchen chit rendering for cloud printers.

A chit is first rendered to a printer-neutral document (a list of lines with size/alignment), stored
on the print job, then converted to the wire format the printer asked for:

* Star CloudPRNT: ``text/plain`` (supported by every CloudPRNT printer; the printer cuts after the job).
* Epson Server Direct Print: an ePOS-Print XML document wrapped in ``PrintRequestInfo``.
"""
from datetime import datetime
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from app.models import KitchenTicket
from app.models.enums import OrderChannel, PrintJobKind

CHANNEL_LABEL = {
    OrderChannel.DINE_IN: "DINE-IN", OrderChannel.TAKEOUT: "TAKEOUT", OrderChannel.DELIVERY: "DELIVERY",
    OrderChannel.ONLINE: "ONLINE", OrderChannel.QR: "QR", OrderChannel.CATERING: "CATERING",
}


def columns(paper_width_mm: int) -> int:
    return 32 if paper_width_mm <= 58 else 48


def _line(text: str, size: str = "normal", align: str = "left") -> dict:
    return {"text": text, "size": size, "align": align}


def ticket_document(t: KitchenTicket, kind: PrintJobKind, tz: str, items=None) -> list[dict]:  # noqa: ANN001
    """Render a ticket. ``items`` restricts the chit to some ticket items (void slips)."""
    when = (t.fired_at or datetime.now()).astimezone(ZoneInfo(tz)).strftime("%H:%M")
    doc: list[dict] = []
    if kind == PrintJobKind.VOID:
        doc.append(_line("*** VOID ***", "large", "center"))
    elif kind == PrintJobKind.REPRINT:
        doc.append(_line("(REPRINT)", "normal", "center"))
    if t.priority and kind != PrintJobKind.VOID:
        doc.append(_line("*** RUSH ***", "large", "center"))
    doc.append(_line(t.station_name.upper(), "large", "center"))
    doc.append(_line(f"#{t.order_number}", "large", "center"))
    where = CHANNEL_LABEL.get(t.channel, t.channel.upper())
    if t.table_label:
        where += f"  Table {t.table_label}"
    elif t.customer_name:
        where += f"  {t.customer_name}"
    doc.append(_line(where))
    if t.dine_option:
        doc.append(_line("EAT HERE" if t.dine_option == "here" else "TO GO", "large", "center"))
    meta = f"Fired {when}"
    if t.fire_number > 1:
        meta += f"  (send {t.fire_number})"
    if t.server_name:
        meta += f"  {t.server_name}"
    doc.append(_line(meta))
    doc.append(_line("-"))
    for it in items if items is not None else t.items:
        name = it.name + (f" ({it.variant_name})" if it.variant_name else "")
        doc.append(_line(f"{it.quantity} x {name}", "large" if kind != PrintJobKind.VOID else "normal"))
        for m in it.modifiers or []:
            doc.append(_line(f"    - {m}"))
        if it.notes:
            doc.append(_line(f"    * {it.notes}"))
        if it.seat:
            doc.append(_line(f"    Seat {it.seat}"))
    if t.order_notes and kind != PrintJobKind.VOID:
        doc.append(_line("-"))
        doc.append(_line(f"Note: {t.order_notes}"))
    return doc


def label_documents(t: KitchenTicket, tz: str) -> list[list[dict]]:
    """Cup labels: one per cup (an item of quantity 2 makes two labels, "1 of 2" and "2 of 2"), each with the order
    number and name to call, the item, its size and options, and the note."""
    when = (t.fired_at or datetime.now()).astimezone(ZoneInfo(tz)).strftime("%H:%M")
    who = t.customer_name or (f"Table {t.table_label}" if t.table_label else "")
    cups = [(it, n) for it in t.items for n in range(1, it.quantity + 1)]
    docs = []
    for i, (it, n) in enumerate(cups, start=1):
        doc = [_line(f"#{t.order_number}  {who}".strip(), "large")]
        doc.append(_line(it.name + (f" ({it.variant_name})" if it.variant_name else ""), "large"))
        for m in it.modifiers or []:
            doc.append(_line(f"- {m}"))
        if it.notes:
            doc.append(_line(f"* {it.notes}"))
        to_go = {"here": "  HERE", "to_go": "  TO GO"}.get(t.dine_option or "", "")
        doc.append(_line(f"{i} of {len(cups)}  {when}{to_go}"))
        docs.append(doc)
    return docs


def test_document(printer_name: str, location_name: str) -> list[dict]:
    return [_line("TEST PRINT", "large", "center"), _line(printer_name, "normal", "center"),
            _line(location_name, "normal", "center"), _line("-"),
            _line("If you can read this, the printer is"), _line("connected to Tablyx.")]


def _wrap(text: str, width: int) -> list[str]:
    out, line = [], ""
    for word in text.split(" "):
        while len(word) > width:  # very long word
            if line:
                out.append(line)
                line = ""
            out.append(word[:width])
            word = word[width:]
        if not line:
            line = word
        elif len(line) + 1 + len(word) <= width:
            line += " " + word
        else:
            out.append(line)
            line = word
    out.append(line)
    return out


def to_text(doc: list[dict], paper_width_mm: int) -> str:
    """Plain text for Star CloudPRNT. Large lines are upper-cased (plain text has no sizes)."""
    width = columns(paper_width_mm)
    lines: list[str] = []
    for ln in doc:
        if ln["text"] == "-":
            lines.append("-" * width)
            continue
        text = ln["text"].upper() if ln["size"] == "large" else ln["text"]
        for part in _wrap(text, width):
            lines.append(part.center(width).rstrip() if ln["align"] == "center" else part)
    return "\n".join(lines) + "\n\n\n"


EPOS_NS = "http://www.epson-pos.com/schemas/2011/03/epos-print"


def to_epos_xml(doc: list[dict], paper_width_mm: int) -> str:
    """ePOS-Print XML body (the <epos-print> element)."""
    width = columns(paper_width_mm)
    parts = [f'<epos-print xmlns="{EPOS_NS}">', '<text lang="en"/>']
    for ln in doc:
        if ln["text"] == "-":
            parts.append(f'<text align="left" dw="false" dh="false">{"-" * width}&#10;</text>')
            continue
        big = ln["size"] == "large"
        wrap = width // 2 if big else width
        for part in _wrap(ln["text"], wrap):
            parts.append(f'<text align="{ln["align"]}" dw="{str(big).lower()}" dh="{str(big).lower()}" '
                         f'em="{str(big).lower()}">{escape(part)}&#10;</text>')
    parts.append('<feed line="3"/><cut type="feed"/></epos-print>')
    return "".join(parts)


def epson_request(job_id: str, doc: list[dict], paper_width_mm: int) -> str:
    """Server Direct Print response body carrying one print job."""
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<PrintRequestInfo Version="2.00"><ePOSPrint><Parameter>'
        '<devid>local_printer</devid><timeout>10000</timeout>'
        f'<printjobid>{escape(job_id)}</printjobid>'
        f'</Parameter><PrintData>{to_epos_xml(doc, paper_width_mm)}</PrintData></ePOSPrint></PrintRequestInfo>'
    )


# ---------- raw printer commands (printers driven through a terminal over USB / Bluetooth) ----------
ESC, GS = b"\x1b", b"\x1d"


def _encode(text: str) -> bytes:
    """Windows-1252 covers English and French (é, è, à, ç, œ...); anything else becomes '?'."""
    return text.encode("cp1252", errors="replace")


def to_escpos(doc: list[dict], paper_width_mm: int) -> bytes:
    """ESC/POS: Epson TM series and most generic thermal printers."""
    width = columns(paper_width_mm)
    out = bytearray(ESC + b"@" + ESC + b"t\x10")  # initialise; code page 16 = WPC1252
    for ln in doc:
        big = ln["size"] == "large"
        if ln["text"] == "-":
            out += ESC + b"a\x00" + GS + b"!\x00" + ESC + b"E\x00" + b"-" * width + b"\n"
            continue
        out += ESC + b"a" + (b"\x01" if ln["align"] == "center" else b"\x00")
        out += GS + b"!" + (b"\x11" if big else b"\x00")  # double width + height
        out += ESC + b"E" + (b"\x01" if big else b"\x00")  # bold
        for part in _wrap(ln["text"], width // 2 if big else width):
            out += _encode(part) + b"\n"
    out += GS + b"!\x00" + ESC + b"E\x00" + ESC + b"a\x00"
    out += ESC + b"d\x04" + GS + b"V\x42\x00"  # feed 4 lines, then feed and partial cut
    return bytes(out)


def to_starprnt(doc: list[dict], paper_width_mm: int) -> bytes:
    """StarPRNT / Star Line Mode: Star mC-Print, TSP100/TSP650, SM-S/SM-L Bluetooth printers."""
    width = columns(paper_width_mm)
    out = bytearray(ESC + b"@" + ESC + GS + b"t\x20")  # initialise; code page 32 = Windows-1252
    for ln in doc:
        big = ln["size"] == "large"
        if ln["text"] == "-":
            out += ESC + GS + b"a\x00" + ESC + b"i\x00\x00" + ESC + b"F" + b"-" * width + b"\n"
            continue
        out += ESC + GS + b"a" + (b"\x01" if ln["align"] == "center" else b"\x00")
        out += ESC + b"i" + (b"\x01\x01" if big else b"\x00\x00")  # double height + width
        out += ESC + (b"E" if big else b"F")  # bold on / off
        for part in _wrap(ln["text"], width // 2 if big else width):
            out += _encode(part) + b"\n"
    out += ESC + b"i\x00\x00" + ESC + b"F" + ESC + GS + b"a\x00"
    out += ESC + b"d\x03"  # feed to the cutter and partial cut
    return bytes(out)
