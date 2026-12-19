"""Business days and reporting periods, per location (Phase 7).

A location's business day starts when it opens, so a sale belongs to the business day whose opening precedes it:
with Friday hours of 11:30 AM to midnight, a sale at 12:15 AM on Saturday counts toward Friday, and anything before
Saturday's 11:30 AM opening still does. On a day the location is closed, the day starts at midnight, or when the
previous day's hours end if they run past midnight.

``business_hours`` maps a weekday ("0" = Monday … "6" = Sunday) to ``["HH:MM", "HH:MM"]`` or null (closed). A close
at or before the open runs past midnight; "24:00" is midnight.
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

UTC = ZoneInfo("UTC")
PRESETS = ("today", "yesterday", "this_week", "last_week", "last_7_days", "last_14_days", "last_30_days",
           "this_month", "last_month", "this_quarter", "this_year", "custom")
COMPARISONS = ("previous", "last_year", "custom", "none")


def _minutes(s: str) -> int:
    try:
        h, m = (int(p) for p in str(s).strip().split(":"))
    except ValueError:
        raise ValueError(f"Invalid time {s!r}; use HH:MM") from None
    if not (0 <= h <= 24 and 0 <= m < 60) or (h == 24 and m):
        raise ValueError(f"Invalid time {s!r}")
    return h * 60 + m


def validate_business_hours(hours: dict) -> dict:
    """Normalise a business-hours object; raises ValueError with a readable message."""
    if not isinstance(hours, dict):
        raise ValueError("Business hours must map weekdays 0 to 6 to [open, close] or null")
    out: dict[str, list[str] | None] = {}
    for d in range(7):
        w = hours.get(str(d))
        if w is None:
            out[str(d)] = None
            continue
        if not isinstance(w, (list, tuple)) or len(w) != 2:
            raise ValueError("Each day is [open, close] or null when closed")
        a, b = (str(x).strip() for x in w)
        if _minutes(a) >= 24 * 60:
            raise ValueError("Opening time must be before 24:00")
        _minutes(b)
        if a == b:
            raise ValueError("A day cannot open and close at the same time")
        out[str(d)] = [a, b]
    return out


def _at(day: date, minutes: int, tz: ZoneInfo) -> datetime:
    """Wall-clock time ``minutes`` after local midnight of ``day`` (24:00 = next midnight), DST-aware."""
    extra, minutes = divmod(minutes, 24 * 60)
    return datetime.combine(day + timedelta(days=extra), time(minutes // 60, minutes % 60), tz)


@dataclass(frozen=True)
class Hours:
    hours: dict
    tz: ZoneInfo

    @classmethod
    def of(cls, location) -> "Hours":  # noqa: ANN001  (a Location)
        return cls(location.business_hours or {}, ZoneInfo(location.timezone))

    def window(self, day: date) -> tuple[datetime, datetime] | None:
        """Opening and closing time of ``day``, or None when closed."""
        w = self.hours.get(str(day.weekday()))
        if not w:
            return None
        a, b = _minutes(w[0]), _minutes(w[1])
        if b <= a:
            b += 24 * 60
        return _at(day, a, self.tz), _at(day, b, self.tz)

    def day_start(self, day: date) -> datetime:
        w = self.window(day)
        if w:
            return w[0]
        midnight = _at(day, 0, self.tz)
        prev = self.window(day - timedelta(days=1))
        return max(midnight, prev[1]) if prev else midnight

    def bounds(self, start_day: date, end_day: date) -> tuple[datetime, datetime]:
        """[start, end) in UTC covering business days start_day … end_day inclusive."""
        return (self.day_start(start_day).astimezone(UTC),
                self.day_start(end_day + timedelta(days=1)).astimezone(UTC))

    def day_of(self, ts: datetime) -> date:
        """The business day a moment belongs to."""
        d = ts.astimezone(self.tz).date()
        return d if ts >= self.day_start(d) else d - timedelta(days=1)

    def is_open_day(self, day: date) -> bool:
        return self.window(day) is not None


# ---------- periods ----------
def _month_start(d: date) -> date:
    return d.replace(day=1)


def _add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    last = (date(y + m // 12, m % 12 + 1, 1) - timedelta(days=1)).day
    return date(y, m, min(d.day, last))


def _month_end(d: date) -> date:
    return _add_months(_month_start(d), 1) - timedelta(days=1)


@dataclass(frozen=True)
class Period:
    start: date
    end: date  # inclusive
    kind: str  # "days" (shift by days) or "months" (shift by calendar months)

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1


def period(preset: str, today: date, start: date | None = None, end: date | None = None) -> Period:
    if preset == "today":
        return Period(today, today, "days")
    if preset == "yesterday":
        y = today - timedelta(days=1)
        return Period(y, y, "days")
    if preset == "this_week":
        return Period(today - timedelta(days=today.weekday()), today, "days")
    if preset == "last_week":
        s = today - timedelta(days=today.weekday() + 7)
        return Period(s, s + timedelta(days=6), "days")
    if preset in ("last_7_days", "last_14_days", "last_30_days"):
        n = int(preset.split("_")[1])
        return Period(today - timedelta(days=n - 1), today, "days")
    if preset == "this_month":
        return Period(_month_start(today), today, "months")
    if preset == "last_month":
        s = _add_months(_month_start(today), -1)
        return Period(s, _month_end(s), "months")
    if preset == "this_quarter":
        return Period(date(today.year, 3 * ((today.month - 1) // 3) + 1, 1), today, "months")
    if preset == "this_year":
        return Period(date(today.year, 1, 1), today, "months")
    if preset == "custom":
        if not start or not end:
            raise ValueError("A custom period needs a start and an end date")
        if end < start:
            raise ValueError("The end date is before the start date")
        if (end - start).days > 366:
            raise ValueError("Choose a period of up to a year")
        return Period(start, end, "days")
    raise ValueError(f"Unknown period {preset!r}")


def _shift(p: Period, months: int = 0, days: int = 0) -> Period:
    if months:
        end = _add_months(p.end, months)
        if p.end == _month_end(p.end):  # a whole month stays a whole month
            end = _month_end(end)
        return Period(_add_months(p.start, months), end, p.kind)
    return Period(p.start - timedelta(days=days), p.end - timedelta(days=days), p.kind)


def comparison(p: Period, preset: str, mode: str, start: date | None = None, end: date | None = None) -> Period | None:
    """The period compared with ``p``: the one just before it, the same one a year earlier, or a custom one."""
    if mode == "none":
        return None
    if mode == "custom":
        if not start or not end or end < start:
            raise ValueError("A custom comparison needs a start and an end date")
        return Period(start, end, "days")
    if mode == "last_year":
        # Day-based periods keep the weekdays (52 weeks back); calendar periods go back a calendar year.
        return _shift(p, months=-12) if p.kind == "months" else _shift(p, days=364)
    if mode != "previous":
        raise ValueError(f"Unknown comparison {mode!r}")
    if preset == "this_week":
        return _shift(p, days=7)
    if preset in ("this_month", "last_month"):
        return _shift(p, months=-1)
    if preset == "this_quarter":
        return _shift(p, months=-3)
    if preset == "this_year":
        return _shift(p, months=-12)
    return _shift(p, days=p.days)
