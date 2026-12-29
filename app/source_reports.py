"""Small, administrator-only live preview of an approved source metric.

The compiler accepts catalog identifiers and a reviewed, structured definition.
There is no SQL text input, AI, or implicit DWH mapping. One direct reviewed
dimension can be grouped without ever multiplying source rows.
"""
from contextlib import closing
from decimal import Decimal
import json
import threading
import time

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from app.data_sources import SourceConflict, SourceUnavailable, open_sqlserver
from app.source_metrics import MetricStore, MetricEdit, _definition, _type, INT_RANGES, TEXT_TYPES, Ordinal, can_group, related_pairs
from app.source_relationships import _quote, _table

MAX_GROUPS = 100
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


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: StrictInt = Field(ge=1, le=2**31-1)
    expected_context: str = Field(pattern=r"^[a-f0-9]{64}$")
    group_column: Ordinal | None = None
    group_revision: StrictInt | None = Field(default=None, ge=1, le=2**31-1)

    related_group: RelatedGroup | None = None

    @model_validator(mode="after")
    def group_revision_required(self):
        if (self.group_column is None) != (self.group_revision is None):
            raise ValueError("Group column and semantic revision must be supplied together")
        if self.related_group is not None and self.group_column is not None:
            raise ValueError("Choose exactly one grouping source")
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


def _dimension_join(src,dst,pairs,c):
    """Each non-null destination key becomes at most one row, even without a UNIQUE constraint.

    A count per key reveals when a relevant fact row matches multiple destination rows.
    No arbitrary MIN result from an ambiguous key is published.
    Exact numeric compatible key types preserve equality across the grouped mapping and join.
    """
    if not related_pairs(src,dst,pairs) or c not in dst["columns"] or c.get("computed"):
        raise SourceConflict("رابطه برای اجرای گزارش پشتیبانی نمی‌شود.")
    keys=[f"t.{_quote(pair['target'])}" for pair in pairs]
    group_col="t."+_quote(c["name"])
    if _type(c)=="bit":
        group_col=f"CAST({group_col} AS tinyint)"
    selected=", ".join(f"{key} AS [k{i}]" for i,key in enumerate(keys))
    match=" AND ".join(f"f.{_quote(pair['source'])}=d.[k{i}]" for i,pair in enumerate(pairs))
    nonnull=" AND ".join(f"{key} IS NOT NULL" for key in keys)
    joined=(f" LEFT JOIN (SELECT {selected}, MIN({group_col}) AS [group_value], "
            f"COUNT_BIG(*) AS [key_count] FROM {_table(dst)} AS t WHERE {nonnull}"
            f" GROUP BY {', '.join(keys)}) AS d ON {match}")
    # Separate missing relation from a matched row whose grouping value is itself NULL.
    state="CASE WHEN d.[key_count] IS NULL THEN 0 WHEN d.[key_count]>1 THEN 2 ELSE 1 END"
    return joined,state


