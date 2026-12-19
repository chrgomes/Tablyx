"""Phase 7c: KPI targets (scaled per business day, audited), the business's KPI labels and order, dashboard
preferences, day close and stored KPI values, alert rules that fire once per breach (in the app and by email),
saved views and scheduled reports, marketing spend and customer acquisition cost, the locations comparison, and
access rules. Email is tested end to end: messages go through the outbox to a real SMTP server on localhost."""
import email
import socketserver
import threading
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from conftest import Tenant, owner_engine
from sqlalchemy import select, text

from app.core.config import get_settings
from app.core.db import SessionLocal, set_tenant
from app.models import AlertEvent, AlertRule, DayClose, KpiMeasurement, Location, Notification, ReportSchedule
from app.models.enums import NotificationStatus
from app.modules.analytics import alerts, closing, scheduled
from app.modules.online import notify

TZ = ZoneInfo("America/Toronto")


# ---------- a real SMTP server on localhost ----------
class _Handler(socketserver.StreamRequestHandler):
    def handle(self):  # a small, standards-following subset of SMTP (RFC 5321) without TLS
        w = self.wfile.write
        w(b"220 localhost test SMTP\r\n")
        mail_from, rcpt = None, []
        while True:
            line = self.rfile.readline()
            if not line:
                return
            cmd = line.decode().strip()
            up = cmd.upper()
            if up.startswith(("EHLO", "HELO")):
                w(b"250-localhost\r\n250 8BITMIME\r\n")
            elif up.startswith("MAIL FROM:"):
                mail_from, rcpt = cmd[10:].strip(), []
                w(b"250 OK\r\n")
            elif up.startswith("RCPT TO:"):
                rcpt.append(cmd[8:].strip().strip("<>"))
                w(b"250 OK\r\n")
            elif up == "DATA":
                w(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                data = []
                while (part := self.rfile.readline()) not in (b".\r\n", b""):
                    data.append(part[1:] if part.startswith(b"..") else part)
                self.server.messages.append((mail_from, rcpt, email.message_from_bytes(b"".join(data))))
                w(b"250 OK queued\r\n")
            elif up == "RSET":
                w(b"250 OK\r\n")
            elif up == "NOOP":
                w(b"250 OK\r\n")
            elif up == "QUIT":
                w(b"221 Bye\r\n")
                return
            else:
                w(b"502 Command not implemented\r\n")


@pytest.fixture
def smtp(monkeypatch):
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    server.messages = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    s = get_settings()
    for k, v in {"smtp_host": "127.0.0.1", "smtp_port": server.server_address[1], "smtp_starttls": False,
                 "smtp_username": None, "smtp_from": "Tablyx <reports@example.com>"}.items():
        monkeypatch.setattr(s, k, v)
    yield server
    server.shutdown()
    server.server_close()


# ---------- helpers ----------
def cid() -> str:
    return uuid.uuid4().hex


def pay_cash(term, o):
    return term.post(f"/orders/{o['id']}/payments", {"client_payment_id": cid(), "method": "cash",
                                                     "amount_cents": o["total_cents"]}, 201)


def sale(s, n=1) -> dict:
    term, m = s["term"], s["m"]
    o = term.post("/orders", {"channel": "takeout", "items": [{"product_id": m["beer"]["id"], "quantity": n}]}, 201)
    o = term.post(f"/orders/{o['id']}/send")
    pay_cash(term, o)
    return o


def move_to(order_id: str, when: datetime) -> None:
    """Put an order (and its payment) in another business day."""
    with owner_engine.begin() as c:
        c.execute(text("UPDATE orders SET closed_at = :w, created_at = :w, opened_at = :w WHERE id = :o"),
                  {"w": when, "o": order_id})
        c.execute(text("UPDATE payments SET succeeded_at = :w, created_at = :w WHERE order_id = :o"),
                  {"w": when, "o": order_id})


def db_for(t: Tenant):
    db = SessionLocal()
    set_tenant(db, uuid.UUID(t.me["tenant_id"]))
    return db


def staff(t: Tenant, pin: str):
    term = t.terminal()
    term.login(pin)
    return term


def cards(d, key="cards") -> dict:
    return {c["key"]: c for c in d[key]}


@pytest.fixture
def shop(tenant: Tenant):
    t = tenant
    m = t.simple_menu()
    t.employee("Server", "1234", first_name="Sam")
    mia = t.employee("Manager", "9999", first_name="Mia", email="mia@example.com")
    term = t.terminal()
    term.login("1234")
    # back-date the location so day close can look back over earlier days
    with owner_engine.begin() as c:
        c.execute(text("UPDATE locations SET created_at = now() - interval '30 days' WHERE id = :l"),
                  {"l": t.location_id})
    return {"t": t, "m": m, "term": term, "mia": mia}


def yesterday_noon(t: Tenant) -> tuple[datetime, object]:
    """13:00 local on the last business day before today, and that day."""
    with SessionLocal() as db:
        set_tenant(db, uuid.UUID(t.me["tenant_id"]))
        from app.modules.analytics.business_day import Hours
        h = Hours.of(db.get(Location, uuid.UUID(t.location_id)))
        day = h.day_of(datetime.now(UTC)) - timedelta(days=1)
    return datetime(day.year, day.month, day.day, 13, tzinfo=TZ), day


# ---------- targets ----------
def test_targets_scale_per_business_day_and_are_audited(shop):
    t = shop["t"]
    sale(shop, 2)  # $16 of beer
    t.put("/analytics/targets", {"kpi_key": "net_sales", "value": 150000})  # $1,500 a day, every location
    t.put("/analytics/targets", {"kpi_key": "average_transaction", "location_id": t.location_id, "value": 1000})
    t.put("/analytics/targets", {"kpi_key": "nope", "value": 1}, 400)
    q = {"location_id": t.location_id, "period": "today", "compare": "none"}
    c = cards(t.get("/analytics/dashboard", params=q))
    assert c["net_sales"]["target"] == 150000 and c["net_sales"]["target_status"] == "missed"
    assert c["average_transaction"]["target"] == 1000 and c["average_transaction"]["target_status"] == "met"
    # a 7-day period: amounts scale with the open business days, rates and averages do not
    d = t.get("/analytics/sales", params={**q, "period": "last_7_days"})
    tot = cards(d, "totals")
    assert tot["net_sales"]["target"] % 150000 == 0 and tot["net_sales"]["target"] >= 5 * 150000  # open days
    assert tot["average_transaction"]["target"] == 1000
    # change it: the history keeps who, when, old and new
    t.put("/analytics/targets", {"kpi_key": "net_sales", "value": 1000})
    assert cards(t.get("/analytics/dashboard", params=q))["net_sales"]["target_status"] == "met"
    hist = t.get("/analytics/targets/history", params={"kpi_key": "net_sales"})
    assert [(h["old"], h["new"]) for h in hist] == [(150000.0, 1000.0), (None, 150000.0)]
    assert hist[0]["by"]
    tid = next(x["id"] for x in t.get("/analytics/targets") if x["kpi_key"] == "net_sales")
    t.delete(f"/analytics/targets/{tid}")
    assert t.get("/analytics/targets/history", params={"kpi_key": "net_sales"})[0]["removed"]
    assert cards(t.get("/analytics/dashboard", params=q))["net_sales"]["target"] is None


def test_kpi_labels_order_visibility_and_my_dashboard(shop):
    t = shop["t"]
    t.put("/analytics/kpi-settings", {"items": [
        {"kpi_key": "net_sales", "label": "Sales (net)", "position": 0},
        {"kpi_key": "guests", "hidden": True},
        {"kpi_key": "transactions", "position": 1}]})
    q = {"location_id": t.location_id, "period": "today", "compare": "none"}
    d = t.get("/analytics/dashboard", params=q)
    keys = [c["key"] for c in d["cards"]]
    assert keys[:2] == ["net_sales", "transactions"] and "guests" not in keys
    assert d["cards"][0]["label"] == "Sales (net)"
    # hiding is for dashboards; reports still list it, with the business's label everywhere
    tot = cards(t.get("/analytics/sales", params=q), "totals")
    assert "guests" in tot and tot["net_sales"]["label"] == "Sales (net)"
    defs = {k["key"]: k for k in t.get("/analytics/kpis")}
    assert defs["net_sales"]["default_label"] == "Net sales" and defs["guests"]["hidden"]
    assert defs["net_sales"]["per_day"] and not defs["average_transaction"]["per_day"]
    # each person picks their own overview cards
    t.put("/analytics/preferences", {"cards": ["tips", "net_sales", "bogus"], "filters": {"period": "this_week"}})
    assert t.get("/analytics/preferences") == {"cards": ["tips", "net_sales"], "filters": {"period": "this_week"}}
    assert [c["key"] for c in t.get("/analytics/dashboard", params=q)["cards"]] == ["net_sales", "tips"]
    t.put("/analytics/preferences", {"cards": [], "filters": {"period": "never"}}, 422)
    mia = staff(t, "9999")  # Mia's dashboard is unchanged by the owner's choice
    assert len(mia.get("/analytics/dashboard", params=q)["cards"]) > 2


# ---------- day close and alerts: fire once per breach ----------
def test_day_close_stores_kpis_and_an_alert_fires_once_per_breach(shop, smtp):
    t = shop["t"]
    when, day = yesterday_noon(t)
    move_to(sale(shop, 3)["id"], when)
    mia_id = shop["mia"]["id"]
    rule = t.post("/analytics/alert-rules", {
        "name": "Slow day", "kpi_key": "net_sales", "condition": "below", "threshold": 100000, "severity": "critical",
        "email": True, "recipient_ids": [mia_id]}, 201)
    t.post("/analytics/alert-rules", {"name": "x", "kpi_key": "net_sales", "condition": "below", "threshold": 1,
                                      "email": True, "recipient_ids": []}, 400)
    with db_for(t) as db:
        res = closing.run(db)
        db.commit()
        assert res["days_closed"] >= 1
        dc = db.get(DayClose, (uuid.UUID(t.location_id), day))
        assert dc is not None
        m = db.get(KpiMeasurement, (uuid.UUID(t.location_id), day, "net_sales"))
        assert float(m.value) == 2400  # 3 × $8
        # run again (the worker runs every minute): nothing new fires
        closing.run(db)
        db.commit()
        evs = db.scalars(select(AlertEvent)).all()
        assert len(evs) == 1 and evs[0].business_day == day and evs[0].severity.value == "critical"
        assert "$24.00" in evs[0].message and "below" in evs[0].message
        # the email goes through the outbox to the SMTP server
        assert notify.send_due(db) == 1
        db.commit()
    (_, rcpt, msg), = smtp.messages
    assert rcpt == ["mia@example.com"] and msg["Subject"] == "Alert: Net sales at Downtown"
    assert "$24.00" in msg.get_payload(decode=True).decode()
    # in the app: listed, on Today, acknowledgeable once
    a = t.get("/analytics/alerts", params={"status": "open"})
    assert len(a) == 1 and a[0]["rule_name"] == "Slow day"
    today = t.get("/analytics/today", params={"location_id": t.location_id})
    assert today["attention"][0]["kind"] == "kpi_alert"
    t.post(f"/analytics/alerts/{a[0]['id']}/acknowledge")
    t.post(f"/analytics/alerts/{a[0]['id']}/acknowledge", status=409)
    assert all(x["kind"] != "kpi_alert" for x in t.get("/analytics/today",
                                                       params={"location_id": t.location_id})["attention"])
    # breach → stays quiet while open → back within the threshold resolves → a new breach fires again
    with db_for(t) as db:
        r = db.get(AlertRule, uuid.UUID(rule["id"]))
        loc = db.get(Location, uuid.UUID(t.location_id))
        now = datetime.now(UTC)
        assert alerts.evaluate(db, r, loc, day, 5000, now) is None  # still breached: no second alert
        assert alerts.evaluate(db, r, loc, day, None, now) is None  # no data: neither fires nor resolves
        assert alerts.evaluate(db, r, loc, day, 200000, now) is None  # recovered
        assert db.scalar(select(AlertEvent)).resolved_at is not None
        assert alerts.evaluate(db, r, loc, day, 100, now) is not None  # a new breach
        db.commit()
        assert len(db.scalars(select(AlertEvent)).all()) == 2


def test_live_rule_checks_today_and_closes_with_the_day(shop):
    t = shop["t"]
    sale(shop, 1)
    t.post("/analytics/alert-rules", {"name": "Busy", "kpi_key": "transactions", "condition": "above",
                                      "threshold": 0, "scope": "live", "severity": "info"}, 201)
    with db_for(t) as db:
        closing.run(db)
        db.commit()
        closing.run(db)  # within five minutes: not checked again
        db.commit()
        ev = db.scalars(select(AlertEvent)).all()
        assert len(ev) == 1 and "so far today" in ev[0].message
        assert db.scalar(select(AlertRule)).checked_at is not None
        loc = db.get(Location, uuid.UUID(t.location_id))
        alerts.resolve_stale_live(db, loc, ev[0].business_day + timedelta(days=1), datetime.now(UTC))
        assert ev[0].resolved_at is not None
        # no email was asked for
        assert db.scalars(select(Notification)).all() == []


def test_alert_email_is_skipped_not_faked_without_smtp(shop, monkeypatch):
    monkeypatch.setattr(get_settings(), "smtp_host", None)
    t = shop["t"]
    when, _ = yesterday_noon(t)
    move_to(sale(shop)["id"], when)
    t.post("/analytics/alert-rules", {"name": "Low", "kpi_key": "net_sales", "condition": "below",
                                      "threshold": 999999, "email": True, "recipient_ids": [shop["mia"]["id"]]}, 201)
    with db_for(t) as db:
        closing.run(db)
        db.commit()
        n = db.scalar(select(Notification))
        assert n.status == NotificationStatus.SKIPPED and "not configured" in n.error


# ---------- saved views and scheduled reports ----------
def test_scheduled_report_is_emailed_with_its_file(shop, smtp):
    t, mia = shop["t"], shop["mia"]
    when, day = yesterday_noon(t)
    move_to(sale(shop, 2)["id"], when)
    t.put("/analytics/targets", {"kpi_key": "net_sales", "value": 1000})
    sam_no_email = t.employee("Server", "5555", first_name="Sal", email="sal@example.com")
    owner_id = t.me["employee_id"]
    saved = t.post("/analytics/saved-reports", {"name": "Morning numbers", "report": "daily_summary",
                                                "query": {"location_ids": [t.location_id]}, "shared": True}, 201)
    sched = t.post("/analytics/schedules", {
        "saved_report_id": saved["id"], "frequency": "daily", "send_hour": 7, "format": "pdf",
        "recipient_ids": [owner_id, mia["id"], sam_no_email["id"]]}, 201)
    nxt = datetime.fromisoformat(sched["next_run_at"]).astimezone(TZ)
    assert nxt.hour == 7 and nxt.minute == 0 and nxt > datetime.now(UTC)
    res = t.post(f"/analytics/schedules/{sched['id']}/send-now")
    assert res["queued"] == 2 and "1 recipient(s) skipped" in res["last_error"]  # Sal cannot see analytics
    with db_for(t) as db:
        assert notify.send_due(db) == 2
        db.commit()
    got = {r[0]: m for _, r, m in smtp.messages}
    assert set(got) == {t.email, "mia@example.com"}
    msg = got["mia@example.com"]
    assert msg["Subject"].startswith("Morning numbers: Daily summary, ")
    parts = list(msg.walk())
    body = next(p for p in parts if p.get_content_type() == "text/plain").get_payload(decode=True).decode()
    assert "Net sales: $16.00" in body and "target $10.00 met" in body
    pdf = next(p for p in parts if p.get_content_type() == "application/pdf")
    assert pdf.get_filename().endswith(".pdf") and pdf.get_payload(decode=True).startswith(b"%PDF")
    # the worker sends it when due and moves it on to the next day
    with db_for(t) as db:
        s = db.get(ReportSchedule, uuid.UUID(sched["id"]))
        s.next_run_at = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()
        assert scheduled.run_due(db) == 2
        db.commit()
        assert s.next_run_at > datetime.now(UTC) and s.last_run_at is not None
    # a weekly sales report as an Excel file
    weekly = t.post("/analytics/saved-reports", {"name": "Week", "report": "sales",
                                                 "query": {"location_ids": [t.location_id]}}, 201)
    s2 = t.post("/analytics/schedules", {"saved_report_id": weekly["id"], "frequency": "weekly", "weekday": 0,
                                         "format": "xlsx", "send_hour": 6}, 201)
    assert datetime.fromisoformat(s2["next_run_at"]).astimezone(TZ).weekday() == 0
    assert [r["id"] for r in s2["recipients"]] == [owner_id]  # nobody chosen: the creator
    assert t.post(f"/analytics/schedules/{s2['id']}/send-now")["queued"] == 1
    listed = {x["name"]: x for x in t.get("/analytics/saved-reports")}
    assert len(listed["Week"]["schedules"]) == 1 and listed["Morning numbers"]["mine"]


def test_who_may_schedule_and_change_settings(shop):
    t = shop["t"]
    role = t.post("/roles", {"name": "Lead", "permissions": ["pos.access", "analytics.view"]}, 201)
    t.post("/employees", {"first_name": "Lee", "role_id": role["id"], "pin": "4321", "email": "lee@example.com",
                          "location_ids": [t.location_id]}, 201)
    lee = staff(t, "4321")
    lee.put("/analytics/targets", {"kpi_key": "net_sales", "value": 1}, 403)
    lee.post("/analytics/alert-rules", {"name": "x", "kpi_key": "net_sales", "condition": "below",
                                        "threshold": 1}, 403)
    lee.put("/analytics/kpi-settings", {"items": []}, 403)
    lee.get("/analytics/marketing-spend", 403)
    lee.post("/analytics/saved-reports", {"name": "Money", "report": "financial",
                                          "query": {"location_ids": [t.location_id]}}, 403)
    mine = lee.post("/analytics/saved-reports", {"name": "Mine", "report": "sales",
                                                 "query": {"location_ids": [t.location_id]}}, 201)
    # to themselves, as a summary only (no export permission): allowed; to others: needs analytics.manage
    lee.post("/analytics/schedules", {"saved_report_id": mine["id"], "frequency": "daily", "format": "none"}, 201)
    lee.post("/analytics/schedules", {"saved_report_id": mine["id"], "frequency": "daily", "format": "pdf"}, 403)
    lee.post("/analytics/schedules", {"saved_report_id": mine["id"], "frequency": "daily", "format": "none",
                                      "recipient_ids": [shop["mia"]["id"]]}, 403)
    assert [r["name"] for r in lee.get("/analytics/recipients")] == ["Lee"]
    # the owner's private view is not Lee's to see; a shared one is, read-only
    own = t.post("/analytics/saved-reports", {"name": "Private", "report": "sales",
                                              "query": {"location_ids": [t.location_id]}}, 201)
    shared = t.post("/analytics/saved-reports", {"name": "Shared", "report": "sales", "shared": True,
                                                 "query": {"location_ids": [t.location_id]}}, 201)
    names = {x["name"] for x in lee.get("/analytics/saved-reports")}
    assert names == {"Mine", "Shared"}
    assert lee.client.delete(f"/api/v1/analytics/saved-reports/{shared['id']}", headers=lee.h).status_code == 403
    assert lee.client.delete(f"/api/v1/analytics/saved-reports/{own['id']}", headers=lee.h).status_code == 404


# ---------- marketing spend, new customers and customer acquisition cost ----------
def test_marketing_spend_and_customer_acquisition_cost(shop):
    t = shop["t"]
    o1, o2 = sale(shop), sale(shop)
    ann = t.post("/customers", {"first_name": "Ann"}, 201)
    bob = t.post("/customers", {"first_name": "Bob"}, 201)
    with owner_engine.begin() as c:
        c.execute(text("UPDATE orders SET customer_id = :c WHERE id = :o"), {"c": ann["id"], "o": o1["id"]})
        c.execute(text("UPDATE orders SET customer_id = :c WHERE id = :o"), {"c": bob["id"], "o": o2["id"]})
    q = {"location_id": t.location_id, "period": "this_month", "compare": "none"}
    fin = cards(t.get("/analytics/financial", params=q), "totals")
    assert fin["marketing_spend"]["value"] is None or "No marketing spend" in (fin["marketing_spend"]["note"] or "")
    month = datetime.now(TZ).date().replace(day=1)
    t.put("/analytics/marketing-spend", {"location_id": t.location_id, "month": str(month.replace(day=9)),
                                         "amount_cents": 31000, "note": "Flyers"})
    assert t.get("/analytics/marketing-spend")[0]["month"] == str(month)  # stored by calendar month
    tot = cards(t.get("/analytics/sales", params=q), "totals")
    assert tot["new_customers"]["value"] == 2
    fin = cards(t.get("/analytics/financial", params=q), "totals")
    spent = fin["marketing_spend"]["value"]
    assert 0 < spent <= 31000  # this month so far: the spend is spread over the month's days
    assert fin["customer_acquisition_cost"]["value"] == pytest.approx(spent / 2, abs=1)
    t.put("/analytics/marketing-spend", {"location_id": t.location_id, "month": str(month), "amount_cents": -1}, 422)
    # a filtered report leaves marketing out rather than guess
    f = cards(t.get("/analytics/financial", params={**q, "channel": "takeout"}), "totals")
    assert f["marketing_spend"]["value"] is None


# ---------- locations side by side ----------
def test_locations_comparison_and_export(shop):
    t = shop["t"]
    sale(shop, 1)
    other = t.post("/locations", {"restaurant_id": t.restaurant_id, "name": "Uptown", "province": "ON",
                                  "city": "Toronto"}, 201)
    d = t.get("/analytics/locations", params={"period": "today", "compare": "none"})
    rows = d["tables"][0]["rows"]
    assert [r["location"] for r in rows] == ["Downtown", "Uptown", "All locations"]
    assert rows[0]["net_sales"] == 800 and rows[1]["net_sales"] == 0 and rows[2]["net_sales"] == 800
    r = t.client.get("/api/v1/analytics/export", headers=t.h,
                     params={"report": "locations", "format": "xlsx", "period": "today"})
    assert r.status_code == 200 and r.content[:2] == b"PK"
    mia = staff(t, "9999")  # Mia's role compares, but only the locations she is assigned
    assert mia.get("/analytics/locations", 403, params={"location_id": other["id"], "period": "today"})


# ---------- tenant isolation ----------
def test_settings_and_alerts_are_isolated_between_tenants(shop, client):
    t = shop["t"]
    t.put("/analytics/targets", {"kpi_key": "net_sales", "value": 5})
    t.post("/analytics/alert-rules", {"name": "Low", "kpi_key": "net_sales", "condition": "below",
                                      "threshold": 1}, 201)
    t.post("/analytics/saved-reports", {"name": "S", "report": "sales", "shared": True,
                                        "query": {"location_ids": [t.location_id]}}, 201)
    other = Tenant(client)
    assert other.get("/analytics/targets") == [] and other.get("/analytics/alert-rules") == []
    assert other.get("/analytics/saved-reports") == []
    with db_for(other) as db:
        for table in ("kpi_targets", "kpi_alert_rules", "saved_reports"):
            assert db.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0
    # the worker's tenant finder sees both, and nothing else
    with SessionLocal() as db:
        ids = {r[0] for r in db.execute(text("SELECT * FROM analytics_tenants()"))}
        assert {uuid.UUID(t.me["tenant_id"]), uuid.UUID(other.me["tenant_id"])} <= ids
