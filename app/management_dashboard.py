"""Fixed, read-only management dashboard over confirmed DWH sales."""
from collections import defaultdict
from contextlib import closing
from decimal import Decimal, localcontext
from app.report_period import comparable_ytd, _lookup

# Product dimension keys are consolidated before joining sales. Repeated dimension
# rows must never multiply invoice amounts. Conflicting nonempty groups are classified
# separately, while transactions without a dimension match remain in the totals.
DASHBOARD_SQL = """
WITH product_groups AS (
    SELECT Product_ID_BK,
           COUNT(DISTINCT NULLIF(LTRIM(RTRIM(Hierarch1)), N'')) AS group_count,
           MAX(NULLIF(LTRIM(RTRIM(Hierarch1)), N'')) AS group_name
    FROM sale.Dim_Product
    GROUP BY Product_ID_BK
), sales AS (
    SELECT pr.period_number,
           CONVERT(int, d.jmonthN) AS month_number, f.Product_ID,
           SUM(CASE WHEN f.Is_Return=0 THEN ISNULL(f.Net_Price,0) ELSE 0 END) AS gross_sales,
           SUM(CASE WHEN f.Is_Return=1 THEN ISNULL(f.Net_Price,0) ELSE 0 END) AS return_amount,
           COUNT_BIG(*) AS line_count
    FROM sale.Fact_Invoice AS f
    INNER JOIN sale.Dim_Date AS d ON f.Creation_Date_ID=d.MiladiDateKey
    CROSS APPLY (VALUES (CASE WHEN f.Creation_Date_ID BETWEEN ? AND ? THEN 1 ELSE 0 END)) AS pr(period_number)
    WHERE f.Invoice_Status IN (2,11) AND f.Is_Return IN (0,1)
      AND d.jyear IN (?,?)
      AND (f.Creation_Date_ID BETWEEN ? AND ? OR f.Creation_Date_ID BETWEEN ? AND ?)
    GROUP BY pr.period_number, CONVERT(int, d.jmonthN), f.Product_ID
)
SELECT s.period_number, s.month_number,
       CASE WHEN g.group_count > 1 THEN 2 WHEN g.group_count = 1 THEN 1 ELSE 0 END AS group_status,
       CASE WHEN g.group_count = 1 THEN g.group_name ELSE NULL END AS group_name,
       SUM(s.gross_sales) AS gross_sales, SUM(s.return_amount) AS return_amount,
       SUM(s.line_count) AS line_count
FROM sales AS s
LEFT JOIN product_groups AS g ON s.Product_ID=g.Product_ID_BK
GROUP BY s.period_number, s.month_number,
         CASE WHEN g.group_count > 1 THEN 2 WHEN g.group_count = 1 THEN 1 ELSE 0 END,
         CASE WHEN g.group_count = 1 THEN g.group_name ELSE NULL END
"""
MAX_AGGREGATE_ROWS = 12000


class DashboardPeriodError(ValueError):
    """Selected year cannot be resolved safely using the DWH calendar."""


class DashboardDataError(ValueError):
    """Unexpected or excessively large aggregate result."""


def dashboard_periods(cursor, watermark, year=None):
    """Default to the latest available Persian year, not the server's wall clock."""
    try:
        last, _ = _lookup(cursor, "MiladiDateKey", watermark)
        latest_year = last // 10000
        if year is None or year == latest_year:
            return comparable_ytd(cursor, watermark)
        if type(year) is not int or not 1300 <= year < latest_year:
            raise ValueError("Selected year is outside available calendar")
        endings = cursor.execute(
            "SELECT TOP (2) DateID, MiladiDateKey FROM sale.Dim_Date "
            "WHERE DateID IN (?,?) ORDER BY DateID DESC",
            year * 10000 + 1230, year * 10000 + 1229,
        ).fetchall()
        if not endings or (len(endings) == 2 and endings[0][0] == endings[1][0]):
            raise ValueError("Missing or ambiguous year end")
        cutoff = int(endings[0][1])
        if cutoff > watermark:
            raise ValueError("Selected cutoff exceeds latest confirmed sale")
        return comparable_ytd(cursor, cutoff)
    except ValueError as exc:
        raise DashboardPeriodError("سال انتخابی یا دوره مشابه آن در تقویم داده‌ها قابل محاسبه نیست.") from exc


