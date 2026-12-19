"""Phase 7d: sales forecasts (back-tested against "same day last week"), staffing and inventory demand forecasts,
day-close anomalies and live business insights (each explained by its data, never applied), customer analytics,
permissions, tenant isolation and response time.

History is written straight into the database (closed orders, kitchen tickets, stock movements) so eight weeks of
trading can be tested in seconds; every figure is then read back through the API."""
import random
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from datetime import time as dtime
from zoneinfo import ZoneInfo

import pytest
from conftest import Tenant, owner_engine
from sqlalchemy import func, select, text

from app.core.db import SessionLocal, set_tenant
from app.models import Forecast, Insight, KpiMeasurement, Location, PurchaseOrder
from app.modules.analytics import closing, forecast, insights
from app.modules.analytics.business_day import Hours


# ---------- helpers ----------
def db_for(t: Tenant):
    db = SessionLocal()
    set_tenant(db, uuid.UUID(t.me["tenant_id"]))
    return db


def staff(t: Tenant, pin: str):
    term = t.terminal()
    term.login(pin)
    return term


def hours_of(t: Tenant) -> tuple[Hours, date]:
    with db_for(t) as db:
        h = Hours.of(db.get(Location, uuid.UUID(t.location_id)))
    return h, h.day_of(datetime.now(UTC))


def at(h: Hours, day: date, hour: int = 13, minute: int = 0) -> datetime:
    return datetime.combine(day, dtime(hour, minute), h.tz)


def backdate_location(t: Tenant, days: int = 120) -> None:
    with owner_engine.begin() as c:
        c.execute(text("UPDATE locations SET created_at = now() - make_interval(days => :d) WHERE id = :l"),
                  {"d": days, "l": t.location_id})


def bulk_orders(t: Tenant, rows: list[dict]) -> list[str]:
    """Closed, paid takeout orders: each row has ``when`` and ``cents``; optional ``server``, ``customer``,
    ``discount``."""
    ids = []
    with owner_engine.begin() as c:
        n = c.execute(text("SELECT coalesce(max(order_number), 0) FROM orders WHERE location_id = :l"),
                      {"l": t.location_id}).scalar() + 1000
        params = []
        for i, r in enumerate(rows):
            oid = str(uuid.uuid4())
            ids.append(oid)
            disc = r.get("discount", 0)
            params.append({"id": oid, "t": t.me["tenant_id"], "l": t.location_id, "n": n + i, "s": r["cents"],
                           "d": disc, "tot": r["cents"] - disc, "w": r["when"], "srv": r.get("server"),
                           "cust": r.get("customer")})
        c.execute(text(
            "INSERT INTO orders (id, tenant_id, location_id, order_number, channel, status, payment_status, "
            "subtotal_cents, discount_cents, tax_cents, total_cents, paid_cents, version, opened_at, created_at, "
            "closed_at, server_employee_id, customer_id) VALUES (:id, :t, :l, :n, 'takeout', 'closed', 'paid', :s, "
            ":d, 0, :tot, :tot, 1, :w, :w, :w, :srv, :cust)"), params)
    return ids


WEEKLY = [0.8, 0.85, 0.9, 1.0, 1.6, 1.5, 0.9]  # Monday … Sunday


def seasonal_history(t: Tenant, weeks: int = 10, base: int = 100000, seed: int = 7) -> dict[date, int]:
    """A busy-Friday pattern with noise: one order per open day carrying the day's sales."""
    rnd = random.Random(seed)
    h, today = hours_of(t)
    rows, out = [], {}
    for i in range(weeks * 7, 0, -1):
        d = today - timedelta(days=i)
        if not h.is_open_day(d):
            continue
        cents = int(base * WEEKLY[d.weekday()] * rnd.uniform(0.9, 1.1))
        rows.append({"when": at(h, d), "cents": cents})
        out[d] = cents
    bulk_orders(t, rows)
    return out


@pytest.fixture
def shop(tenant: Tenant):
    backdate_location(tenant)
    return tenant


