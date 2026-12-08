"""Global confirmed-sales watermark, not a guarantee of ETL completeness."""
from datetime import date

WATERMARK_SQL = """
SELECT MAX(f.Creation_Date_ID)
FROM sale.Fact_Invoice AS f
WHERE f.Invoice_Status IN (2, 11)
"""

def read_watermark(cursor):
    row = cursor.execute(WATERMARK_SQL).fetchone()
    return int(row[0]) if row and row[0] is not None else None

def freshness_metadata(watermark, *, read_failed=False, today=None):
    sales_date = None
    if watermark is not None:
        try:
            sales_date = date.fromisoformat(str(watermark)[:4] + "-" + str(watermark)[4:6] + "-" + str(watermark)[6:])
        except ValueError:
            pass
    status = "error" if read_failed else "available" if sales_date else "empty" if watermark is None else "invalid"
    warning = {
        "error": "دریافت تاریخ آخرین فروش ناموفق بود.",
        "available": "آخرین تاریخ ثبت فروش، تضمین کامل بودن بارگذاری داده‌ها نیست.",
        "empty": "آخرین تاریخ فروش مشخص نیست.",
        "invalid": "کلید تاریخ آخرین فروش معتبر نیست.",
    }[status]
    return {
        "latest_confirmed_sales_date_key": watermark,
        "scope": "global_confirmed_sales",
        "completeness_verified": False,
        "warning": warning,
        "watermark_status": status,
        "latest_confirmed_sales_date": sales_date.isoformat() if sales_date else None,
        "sales_age_days": ((today or date.today()) - sales_date).days if sales_date else None,
        "last_successful_etl_at": None,
        "etl_status": "unknown",
    }


# Cache is scoped to a connection factory (one configured database).
from threading import Lock
from time import monotonic
import logging
import re

class WatermarkCache:
    def __init__(self, ttl=300, retry=30, clock=monotonic):
        self.ttl = ttl
        self.retry = retry
        self.clock = clock
        self.lock = Lock()
        self.entries = {}

    def get(self, connection_factory):
        with self.lock:
            entry = self.entries.get(connection_factory)
            if entry is not None and self.clock() < entry[0]:
                return freshness_metadata(entry[1], read_failed=entry[2])
            watermark, failed = None, False
            try:
                with connection_factory() as connection:
                    connection.timeout = 5
                    cursor = connection.cursor()
                    cursor.execute("SET LOCK_TIMEOUT 3000")
                    watermark = read_watermark(cursor)
            except Exception as exc:
                failed = True
                state = exc.args[0] if exc.args else None
                logging.getLogger("uvicorn.error").warning(
                    "Sales watermark unavailable: error_type=%s, sqlstate=%s",
                    type(exc).__name__,
                    state if isinstance(state, str) and re.fullmatch(r"[A-Z0-9]{5}", state) else "unknown",
                )
            self.entries[connection_factory] = (
                self.clock() + (self.retry if failed else self.ttl), watermark, failed
            )
            return freshness_metadata(watermark, read_failed=failed)

watermark_cache = WatermarkCache()
