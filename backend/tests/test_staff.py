"""Phase 6: employee management. Clock in/out and breaks (with per-location enforcement), timesheets and manager
edits, the schedule, tips per employee and the optional pool, sales performance, and cash drawers per till (float,
cash sales and refunds, pay-ins/outs with approval, blind count, over/short per employee)."""
import uuid
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from conftest import Tenant


def cid() -> str:
    return uuid.uuid4().hex


@pytest.fixture
def staff(tenant: Tenant):
    t = tenant
    m = t.simple_menu()
    sam = t.employee("Server", "1234", first_name="Sam")
    ana = t.employee("Server", "2345", first_name="Ana")
    mia = t.employee("Manager", "9999", first_name="Mia")
    term = t.terminal()
    term.login("1234")
    return {"t": t, "m": m, "term": term, "sam": sam, "ana": ana, "mia": mia}


def settings(t: Tenant, **over) -> dict:
    s = t.get(f"/locations/{t.location_id}/staff-settings")
    body = {k: v for k, v in s.items() if k != "location_id"}
    return t.put(f"/locations/{t.location_id}/staff-settings", {**body, **over})


def order(term, m, **extra) -> dict:
    o = term.post("/orders", {"channel": "takeout", "items": [{"product_id": m["beer"]["id"]}], **extra}, 201)
    return term.post(f"/orders/{o['id']}/send")


def pay_cash(term, o, tip=0, status=201, tendered=None):
    return term.post(f"/orders/{o['id']}/payments", {"client_payment_id": cid(), "method": "cash",
                                                     "amount_cents": o["total_cents"], "tip_cents": tip,
                                                     **({"tendered_cents": tendered} if tendered else {})},
                     status=status)


def test_clock_in_out_breaks_and_enforcement(staff):
    t, m, term = staff["t"], staff["m"], staff["term"]
    st = term.get("/pos/clock")
    assert st["clocked_in"] is False and st["required"] is False
    order(term, m)  # not required yet
    settings(t, require_clock_in=True)
    err = term.post("/orders", {"channel": "takeout", "items": [{"product_id": m["beer"]["id"]}]}, status=403)
    assert err["error"]["code"] == "clock_in_required"
    st = term.post("/pos/clock/in")
    assert st["clocked_in"] and st["required"] and st["entry"]["role_name"] == "Server"
    term.post("/pos/clock/in", status=409)
    o = order(term, m)
    term.post("/pos/clock/break/start", {"paid": False})
    assert term.get("/pos/clock")["on_break"]
    assert pay_cash(term, o, status=403)["error"]["code"] == "on_break"
    term.post("/pos/clock/break/end")
    pay_cash(term, o)
    st = term.post("/pos/clock/out", {"declared_cash_tips_cents": 1500})
    assert st["clocked_in"] is False
    term.post("/pos/clock/out", status=409)
    sheet = t.get(f"/staff/timesheets?location_id={t.location_id}")
    e = sheet["entries"][0]
    assert e["employee_name"] == "Sam" and e["clock_out_at"] and len(e["breaks"]) == 1
    assert e["declared_cash_tips_cents"] == 1500
    actions = [a["action"] for a in t.get("/audit-logs", params={"employee_id": staff["sam"]["id"]})["items"]]
    assert "timeclock.clock_in" in actions and "timeclock.break_start" in actions