# ---------- the method, on synthetic history ----------
def _synthetic(weeks: int, seed: int, trend: float = 0.0) -> forecast.History:
    rnd = random.Random(seed)
    h = Hours({str(i): ["11:00", "22:00"] for i in range(7)}, ZoneInfo("America/Toronto"))
    until = date(2026, 12, 1)
    hist = forecast.History(None, h, until)  # type: ignore[arg-type]
    for i in range(weeks * 7, 0, -1):
        d = until - timedelta(days=i)
        level = 100000 * (1 + trend * (weeks * 7 - i) / 7)
        hist.days[d] = int(level * WEEKLY[d.weekday()] * rnd.uniform(0.85, 1.15))
    hist.first_sale = min(hist.days)
    return hist


def test_method_beats_same_day_last_week():
    """Back-tested over 28 days on 30 noisy histories with a weekly pattern, the weighted same-weekday average makes
    smaller errors than "same day last week" on average and in most histories (28 days of noise can still favour
    the baseline now and then, which is why the page always shows both numbers)."""
    wins, ours, naive = 0, [], []
    for seed in range(30):
        for trend in (0.0, 0.01):
            bt = forecast.backtest(_synthetic(12, seed, trend))
            assert bt.days == 28
            wins += bt.beats_naive
            ours.append(bt.error)
            naive.append(bt.naive_error)
            lo, hi, rough = bt.range()
            assert not rough and lo < 1 < hi
    assert sum(ours) / len(ours) < 0.85 * sum(naive) / len(naive)
    assert wins >= 0.8 * len(ours)


def test_one_odd_day_does_not_swing_the_forecast():
    hist = _synthetic(10, 9)
    target = hist.until + timedelta(days=(4 - hist.until.weekday()) % 7)  # next Friday
    before = forecast.predict(hist.days, target, hist.until)[0]
    last_friday = target - timedelta(days=7)
    hist.days[last_friday] = 0  # closed early, a power cut
    after = forecast.predict(hist.days, target, hist.until)[0]
    assert abs(after - before) / before < 0.2  # clipped at half the median, not zero
    # fewer than 3 past weekdays: no forecast rather than a guess
    short = _synthetic(2, 1)
    assert forecast.predict(short.days, short.until + timedelta(days=1), short.until) is None


# ---------- sales forecast through the API ----------
def test_sales_forecast_api_with_history_and_without(shop, client):
    t = shop
    fresh = Tenant(client)
    d = fresh.get("/analytics/forecast/sales", params={"location_id": fresh.location_id})
    assert d["enough_history"] is False and "Not enough history" in d["note"]
    assert all(r["forecast_cents"] is None for r in d["days"] if r["open"])

    actual = seasonal_history(t, weeks=10)
    d = t.get("/analytics/forecast/sales", params={"location_id": t.location_id})
    assert d["enough_history"] and len(d["days"]) == 14
    assert d["advice_only"] and "Same-weekday" in d["method"]
    bt = d["backtest"]
    assert bt["days"] >= 20 and bt["beats_naive"] and bt["error_percent"] < bt["naive_error_percent"]
    rows = {r["day"]: r for r in d["days"]}
    fri = next(r for r in d["days"] if r["weekday"] == "Friday" and r["open"])
    tue = next(r for r in d["days"] if r["weekday"] == "Tuesday" and r["open"])
    assert fri["forecast_cents"] > 1.4 * tue["forecast_cents"]  # it learned the weekly pattern
    assert fri["low_cents"] < fri["forecast_cents"] < fri["high_cents"]
    assert "past Fridays" in fri["basis"]
    assert sum(x["share_percent"] for x in d["profiles"]["Friday"]) == pytest.approx(100, abs=0.5)
    # the history chart matches the KPI's net sales
    last = max(actual)
    assert next(a for a in d["actual"] if a["day"] == last.isoformat())["net_cents"] == actual[last]
    assert rows  # serialised
    # export
    r = t.client.get("/api/v1/analytics/forecast/export", headers=t.h,
                     params={"location_id": t.location_id, "kind": "sales", "format": "csv"})
    assert r.status_code == 200 and "Sales forecast" in r.text and "estimates" in r.text


