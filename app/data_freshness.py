"""Global confirmed-sales watermark, not a guarantee of ETL completeness."""
from sqlglot import parse_one, exp

WATERMARK_SQL = """
SELECT MAX(f.Creation_Date_ID)
FROM sale.Fact_Invoice AS f
WHERE f.Invoice_Status IN (2, 11)
"""

def read_watermark(cursor):
    row = cursor.execute(WATERMARK_SQL).fetchone()
    return int(row[0]) if row and row[0] is not None else None

def freshness_metadata(watermark):
    return {
        "latest_confirmed_sales_date_key": watermark,
        "scope": "global_confirmed_sales",
        "completeness_verified": False,
        "warning": "آخرین تاریخ ثبت فروش، تضمین کامل بودن بارگذاری داده‌ها نیست." if watermark else "آخرین تاریخ فروش مشخص نیست."
    }
