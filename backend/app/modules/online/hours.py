"""Opening hours and pickup / delivery time slots, in the location's own time zone.

``hours`` maps a weekday ("0" = Monday … "6" = Sunday) to a list of ["HH:MM", "HH:MM"] windows. A window
may end at "24:00"; one that ends before it starts runs past midnight (e.g. ["18:00", "02:00"]).
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

UTC = ZoneInfo("UTC")


def _t(s: str) -> timedelta:
    h, m = s.split(":")
    return timedelta(hours=int(h), minutes=int(m))


def validate_hours(hours: dict) -> dict:
    """Normalise and check an hours object; raises ValueError with a readable message."""
    out: dict[str, list[list[str]]] = {}
    for d in range(7):
        windows = hours.get(str(d)) or []
        clean = []
        for w in windows:
            if not isinstance(w, (list, tuple)) or len(w) != 2:
                raise ValueError("Each opening window is [open, close]")
            a, b = (str(x).strip() for x in w)
            for x in (a, b):
                try:
                    h, m = (int(p) for p in x.split(":"))
                except ValueError:
                    raise ValueError(f"Invalid time {x!r}; use HH:MM") from None
                if not (0 <= h <= 24 and 0 <= m < 60) or (h == 24 and m):
                    raise ValueError(f"Invalid time {x!r}")
            if a == b:
                raise ValueError("An opening window cannot start and end at the same time")
            clean.append([a, b])
        out[str(d)] = sorted(clean)
    return out


def windows_for(hours: dict, day: date, tz: ZoneInfo) -> list[tuple[datetime, datetime]]:
    """Opening windows that start on ``day`` (local), as aware datetimes."""
    out = []
    midnight = datetime.combine(day, time(0), tz)
    for a, b in hours.get(str(day.weekday())) or []:
        start, end = midnight + _t(a), midnight + _t(b)
        if end <= start:
            end += timedelta(days=1)
        # Re-attach the zone so a DST change inside the day lands on the wall-clock time.
        out.append((start.replace(tzinfo=None).replace(tzinfo=tz), end.replace(tzinfo=None).replace(tzinfo=tz)))
    return out


Windows = list[tuple[datetime, datetime]]  # explicit opening windows (truck stops), replacing the weekly hours


def is_open(hours: dict, tz: ZoneInfo, now: datetime, stops: Windows | None = None) -> bool:
    if stops is not None:
        return any(s <= now < e for s, e in stops)
    local = now.astimezone(tz)
    for d in (local.date() - timedelta(days=1), local.date()):
        if any(s <= local < e for s, e in windows_for(hours, d, tz)):
            return True
    return False


def open_until(hours: dict, tz: ZoneInfo, now: datetime, stops: Windows | None = None) -> datetime | None:
    """When the restaurant next closes, or None if it is closed now. Back-to-back windows count as one
    open stretch, so a place open 24 hours, or until "24:00" and again from "00:00", stays open past midnight.
    Looks up to a week ahead (a place open around the clock reports the end of that week)."""
    local = now.astimezone(tz)
    if stops is not None:
        wins = sorted((s.astimezone(tz), e.astimezone(tz)) for s, e in stops)
    else:
        wins = [w for i in range(-1, 8) for w in windows_for(hours, local.date() + timedelta(days=i), tz)]
    end = None
    for s, e in wins:
        if end is None:
            if s <= local < e:
                end = e
        elif s <= end:
            end = max(end, e)
    return end


@dataclass(frozen=True)
class Slots:
    asap: datetime | None  # earliest ready / delivered time if ordering now is possible, else None
    days: list[tuple[date, list[datetime]]]  # scheduled times by local date


def _ceil(dt: datetime, minutes: int) -> datetime:
    step = minutes * 60
    ts = dt.timestamp()
    return datetime.fromtimestamp(-(-ts // step) * step, dt.tzinfo)


def slots(hours: dict, tz: ZoneInfo, now: datetime, *, lead_minutes: int, slot_minutes: int, days_ahead: int,
          closed_until: datetime | None = None, stops: Windows | None = None) -> Slots:
    """Times a customer can choose. A time is offered when it is at least ``lead_minutes`` away (preparation,
    plus delivery travel) and falls within an opening window: food is ready / arrives while the restaurant is
    open, and the kitchen starts it while open too."""
    local_now = now.astimezone(tz)
    earliest = now + timedelta(minutes=lead_minutes)
    if closed_until and closed_until > now:
        earliest = max(earliest, closed_until + timedelta(minutes=lead_minutes))
    asap = None
    if closed_until is None or closed_until <= now:
        # ASAP only while open now and the order would be ready before closing.
        until = open_until(hours, tz, now, stops)
        if until is not None and earliest <= until:
            asap = earliest
    by_day: dict[date, set[datetime]] = {}
    last_day = local_now.date() + timedelta(days=days_ahead)
    if stops is not None:
        wins = [(s.astimezone(tz), e.astimezone(tz)) for s, e in stops]
    else:  # yesterday too: a window may run past midnight
        wins = [w for i in range(-1, days_ahead + 1)
                for w in windows_for(hours, local_now.date() + timedelta(days=i), tz)]
    for s, e in wins:
        t = _ceil(max(s + timedelta(minutes=lead_minutes), earliest.astimezone(tz)), slot_minutes)
        while t <= e:
            if t.date() <= last_day:
                by_day.setdefault(t.date(), set()).add(t.astimezone(UTC))
            t += timedelta(minutes=slot_minutes)
    days = [(d, sorted(ts)) for d, ts in sorted(by_day.items())]
    return Slots(asap=asap, days=days)


def is_offered(s: Slots, when: datetime) -> bool:
    return any(when == t for _, times in s.days for t in times)