def test_day_close_stores_day_ahead_forecasts_and_measures_accuracy(shop):
    t = shop
    seasonal_history(t, weeks=10)
    h, today = hours_of(t)
    with db_for(t) as db:
        closing.run(db)
        db.commit()
        fc = db.scalars(select(Forecast).where(Forecast.business_day >= today)).all()
        assert fc and all(f.made_on < f.business_day for f in fc)
        assert all(f.low <= f.value <= f.high for f in fc)
        # yesterday's stored forecast against yesterday's closed net sales
        y = today - timedelta(days=1)
        net = db.scalar(select(KpiMeasurement.value).where(KpiMeasurement.business_day == y,
                                                           KpiMeasurement.kpi_key == "net_sales"))
        db.add(Forecast(tenant_id=uuid.UUID(t.me["tenant_id"]), location_id=uuid.UUID(t.location_id),
                        kind="net_sales", business_day=y, value=net * 2, low=net, high=net * 3, method="test",
                        made_on=y - timedelta(days=1)))
        db.commit()
    acc = t.get("/analytics/forecast/sales", params={"location_id": t.location_id})["accuracy"]
    assert acc["days"] == 1 and acc["error_percent"] == 100.0 and acc["within_range_percent"] == 100


# ---------- staffing and inventory demand ----------
def test_staffing_forecast_against_the_schedule(shop):
    t = shop
    seasonal_history(t, weeks=6)
    h, today = hours_of(t)
    t.put("/analytics/targets", {"kpi_key": "sales_per_labour_hour", "value": 10000})  # $100 per labour hour
    sam = t.employee("Server", "1234", first_name="Sam")
    day = next(today + timedelta(days=i) for i in range(1, 7) if h.is_open_day(today + timedelta(days=i)))
    w = h.window(day)
    t.post("/staff/shifts", {"employee_id": sam["id"], "location_id": t.location_id, "starts_at": w[0].isoformat(),
                       "ends_at": (w[0] + timedelta(hours=6)).isoformat()}, 201)
    t.post("/staff/shifts/publish", {"location_id": t.location_id, "start": h.day_start(today).isoformat(),
                                     "end": h.day_start(today + timedelta(days=8)).isoformat()})
    d = t.get("/analytics/forecast/staffing", params={"location_id": t.location_id, "day": str(day)})
    assert d["basis"] == "your sales-per-labour-hour target" and d["sales_per_labour_hour_cents"] == 10000
    row = next(r for r in d["days"] if r["day"] == day.isoformat())
    assert row["scheduled_hours"] == 6.0
    assert row["suggested_hours"] == pytest.approx(row["forecast_cents"] / 10000, abs=0.1)
    assert row["advice"]
    assert d["hours"] and any(x["scheduled_staff"] == 1 for x in d["hours"])
    assert sum(x["forecast_cents"] for x in d["hours"]) == pytest.approx(row["forecast_cents"], abs=len(d["hours"]))
    # labour figures need analytics.labour
    role = t.post("/roles", {"name": "Lead", "permissions": ["pos.access", "analytics.view"]}, 201)
    t.post("/employees", {"first_name": "Lee", "role_id": role["id"], "pin": "4321",
                          "location_ids": [t.location_id]}, 201)
    staff(t, "4321").get("/analytics/forecast/staffing", 403, params={"location_id": t.location_id})


