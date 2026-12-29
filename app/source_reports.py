"""Small, administrator-only live preview of an approved source metric.

The compiler accepts catalog identifiers and a reviewed, structured definition.
There is no SQL text input, AI, or implicit DWH mapping. One direct reviewed
dimension can be grouped without ever multiplying source rows.
"""
from contextlib import closing
from decimal import Decimal, localcontext, ROUND_HALF_UP
from datetime import date, timedelta
import re
import json
import threading
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator, field_validator

from app.data_sources import SourceConflict, SourceUnavailable, open_sqlserver
from app.source_metrics import MetricStore, MetricEdit, _definition, _type, INT_RANGES, TEXT_TYPES, Ordinal, can_group, related_pairs
from app.source_relationships import _quote, _table

MAX_GROUPS = 100
MAX_CALENDAR_DAYS = 3660
QUERY_TIMEOUT = 15
_PREVIEW_LOCK = threading.Lock()
class PreviewUnavailable(SourceUnavailable):
    """Fixed safe preview error exposed to administrators."""


_METADATA_FIELDS = ("ordinal", "name", "type_schema", "type", "max_length_bytes", "precision",
                    "scale", "nullable", "identity", "computed")


class RelatedGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relation_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    column: Ordinal
    expected_context: str = Field(pattern=r"^[a-f0-9]{64}$")


class DateBounds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: str = Field(max_length=10)
    end: str = Field(max_length=10)

    @field_validator("start","end",mode="before")
    @classmethod
    def normalize_day(cls,v):
        if not isinstance(v,str):
            raise ValueError("Enter date as YYYY/MM/DD")
        v=v.strip().translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩","01234567890123456789"))
        if re.fullmatch(r"[0-9]{8}",v):
            v=v[:4]+"/"+v[4:6]+"/"+v[6:]
        if not re.fullmatch(r"[0-9]{4}[/\-][0-9]{2}[/\-][0-9]{2}",v):
            raise ValueError("Enter date as YYYY/MM/DD")
        return v.replace("-","/")

    @model_validator(mode="after")
    def ordered(self):
        if self.start>self.end:
            raise ValueError("Start date must not exceed end date")
        return self


class CalendarRange(DateBounds, RelatedGroup):
    pass


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: StrictInt = Field(ge=1, le=2**31-1)
    expected_context: str = Field(pattern=r"^[a-f0-9]{64}$")
    group_column: Ordinal | None = None
    group_revision: StrictInt | None = Field(default=None, ge=1, le=2**31-1)

    related_group: RelatedGroup | None = None
    date_range: CalendarRange | None = None
    time_group: Literal["month"] | None = None
    comparison_range: DateBounds | None = None

    @model_validator(mode="after")
    def group_revision_required(self):
        if (self.group_column is None) != (self.group_revision is None):
            raise ValueError("Group column and semantic revision must be supplied together")
        if self.related_group is not None and self.group_column is not None:
            raise ValueError("Choose exactly one grouping source")
        if (self.time_group is not None or self.comparison_range is not None) and self.date_range is None:
            raise ValueError("Select an approved calendar and date range")
        if self.time_group is not None and (self.group_column is not None or self.related_group is not None
                                            or self.comparison_range is not None):
            raise ValueError("Monthly grouping cannot be combined with another grouping or comparison")
        return self


def _parameter(c, value):
    """Use bound values, with explicit SQL type for exact numeric comparisons."""
    typ = _type(c)
    if typ in INT_RANGES:
        # Bind the integer as text even for bigint extrema; SQL casts exactly.
        return f"CAST(? AS {typ})", value
    if typ in {"decimal", "numeric"}:
        precision, scale = int(c["precision"]), int(c["scale"])
        if not 1 <= precision <= 38 or not 0 <= scale <= precision:
            raise SourceConflict("دقت نوع عددی ستون نامعتبر است؛ کاتالوگ را بررسی کنید.")
        return f"CAST(? AS decimal({precision},{scale}))", value
    if typ in TEXT_TYPES:
        # Unicode parameters follow the database/column collation.
        return "?", value
    raise SourceConflict("نوع شرط برای اجرا پشتیبانی نمی‌شود.")


