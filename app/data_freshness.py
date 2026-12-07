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