def test_inventory_demand_flags_items_and_never_orders(shop):
    t = shop
    seasonal_history(t, weeks=6)
    h, today = hours_of(t)
    sup = t.post("/inventory/suppliers", {"name": "Lakeshore", "lead_days": 3}, 201)
    buns = t.post("/inventory/items", {"name": "Buns", "unit": "each", "cost_cents": "50",
                                       "default_supplier_id": sup["id"]}, 201)
    salt = t.post("/inventory/items", {"name": "Salt", "unit": "g", "cost_cents": "0.1"}, 201)
    t.put(f"/inventory/items/{buns['id']}/levels/{t.location_id}", {"reorder_point": "40", "par_level": "200"})
    with owner_engine.begin() as c:
        c.execute(text("UPDATE inventory_stock SET on_hand = 60 WHERE item_id = :i"), {"i": buns["id"]})
        c.execute(text("INSERT INTO inventory_stock (tenant_id, item_id, location_id, on_hand) "
                       "VALUES (:t, :i, :l, 5000) ON CONFLICT (item_id, location_id) DO UPDATE SET on_hand = 5000"),
                  {"t": t.me["tenant_id"], "i": salt["id"], "l": t.location_id})
        rows = []
        for i in range(1, 28):  # 20 buns and 10 g of salt a day
            d = today - timedelta(days=i)
            if h.is_open_day(d):
                for item, q in ((buns["id"], 20), (salt["id"], 10)):
                    rows.append({"t": t.me["tenant_id"], "l": t.location_id, "i": item, "q": -q, "w": at(h, d)})
        c.execute(text("INSERT INTO stock_movements (tenant_id, location_id, item_id, kind, quantity, "
                       "unit_cost_cents, value_cents, on_hand_after, created_at) VALUES (:t, :l, :i, 'sale', :q, 0, "
                       "0, 0, :w)"), rows)
    d = t.get("/analytics/forecast/inventory", params={"location_id": t.location_id})
    by = {r["item"]: r for r in d["tables"][0]["rows"]}
    b = by["Buns"]
    assert b["status"] in ("Runs out before a delivery could arrive", "Will run out") and b["lead_days"] == 3
    assert b["runs_out"] and b["suggested_order"] > 0 and b["days_of_cover"] < 5 and "order_cost_cents" in b
    assert by["Salt"]["status"] == "Enough stock" and by["Salt"]["suggested_order"] == 0
    assert d["tables"][0]["rows"][0]["item"] == "Buns"  # most urgent first
    assert "never created automatically" in d["tables"][0]["note"]
    with db_for(t) as db:
        assert db.scalar(select(func.count()).select_from(PurchaseOrder)) == 0
    # the insight that points to it
    ins = t.get("/analytics/insights", params={"location_id": t.location_id})["insights"]
    assert any(i["kind"] == "low_stock" and "Buns" in i["detail"] for i in ins)


# ---------- day-close anomalies ----------
def _measure(t: Tenant, key: str, values: dict[date, float]) -> None:
    with db_for(t) as db:
        for d, v in values.items():
            db.add(KpiMeasurement(tenant_id=uuid.UUID(t.me["tenant_id"]), location_id=uuid.UUID(t.location_id),
                                  business_day=d, kpi_key=key, value=v, completeness=100))
        db.commit()


def test_day_close_anomaly_is_explained_shown_and_acknowledged(shop):
    t = shop
    h, today = hours_of(t)
    day = today - timedelta(days=1)
    rnd = random.Random(3)
    _measure(t, "labour_cost_percent", {day - timedelta(days=i): 25 + rnd.uniform(-1.5, 1.5) for i in range(1, 29)})
    _measure(t, "net_sales", {day - timedelta(days=i): 200000 for i in range(1, 29)})
    _measure(t, "labour_hours", {day - timedelta(days=i): 40 for i in range(1, 29)})
    with db_for(t) as db:
        loc = db.get(Location, uuid.UUID(t.location_id))
        now = datetime.now(UTC)
        normal = insights.detect(db, loc, day, {"labour_cost_percent": (26.0, 100)}, now)
        assert normal == []  # inside the usual range
        vals = {"labour_cost_percent": (38.0, 100), "net_sales": (190000, None), "labour_hours": (57.0, None)}
        assert insights.detect(db, loc, day, vals, now) == ["labour_cost_percent"]
        insights.detect(db, loc, day, vals, now)  # once per day and KPI
        db.commit()
        rows = db.scalars(select(Insight)).all()
        assert len(rows) == 1
        i = rows[0]
        assert "usual" in i.detail and "Labour hours were 57.0 (usually 40.0)" in i.detail
        assert i.severity.value in ("warning", "critical") and i.permission == "analytics.financial"
    today_d = t.get("/analytics/today", params={"location_id": t.location_id})
    item = next(a for a in today_d["attention"] if a["kind"] == "insight")
    listed = t.get("/analytics/insights/anomalies")
    assert [x["subject"] for x in listed] == ["labour_cost_percent"]
    # a server without analytics.financial does not see a cost anomaly
    role = t.post("/roles", {"name": "Lead", "permissions": ["pos.access", "analytics.view"]}, 201)
    t.post("/employees", {"first_name": "Lee", "role_id": role["id"], "pin": "4321",
                          "location_ids": [t.location_id]}, 201)
    lee = staff(t, "4321")
    assert lee.get("/analytics/insights/anomalies") == []
    lee.post(f"/analytics/insights/{item['insight_id']}/acknowledge", None, 404)
    ack = t.post(f"/analytics/insights/{item['insight_id']}/acknowledge")
    assert ack["acknowledged_at"]
    assert not any(a["kind"] == "insight" for a in
                   t.get("/analytics/today", params={"location_id": t.location_id})["attention"])
    assert t.get("/analytics/insights/anomalies") == []
    assert len(t.get("/analytics/insights/anomalies", params={"include_acknowledged": True})) == 1


