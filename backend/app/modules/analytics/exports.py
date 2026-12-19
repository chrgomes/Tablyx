"""Report exports (Phase 7): CSV, Excel (XLSX) and PDF. All three are written from the same table spec, built from
the same report data the screen shows, so an export always matches the dashboard for the same filters."""
import csv
import io
from dataclasses import dataclass
from datetime import date, datetime
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Font
from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.modules.analytics.service import CHANNEL_LABELS


@dataclass
class Section:
    title: str
    headers: list[str]
    rows: list[list]
    # per column: "text" | "cents" | "count" | "percent" | "minutes" | "hours" | "date"
    kinds: list[str]


def _kpi_rows(cards: list[dict], with_compare: bool) -> Section:
    headers = ["KPI", "Value"] + (["Previous", "Change %"] if with_compare else []) + ["Data complete %", "Note"]
    rows, kinds = [], ["text", "mixed"] + (["mixed", "percent"] if with_compare else []) + ["percent", "text"]
    for c in cards:
        row = [c["label"], (c["value"], c["unit"])]
        if with_compare:
            row += [(c["previous"], c["unit"]), c["change_percent"]]
        row += [c["completeness_percent"], c["note"] or ""]
        rows.append(row)
    return Section("Key figures", headers, rows, kinds)


def sections(report: str, data: dict) -> list[Section]:
    cmp = data.get("comparison") is not None
    out: list[Section] = []
    if report == "dashboard":
        out.append(_kpi_rows(data["cards"], cmp))
    else:
        out.append(_kpi_rows(data["totals"], cmp))
    if "daily" in data:
        hdr = ["Business day", "Orders", "Net sales"] + (["Compared day", "Compared net sales"] if cmp else [])
        rows = [[d["day"], d["orders"], d["net_cents"]] + ([d.get("compare_day"), d.get("compare_net_cents")]
                                                           if cmp else []) for d in data["daily"]]
        out.append(Section("Net sales by business day", hdr, rows,
                           ["date", "count", "cents"] + (["date", "cents"] if cmp else [])))
    if "channels" in data:
        out.append(Section("Sales by channel", ["Channel", "Orders", "Net sales", "Share %"],
                           [[CHANNEL_LABELS.get(c["channel"], c["channel"]), c["orders"], c["net_cents"],
                             c["share_percent"]] for c in data["channels"]], ["text", "count", "cents", "percent"]))
    if "sales_classes" in data:
        out.append(Section("Sales by class", ["Class", "Net sales", "Share %"],
                           [[c["label"], c["net_cents"], c["share_percent"]] for c in data["sales_classes"]],
                           ["text", "cents", "percent"]))
    if "categories" in data:
        out.append(Section("Sales by category", ["Category", "Quantity", "Gross sales", "Net sales", "Share %"],
                           [[c["name"], c["quantity"], c["gross_cents"], c["net_cents"], c["share_percent"]]
                            for c in data["categories"]], ["text", "count", "cents", "cents", "percent"]))
    products = data.get("products") or data.get("top_products")
    if products:
        out.append(Section("Sales by item" if "products" in data else "Top items",
                           ["Item", "Category", "Class", "Quantity", "Gross sales", "Net sales", "Share %"],
                           [[p["name"], p["category"], p["sales_class"], p["quantity"], p["gross_cents"],
                             p["net_cents"], p["share_percent"]] for p in products],
                           ["text", "text", "text", "count", "cents", "cents", "percent"]))
    if data.get("payments") is not None:
        out.append(Section("Payment methods", ["Method", "Payments", "Amount", "Tips", "Share %"],
                           [[p["label"], p["count"], p["amount_cents"], p["tips_cents"], p["share_percent"]]
                            for p in data["payments"]], ["text", "count", "cents", "cents", "percent"]))
    if "hourly" in data:
        out.append(Section("Average day by hour", ["Hour", "Orders per day", "Net sales per day"],
                           [[f"{h['hour']:02d}:00", h["orders"], h["net_cents"]] for h in data["hourly"]
                            if h["net_cents"] or h["orders"]], ["text", "count", "cents"]))
    if data.get("employees"):
        out.append(Section("Sales by server", ["Server", "Orders", "Net sales", "Average order"],
                           [[e["name"], e["orders"], e["net_cents"], e["average_cents"]] for e in data["employees"]],
                           ["text", "count", "cents", "cents"]))
    if data.get("labour_by_department"):
        out.append(Section("Labour by department", ["Department", "Hours", "Cost"],
                           [[d["label"], d["hours"], d["cost_cents"]] for d in data["labour_by_department"]],
                           ["text", "hours", "cents"]))
    if data.get("summary"):  # operations reports (7b): self-describing figures and tables
        out.append(Section("Summary", ["Figure", "Value", "Note"],
                           [[x["label"], (x["value"], x["unit"]), x["note"] or ""] for x in data["summary"]],
                           ["text", "mixed", "text"]))
    for t in data.get("tables") or []:
        if t["rows"]:
            out.append(Section(t["title"], [c["label"] for c in t["columns"]],
                               [[r.get(c["key"]) for c in t["columns"]] for r in t["rows"]],
                               [c["unit"] for c in t["columns"]]))
    if data.get("by_location"):
        out.append(Section("Sales by location", ["Location", "Orders", "Net sales"],
                           [[x["name"], x["orders"], x["net_cents"]] for x in data["by_location"]],
                           ["text", "count", "cents"]))
    return out


