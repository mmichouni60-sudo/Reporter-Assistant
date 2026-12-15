"""Resolve inclusive Persian reporting periods using the verified DWH calendar."""
from dataclasses import dataclass, asdict
from datetime import date, timedelta

@dataclass(frozen=True)
class Period:
    start: int
    end: int
    start_miladi: int
    end_miladi: int
    days: int

def _date(key):
    return date.fromisoformat(str(key)[:4] + "-" + str(key)[4:6] + "-" + str(key)[6:])

def _key(value):
    return int(value.strftime("%Y%m%d"))

def _lookup(cursor, column, value):
    if column not in ("DateID", "MiladiDateKey"):
        raise ValueError("Invalid calendar key")
    rows = cursor.execute(
        "SELECT TOP (2) DateID, MiladiDateKey FROM sale.Dim_Date WHERE " + column + " = ?", value
    ).fetchall()
    if len(rows) != 1:
        raise ValueError("Calendar date missing or ambiguous")
    return int(rows[0][0]), int(rows[0][1])

def _period(cursor, start, end):
    a, b = _lookup(cursor, "DateID", start), _lookup(cursor, "DateID", end)
    days = (_date(b[1]) - _date(a[1])).days + 1
    if days <= 0:
        raise ValueError("Invalid period order")
    return Period(a[0], b[0], a[1], b[1], days)

def comparable_ytd(cursor, watermark):
    """Same Persian calendar date, clamped to Esfand 29 if necessary."""
    end, _ = _lookup(cursor, "MiladiDateKey", watermark)
    year, md = divmod(end, 10000)
    previous_end = (year - 1) * 10000 + md
    clamped = False
    if md == 1230:
        rows = cursor.execute("SELECT TOP (2) DateID FROM sale.Dim_Date WHERE DateID = ?", previous_end).fetchall()
        if not rows:
            previous_end -= 1
            clamped = True
        elif len(rows) != 1:
            raise ValueError("Ambiguous calendar date")
    current = _period(cursor, year * 10000 + 101, end)
    previous = _period(cursor, (year - 1) * 10000 + 101, previous_end)
    return {"current": asdict(current), "previous": asdict(previous),
            "equal_days": current.days == previous.days, "leap_day_clamped": clamped}

def rolling_days(cursor, watermark, days):
    if type(days) is not int or not 1 <= days <= 366:
        raise ValueError("Invalid rolling window")
    end, _ = _lookup(cursor, "MiladiDateKey", watermark)
    start_key = _key(_date(watermark) - timedelta(days=days - 1))
    start, _ = _lookup(cursor, "MiladiDateKey", start_key)
    return _period(cursor, start, end)


def consecutive_days(cursor, watermark, days):
    """Two adjacent inclusive windows of identical calendar length."""
    current = rolling_days(cursor, watermark, days)
    previous_cutoff = _key(_date(current.start_miladi) - timedelta(days=1))
    previous = rolling_days(cursor, previous_cutoff, days)
    return {"current": asdict(current), "previous": asdict(previous),
            "equal_days": current.days == previous.days}


def explicit_comparison(cursor, watermark, bounds):
    """First requested period is the baseline; second is the comparison."""
    if len(bounds) != 4 or any(type(k) is not int for k in bounds):
        raise ValueError("Invalid date bounds")
    previous = _period(cursor, bounds[0], bounds[1])
    current = _period(cursor, bounds[2], bounds[3])
    if max(previous.end_miladi, current.end_miladi) > watermark:
        raise ValueError("Period exceeds latest sales date")
    overlap = max(previous.start_miladi, current.start_miladi) <= min(previous.end_miladi, current.end_miladi)
    return {"previous": asdict(previous), "current": asdict(current),
            "equal_days": previous.days == current.days, "overlap": overlap}
