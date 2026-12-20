"""Opening hours near midnight: ASAP ordering must not depend on the time of day the order is placed."""
from datetime import datetime
from zoneinfo import ZoneInfo

from app.modules.online import hours as hrs

TZ = ZoneInfo("America/Toronto")
UTC = ZoneInfo("UTC")
ALL_DAY = {str(d): [["00:00", "24:00"]] for d in range(7)}


def at(y, mo, d, h, mi):
    return datetime(y, mo, d, h, mi, tzinfo=TZ).astimezone(UTC)


def asap(hours, now, lead=45):
    return hrs.slots(hours, TZ, now, lead_minutes=lead, slot_minutes=15, days_ahead=2).asap


def test_open_all_day_takes_asap_orders_just_before_midnight():
    now = at(2026, 12, 19, 23, 37)  # Saturday night; ready time falls on Sunday
    assert asap(ALL_DAY, now) is not None
    assert hrs.open_until(ALL_DAY, TZ, now) is not None


def test_back_to_back_windows_across_midnight_count_as_one():
    hours = {str(d): [] for d in range(7)}
    hours["5"] = [["17:00", "24:00"]]  # Saturday
    hours["6"] = [["00:00", "02:00"]]  # Sunday early hours
    now = at(2026, 12, 19, 23, 40)
    assert hrs.open_until(hours, TZ, now) == datetime(2026, 12, 20, 2, 0, tzinfo=TZ)
    assert asap(hours, now) is not None
    # Too late for the kitchen to finish before 2:00: no ASAP.
    assert asap(hours, at(2026, 12, 20, 1, 30)) is None


def test_closing_at_midnight_still_stops_asap_near_close():
    hours = {str(d): [["11:00", "24:00"]] for d in range(7)}
    hours["6"] = []  # closed Sunday
    assert asap(hours, at(2026, 12, 19, 23, 37)) is None
    assert asap(hours, at(2026, 12, 19, 22, 0)) is not None
    assert hrs.open_until(hours, TZ, at(2026, 12, 20, 9, 0)) is None


def test_overnight_window_from_yesterday():
    hours = {str(d): [["18:00", "02:00"]] for d in range(7)}
    now = at(2026, 12, 20, 0, 30)
    assert hrs.open_until(hours, TZ, now) == datetime(2026, 12, 20, 2, 0, tzinfo=TZ)
    assert asap(hours, now) is not None