def test_timesheet_edits_and_schedule(staff):
    t, term = staff["t"], staff["term"]
    loc = t.location_id
    start = datetime(2026, 12, 14, 14, 0, tzinfo=UTC)
    e = t.post("/staff/time-entries", {"employee_id": staff["ana"]["id"], "location_id": loc,
                                       "clock_in_at": start.isoformat(),
                                       "clock_out_at": (start + timedelta(hours=8)).isoformat(),
                                       "unpaid_break_minutes": 30, "note": "Forgot to clock in"}, 201)
    assert e["worked_minutes"] == 450 and e["edited_by_employee_id"]
    e = t.patch(f"/staff/time-entries/{e['id']}", {"clock_out_at": (start + timedelta(hours=9)).isoformat()})
    assert e["worked_minutes"] == 510
    t.patch(f"/staff/time-entries/{e['id']}", {"clock_out_at": (start - timedelta(hours=1)).isoformat()}, 400)
    sheet = t.get(f"/staff/timesheets?location_id={loc}&start=2026-12-14&end=2026-12-21")
    row = next(r for r in sheet["rows"] if r["name"] == "Ana")
    assert row["hours"] == 8.5
    edits = t.get("/audit-logs", params={"action": "timeclock.entry_edited"})["items"]
    assert edits and edits[0]["data"]["before"]["clock_out_at"]
    # schedule: overlap refused, publish, the employee sees it on the POS
    tomorrow = datetime.now(UTC) + timedelta(days=1)
    shift = {"employee_id": staff["sam"]["id"], "location_id": loc, "starts_at": tomorrow.isoformat(),
             "ends_at": (tomorrow + timedelta(hours=6)).isoformat(), "position": "Server"}
    s = t.post("/staff/shifts", shift, 201)
    t.post("/staff/shifts", {**shift, "starts_at": (tomorrow + timedelta(hours=2)).isoformat()}, 409)
    assert term.get("/pos/shifts") == []  # not published yet
    t.post("/staff/shifts/publish", {"location_id": loc, "start": (tomorrow - timedelta(hours=1)).isoformat(),
                                     "end": (tomorrow + timedelta(days=1)).isoformat()})
    mine = term.get("/pos/shifts")
    assert [x["id"] for x in mine] == [s["id"]] and term.get("/pos/clock")["next_shift"]["id"] == s["id"]
    term.get("/staff/timesheets?location_id=" + loc, status=403)  # not for servers


def _today_entries(t: Tenant, emp_id: str, hours: float, offset_h: int = 12):
    """A shift today, starting after opening (11:30 by default): business days start at opening, so a shift before
    it would belong to yesterday's business day, and on the first day of a pay period to the previous period."""
    tz = ZoneInfo("America/Toronto")
    day = datetime.now(tz).date()
    start = datetime.combine(day, time(offset_h), tz)
    t.post("/staff/time-entries", {"employee_id": emp_id, "location_id": t.location_id,
                                   "clock_in_at": start.isoformat(),
                                   "clock_out_at": (start + timedelta(hours=hours)).isoformat()}, 201)


def test_tips_per_employee_and_pool(staff):
    t, m, term = staff["t"], staff["m"], staff["term"]
    pay_cash(term, order(term, m), tip=600)  # Sam's table
    term2 = t.terminal(name="Till 2")
    term2.login("2345")
    pay_cash(term2, order(term2, m), tip=300)  # Ana's
    rep = t.get(f"/staff/tips?location_id={t.location_id}")
    by = {r["name"]: r for r in rep["employees"]}
    assert rep["pooling"] is False and rep["total_tips_cents"] == 900
    assert by["Sam"]["tips_payable_cents"] == 600 and by["Ana"]["cash_tips_cents"] == 300
    # pool by hours × role weight (managers excluded)
    _today_entries(t, staff["sam"]["id"], 6)
    _today_entries(t, staff["ana"]["id"], 3)
    _today_entries(t, staff["mia"]["id"], 8)
    settings(t, tip_pooling=True, tip_role_weights={t.roles["Manager"]: 0})
    rep = t.get(f"/staff/tips?location_id={t.location_id}")
    by = {r["name"]: r for r in rep["employees"]}
    assert rep["pooling"] and rep["days"][0]["shared"]
    assert (by["Sam"]["tips_payable_cents"], by["Ana"]["tips_payable_cents"]) == (600, 300)  # 6:3 of 900
    assert by["Mia"]["tips_payable_cents"] == 0 and by["Sam"]["pool_out_cents"] == 600
    perf = {r["name"]: r for r in t.get(f"/staff/performance?location_id={t.location_id}")}
    assert perf["Sam"]["orders"] == 1 and perf["Sam"]["net_sales_cents"] == 800 and perf["Sam"]["tips_cents"] == 600
    assert perf["Sam"]["hours"] == 6.0 and perf["Sam"]["sales_per_hour_cents"] == 133