def dashboard_parameters(periods):
    a, b = periods["current"], periods["previous"]
    current = (a["start_miladi"], a["end_miladi"])
    previous = (b["start_miladi"], b["end_miladi"])
    return (*current, str(a["start"] // 10000), str(b["start"] // 10000),
            *current, *previous)


def _amount(value):
    if value is None:
        return Decimal(0)
    d = Decimal(str(value))
    if not d.is_finite():
        raise DashboardDataError("Invalid amount")
    return d


def _empty():
    return [Decimal(0), Decimal(0), 0]


def _add(target, values):
    target[0] += values[0]
    target[1] += values[1]
    target[2] += values[2]


def _str(value):
    return format(value, "f") if value is not None else None


def _percentage(numerator, denominator):
    return _str((100 * numerator / denominator).quantize(Decimal("0.01"))) if denominator > 0 else None


def _metrics(values):
    gross, returns, count = values
    return {
        "gross_sales": _str(gross) if count else None,
        "return_amount": _str(returns) if count else None,
        "net_sales": _str(gross - returns) if count else None,
        "return_rate_percent": _percentage(returns, gross) if count else None,
        "line_count": count,
    }


def _comparison(current, previous):
    a, b = _metrics(current), _metrics(previous)
    new, old = current[0] - current[1], previous[0] - previous[1]
    both = current[2] > 0 and previous[2] > 0
    return {"current": a, "previous": b,
            "change_amount": _str(new - old) if both else None,
            "growth_percent": _percentage(new - old, old) if both else None}


def _series(buckets, months):
    total = [_empty(), _empty()]
    monthly = []
    for month in range(1, months + 1):
        previous, current = buckets.get((0, month), _empty()), buckets.get((1, month), _empty())
        _add(total[0], previous)
        _add(total[1], current)
        monthly.append({"month": month, **_comparison(current, previous)})
    return {**_comparison(total[1], total[0]), "monthly": monthly}


def summarize_dashboard(rows, periods, freshness):
    """All aggregates are decimal strings, never float or arbitrary TOP-N sums."""
    if len(rows) > MAX_AGGREGATE_ROWS:
        raise DashboardDataError("Too many aggregate rows")
    months = (periods["current"]["end"] // 100) % 100
    before_months = (periods["previous"]["end"] // 100) % 100
    totals, groups = defaultdict(_empty), {}
    with localcontext() as ctx:
        ctx.prec = 60
        for period, month, status, name, gross, returns, count in rows:
            if (period not in (0, 1) or not 1 <= month <= (months if period == 1 else before_months)
                    or status not in (0, 1, 2) or not isinstance(count, int) or count <= 0):
                raise DashboardDataError("Unexpected grouped row")
            if status == 1 and (not isinstance(name, str) or not name.strip()):
                raise DashboardDataError("Invalid product group")
            key = (status, name if status == 1 else None)
            group = groups.setdefault(key, defaultdict(_empty))
            values = [_amount(gross), _amount(returns), count]
            _add(totals[(period, month)], values)
            _add(group[(period, month)], values)
        # Stable group IDs are local to this response; no UI filter goes to SQL.
        result = []
        for i, ((status, name), buckets) in enumerate(sorted(groups.items(), key=lambda item: (item[0][0], item[0][1] or ""))):
            display_name = name if status == 1 else "فاقد گروه کالا" if status == 0 else "گروه کالای متعارض"
            result.append({"id": str(i + 1), "name": display_name,
                           "classification": {0: "unclassified", 1: "known", 2: "ambiguous"}[status],
                           **_series(buckets, max(months, before_months))})
        return {"currency": "IRR", "year": periods["current"]["start"] // 10000,
                "periods": periods, "data_freshness": freshness,
                "overview": _series(totals, max(months, before_months)), "groups": result}


def load_dashboard(connection_factory, freshness, year=None):
    """One bounded aggregate query after calendar resolution; no AI or writes."""
    with closing(connection_factory()) as connection:
        connection.timeout = 35
        cursor = connection.cursor()
        cursor.execute("SET LOCK_TIMEOUT 3000")
        periods = dashboard_periods(cursor, freshness["latest_confirmed_sales_date_key"], year)
        rows = cursor.execute(DASHBOARD_SQL, *dashboard_parameters(periods)).fetchmany(MAX_AGGREGATE_ROWS + 1)
        return summarize_dashboard(rows, periods, freshness)