def _plain(v, kind: str):  # noqa: ANN001, ANN202
    """Numbers stay numbers (dollars, not cents) so spreadsheets can sum them."""
    if isinstance(v, tuple):
        v, kind = v
    if v is None:
        return ""
    if kind == "cents":
        return round(v / 100, 2)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def _text(v, kind: str) -> str:  # noqa: ANN001
    if isinstance(v, tuple):
        v, kind = v
    if v is None or v == "":
        return "—" if kind != "text" else ""
    if kind == "cents":
        return f"-${-v / 100:,.2f}" if v < 0 else f"${v / 100:,.2f}"
    if kind == "percent":
        return f"{v:.1f}%"
    if kind == "minutes":
        return f"{v:.1f} min"
    if kind == "hours":
        return f"{v:.1f} h"
    if isinstance(v, (date, datetime)):
        return v.strftime("%a %b %-d, %Y")
    if isinstance(v, float):
        return f"{v:,.1f}"
    if isinstance(v, int):
        return f"{v:,}"
    return str(v)


def _header(data: dict, title: str) -> list[str]:
    p = data["period"]
    lines = [title, "Locations: " + ", ".join(loc["name"] for loc in data["locations"]),
             f"Business days {p['start']} to {p['end']}" + (" (day in progress)" if p["partial"] else "")]
    if data.get("comparison"):
        c = data["comparison"]
        lines.append(f"Compared with {c['start']} to {c['end']}")
    if data["filters"]["channels"]:
        lines.append("Channels: " + ", ".join(CHANNEL_LABELS.get(c, c) for c in data["filters"]["channels"]))
    lines.append(f"Generated {data['generated_at']:%Y-%m-%d %H:%M} UTC. Amounts in CAD. Costs and gross profit are "
                 "operational estimates, not accounting figures.")
    return lines


def to_csv(report: str, title: str, data: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    for line in _header(data, title):
        w.writerow([line])
    for s in sections(report, data):
        w.writerow([])
        w.writerow([s.title])
        w.writerow(s.headers)
        for row in s.rows:
            w.writerow([_plain(v, k) for v, k in zip(row, s.kinds, strict=False)])
    return ("\ufeff" + buf.getvalue()).encode()  # BOM: Excel opens UTF-8 CSV correctly


def to_xlsx(report: str, title: str, data: dict) -> bytes:
    wb = Workbook()
    info = wb.active
    info.title = "Report"
    for line in _header(data, title):
        info.append([line])
    info["A1"].font = Font(bold=True, size=13)
    used: set[str] = {"Report"}
    for s in sections(report, data):
        name = s.title[:31]
        while name in used:
            name = name[:28] + f" {len(used)}"
        used.add(name)
        ws = wb.create_sheet(name)
        ws.append(s.headers)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in s.rows:
            ws.append([_plain(v, k) for v, k in zip(row, s.kinds, strict=False)])
        for col, kind in enumerate(s.kinds, start=1):
            fmt = {"cents": '"$"#,##0.00', "percent": '0.0"%"'}.get(kind)
            if fmt:
                for r in range(2, ws.max_row + 1):
                    ws.cell(r, col).number_format = fmt
            width = max([len(str(s.headers[col - 1]))] + [len(str(_plain(r[col - 1], kind))) for r in s.rows[:200]])
            ws.column_dimensions[ws.cell(1, col).column_letter].width = min(max(width + 2, 10), 48)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def to_pdf(report: str, title: str, data: dict) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(LETTER), leftMargin=0.5 * inch, rightMargin=0.5 * inch,
                            topMargin=0.5 * inch, bottomMargin=0.5 * inch, title=title, author="Tablyx")
    ss = getSampleStyleSheet()
    small = ParagraphStyle("small", parent=ss["Normal"], fontSize=8.5, leading=11, textColor=colors.HexColor("#555"))
    cell = ParagraphStyle("cell", parent=ss["Normal"], fontSize=8, leading=10)
    h = ParagraphStyle("h", parent=ss["Heading2"], fontSize=11, spaceBefore=10, spaceAfter=4)
    lines = _header(data, title)
    out = [Paragraph(f"<b>{escape(lines[0])}</b>", ss["Title"])]
    out += [Paragraph(escape(x), small) for x in lines[1:]]
    for s in sections(report, data):
        rows = s.rows if s.title != "Sales by item" else s.rows[:60]
        body = [[Paragraph(f"<b>{escape(x)}</b>", cell) for x in s.headers]]
        body += [[Paragraph(escape(_text(v, k)), cell) for v, k in zip(r, s.kinds, strict=False)] for r in rows]
        t = Table(body, repeatRows=1)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#ccc")),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f3f5")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        out += [Paragraph(escape(s.title + (" (top 60)" if len(rows) < len(s.rows) else "")), h), t,
                Spacer(1, 4)]
    doc.build(out)
    return buf.getvalue()


FORMATS = {"csv": (to_csv, "text/csv; charset=utf-8"),
           "xlsx": (to_xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
           "pdf": (to_pdf, "application/pdf")}