def test_cash_drawer_blind_count_and_over_short(staff):
    t, m, term = staff["t"], staff["m"], staff["term"]
    assert term.get("/pos/drawer") is None
    settings(t, require_cash_drawer=True)
    o = order(term, m)
    assert pay_cash(term, o, status=409)["error"]["code"] == "drawer_closed"
    d = term.post("/pos/drawer/open", {"opening_float_cents": 20000}, 201)
    assert d["status"] == "open" and d["expected_cents"] is None  # blind
    term.post("/pos/drawer/open", {"opening_float_cents": 20000}, 409)
    r = pay_cash(term, o, tip=100, tendered=2000)  # 9.04 + 1.00 tip kept
    assert r["payment"]["rounding_cents"] == 1  # 10.04 in cash is 10.05 (no pennies)
    kept = r["payment"]["amount_cents"] + 100 + r["payment"]["rounding_cents"]
    term.post("/pos/drawer/cash", {"kind": "pay_in", "amount_cents": 5000, "reason": "Change top-up"})
    err = term.post("/pos/drawer/cash", {"kind": "pay_out", "amount_cents": 2500, "reason": "Milk run"}, 403)
    assert err["error"]["code"] == "approval_required"
    d = term.post("/pos/drawer/cash", {"kind": "pay_out", "amount_cents": 2500, "reason": "Milk run",
                                       "approval": {"pin": "9999"}})
    assert [x["kind"] for x in d["movements"]] == ["cash_sale", "pay_in", "pay_out"] and d["expected_cents"] is None
    # cash refund comes out of the drawer
    term.post(f"/payments/{r['payment']['id']}/refunds", {"client_refund_id": cid(), "amount_cents": 200,
                                                          "reason": "Overcharge", "approval": {"pin": "9999"}}, 201)
    expected = 20000 + kept + 5000 - 2500 - 200
    # blind count by denomination: 5 short
    detail = {"5000": 0, "2000": 1, "1000": 0, "500": 0, "200": 0, "100": 0, "25": 0, "10": 0, "5": 0,
              "rolls": expected - 2000 - 5}
    closed = term.post("/pos/drawer/close", {"count_detail": detail})
    assert closed["status"] == "closed" and closed["expected_cents"] == expected
    assert closed["over_short_cents"] == -5 and closed["totals"]["cash_refund"] == -200
    now = datetime.now(UTC)
    rows = t.get("/cash-drawers/over-short", params={"location_id": t.location_id,
                                                     "start": (now - timedelta(hours=1)).isoformat(),
                                                     "end": (now + timedelta(hours=1)).isoformat()})
    assert rows == [{"employee_id": staff["sam"]["id"], "name": "Sam", "sessions": 1, "over_short_cents": -5}]
    assert t.get(f"/cash-drawers?location_id={t.location_id}")[0]["over_short_cents"] == -5
    # a manager closes a drawer left open on a till
    term.post("/pos/drawer/open", {"opening_float_cents": 10000}, 201)
    sid = t.get(f"/cash-drawers?location_id={t.location_id}&status=open")[0]["id"]
    assert t.post(f"/cash-drawers/{sid}/close", {"counted_cents": 10000})["over_short_cents"] == 0
    # kitchen staff have no drawer access
    t.employee("Kitchen", "5555", first_name="Kim")
    k = t.terminal(name="Kitchen")
    k.login("5555")
    k.get("/pos/drawer", status=403)
