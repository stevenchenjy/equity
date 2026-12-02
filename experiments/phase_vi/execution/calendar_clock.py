"""Regular-session clocks and modeled US stock/option settlement dates."""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
UTC = timezone.utc
HOLIDAYS = set(
    """
2024-01-01 2024-01-15 2024-02-19 2024-03-29 2024-05-27 2024-06-19 2024-07-04 2024-09-02 2024-11-28 2024-12-25
2025-01-01 2025-01-09 2025-01-20 2025-02-17 2025-04-18 2025-05-26 2025-06-19 2025-07-04 2025-09-01 2025-11-27 2025-12-25
2026-01-01 2026-01-19 2026-02-16 2026-04-03 2026-05-25 2026-06-19 2026-07-03 2026-09-07 2026-11-26 2026-12-25
2027-01-01 2027-01-18 2027-02-15 2027-03-26 2027-05-31 2027-06-18 2027-07-05 2027-09-06 2027-11-25 2027-12-24
2028-01-17 2028-02-21 2028-04-14 2028-05-29 2028-06-19 2028-07-04 2028-09-04 2028-11-23 2028-12-25
""".split()
)
EARLY = set(
    """
2024-07-03 2024-11-29 2024-12-24 2025-07-03 2025-11-28 2025-12-24 2026-11-27 2026-12-24
2027-11-26 2028-07-03 2028-11-24
""".split()
)


def stamp(x):
    dt = x if isinstance(x, datetime) else datetime.fromisoformat(x)
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("offset-aware clock required")
    return dt.astimezone(UTC)


def session(d):
    if not 2024 <= d.year <= 2028:
        raise ValueError("calendar requires renewed official dates")
    return d.weekday() < 5 and d.isoformat() not in HOLIDAYS


def regular(at, sessions=None):
    local = stamp(at).astimezone(NY)
    d = local.date()
    close = time(13 if d.isoformat() in EARLY else 16)
    if (
        not session(d)
        or (sessions is not None and d.isoformat() not in sessions)
        or not time(9, 30) <= local.time() <= close
    ):
        raise ValueError("outside supplied regular US equity session")
    return d, local.time() == close


def settlement_date(d, option=False):
    n = 1 if option or d >= date(2024, 5, 28) else 2
    while n:
        d += timedelta(days=1)
        nov11 = date(d.year, 11, 11)
        observed = nov11 + timedelta(
            days=1 if nov11.weekday() == 6 else -1 if nov11.weekday() == 5 else 0
        )
        bank_closed = (
            d.month == 10 and d.weekday() == 0 and 8 <= d.day <= 14
        ) or d == observed
        n -= bool(session(d) and not bank_closed)
    return d.isoformat()


def latest_completed(at):
    local = stamp(at).astimezone(NY)
    d = local.date()
    end = time(13 if d.isoformat() in EARLY else 16)
    if session(d) and local.time() >= end:
        return d
    d -= timedelta(days=1)
    while not session(d):
        d -= timedelta(days=1)
    return d