def _dimension_join(src,dst,pairs,c,*,alias="d",day_encoding=None):
    """Each non-null destination key becomes at most one row, even without a UNIQUE constraint.

    A count per key reveals when a relevant fact row matches multiple destination rows.
    No arbitrary MIN result from an ambiguous key is published.
    Exact numeric compatible key types preserve equality across the grouped mapping and join.
    """
    if not related_pairs(src,dst,pairs) or c not in dst["columns"] or c.get("computed"):
        raise SourceConflict("رابطه برای اجرای گزارش پشتیبانی نمی‌شود.")
    keys=[f"t.{_quote(pair['target'])}" for pair in pairs]
    group_col="t."+_quote(c["name"])
    if day_encoding=="gregorian_date":
        group_col=f"CAST({group_col} AS date)"
    elif _type(c)=="bit":
        group_col=f"CAST({group_col} AS tinyint)"
    selected=", ".join(f"{key} AS [k{i}]" for i,key in enumerate(keys))
    match=" AND ".join(f"f.{_quote(pair['source'])}={alias}.[k{i}]" for i,pair in enumerate(pairs))
    nonnull=" AND ".join(f"{key} IS NOT NULL" for key in keys)
    joined=(f" LEFT JOIN (SELECT {selected}, MIN({group_col}) AS [group_value], "
            f"COUNT_BIG(*) AS [key_count] FROM {_table(dst)} AS t WHERE {nonnull}"
            f" GROUP BY {', '.join(keys)}) AS {alias} ON {match}")
    # Separate missing relation from a matched row whose grouping value is itself NULL.
    state=f"CASE WHEN {alias}.[key_count] IS NULL THEN 0 WHEN {alias}.[key_count]>1 THEN 2 ELSE 1 END"
    return joined,state


def _day_parts(value,encoding):
    """Date encodings are explicit; Jalali leap-day existence is calendar-authoritative."""
    try:
        if not re.fullmatch(r"[0-9]{4}/[0-9]{2}/[0-9]{2}",value):
            raise ValueError()
        y,m,d=map(int,value.split("/"))
        if encoding=="jalali_yyyymmdd":
            if not (1<=y<=9999 and 1<=m<=12 and 1<=d<=(31 if m<=6 else 30)):
                raise ValueError()
        else:
            date(y,m,d)
        return y,m,d
    except (TypeError,ValueError):
        raise SourceConflict("تاریخ خارج از قالب یا محدوده تقویم انتخابی است.") from None


def _bounds(spec,encoding):
    for value in (spec.start,spec.end):
        _day_parts(value,encoding)
    if spec.start>spec.end:
        raise SourceConflict("ترتیب بازه تاریخ معتبر نیست.")
    # Cheap pre-limit before touching SQL; the exact length is checked from calendar rows.
    if int(spec.end[:4])-int(spec.start[:4])>10:
        raise SourceConflict("بازه پیش‌نمایش حداکثر ۳۶۶۰ روز است.")
    return [v.replace("/","-") if encoding=="gregorian_date" else v.replace("/","") for v in (spec.start,spec.end)]


def _day_token(encoding):
    return "CONVERT(date, ?, 23)" if encoding=="gregorian_date" else "CAST(? AS bigint)"


def _valid_day_sql(value,encoding):
    if encoding=="gregorian_date":
        return f"{value} IS NOT NULL"
    if encoding=="gregorian_yyyymmdd":
        return f"({value} BETWEEN 10101 AND 99991231 AND TRY_CONVERT(date,RIGHT('00000000'+CONVERT(varchar(20),{value}),8),112) IS NOT NULL)"
    month=f"(({value}/100)%100)"
    day=f"({value}%100)"
    return (f"({value} BETWEEN 10101 AND 99991230 AND {month} BETWEEN 1 AND 12"
            f" AND {day} BETWEEN 1 AND CASE WHEN {month}<=6 THEN 31 ELSE 30 END)")


