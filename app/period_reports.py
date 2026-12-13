"""Fixed SQL templates for explicitly supported relative-period questions."""
import re
from app.report_period import comparable_ytd, rolling_days

def relative_intent(question):
    q = question.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    q = " ".join(q.replace("\u200c", " ").strip(" ؟?").split())
    if re.fullmatch(r"(?:مبلغ )?فروش(?: خالص)? امسال نسبت به (?:مدت|دوره) مشابه سال قبل چند درصد رشد داشته است", q):
        return "ytd", None
    match = re.fullmatch(r"(?:مبلغ )?فروش(?: خالص)? (30|90|365) روز گذشته(?: چقدر است)?", q)
    return ("rolling", int(match[1])) if match else None

def label(key):
    s = str(key)
    return s[:4]+"/"+s[4:6]+"/"+s[6:]

def build_period_report(cursor, watermark, intent):
    mode, days = intent
    def amount(p):
        return ("SUM(CASE WHEN d.DateID BETWEEN %d AND %d AND f.Is_Return=0 THEN f.Net_Price "
                "WHEN d.DateID BETWEEN %d AND %d AND f.Is_Return=1 THEN -f.Net_Price ELSE 0 END)"
                % (p["start"], p["end"], p["start"], p["end"]))
    if mode == "ytd":
        periods = comparable_ytd(cursor, watermark)
        a,b = periods["current"], periods["previous"]
        x,y = amount(a), amount(b)
        fields = f"{y} AS Net_Sales_{b['start']//10000}_IRR, {x} AS Net_Sales_{a['start']//10000}_IRR, 100.0 * ({x} - {y}) / NULLIF({y}, 0) AS Growth_Percent"
        start,end = b["start"],a["end"]
        title = f"فروش خالص {label(b['start'])} تا {label(b['end'])} در مقایسه با {label(a['start'])} تا {label(a['end'])}"
        if not periods["equal_days"]:
            title += " (تعداد روزهای دو دوره متفاوت است)"
    elif mode == "rolling":
        from dataclasses import asdict
        a = asdict(rolling_days(cursor, watermark, days))
        periods = {"current": a}
        start,end = a["start"],a["end"]
        fields = amount(a) + " AS Net_Sales_IRR"
        title = f"فروش خالص {days} روز تقویمی: {label(start)} تا {label(end)}"
    else:
        raise ValueError("Unsupported period")
    years = ",".join("'%d'" % y for y in range(start//10000,end//10000+1))
    sql = f"SELECT {fields} FROM sale.Fact_Invoice f JOIN sale.Dim_Date d ON f.Creation_Date_ID=d.MiladiDateKey WHERE f.Invoice_Status IN (2,11) AND d.jyear IN ({years}) AND d.DateID BETWEEN {start} AND {end}"
    return {"sql":sql,"title":title,"chart":"table","clarification":""}, periods