def compile_preview(obj, definition, group=None, *, dimension=None):
    """Return one SELECT and parameter list; called only after approval checks."""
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
    count = "COUNT_BIG(*)"
    value = None
    if p["value_column"] is not None:
        c = physical(p["value_column"])
        value = "f." + _quote(c["name"])
    if calc == "count_rows":
        aggregate = count
    elif calc == "count_distinct":
        aggregate = f"COUNT_BIG(DISTINCT {value})"
    else:
        typ = _type(c)
        scale = 4 if typ in {"money", "smallmoney"} else int(c["scale"]) if typ in {"decimal", "numeric"} else 0
        if not 0 <= scale <= 38:
            raise SourceConflict("مقیاس مبلغ معتبر نیست.")
        # Widen before negation and SUM, avoiding bigint/int/ money overflow;
        # decimal(38,s) preserves the source fractional digits.
        amount = f"CAST({value} AS decimal(38,{scale}))"
        if calc == "signed_sum":
            sign = p["sign"]
            positive = membership(sign["column"], sign["positive"])
            amount = f"CASE WHEN {positive} THEN {amount} ELSE -{amount} END"
        aggregate = f"SUM({amount})"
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
    selected = ([grouping + " AS [group_value]"] if grouping else []) + [
        aggregate + " AS [metric_value]", count + " AS [matched_rows]",
        (f"COUNT_BIG({value})" if value is not None else count) + " AS [non_null_rows]"]
    if state:
        selected.append(state + " AS [relationship_state]")
    sql = "SELECT " + (f"TOP ({MAX_GROUPS+1}) " if grouping else "") + ", ".join(selected)
    sql += " FROM " + _table(obj) + " AS f" + joined
    if conditions:
        sql += " WHERE " + " AND ".join(conditions)
    if grouping:
        sql += f" GROUP BY {grouping}" + (f", {state}" if state else "") + f" ORDER BY {grouping}" + (", [relationship_state]" if state else "")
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
            source = self.sources._row(db, sid)
            if source["last_test_status"] != "connected":
                raise SourceConflict("ابتدا آزمون اتصال همین نسخه منبع را با موفقیت انجام دهید.")
            # Definitions come from the SQLite record, not from the request.
            return snap, obj, m, json.loads(row["payload_json"]), group_label, dimension

    def run(self, sid, snap_id, object_no, metric_id, spec, *, allow_untrusted=False):
        if not _PREVIEW_LOCK.acquire(blocking=False):
            raise SourceConflict("یک پیش‌نمایش دیگر در حال اجراست؛ پس از اتمام دوباره تلاش کنید.")
        try:
            snap, obj, metric, p, group_label, dimension = self._checked(sid, snap_id, object_no, metric_id, spec)
            source, password = self.sources.connection_profile(sid, allow_untrusted=allow_untrusted, require_test=True)
            if source["revision"] != snap["source_revision"]:
                raise SourceConflict("منبع در حین آماده‌سازی تغییر کرد؛ دوباره بررسی کنید.")
            sql, params = compile_preview(obj, p, spec.group_column, dimension=dimension)
            grouped = spec.group_column is not None or dimension is not None
            limit = MAX_GROUPS if grouped else 1
            # Recheck just before the live operation (and discard results if changed during it).
            self._checked(sid, snap_id, object_no, metric_id, spec)
            try:
                with closing(open_sqlserver(source, password)) as conn:
                    conn.timeout = QUERY_TIMEOUT
                    with closing(conn.cursor()) as cursor:
                        _verify_metadata(cursor, obj)
                        if dimension is not None:
                            _verify_metadata(cursor, dimension[1])
                        raw = cursor.execute(sql, *params).fetchmany(limit+1)
            except SourceConflict:
                raise
            except Exception:
                # Driver errors can contain credential, SQL or values: never expose/log them.
                raise PreviewUnavailable("اجرای پیش‌نمایش ناموفق بود؛ اتصال، دسترسی خواندن، محدودیت زمان و نوع داده را بررسی کنید.") from None
            self._checked(sid, snap_id, object_no, metric_id, spec)
            if len(raw) > limit:
                raise SourceConflict("تعداد گروه‌ها بیش از ۱۰۰ است؛ پیش‌نمایش ناقص نمایش داده نمی‌شود.")
            if not grouped and len(raw) != 1:
                raise PreviewUnavailable("نتیجه تجمیع خارج از انتظار است.")
            if dimension is not None:
                if any(len(r)!=5 or type(r[4]) is not int or r[4] not in (0,1,2) for r in raw):
                    raise PreviewUnavailable("وضعیت اتصال گروه‌ها خارج از انتظار است.")
                if any(r[4]==2 for r in raw):
                    raise SourceConflict("برای بعضی ردیف‌های مشمول، بیش از یک کلید مقصد تطبیق دارد؛ گزارش برای جلوگیری از تکرار مبلغ متوقف شد. رابطه و یکتایی کلید مقصد را بررسی کنید.")
            rows = []
            for r in raw:
                offset = 1 if grouped else 0
                item={"group": _group_value(r[0]) if grouped else None,
                      "value": _number(r[offset]), "matched_rows": _number(r[offset+1]),
                      "non_null_rows": _number(r[offset+2])}
                if dimension is not None:
                    item["relation_status"]="matched" if r[4]==1 else "unmatched"
                rows.append(item)
            return {"metric_id":metric_id,"label":metric["label"],"unit":metric["unit"],
                    "calculation":metric["calculation"],"metric_revision":metric["revision"],
                    "source_name":source["name"],"table":obj["schema"]+"."+obj["name"],
                    "catalog_version":snap["version"],"group_label":group_label,
                    "related_table":dimension[0]["table"] if dimension is not None else None,
                    "related_pairs":dimension[0]["pairs"] if dimension is not None else None,
                    "executed_at":int(time.time()),"local_tls_test":source["trust_server_certificate"],
                    "rows":rows}
        finally:
            _PREVIEW_LOCK.release()