def _calendar_state(obj,calendar,spec,comparison=None):
    public,dst,c=calendar
    encoding=public["encoding"]
    bounds=_bounds(spec,encoding)
    joined,_=_dimension_join(obj,dst,public["pairs"],c,alias="cal",day_encoding=encoding)
    token=_day_token(encoding)
    bound_columns=f"{token} AS [start_day], {token} AS [end_day]"
    v="cal.[group_value]"
    included=f"{v} BETWEEN bounds.[start_day] AND bounds.[end_day]"
    if comparison is not None:
        bounds.extend(_bounds(comparison,encoding))
        bound_columns+=f", {token} AS [compare_start], {token} AS [compare_end]"
        included+=f" OR {v} BETWEEN bounds.[compare_start] AND bounds.[compare_end]"
    joined+=f" CROSS JOIN (SELECT {bound_columns}) AS bounds"
    # All rows passing the business rules are checked, including outside the selected
    # period: missing/ambiguous dates cannot be silently discarded by a date filter.
    state=(f"CASE WHEN cal.[key_count] IS NULL OR cal.[key_count]>1 OR {v} IS NULL"
           f" OR NOT ({_valid_day_sql(v,encoding)}) THEN 2"
           f" WHEN {included} THEN 1 ELSE 0 END")
    return joined,state,bounds


def _calendar_day(value,encoding):
    if encoding=="gregorian_date":
        if not isinstance(value,date):
            raise PreviewUnavailable("نوع روز تقویم خارج از انتظار است.")
        result=f"{value.year:04d}/{value.month:02d}/{value.day:02d}"
    else:
        if type(value) is not int or not 0<value<=99991231:
            raise PreviewUnavailable("نوع کلید روز تقویم خارج از انتظار است.")
        key=f"{value:08d}"
        result=key[:4]+"/"+key[4:6]+"/"+key[6:]
    return _day_parts(result,encoding)


def _following_day(a,b,encoding):
    if encoding!="jalali_yyyymmdd":
        return date(*b)-date(*a)==timedelta(days=1)
    y,m,d=a
    # For Esfand, the reviewed calendar supplies leap-day existence.
    if d<(31 if m<=6 else 30) and b==(y,m,d+1):
        return True
    if m<12 and d==(31 if m<=6 else 30):
        return b==(y,m+1,1)
    return m==12 and d in (29,30) and b==(y+1,1,1)


def _verify_calendar_range(cursor,calendar,spec,*,months=None):
    public,dst,c=calendar
    encoding=public["encoding"]
    bounds=_bounds(spec,encoding)
    value="t."+_quote(c["name"])
    if encoding=="gregorian_date":
        value=f"CAST({value} AS date)"
    token=_day_token(encoding)
    sql=(f"SELECT TOP ({MAX_CALENDAR_DAYS+1}) {value} FROM {_table(dst)} AS t "
         f"WHERE {value} BETWEEN {token} AND {token} ORDER BY {value} OPTION (MAXDOP 1)")
    rows=cursor.execute(sql,*bounds).fetchmany(MAX_CALENDAR_DAYS+1)
    if len(rows)>MAX_CALENDAR_DAYS:
        raise SourceConflict("بازه پیش‌نمایش حداکثر ۳۶۶۰ روز است.")
    days=[_calendar_day(r[0],encoding) for r in rows]
    if not days or days[0]!=_day_parts(spec.start,encoding) or days[-1]!=_day_parts(spec.end,encoding):
        raise SourceConflict("ابتدا یا انتهای بازه در تقویم تأییدشده موجود نیست.")
    if any(not _following_day(a,b,encoding) for a,b in zip(days,days[1:])):
        raise SourceConflict("تقویم در بازه انتخابی روز تکراری یا فاصله دارد؛ گزارش اجرا نشد.")
    if months is not None:
        for y,m,_ in days:
            key=y*100+m
            months[key]=months.get(key,0)+1
        if len(months)>MAX_GROUPS:
            raise SourceConflict("تعداد ماه‌های بازه بیش از ۱۰۰ است؛ بازه کوتاه‌تری انتخاب کنید.")
    return len(days)