def test_sales_anomaly_uses_the_same_weekday():
    w = insights.WATCHED["net_sales"]
    fridays = [300000, 310000, 290000, 305000]
    assert insights.unusual(300000, fridays, w) is None
    assert insights.unusual(150000, fridays, w) is not None  # half a normal Friday
    # a Tuesday-sized Friday is unusual, but a Tuesday-sized Tuesday is not, though both are $1,500
    assert insights.unusual(150000, [150000, 155000, 148000, 152000], w) is None


# ---------- live insights ----------
def test_transaction_patterns_by_employee(shop):
    t = shop
    h, today = hours_of(t)
    servers = [t.employee("Server", str(1000 + i), first_name=n)["id"] for i, n in enumerate(["Ana", "Ben", "Cy",
                                                                                             "Dee"])]
    rows = []
    for i in range(1, 11):
        d = today - timedelta(days=i)
        if not h.is_open_day(d):
            continue
        for j, s in enumerate(servers):
            rows.append({"when": at(h, d, 13, j), "cents": 10000, "server": s,
                         "discount": 3000 if s == servers[3] else (200 if i % 3 == 0 else 0)})
    bulk_orders(t, rows)
    d = t.get("/analytics/insights", params={"location_id": t.location_id})
    pats = [i for i in d["insights"] if i["kind"] == "transaction_pattern"]
    assert len(pats) == 1 and "Dee" in pats[0]["title"] and "not a finding of wrongdoing" in pats[0]["detail"]
    assert pats[0]["evidence"][0]["value"] > 20
    # sales by employee need analytics.labour
    role = t.post("/roles", {"name": "Lead", "permissions": ["pos.access", "analytics.view"]}, 201)
    t.post("/employees", {"first_name": "Lee", "role_id": role["id"], "pin": "4321",
                          "location_ids": [t.location_id]}, 201)
    seen = staff(t, "4321").get("/analytics/insights", params={"location_id": t.location_id})["insights"]
    assert not any(i["kind"] in ("transaction_pattern", "food_cost", "labour_cost", "menu", "waste") for i in seen)


def test_kitchen_bottleneck_and_weekday_pattern(shop):
    t = shop
    seasonal_history(t, weeks=9)
    h, today = hours_of(t)
    oid = bulk_orders(t, [{"when": at(h, today - timedelta(days=1)), "cents": 100}])[0]
    with owner_engine.begin() as c:
        for i in range(1, 11):
            d = today - timedelta(days=i)
            for k in range(4):  # 4 tickets a day; the wings ticket is always slow
                fired = at(h, d, 12 + k)
                slow = k == 0
                tid = str(uuid.uuid4())
                c.execute(text(
                    "INSERT INTO kitchen_tickets (id, tenant_id, location_id, order_id, station_name, order_number, "
                    "fire_number, channel, status, priority, fired_at, done_at, recall_count) VALUES (:id, :t, :l, "
                    ":o, 'Grill', 1, 1, 'takeout', 'done', false, :f, :d, 0)"),
                    {"id": tid, "t": t.me["tenant_id"], "l": t.location_id, "o": oid, "f": fired,
                     "d": fired + timedelta(minutes=25 if slow else 6)})
                c.execute(text("INSERT INTO kitchen_ticket_items (tenant_id, ticket_id, position, name, quantity, "
                               "modifiers, status) VALUES (:t, :tid, 1, :n, 1, '[]', 'ready')"),
                          {"t": t.me["tenant_id"], "tid": tid, "n": "Wings" if slow else f"Salad {k}"})
    d = t.get("/analytics/insights", params={"location_id": t.location_id})
    kinds = {i["kind"]: i for i in d["insights"]}
    kitchen = [i for i in d["insights"] if i["kind"] == "kitchen_bottleneck"]
    k = next(i for i in kitchen if "disproportionate" in i["title"])
    assert "Wings" in k["detail"] and k["drill"].endswith("kitchen")
    assert any(i["title"] == "Grill falls behind around 12:00" for i in kitchen)  # the hour the wings are fired
    wd = kinds["weekday_pattern"]
    assert wd["title"].startswith(("Friday", "Saturday")) and "staffing" in wd["detail"]
    assert all(i["detail"] for i in d["insights"])  # every insight explains its data


