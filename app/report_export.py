"""Export a report snapshot without querying the database."""
import re
from io import BytesIO
from decimal import Decimal, InvalidOperation
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, Field

class ExportReport(BaseModel):
    title: str = Field(max_length=1000)
    columns: list[str] = Field(min_length=1, max_length=50)
    rows: list[dict[str, str | int | float | bool | None]] = Field(max_length=200)
    column_metadata: list[dict] = Field(default_factory=list, max_length=50)
    data_freshness: dict = Field(default_factory=dict)
    currency: str | None = None
    truncated: bool = False
    view_description: str | None = Field(default=None, max_length=1000)
    source_row_count: int | None = Field(default=None, ge=0, le=200)

class LearnedExportReport(ExportReport):
    rows: list[dict[str, str | int | float | bool | None]] = Field(max_length=500)
    source_row_count: int | None = Field(default=None, ge=0, le=500)
    # Context and warnings shown for this particular report/view, not source credentials.
    source_context: str = Field(max_length=4000)


def put(sheet, row, col, value):
    cell = sheet.cell(row, col)
    if isinstance(value, str):
        cell.value = value[:32767]
        cell.data_type = "s"  # Never interpret user-controlled strings as formulas.
    else:
        cell.value = value
    return cell

def make_xlsx(report: ExportReport):
    book = Workbook()
    sheet = book.active
    sheet.title = "گزارش"
    sheet.sheet_view.rightToLeft = True
    sheet.freeze_panes = "A2"
    meta = {m.get("name"): m for m in report.column_metadata}
    labels = {"previous_net_sales_irr":"فروش خالص دوره قبل","current_net_sales_irr":"فروش خالص دوره جاری","product_group":"گروه کالا","hierarch1":"گروه کالا","product_name":"نام کالا","product_code":"کد کالا","product_unit":"واحد کالا","net_sales_irr":"فروش خالص","gross_sales_irr":"فروش ناخالص","returns_irr":"مرجوعی","jmonthn":"ماه","jyear":"سال"}
    for j, name in enumerate(report.columns, 1):
        canonical = re.sub(r'^(net|gross)sales(?=14\d{2}$)', r'\1_sales_', name.lower())
        if canonical == 'growthpercent':
            canonical = 'growth_percent'
        heading = labels.get(canonical, name)
        year = re.fullmatch(r'(net_sales|gross_sales|returns)_(14\d{2})(?:_irr)?', canonical)
        if year and meta.get(name, {}).get('kind') == 'amount':
            heading = labels[year[1] + '_irr'] + ' سال ' + year[2].translate(str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹'))
        if meta.get(name, {}).get('kind') == 'percentage':
            heading = 'درصد رشد (%)' if canonical == 'growth_percent' else heading + ' (%)'
        if meta.get(name, {}).get("unit") == "IRR" or name.lower().endswith("_irr"):
            heading += " (ریال)"
        cell = put(sheet, 1, j, heading)
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="243B58")
        sheet.column_dimensions[get_column_letter(j)].width = 26
    for i, row in enumerate(report.rows, 2):
        for j, name in enumerate(report.columns, 1):
            value = row.get(name)
            if value is not None and meta.get(name, {}).get("kind") in {"amount", "quantity", "percentage"}:
                try:
                    d = Decimal(str(value))
                    if d.is_finite() and len(d.normalize().as_tuple().digits) <= 15 and abs(d) < Decimal("1e100"):
                        value = d
                    else:
                        value = str(value)
                except (InvalidOperation, ValueError):
                    value = str(value)
            cell = put(sheet, i, j, value)
            if isinstance(value, Decimal):
                cell.number_format = "0.00" if meta.get(name, {}).get("kind") == "percentage" else "#,##0" if value == value.to_integral_value() else "#,##0.######"
            if i % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="F1F5F9")
        sheet.row_dimensions[i].height = 21
    sheet.row_dimensions[1].height = 28
    sheet.auto_filter.ref = sheet.dimensions
    info = book.create_sheet("مشخصات")
    info.sheet_view.rightToLeft = True
    entries = [("عنوان", report.title), ("واحد پول", report.currency), ("تعداد ردیف", len(report.rows)), ("محدود شده", report.truncated), ("آخرین فروش", report.data_freshness.get("latest_confirmed_sales_date")), ("قدمت روز", report.data_freshness.get("sales_age_days")), ("ETL", report.data_freshness.get("etl_status")), ("هشدار", report.data_freshness.get("warning"))]
    if report.view_description is not None:
        entries.extend([("تعداد ردیف‌های گزارش اولیه", report.source_row_count), ("فیلتر و مرتب‌سازی نمای خروجی", report.view_description)])
    if isinstance(report, LearnedExportReport):
        entries.append(("منبع و بازه گزارش", report.source_context))
    for i, (k, v) in enumerate(entries, 1):
        put(info, i, 1, k)
        put(info, i, 2, v if isinstance(v, (str, int, float, bool)) or v is None else str(v))
    info.column_dimensions["A"].width = 24
    info.column_dimensions["B"].width = 90
    out = BytesIO()
    book.save(out)
    return out.getvalue()