def compile_preview(obj, definition, group=None, *, dimension=None, calendar=None, date_range=None,
                    time_group=None, comparison_range=None):
    """Return one SELECT and parameter list; called only after approval checks."""
    if (time_group or comparison_range is not None) and (calendar is None or date_range is None):
        raise SourceConflict("برای گزارش زمانی، تقویم و بازه تأییدشده لازم است.")
    if time_group and (time_group!="month" or group is not None or dimension is not None or comparison_range is not None):
        raise SourceConflict("تفکیک ماهانه با تفکیک یا مقایسه دیگر قابل ترکیب نیست.")
    # Validate canonical types again before compilation, including old stored definitions.
    p = _definition(MetricEdit(**definition, expected_revision=0), obj)
    cols = {c["ordinal"]: c for c in obj["columns"]}

    def physical(ordinal):
        c = cols[ordinal]
        if c.get("computed"):
            raise SourceConflict("اجرای آزمایشی روی ستون محاسباتی پشتیبانی نمی‌شود: " + c["name"])
        return c

    params = []

    def membership(ordinal, values):
        c = physical(ordinal)
        placeholders = []
        for v in values:
            token, bound = _parameter(c, v)
            placeholders.append(token)
            params.append(bound)
        return "f." + _quote(c["name"]) + " IN (" + ",".join(placeholders) + ")"

    calc = p["calculation"]
    value = None
    if p["value_column"] is not None:
        c = physical(p["value_column"])
        value = "f." + _quote(c["name"])

    def aggregate_set(condition=None):
        # Each period aggregates independently in the same SQL statement and
        # grouping/collation. A row in overlapping periods contributes once to each.
        def masked(expr):
            return f"CASE WHEN {condition} THEN {expr} END" if condition else expr
        count=f"COUNT_BIG({masked('1')})" if condition else "COUNT_BIG(*)"
        nonnull=f"COUNT_BIG({masked(value)})" if value is not None else count
        if calc == "count_rows":
            aggregate=count
        elif calc == "count_distinct":
            aggregate=f"COUNT_BIG(DISTINCT {masked(value)})"
        else:
            typ = _type(c)
            scale = 4 if typ in {"money", "smallmoney"} else int(c["scale"]) if typ in {"decimal", "numeric"} else 0
            if not 0 <= scale <= 38:
                raise SourceConflict("مقیاس مبلغ معتبر نیست.")
            # Widen before negation and SUM, preserving the source fractional digits.
            amount = f"CAST({value} AS decimal(38,{scale}))"
            if calc == "signed_sum":
                sign = p["sign"]
                positive = membership(sign["column"], sign["positive"])
                amount = f"CASE WHEN {positive} THEN {amount} ELSE -{amount} END"
            aggregate=f"SUM({masked(amount)})"
        return aggregate,count,nonnull

    if comparison_range is not None:
        first=aggregate_set("cal.[group_value] BETWEEN bounds.[start_day] AND bounds.[end_day]")
        second=aggregate_set("cal.[group_value] BETWEEN bounds.[compare_start] AND bounds.[compare_end]")
    else:
        first=aggregate_set()
        second=None
    calendar_join,period_state="",None
    if calendar is not None:
        calendar_join,period_state,bounds=_calendar_state(obj,calendar,date_range,comparison_range)
        params.extend(bounds)  # textual SELECT parameters precede JOIN, then WHERE
    conditions = [membership(x["column"], x["values"]) for x in p["conditions"]]
    if p["sign"]:
        sign = p["sign"]
        # Exclude null and unknown direction codes instead of treating them as returns.
        conditions.append(membership(sign["column"], sign["positive"] + sign["negative"]))
    grouping = "f." + _quote(physical(group)["name"]) if group is not None else None
    joined, state = "", None
    if dimension is not None:
        if group is not None:
            raise SourceConflict("فقط یک ستون تفکیک مجاز است.")
        pub,dst,c=dimension
        joined,state=_dimension_join(obj,dst,pub["pairs"],c)
        grouping="d.[group_value]"
    if period_state:
        joined+=calendar_join
        conditions.append("("+period_state+")<>0")
    if time_group=="month":
        # The approved day encoding is the authority for month/year. No name or
        # unapproved auxiliary month column is used, and year is never discarded.
        day="cal.[group_value]"
        month=f"(YEAR({day})*100+MONTH({day}))" if calendar[0]["encoding"]=="gregorian_date" else f"({day}/100)"
        grouping=f"CASE WHEN ({period_state})=1 THEN {month} END"
    selected = ([grouping + " AS [group_value]"] if grouping else []) + [
        expr+" AS ["+alias+"]" for expr,alias in zip(first,("metric_value","matched_rows","non_null_rows"))]
    if second is not None:
        selected += [expr+" AS ["+alias+"]" for expr,alias in zip(second,("compare_value","compare_matched_rows","compare_non_null_rows"))]
    if state:
        selected.append(state + " AS [relationship_state]")
    if period_state:
        selected.append(period_state + " AS [period_state]")
    sql = "SELECT " + (f"TOP ({MAX_GROUPS+1}) " if grouping else "") + ", ".join(selected)
    sql += " FROM " + _table(obj) + " AS f" + joined
    if conditions:
        sql += " WHERE " + " AND ".join(conditions)
    group_keys=[key for key in (grouping,state,period_state) if key]
    if group_keys:
        sql += " GROUP BY "+", ".join(group_keys)
    if grouping:
        sql += f" ORDER BY {grouping}" + (", [relationship_state]" if state else "") + (", [period_state]" if period_state else "")
    sql += " OPTION (MAXDOP 1)"
    return sql, params


