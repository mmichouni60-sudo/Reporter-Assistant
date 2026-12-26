"""Fixed SQL templates for explicitly supported relative-period questions."""
import re
from app.report_period import comparable_ytd, rolling_days, consecutive_days, explicit_comparison

def relative_intent(question):
    q = question.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    q = " ".join(q.replace("\u200c", " ").strip(" ؟?").split())
    explicit = re.fullmatch(r"(?:مبلغ )?فروش(?: خالص)? از (\d{4}/\d{1,2}/\d{1,2}) تا (\d{4}/\d{1,2}/\d{1,2}) با (?:فروش )?از (\d{4}/\d{1,2}/\d{1,2}) تا (\d{4}/\d{1,2}/\d{1,2})(?: به تفکیک (گروه کالا|کالا))? مقایسه شود", q)
    if explicit:
        bounds = tuple(int(y)*10000 + int(m)*100 + int(d) for y,m,d in (v.split("/") for v in explicit.groups()[:4]))
        return "explicit", bounds, explicit[5]
    consecutive = re.fullmatch(r"(?:مبلغ )?فروش(?: خالص)? (30|90|365) روز اخیر با \1 روز قبل(?: به تفکیک (گروه کالا|کالا))? مقایسه شود", q)
    if consecutive:
        return "consecutive", int(consecutive[1]), consecutive[2]
    ranking = re.fullmatch(r"بیشترین (رشد|افت) فروش (گروه کالا|کالا) نسبت به دوره مشابه سال قبل", q)
    if ranking:
        return "ytd", None, ranking[2], ranking[1]
    grouped = re.fullmatch(r"(?:مبلغ )?فروش(?: خالص)? امسال نسبت به (?:مدت|دوره) مشابه سال قبل به تفکیک (گروه کالا|کالا) (?:چند درصد رشد داشته است|مقایسه شود)", q)
    if grouped:
        return "ytd", None, grouped[1]
    if re.fullmatch(r"(?:مبلغ )?فروش(?: خالص)? امسال نسبت به (?:مدت|دوره) مشابه سال قبل چند درصد رشد داشته است", q):
        return "ytd", None
    match = re.fullmatch(r"(?:مبلغ )?فروش(?: خالص)? (30|90|365) روز گذشته(?: چقدر است)?", q)
    return ("rolling", int(match[1])) if match else None

def label(key):
    s = str(key)
    return s[:4]+"/"+s[4:6]+"/"+s[6:]

def build_period_report(cursor, watermark, intent):
    mode, days = intent[:2]
    dimension = intent[2] if len(intent) >= 3 else None
    ranking = intent[3] if len(intent) == 4 else None
    if mode in ("ytd", "consecutive", "explicit"):
        periods = comparable_ytd(cursor, watermark) if mode == "ytd" else (explicit_comparison(cursor, watermark, days) if mode == "explicit" else consecutive_days(cursor, watermark, days))
    elif mode == "rolling":
        from dataclasses import asdict
        periods = {"current": asdict(rolling_days(cursor, watermark, days))}
    else:
        raise ValueError("Unsupported period")
    return render_period_report(periods, mode, dimension, ranking, days=days), periods


def render_period_report(periods, mode, dimension=None, ranking=None, group=None, days=None):
    """Render previously resolved, validated date ranges; no model-generated SQL."""
    def amount(p):
        return ("SUM(CASE WHEN d.DateID BETWEEN %d AND %d AND f.Is_Return=0 THEN f.Net_Price "
                "WHEN d.DateID BETWEEN %d AND %d AND f.Is_Return=1 THEN -f.Net_Price ELSE 0 END)"
                % (p["start"], p["end"], p["start"], p["end"]))
    if mode in ("ytd", "consecutive", "explicit"):
        a,b = periods["current"], periods["previous"]
        x,y = amount(a), amount(b)
        fields = f"{y} AS Net_Sales_{b['start']//10000}_IRR, {x} AS Net_Sales_{a['start']//10000}_IRR, 100.0 * ({x} - {y}) / NULLIF({y}, 0) AS Growth_Percent"
        if mode in ("consecutive", "explicit"):
            fields = f"{y} AS Previous_Net_Sales_IRR, {x} AS Current_Net_Sales_IRR, 100.0 * ({x} - {y}) / NULLIF({y}, 0) AS Growth_Percent"
        start,end = min(b["start"],a["start"]),max(b["end"],a["end"])
        title = f"فروش خالص {label(b['start'])} تا {label(b['end'])} در مقایسه با {label(a['start'])} تا {label(a['end'])}"
        if not periods["equal_days"]:
            title += " (تعداد روزهای دو دوره متفاوت است)"
        if periods.get("overlap"):
            title += " (بازه‌ها هم‌پوشانی دارند)"
    elif mode in ("rolling", "annual"):
        a = periods["current"]
        start,end = a["start"],a["end"]
        x = amount(a)
        fields = x + " AS Net_Sales_IRR"
        title = (f"فروش خالص ثبت‌شده سال {start//10000}: {label(start)} تا {label(end)}"
                 if mode == "annual" else f"فروش خالص {days or a['days']} روز تقویمی: {label(start)} تا {label(end)}")
    else:
        raise ValueError("Unsupported period")
    years = ",".join("'%d'" % y for y in range(start//10000,end//10000+1))
    sql = f"SELECT {fields} FROM sale.Fact_Invoice f JOIN sale.Dim_Date d ON f.Creation_Date_ID=d.MiladiDateKey WHERE f.Invoice_Status IN (2,11) AND d.jyear IN ({years}) AND d.DateID BETWEEN {start} AND {end}"
    chart = "table"
    if dimension or group:
        sql = sql.replace(" WHERE ", " JOIN sale.Dim_Product p ON f.Product_ID=p.Product_ID_BK WHERE ", 1)
    if group:
        # Escape the literal in addition to the ReportState character allowlist.
        sql += " AND p.Hierarch1 = N'" + group.replace("'", "''") + "'"
        title += " | گروه " + group
    if dimension:
        dimensions = {
            "گروه کالا": ("p.Hierarch1", "p.Hierarch1"),
            "کالا": ("p.Product_Code, p.Product_Name", "p.Company_ID, p.Product_ID, p.Product_Code, p.Product_Name"),
        }
        projection, grouping = dimensions[dimension]
        sql = sql.replace("SELECT ", "SELECT " + projection + ", ", 1)
        # Exclude groups with transactions exclusively outside the compared windows.
        sql += " GROUP BY " + grouping
        if mode in ("ytd", "consecutive", "explicit"):
            sql += " HAVING SUM(CASE WHEN d.DateID BETWEEN %d AND %d THEN 1 WHEN d.DateID BETWEEN %d AND %d THEN 1 ELSE 0 END) > 0" % (a["start"],a["end"],b["start"],b["end"])
        if ranking:
            direction = "DESC" if ranking == "رشد" else "ASC"
            comparison = ">" if ranking == "رشد" else "<"
            sql += f" AND {y} > 0 AND {x} {comparison} {y}"
            sql += f" ORDER BY Growth_Percent {direction}, " + grouping
            title = "بیشترین " + ranking + " درصدی - " + title
        else:
            sql += " ORDER BY " + x + " DESC"
        title += " به تفکیک " + dimension
        chart = "bar" if dimension != "کالا" else "table"
    return {"sql":sql,"title":title,"chart":chart,"clarification":""}
