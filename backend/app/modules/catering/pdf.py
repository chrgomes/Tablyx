"""Quote and invoice PDFs for a catering event (reportlab, no external services). The same document serves both:
before acceptance it is a quote, afterwards an invoice showing payments and the balance."""
from datetime import datetime
from io import BytesIO
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.models.enums import CateringStatus


def _money(c: int) -> str:
    return f"-${-c / 100:,.2f}" if c < 0 else f"${c / 100:,.2f}"


def _when(t: datetime | None, tz: str) -> str:
    return t.astimezone(ZoneInfo(tz)).strftime("%a %b %-d, %Y · %-I:%M %p") if t else "-"


def _tier_text(t: dict) -> str:
    keep = {"none": "full refund", "deposit": "the deposit is kept", "all": "the full amount is due",
            "percent": f"{t.get('percent') or 0}% of the total is due"}[t["keep"]]
    if t["min_hours"] == 0:
        return f"Less notice: {keep}"
    h = t["min_hours"]
    span = f"{h // 24} days" if h % 24 == 0 else f"{h} hours"
    return f"Cancelled {span} or more before the event: {keep}"


def render(data: dict, *, kind: str, store: dict) -> bytes:
    """``data``: the event as service.common_out gives it; ``store``: name, address, phone, gst (optional)."""
    tz = store["timezone"]
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=LETTER, leftMargin=0.7 * inch, rightMargin=0.7 * inch,
                            topMargin=0.6 * inch, bottomMargin=0.6 * inch,
                            title=f"{kind.title()} #{data['order_number']}", author=store["name"])
    ss = getSampleStyleSheet()
    small = ParagraphStyle("small", parent=ss["Normal"], fontSize=8.5, leading=11, textColor=colors.HexColor("#555"))
    body = ParagraphStyle("body", parent=ss["Normal"], fontSize=9.5, leading=12.5)
    h = ParagraphStyle("h", parent=ss["Heading2"], fontSize=11, spaceBefore=10, spaceAfter=4)
    e = escape
    out = []

    title = "QUOTE" if kind == "quote" else "INVOICE"
    head = Table([[Paragraph(f"<b>{e(store['name'])}</b><br/>{e(store['address'])}"
                             + (f"<br/>{e(store['phone'])}" if store.get("phone") else "")
                             + (f"<br/>GST/HST {e(store['tax_number'])}" if store.get("tax_number") else ""), body),
                   Paragraph(f"<font size=16><b>{title}</b></font><br/>Catering #{data['order_number']}"
                             + (f" · v{data['quote_version']}" if data["quote_version"] else "")
                             + f"<br/>Issued {_when(datetime.now(ZoneInfo(tz)), tz)}", body)]],
                 colWidths=[4.1 * inch, 3.0 * inch])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (1, 0), (1, 0), "RIGHT")]))
    out += [head, Spacer(1, 10)]

    who = [f"<b>{e(data['contact_name'])}</b>"]
    for k in ("company", "contact_email", "contact_phone"):
        if data.get(k):
            who.append(e(data[k]))
    where = "Pickup at the restaurant"
    if data["fulfillment"] == "delivery" and data.get("address"):
        a = data["address"]
        where = "Delivery to " + e(", ".join(x for x in (a.get("line1"), a.get("line2"), a.get("city"),
                                                          a.get("province"), a.get("postal_code")) if x))
    event = [f"<b>{e(data['event_name'] or 'Catering')}</b>", f"Event: {_when(data['event_at'], tz)}",
             f"{'Delivered' if data['fulfillment'] == 'delivery' else 'Ready'} by: {_when(data['serve_at'], tz)}",
             f"Guests: {data['guest_count']}", where]
    info = Table([[Paragraph("<br/>".join(who), body), Paragraph("<br/>".join(event), body)]],
                 colWidths=[3.2 * inch, 3.9 * inch])
    info.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOX", (0, 0), (-1, -1), 0.5, colors.grey),
                              ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.grey), ("PADDING", (0, 0), (-1, -1), 6)]))
    out.append(info)

    rows = [["Item", "Qty", "Unit", "Amount"]]
    for ln in data["lines"]:
        desc = f"<b>{e(ln.name)}</b>" + (f" · {e(ln.variant_name)}" if ln.variant_name else "")
        if ln.modifiers:
            desc += f"<br/><font size=8>{e(', '.join(ln.modifiers))}</font>"
        if ln.components:
            desc += "<br/><font size=8>" + e(", ".join(f"{c['quantity']} × {c['name']}" for c in ln.components)) \
                + "</font>"
        if ln.notes:
            desc += f"<br/><font size=8><i>{e(ln.notes)}</i></font>"
        rows.append([Paragraph(desc, body), str(ln.quantity), _money(ln.unit_price_cents + ln.modifiers_cents),
                     _money(ln.line_total_cents)])
    totals = [("Subtotal", data["subtotal_cents"])]
    if data["discount_cents"]:
        totals.append(("Discount", -data["discount_cents"]))
    if data["delivery_fee_cents"]:
        totals.append(("Delivery", data["delivery_fee_cents"]))
    totals += [(t.name, t.amount_cents) for t in data["taxes"]]
    totals.append(("Total", data["total_cents"]))
    if kind == "invoice" or data["paid_cents"]:
        totals += [("Paid", -data["paid_cents"]), ("Balance", data["balance_cents"])]
    first_total = len(rows)
    rows += [["", "", label, _money(v)] for label, v in totals]
    t = Table(rows, colWidths=[4.3 * inch, 0.6 * inch, 1.1 * inch, 1.1 * inch], repeatRows=1)
    style = [("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 9), ("FONTSIZE", (0, 1), (-1, -1), 9.5),
             ("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.black), ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
             ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEABOVE", (2, first_total), (-1, first_total), 0.8, colors.black)]
    for i, (label, _) in enumerate(totals):
        if label in ("Total", "Balance"):
            style.append(("FONT", (2, first_total + i), (-1, first_total + i), "Helvetica-Bold", 10))
    t.setStyle(TableStyle(style))
    out += [Paragraph("Menu", h), t]

    dietary = data["dietary"]
    if dietary.counts or dietary.notes or data.get("event_instructions"):
        out.append(Paragraph("Notes", h))
        if dietary.counts:
            out.append(Paragraph("Dietary: " + e(", ".join(f"{n} {k.replace('_', '-')}"
                                                          for k, n in dietary.counts.items())), body))
        if dietary.notes:
            out.append(Paragraph(e(dietary.notes), body))
        if data.get("event_instructions"):
            out.append(Paragraph(e(data["event_instructions"]), body))

    out.append(Paragraph("Payment", h))
    pay = []
    if data["deposit_cents"]:
        pay.append(f"Deposit to confirm: {_money(data['deposit_cents'])} ({data['deposit_percent']}%)"
                   + (" · received" if data["deposit_due_cents"] == 0 and data["paid_cents"] else ""))
    if data.get("balance_due_at"):
        pay.append(f"Balance due by {_when(data['balance_due_at'], tz)}")
    if data["status"] == CateringStatus.QUOTED and data.get("quote_expires_at"):
        pay.append(f"This quote is valid until {_when(data['quote_expires_at'], tz)}")
    if data["status"] == CateringStatus.CANCELLED:
        pay.append(f"Cancelled {_when(data['cancelled_at'], tz)}; kept under the cancellation policy: "
                   f"{_money(data['kept_cents'] or 0)}")
    if data.get("accepted_at"):
        pay.append(f"Accepted by {e(data['accepted_by'] or '')} on {_when(data['accepted_at'], tz)}")
    out += [Paragraph(p, body) for p in pay] or [Paragraph("-", body)]

    out.append(Paragraph("Cancellation policy", h))
    out += [Paragraph("• " + e(_tier_text(t.model_dump() if hasattr(t, "model_dump") else t)), body)
            for t in data["policy"]]
    if data.get("terms"):
        out += [Spacer(1, 6), Paragraph(e(data["terms"]).replace("\n", "<br/>"), small)]
    doc.build(out)
    return buf.getvalue()