def _verify_metadata(cursor, obj):
    """Compare visible column metadata of the exact base table before reading rows."""
    columns = obj["columns"]
    # All columns, including unselected ones, so count_rows also gets a drift check.
    sql = f"""SELECT TOP ({len(columns)+1}) c.column_id,c.name,ts.name,t.name,
        c.max_length,c.precision,c.scale,c.is_nullable,c.is_identity,c.is_computed
        FROM sys.tables o JOIN sys.schemas s ON o.schema_id=s.schema_id
        JOIN sys.columns c ON c.object_id=o.object_id
        JOIN sys.types t ON t.user_type_id=c.user_type_id
        JOIN sys.schemas ts ON ts.schema_id=t.schema_id
        WHERE o.is_ms_shipped=0 AND s.name=? AND o.name=?
        ORDER BY c.column_id"""
    rows = cursor.execute(sql, obj["schema"], obj["name"]).fetchmany(len(columns)+1)
    expected = sorted((tuple(c[field] for field in _METADATA_FIELDS) for c in columns), key=lambda x:x[0])
    if not expected or [tuple(r) for r in rows] != expected:
        raise SourceConflict("ساختار قابل مشاهده جدول با نسخه تأییدشده متفاوت است؛ کاتالوگ را دوباره اسکن و بررسی کنید.")


def _number(value):
    # JSON strings preserve large integers and fixed-point decimals in JavaScript.
    if value is None:
        return None
    if isinstance(value, Decimal) and value.is_finite():
        return format(value, "f")
    if type(value) is int:
        return str(value)
    raise PreviewUnavailable("نوع نتیجه عددی خارج از انتظار است.")


def _group_value(value):
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "1" if value else "0"
    return _number(value)


def _comparison_values(baseline,current):
    """Fixed-point differences; percentage only for a strictly positive baseline."""
    if baseline is None or current is None:
        return None,None
    with localcontext() as ctx:
        # SQL decimal(38,s) and bigint can differ in scale; leave ample exact
        # precision for subtraction, ratios and rounding without default 28-digit loss.
        ctx.prec=100
        base,now=Decimal(baseline),Decimal(current)
        delta=now-base
        growth=((delta/base)*100).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP) if base>0 else None
        return _number(delta),_number(growth)


def _empty_aggregate(calculation):
    return (0 if calculation in {"count_rows","count_distinct"} else None,0,0)