def test_cost_trend_names_its_drivers(shop):
    t = shop
    h, today = hours_of(t)
    seasonal_history(t, weeks=9)
    item = t.post("/inventory/items", {"name": "Beef", "unit": "kg", "cost_cents": "1000"}, 201)
    with owner_engine.begin() as c:
        rows = []
        for i in range(1, 57):
            d = today - timedelta(days=i)
            if h.is_open_day(d):
                recent = i <= 28
                rows.append({"k": "sale", "v": -25000, "w": at(h, d)})
                rows.append({"k": "waste", "v": -(15000 if recent else 1000), "w": at(h, d, 15)})
        c.execute(text("INSERT INTO stock_movements (tenant_id, location_id, item_id, kind, quantity, "
                       "unit_cost_cents, value_cents, on_hand_after, created_at) VALUES (:t, :l, :i, :k, -1, 0, :v, "
                       "0, :w)"), [{**r, "t": t.me["tenant_id"], "l": t.location_id, "i": item["id"]} for r in rows])
    d = t.get("/analytics/insights", params={"location_id": t.location_id})
    fc = next(i for i in d["insights"] if i["kind"] == "food_cost")
    assert fc["title"].startswith("Food cost increased") and "primarily associated with waste" in fc["detail"]
    w = next(i for i in d["insights"] if i["kind"] == "waste")
    assert "Beef" in w["detail"] and w["severity"] == "warning"


# ---------- customer analytics ----------
def test_customer_analytics(shop):
    t = shop
    h, today = hours_of(t)
    with owner_engine.begin() as c:
        cust = {}
        for n in ["Ada", "Bo", "Cal", "Dot"]:
            cust[n] = str(uuid.uuid4())
            c.execute(text("INSERT INTO customers (id, tenant_id, first_name, last_name, marketing_opt_in, "
                           "is_active, token_version, failed_logins) VALUES (:id, :t, :n, 'Smith', false, true, 1, 0)"),
                      {"id": cust[n], "t": t.me["tenant_id"], "n": n})
        c.execute(text("INSERT INTO loyalty_accounts (tenant_id, customer_id, stamps, rewards_available, "
                       "lifetime_stamps, rewards_redeemed) VALUES (:t, :c, 2, 0, 2, 0)"),
                  {"t": t.me["tenant_id"], "c": cust["Ada"]})
    open_days = [today - timedelta(days=i) for i in range(1, 30) if h.is_open_day(today - timedelta(days=i))]
    recent, older = open_days[:3], [d for d in open_days if (today - d).days > 8][:2]
    rows = [
        # Ada: came in the comparison period and twice this period (returning, repeat, retained)
        {"when": at(h, older[0]), "cents": 2000, "customer": cust["Ada"]},
        {"when": at(h, recent[0]), "cents": 3000, "customer": cust["Ada"]},
        {"when": at(h, recent[1]), "cents": 1000, "customer": cust["Ada"]},
        # Bo: new this period
        {"when": at(h, recent[2]), "cents": 3500, "customer": cust["Bo"]},
        # Cal: only in the comparison period (not retained)
        {"when": at(h, older[1]), "cents": 1500, "customer": cust["Cal"]},
        # two walk-ins without a customer
        {"when": at(h, recent[0], 14), "cents": 500}, {"when": at(h, recent[1], 14), "cents": 500},
    ]
    bulk_orders(t, rows)
    d = t.get("/analytics/customers", params={"location_id": t.location_id, "period": "last_7_days"})
    s = {x["key"]: x for x in d["summary"]}
    assert s["customers"]["value"] == 2 and s["new"]["value"] == 1 and s["returning"]["value"] == 1
    assert s["repeat_rate"]["value"] == 50.0 and s["visit_frequency"]["value"] == 1.5
    assert s["retention_rate"]["value"] == 50.0  # Ada came back, Cal did not
    assert s["average_spend"]["value"] == 3750 and s["lifetime_value"]["value"] == 4750  # (6000 + 3500) / 2
    assert s["loyalty_participation"]["value"] == 50.0 and s["completeness"]["value"] == 60.0
    assert s["satisfaction"]["value"] is None and "Not tracked" in s["satisfaction"]["note"]
    top = d["tables"][2]["rows"]
    assert [r["customer"] for r in top] == ["Ada S", "Bo S"] and top[0]["lifetime_cents"] == 6000
    r = t.client.get("/api/v1/analytics/export", headers=t.h, params={"report": "customers", "format": "pdf",
                                                                      "location_id": t.location_id})
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    # needs analytics.customers: Managers have it, a role without it does not
    mia = t.employee("Manager", "9999", first_name="Mia")
    assert mia
    assert staff(t, "9999").get("/analytics/customers", params={"location_id": t.location_id})["summary"]
    role = t.post("/roles", {"name": "Lead", "permissions": ["pos.access", "analytics.view", "analytics.export"]},
                  201)
    t.post("/employees", {"first_name": "Lee", "role_id": role["id"], "pin": "4321",
                          "location_ids": [t.location_id]}, 201)
    lee = staff(t, "4321")
    lee.get("/analytics/customers", 403, params={"location_id": t.location_id})
    assert lee.client.get("/api/v1/analytics/export", headers=lee.h,
                          params={"report": "customers", "location_id": t.location_id}).status_code == 403


# ---------- isolation, access, speed ----------
def test_tenant_isolation_and_location_access(shop, client):
    t = shop
    seasonal_history(t, weeks=6)
    with db_for(t) as db:
        closing.run(db)
        loc = db.get(Location, uuid.UUID(t.location_id))
        db.add(Insight(tenant_id=loc.tenant_id, location_id=loc.id, business_day=date(2026, 12, 1), kind="kpi_anomaly",
                       subject="net_sales", severity="warning", title="x", detail="y", evidence={}))
        db.commit()
        iid = db.scalar(select(Insight.id))
        assert db.scalar(select(func.count()).select_from(Forecast)) > 0
    other = Tenant(client)
    for path in ("/analytics/forecast/sales", "/analytics/insights", "/analytics/forecast/inventory"):
        r = other.client.get("/api/v1" + path, headers=other.h, params={"location_id": t.location_id})
        assert r.status_code in (403, 404)
    assert other.get("/analytics/insights/anomalies") == []
    other.post(f"/analytics/insights/{iid}/acknowledge", None, 404)
    with db_for(other) as db:  # row-level security: the other tenant's session sees none of them
        assert db.scalar(select(func.count()).select_from(Insight)) == 0
        assert db.scalar(select(func.count()).select_from(Forecast)) == 0
    # a manager assigned to another location only
    up = t.post("/locations", {"restaurant_id": t.restaurant_id, "name": "Uptown", "province": "ON",
                               "city": "Toronto"}, 201)
    t.employee("Manager", "8888", first_name="Max", location_ids=[up["id"]])
    max_ = t.terminal(location_id=up["id"])
    max_.login("8888")
    max_.get("/analytics/forecast/sales", 403, params={"location_id": t.location_id})
    assert max_.get("/analytics/forecast/sales", params={"location_id": up["id"]})["enough_history"] is False


def test_forecasts_and_insights_respond_quickly(shop):
    """Acceptance criterion 14: ten weeks at ~40 orders a day stay well under two seconds per page."""
    t = shop
    h, today = hours_of(t)
    rows = []
    for i in range(70, 0, -1):
        d = today - timedelta(days=i)
        if h.is_open_day(d):
            rows += [{"when": at(h, d, 12 + k % 9, k), "cents": 2500 + k * 10} for k in range(40)]
    bulk_orders(t, rows)
    for path in ("/analytics/forecast/sales", "/analytics/insights", "/analytics/forecast/staffing",
                 "/analytics/forecast/inventory"):
        start = time.perf_counter()
        t.get(path, params={"location_id": t.location_id})
        assert time.perf_counter() - start < 2.0, path