class SourcePreview:
    def __init__(self, sources):
        self.sources = sources
        self.metrics = MetricStore(sources)

    def _checked(self, sid, snap_id, object_no, metric_id, spec):
        with closing(self.metrics._connect()) as db, db:
            db.execute("BEGIN")
            snap, current, obj, sem = self.metrics._context(db, sid, snap_id, object_no)
            row = self.metrics._row(db, snap_id, object_no, metric_id)
            m = self.metrics._public(row, current, obj, sem)
            if not m["usable"] or m["revision"] != spec.expected_revision or m["review_context"] != spec.expected_context:
                raise SourceConflict("شاخص یا وابستگی‌های آن دیگر تأیید معتبر ندارد؛ فهرست را دوباره بارگذاری کنید.")
            group_label = None
            if spec.group_column is not None:
                c = next((c for c in obj["columns"] if c["ordinal"] == spec.group_column), None)
                s = sem.get(spec.group_column)
                if c is None or not can_group(c, s) or s["revision"] != spec.group_revision:
                    raise SourceConflict("ستون تفکیک یا تأیید آن معتبر نیست؛ فهرست را دوباره بارگذاری کنید.")
                group_label = s["label"]
            dimension=None
            if spec.related_group is not None:
                dimension=self.metrics.resolve_related(db,snap_id,object_no,obj,spec.related_group)
                group_label=dimension[0]["title"]
            calendar=None
            if spec.date_range is not None:
                calendar=self.metrics.resolve_calendar(db,snap_id,object_no,obj,spec.date_range)
                _bounds(spec.date_range,calendar[0]["encoding"])
                if spec.comparison_range is not None:
                    _bounds(spec.comparison_range,calendar[0]["encoding"])
                if spec.time_group=="month":
                    group_label="ماه شمسی" if calendar[0]["encoding"]=="jalali_yyyymmdd" else "ماه میلادی"
            source = self.sources._row(db, sid)
            if source["last_test_status"] != "connected":
                raise SourceConflict("ابتدا آزمون اتصال همین نسخه منبع را با موفقیت انجام دهید.")
            # Definitions come from the SQLite record, not from the request.
            return snap, obj, m, json.loads(row["payload_json"]), group_label, dimension, calendar

    def run(self, sid, snap_id, object_no, metric_id, spec, *, allow_untrusted=False):
        if not _PREVIEW_LOCK.acquire(blocking=False):
            raise SourceConflict("یک پیش‌نمایش دیگر در حال اجراست؛ پس از اتمام دوباره تلاش کنید.")
        try:
            snap, obj, metric, p, group_label, dimension, calendar = self._checked(sid, snap_id, object_no, metric_id, spec)
            source, password = self.sources.connection_profile(sid, allow_untrusted=allow_untrusted, require_test=True)
            if source["revision"] != snap["source_revision"]:
                raise SourceConflict("منبع در حین آماده‌سازی تغییر کرد؛ دوباره بررسی کنید.")
            sql, params = compile_preview(obj, p, spec.group_column, dimension=dimension,calendar=calendar,date_range=spec.date_range,
                                          time_group=spec.time_group,comparison_range=spec.comparison_range)
            comparing=spec.comparison_range is not None
            monthly=spec.time_group=="month"
            grouped = spec.group_column is not None or dimension is not None or monthly
            limit = MAX_GROUPS if grouped else (2 if calendar is not None else 1)
            calendar_days=None
            compare_days=None
            months={} if monthly else None
            # Recheck just before the live operation (and discard results if changed during it).
            self._checked(sid, snap_id, object_no, metric_id, spec)
            try:
                with closing(open_sqlserver(source, password)) as conn:
                    conn.timeout = QUERY_TIMEOUT
                    with closing(conn.cursor()) as cursor:
                        _verify_metadata(cursor, obj)
                        if dimension is not None:
                            _verify_metadata(cursor, dimension[1])
                        if calendar is not None:
                            _verify_metadata(cursor,calendar[1])
                            calendar_days=_verify_calendar_range(cursor,calendar,spec.date_range,months=months)
                            if comparing:
                                compare_days=_verify_calendar_range(cursor,calendar,spec.comparison_range)
                        raw = cursor.execute(sql, *params).fetchmany(limit+1)
            except SourceConflict:
                raise
            except Exception:
                # Driver errors can contain credential, SQL or values: never expose/log them.
                raise PreviewUnavailable("اجرای پیش‌نمایش ناموفق بود؛ اتصال، دسترسی خواندن، محدودیت زمان و نوع داده را بررسی کنید.") from None
            self._checked(sid, snap_id, object_no, metric_id, spec)
            if len(raw) > limit:
                raise SourceConflict("تعداد گروه‌ها بیش از ۱۰۰ است؛ پیش‌نمایش ناقص نمایش داده نمی‌شود.")
            if calendar is not None:
                width=(4 if grouped else 3)+(3 if comparing else 0)+(1 if dimension is not None else 0)+1
                if any(len(r)!=width or type(r[-1]) is not int or r[-1] not in (1,2) for r in raw):
                    raise PreviewUnavailable("وضعیت تاریخ گزارش خارج از انتظار است.")
                if any(r[-1]==2 for r in raw):
                    raise SourceConflict("تاریخ بعضی ردیف‌های مشمول نامعتبر، بدون تطبیق یا چندتطبیقی است؛ گزارش بدون حذف پنهانی ردیف متوقف شد.")
                raw=[tuple(r[:-1]) for r in raw]
                if not grouped and not raw:
                    empty=_empty_aggregate(metric["calculation"])
                    raw=[empty+empty if comparing else empty]
            if not grouped and len(raw) != 1:
                raise PreviewUnavailable("نتیجه تجمیع خارج از انتظار است.")
            if dimension is not None:
                if any(len(r)!=(8 if comparing else 5) or type(r[-1]) is not int or r[-1] not in (0,1,2) for r in raw):
                    raise PreviewUnavailable("وضعیت اتصال گروه‌ها خارج از انتظار است.")
                if any(r[-1]==2 for r in raw):
                    raise SourceConflict("برای بعضی ردیف‌های مشمول، بیش از یک کلید مقصد تطبیق دارد؛ گزارش برای جلوگیری از تکرار مبلغ متوقف شد. رابطه و یکتایی کلید مقصد را بررسی کنید.")
            if monthly:
                seen={}
                for r in raw:
                    if type(r[0]) is not int or r[0] not in months or r[0] in seen:
                        raise PreviewUnavailable("ماه خروجی با روزهای بررسی‌شده تقویم سازگار نیست.")
                    seen[r[0]]=r
                # Preserve all months in the verified range, even without activity.
                raw=[seen.get(key,(key,)+_empty_aggregate(metric["calculation"])) for key in sorted(months)]
            rows = []
            for r in raw:
                offset = 1 if grouped else 0
                item={"group": _group_value(r[0]) if grouped else None,
                      "value": _number(r[offset]), "matched_rows": _number(r[offset+1]),
                      "non_null_rows": _number(r[offset+2])}
                if dimension is not None:
                    item["relation_status"]="matched" if r[-1]==1 else "unmatched"
                if monthly:
                    item["group"]=f"{r[0]//100:04d}/{r[0]%100:02d}"
                    item["calendar_days"]=months[r[0]]
                if comparing:
                    item["comparison_value"]=_number(r[offset+3])
                    item["comparison_matched_rows"]=_number(r[offset+4])
                    item["comparison_non_null_rows"]=_number(r[offset+5])
                    item["change"],item["growth_percent"]=_comparison_values(item["value"],item["comparison_value"])
                rows.append(item)
            return {"metric_id":metric_id,"label":metric["label"],"unit":metric["unit"],
                    "calculation":metric["calculation"],"metric_revision":metric["revision"],
                    "source_name":source["name"],"table":obj["schema"]+"."+obj["name"],
                    "catalog_version":snap["version"],"group_label":group_label,
                    "related_table":dimension[0]["table"] if dimension is not None else None,
                    "related_pairs":dimension[0]["pairs"] if dimension is not None else None,
                    "date_range": ({"start":spec.date_range.start,"end":spec.date_range.end,
                        "days":calendar_days,"encoding":calendar[0]["encoding"],"table":calendar[0]["table"],
                        "column_name":calendar[0]["column_name"],"pairs":calendar[0]["pairs"]} if calendar is not None else None),
                    "time_group":spec.time_group,
                    "comparison_range":({"start":spec.comparison_range.start,"end":spec.comparison_range.end,
                         "days":compare_days,"equal_days":compare_days==calendar_days,
                         "overlap":max(spec.date_range.start,spec.comparison_range.start)<=min(spec.date_range.end,spec.comparison_range.end)}
                         if comparing else None),
                    "executed_at":int(time.time()),"local_tls_test":source["trust_server_certificate"],
                    "rows":rows}
        finally:
            _PREVIEW_LOCK.release()
