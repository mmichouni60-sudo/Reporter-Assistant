"""Reviewed business metric definitions, scoped to one catalog object/version.

No SQL execution, free SQL, operational data or AI in this layer. The separate
preview compiler consumes only current approved definitions and binds literals.
"""
from contextlib import closing
from decimal import Decimal
import json
import hashlib
import re
import time
import unicodedata
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StringConstraints, field_validator, model_validator

from app.data_sources import SourceConflict, SourceNotFound
from app.source_catalog import _json
from app.source_relationships import Decision, compatible
from app.source_semantics import SemanticStore, calendar_encoding

MAX_METRICS = 200
EXACT_NUMERIC = {"tinyint","smallint","int","bigint","decimal","numeric","money","smallmoney"}
INT_RANGES = {"bit":(0,1),"tinyint":(0,255),"smallint":(-32768,32767),
              "int":(-2**31,2**31-1),"bigint":(-2**63,2**63-1)}
TEXT_TYPES = {"char","varchar","nchar","nvarchar"}
FILTER_TYPES = set(INT_RANGES)|{"decimal","numeric"}|TEXT_TYPES
DISTINCT_TYPES = EXACT_NUMERIC|TEXT_TYPES|{"uniqueidentifier"}
FILTER_ROLES = {"identifier","reference","date_key","status","flag","category","unit","description"}
Ordinal = Annotated[StrictInt, Field(ge=1,le=2147483647)]
Value = Annotated[str, StringConstraints(strip_whitespace=True,min_length=1,max_length=100)]


class Condition(BaseModel):
    model_config=ConfigDict(extra="forbid")
    column: Ordinal
    values: list[Value] = Field(min_length=1,max_length=20)


class SignRule(BaseModel):
    model_config=ConfigDict(extra="forbid")
    column: Ordinal
    positive: list[Value] = Field(min_length=1,max_length=20)
    negative: list[Value] = Field(min_length=1,max_length=20)


class MetricEdit(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)
    label: str=Field(min_length=1,max_length=150)
    description: str=Field(default="",max_length=1000)
    aliases: list[Value]=Field(default_factory=list,max_length=8)
    calculation: Literal["sum","signed_sum","count_rows","count_distinct"]
    value_column: Ordinal|None=None
    conditions: list[Condition]=Field(default_factory=list,max_length=4)
    sign: SignRule|None=None
    aggregation_confirmed: StrictBool=False
    expected_revision: StrictInt=Field(ge=0,le=2**31-1)

    @field_validator("label","description","aliases")
    @classmethod
    def clean(cls,v):
        values=v if isinstance(v,list) else [v]
        if any(any(unicodedata.category(c) in {"Cc","Cs"} and c!="\n" for c in value) for value in values):
            raise ValueError("Invalid text")
        return v

    @model_validator(mode="after")
    def shape(self):
        if (self.calculation=="count_rows")!=(self.value_column is None):
            raise ValueError("Invalid metric column")
        if (self.calculation=="signed_sum")!=(self.sign is not None):
            raise ValueError("Invalid sign rule")
        if len({c.column for c in self.conditions})!=len(self.conditions):
            raise ValueError("Duplicate conditions")
        if self.sign and (self.sign.column==self.value_column or any(c.column==self.sign.column for c in self.conditions)):
            raise ValueError("Sign column must be separate")
        if self.calculation not in {"sum","signed_sum"} and self.aggregation_confirmed:
            raise ValueError("Unexpected aggregation confirmation")
        if len({_name(n) for n in [self.label,*self.aliases]})!=len(self.aliases)+1:
            raise ValueError("Duplicate label or alias")
        return self


class MetricDecision(Decision):
    expected_context: str|None=Field(default=None,pattern=r"^[a-f0-9]{64}$")


def _context_hash(deps):
    return hashlib.sha256(_json(deps).encode()).hexdigest()


def _name(value):
    return " ".join(unicodedata.normalize("NFKC",value).casefold().replace("ي","ی").replace("ك","ک").split())


def _type(c):
    return c["type"].lower() if c.get("type_schema")=="sys" else ""


def _group_issues(c,semantic):
    typ=_type(c)
    issues=[]
    if not semantic:
        issues.append("دانش معنایی ستون تعریف نشده است.")
    else:
        if semantic["decision"]!="approved":
            issues.append("دانش معنایی ستون هنوز تأیید مدیر را ندارد.")
        if semantic["role"] not in {"category","status","flag"}:
            issues.append("نقش ستون باید گروه‌بندی، وضعیت یا شرط بله / خیر باشد.")
    if c.get("computed"):
        issues.append("ستون محاسباتی در پیش‌نمایش پشتیبانی نمی‌شود.")
    if typ not in INT_RANGES and not (typ in TEXT_TYPES and 0<c.get("max_length_bytes",0)<=512):
        issues.append("نوع یا طول فیزیکی ستون برای تفکیک پشتیبانی نمی‌شود؛ عدد صحیح/bit یا متن حداکثر ۵۱۲ بایت لازم است.")
    return issues


def can_group(c, semantic):
    """Only explicit reviewed categories/statuses/flags, not identifiers or free text."""
    return not _group_issues(c,semantic)


MAX_RELATED_GROUPS = 200
MAX_DIAGNOSTIC_RELATIONS = 10
MAX_DIAGNOSTIC_COLUMNS = 12
JOIN_KEY_TYPES = (set(INT_RANGES)-{"bit"}) | {"decimal","numeric"}


def related_pairs(src,dst,pairs):
    """Only direct, exact numeric keys; no implicit lossy/collated key matching."""
    if src["kind"]!="table" or dst["kind"]!="table" or not 1<=len(pairs)<=4:
        return False
    sc={c["name"]:c for c in src["columns"]}
    tc={c["name"]:c for c in dst["columns"]}
    if len({p["source"] for p in pairs})!=len(pairs) or len({p["target"] for p in pairs})!=len(pairs):
        return False
    for p in pairs:
        a,b=sc.get(p["source"]),tc.get(p["target"])
        if not a or not b or a.get("computed") or b.get("computed") or _type(a) not in JOIN_KEY_TYPES or _type(b) not in JOIN_KEY_TYPES or not compatible(a,b):
            return False
    return True


def _approved_relations_exist(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_relationships'").fetchone() is not None


def _relation_issues(src,dst,rel,object_no,pairs):
    issues=[]
    if rel is None:
        return ["بین جدول شاخص و جدول مقصد رابطه مستقیم ثبت نشده است."]
    if rel["from_object"]!=object_no or rel["to_object"]==object_no:
        issues.append("جهت رابطه صحیح نیست؛ مبدأ باید جدول شاخص و مقصد باید جدول بُعد باشد.")
    if rel["decision"]!="approved":
        issues.append("رابطه تأیید مدیر را ندارد.")
    if json.loads(rel["validation_json"] or "{}").get("status")!="sample_passed":
        issues.append("آزمون نمونه رابطه موفق و معتبر نیست.")
    # In a reversed relation, inspect the real source and target key types.
    a,b=(src,dst) if rel["from_object"]==object_no else (dst,src)
    if not related_pairs(a,b,pairs):
        issues.append("نوع کلیدهای رابطه برای اجرای گزارش پشتیبانی نمی‌شود؛ کلید عددی دقیق سازگار و غیرمحاسباتی لازم است.")
    return issues


def _table_issues(table):
    if not table:
        return ["دانش معنایی جدول مقصد تعریف نشده است."]
    issues=[]
    if table["decision"]!="approved":
        issues.append("دانش معنایی خود جدول مقصد هنوز تأیید مدیر را ندارد.")
    if table["role"] not in {"dimension","lookup"}:
        issues.append("نقش جدول مقصد باید جدول اطلاعات توصیفی یا جدول مرجع باشد.")
    if not table.get("grain","").strip():
        issues.append("مفهوم هر ردیف (دانه‌بندی) جدول مقصد خالی است.")
    return issues


def _related_column_issues(c,group,target_keys):
    issues=_group_issues(c,group)
    if c["name"] in target_keys:
        issues.append("ستون کلید رابطه است و برای تفکیک مرتبط مجاز نیست.")
    return issues


def _semantic_entries(db,snapshot_id,object_no,semantic):
    return {r["column_ordinal"]:semantic._public(r) for r in db.execute(
        "SELECT * FROM source_semantics WHERE snapshot_id=? AND object_no=?", (snapshot_id,object_no))}


def _related_options(db, snapshot_id, object_no, src, rel, semantic):
    """Return checked relation and grouping options, using only local reviewed records."""
    if rel["from_object"]!=object_no:
        return
    dst=semantic._object(db,snapshot_id,rel["to_object"])
    pairs=json.loads(rel["pairs_json"])
    if _relation_issues(src,dst,rel,object_no,pairs):
        return
    sem=_semantic_entries(db,snapshot_id,rel["to_object"],semantic)
    table=sem.get(0)
    if _table_issues(table):
        return
    target_keys={p["target"] for p in pairs}
    for c in dst["columns"]:
        group=sem.get(c["ordinal"])
        if _related_column_issues(c,group,target_keys):
            continue
        token=_context_hash({"snapshot":snapshot_id,"relation":rel["id"],"revision":rel["revision"],
                             "table":[table["id"],table["revision"]],
                             "group":[group["id"],group["revision"]]})
        yield {"relation_id":rel["id"],"column":c["ordinal"],"expected_context":token,
               "title":group["label"],"aliases":group["aliases"],"table":dst["schema"]+"."+dst["name"],
               "column_name":c["name"],"pairs":pairs},dst,c


def _calendar_options(db,snapshot_id,object_no,src,rel,semantic):
    """Explicit, reviewed day encodings, never inferred from names or a date key."""
    if rel["from_object"]!=object_no:
        return
    dst=semantic._object(db,snapshot_id,rel["to_object"])
    pairs=json.loads(rel["pairs_json"])
    if _relation_issues(src,dst,rel,object_no,pairs):
        return
    sem=_semantic_entries(db,snapshot_id,rel["to_object"],semantic)
    table=sem.get(0)
    if _table_issues(table):
        return
    for c in dst["columns"]:
        day=sem.get(c["ordinal"])
        if not day or day["decision"]!="approved" or c.get("computed"):
            continue
        encoding=calendar_encoding(c,day["role"])
        if not encoding:
            continue
        token=_context_hash({"snapshot":snapshot_id,"relation":rel["id"],"revision":rel["revision"],
                             "table":[table["id"],table["revision"]],
                             "day":[day["id"],day["revision"]],"encoding":encoding})
        yield {"relation_id":rel["id"],"column":c["ordinal"],"expected_context":token,
               "title":day["label"],"table":dst["schema"]+"."+dst["name"],
               "column_name":c["name"],"pairs":pairs,"encoding":encoding},dst,c


def _diagnose_relation(db,snapshot_id,object_no,src,target_no,rel,semantic,column):
    dst=semantic._object(db,snapshot_id,target_no)
    sem=_semantic_entries(db,snapshot_id,target_no,semantic)
    table=sem.get(0)
    pairs=json.loads(rel["pairs_json"]) if rel else []
    direction="outgoing" if rel and rel["from_object"]==object_no else "incoming" if rel else "missing"
    keys={p["target"] if direction=="outgoing" else p["source"] for p in pairs}
    issues=_relation_issues(src,dst,rel,object_no,pairs)+_table_issues(table)
    if dst["kind"]!="table":
        issues.append("مقصد جدول پایه نیست.")
    candidates=[]
    for c in dst["columns"]:
        group=sem.get(c["ordinal"])
        if column:
            if c["name"].casefold()!=column.casefold():
                continue
        elif not (group and group["role"] in {"category","status","flag"}):
            continue
        problems=_related_column_issues(c,group,keys)
        candidates.append({"name":c["name"],"ordinal":c["ordinal"],"type":c["type_schema"]+"."+c["type"],
                           "max_length_bytes":c.get("max_length_bytes"),"semantic_role":group["role"] if group else None,
                           "semantic_decision":group["decision"] if group else None,
                           "issues":problems,"eligible":not issues and not problems})
    candidates.sort(key=lambda c:(not c["eligible"],c["ordinal"]))
    return {"target":dst["schema"]+"."+dst["name"],"target_object_no":target_no,"relation_id":rel["id"] if rel else None,
            "direction":direction,"pairs":pairs,"decision":rel["decision"] if rel else None,
            "validation":json.loads(rel["validation_json"] or "{}").get("status") if rel else None,
            "table_role":table["role"] if table else None,"table_decision":table["decision"] if table else None,
            "grain":table.get("grain","") if table else "",
            "issues":issues,"columns":candidates[:MAX_DIAGNOSTIC_COLUMNS],
            "columns_truncated":len(candidates)>MAX_DIAGNOSTIC_COLUMNS,
            "column_not_found":bool(column and not candidates)}

def _column(columns,ordinal):
    if ordinal not in columns:
        raise SourceConflict("ستون انتخاب‌شده در جدول این نسخه وجود ندارد.")
    return columns[ordinal]


def _canonical(c,value):
    typ=_type(c)
    if typ in INT_RANGES:
        # Use decimal digit strings, not floats or SQL expressions.
        if not re.fullmatch(r"[+-]?[0-9]{1,20}",value):
            raise SourceConflict("مقدار شرط عدد صحیح معتبر نیست: "+c["name"])
        n=int(value);lo,hi=INT_RANGES[typ]
        if not lo<=n<=hi:
            raise SourceConflict("مقدار شرط خارج از دامنه نوع ستون است: "+c["name"])
        return str(n)
    if typ in {"decimal","numeric"}:
        if not re.fullmatch(r"[+-]?[0-9]{1,38}(?:\.[0-9]{1,38})?",value):
            raise SourceConflict("مقدار شرط اعشاری معتبر نیست: "+c["name"])
        d=Decimal(value)
        # Compare actual significant scale without Decimal context rounding.
        canonical=format(d,"f")
        if "." in canonical: canonical=canonical.rstrip("0").rstrip(".")
        if d==0: canonical="0"
        integral,_,fraction=canonical.lstrip("-").partition(".")
        precision,scale=int(c["precision"]),int(c["scale"])
        if len(integral.lstrip("0"))>precision-scale or len(fraction)>scale:
            raise SourceConflict("مقدار شرط خارج از دقت یا مقیاس ستون است: "+c["name"])
        return canonical
    if typ in TEXT_TYPES:
        if any(unicodedata.category(ch) in {"Cc","Cs"} for ch in value):
            raise SourceConflict("مقدار متنی شرط نامعتبر است.")
        # UTF-8 length is conservative for legacy varchar code pages.
        size=len(value.encode("utf-16-le" if typ in {"nchar","nvarchar"} else "utf-8"))
        max_bytes=int(c.get("max_length_bytes",0))
        if max_bytes<=0 or size>max_bytes:
            raise SourceConflict("طول یا نوع ستون متنی شرط پشتیبانی نمی‌شود: "+c["name"])
        return value
    raise SourceConflict("نوع فیزیکی ستون برای شرط دقیق پشتیبانی نمی‌شود: "+c["name"])


def _values(c,values):
    canonical=[_canonical(c,v) for v in values]
    if len(set(canonical))!=len(canonical):
        raise SourceConflict("مقادیر تکراری شرط مجاز نیست: "+c["name"])
    return canonical


def _definition(spec,obj):
    if obj["kind"]!="table":
        raise SourceConflict("در این مرحله فقط جدول پایه برای شاخص مجاز است.")
    columns={c["ordinal"]:c for c in obj["columns"]}
    p=spec.model_dump(exclude={"expected_revision"})
    if spec.value_column is not None:
        c=_column(columns,spec.value_column)
        if spec.calculation=="count_distinct":
            if _type(c) not in DISTINCT_TYPES or (_type(c) in TEXT_TYPES and int(c.get("max_length_bytes",0))<=0):
                raise SourceConflict("نوع ستون برای شمارش متمایز پشتیبانی نمی‌شود.")
        elif _type(c) not in EXACT_NUMERIC:
            raise SourceConflict("جمع فقط برای ستون عددی دقیق پشتیبانی می‌شود؛ اعشاری شناور مجاز نیست.")
    for condition in p["conditions"]:
        c=_column(columns,condition["column"])
        condition["values"]=_values(c,condition["values"])
    if p["sign"]:
        c=_column(columns,p["sign"]["column"])
        if _type(c) not in set(INT_RANGES)|{"decimal","numeric"}:
            raise SourceConflict("شناسه جهت افزایش/کاهش باید عددی دقیق یا bit باشد.")
        p["sign"]["positive"]=_values(c,p["sign"]["positive"])
        p["sign"]["negative"]=_values(c,p["sign"]["negative"])
        if set(p["sign"]["positive"])&set(p["sign"]["negative"]):
            raise SourceConflict("مجموعه مقادیر افزایش و کاهش نباید مشترک باشند.")
    return p


def _check(obj,p,semantics):
    """Check current business dependencies; never infer or silently reuse old approval."""
    issues=[];dependencies={};columns={c["ordinal"]:c for c in obj["columns"]}
    def approved(ordinal,roles):
        s=semantics.get(ordinal)
        field=obj["name"] if ordinal==0 else columns[ordinal]["name"]
        if not s or s["decision"]!="approved":
            issues.append("دانش معنایی تأیید نشده: "+field);return None
        if s["role"] not in roles:
            issues.append("نقش معنایی برای این کاربرد مناسب نیست: "+field);return None
        dependencies[str(ordinal)]={"id":s["id"],"revision":s["revision"]}
        return s
    table=approved(0,{"fact"})
    if table and not table.get("grain","").strip():
        issues.append("مفهوم هر ردیف جدول (دانه‌بندی) باید مشخص باشد.")
    unit="ردیف" if p["calculation"]=="count_rows" else "شناسه متمایز"
    if p["value_column"] is not None:
        if p["calculation"]=="count_distinct":
            approved(p["value_column"],{"identifier","reference"})
        else:
            s=approved(p["value_column"],{"amount","quantity"})
            unit=s.get("unit","") if s else ""
            if s and not unit.strip():
                issues.append("واحد مبلغ یا مقدار در دانش معنایی باید تعیین شود.")
            if not p["aggregation_confirmed"]:
                issues.append("تأیید جمع‌پذیری و یکسان بودن واحد در محدوده شاخص لازم است.")
    for condition in p["conditions"]:
        approved(condition["column"],FILTER_ROLES)
    if p["sign"]:
        approved(p["sign"]["column"],{"flag","status","category","identifier","reference"})
    return issues,dependencies,unit


def _preview(obj,p,semantics):
    columns={c["ordinal"]:c for c in obj["columns"]}
    def label(ordinal):
        s=semantics.get(ordinal)
        return (s["label"]+" ("+columns[ordinal]["name"]+")") if s else columns[ordinal]["name"]
    def codes(values): return "، ".join(values)
    calculation=p["calculation"]
    if calculation=="count_rows":
        formula="تعداد ردیف‌های مشمول"
    elif calculation=="count_distinct":
        formula="تعداد مقادیر غیرتهی متمایز "+label(p["value_column"])
    elif calculation=="sum":
        formula="جمع "+label(p["value_column"])
    else:
        s=p["sign"];v=label(p["value_column"]);flag=label(s["column"])
        formula="جمع "+v+" برای "+flag+" ∈ {"+codes(s["positive"])+"} منهای جمع همان ستون برای "+flag+" ∈ {"+codes(s["negative"])+"}"
    conditions=[label(c["column"])+" ∈ {"+codes(c["values"])+"}" for c in p["conditions"]]
    return {"formula":formula,"filters":conditions,"null_policy":"مقادیر تهی ستون مبلغ/شناسه در جمع یا شمارش متمایز لحاظ نمی‌شوند؛ شرط تهی تطابق ندارد. ردیف با کد جهت خارج از دو گروه حذف می‌شود." if calculation=="signed_sum" else "مقادیر تهی ستون مبلغ/شناسه در جمع یا شمارش متمایز لحاظ نمی‌شوند؛ شرط تهی تطابق ندارد. شمارش ردیف، همه ردیف‌های مشمول را می‌شمارد."}


class MetricStore:
    def __init__(self,sources):
        self.semantic=SemanticStore(sources)

    def _connect(self):
        db=self.semantic._connect()
        try:
            db.execute("""CREATE TABLE IF NOT EXISTS source_metrics(
                id TEXT PRIMARY KEY,snapshot_id TEXT NOT NULL,object_no INTEGER NOT NULL,
                label_key TEXT NOT NULL,payload_json TEXT NOT NULL,
                decision TEXT NOT NULL DEFAULT 'pending',revision INTEGER NOT NULL DEFAULT 1,
                dependencies_json TEXT,updated_at INTEGER NOT NULL,decided_at INTEGER,
                UNIQUE(snapshot_id,label_key),
                FOREIGN KEY(snapshot_id,object_no) REFERENCES source_catalog_objects(snapshot_id,object_no) ON DELETE CASCADE)""")
            return db
        except BaseException:
            db.close();raise

    def _context(self,db,sid,snapshot_id,object_no,write=False):
        snap,current=self.semantic._context(db,sid,snapshot_id,write=write)
        obj=self.semantic._object(db,snapshot_id,object_no)
        sem={r["column_ordinal"]:self.semantic._public(r) for r in db.execute(
            "SELECT * FROM source_semantics WHERE snapshot_id=? AND object_no=?",(snapshot_id,object_no))}
        return snap,current,obj,sem

    @staticmethod
    def _row(db,snapshot_id,object_no,metric_id):
        row=db.execute("SELECT * FROM source_metrics WHERE snapshot_id=? AND object_no=? AND id=?",
                       (snapshot_id,object_no,metric_id)).fetchone()
        if row is None:
            raise SourceNotFound("شاخص در این جدول یافت نشد.")
        return row

    def _public(self,row,current,obj,sem):
        p=json.loads(row["payload_json"])
        issues,deps,unit=_check(obj,p,sem)
        stale=row["decision"]=="approved" and json.loads(row["dependencies_json"] or "{}")!=deps
        ready=bool(current and not issues)
        return {k:row[k] for k in ("id","decision","revision","updated_at","decided_at")}|p|{
            "issues":issues,"ready":ready,"stale_approval":stale,"review_context":_context_hash(deps),
            "usable":bool(ready and row["decision"]=="approved" and not stale),
            "unit":unit,"preview":_preview(obj,p,sem)}

    def _related(self,db,snapshot_id,object_no,obj):
        if not _approved_relations_exist(db):
            return [],False
        options=[]
        for rel in db.execute("""SELECT * FROM source_relationships
                WHERE snapshot_id=? AND from_object=? AND decision='approved'
                ORDER BY to_object,id""",(snapshot_id,object_no)):
            for public,_,_ in _related_options(db,snapshot_id,object_no,obj,rel,self.semantic):
                if len(options)>=MAX_RELATED_GROUPS:
                    return options,True
                options.append(public)
        return options,False

    def _related_diagnostics(self,db,snapshot_id,object_no,obj,current,target,column):
        """Bounded, local-only explanation, including pending and reversed paths."""
        target=(target or "").strip()
        column=(column or "").strip()
        result={"target":target,"column":column,"items":[],"total":0,"truncated":False,"message":""}
        if not current:
            result["message"]="نسخه فعلی و فعال نیست؛ گزینه مرتبط قابل اجرا نیست."
            return result
        target_no=None
        if column and not target:
            result["message"]="برای بررسی نام ستون، ابتدا نام جدول مقصد را وارد کنید."
            return result
        if target:
            matches=db.execute("""SELECT object_no FROM source_catalog_objects WHERE snapshot_id=?
                AND (lower(schema_name||'.'||object_name)=lower(?) OR lower(object_name)=lower(?)) LIMIT 2""",
                (snapshot_id,target,target)).fetchall()
            if len(matches)!=1:
                result["message"]="جدول مقصد در این کاتالوگ یافت نشد." if not matches else "نام جدول مبهم است؛ نام کامل Schema.Table را وارد کنید."
                return result
            target_no=matches[0]["object_no"]
            if target_no==object_no:
                result["message"]="این جدول خود جدول شاخص است؛ ستون‌های همین جدول از فهرست اصلی انتخاب می‌شوند."
                return result
        rels=[]
        if _approved_relations_exist(db):
            where="snapshot_id=? AND (from_object=? OR to_object=?)"
            params=[snapshot_id,object_no,object_no]
            if target_no is not None:
                where+=" AND ((from_object=? AND to_object=?) OR (from_object=? AND to_object=?))"
                params.extend((object_no,target_no,target_no,object_no))
            result["total"]=db.execute("SELECT COUNT(*) FROM source_relationships WHERE "+where,params).fetchone()[0]
            rels=db.execute("SELECT * FROM source_relationships WHERE "+where+
                " ORDER BY CASE decision WHEN 'approved' THEN 0 WHEN 'pending' THEN 1 ELSE 2 END,"
                " CASE WHEN from_object=? THEN 0 ELSE 1 END,score DESC,id LIMIT ?",
                (*params,object_no,MAX_DIAGNOSTIC_RELATIONS)).fetchall()
            result["truncated"]=result["total"]>len(rels)
        if rels:
            for rel in rels:
                other=rel["to_object"] if rel["from_object"]==object_no else rel["from_object"]
                if other==object_no:
                    continue
                result["items"].append(_diagnose_relation(db,snapshot_id,object_no,obj,other,rel,self.semantic,column))
        elif target_no is not None:
            result["items"].append(_diagnose_relation(db,snapshot_id,object_no,obj,target_no,None,self.semantic,column))
        else:
            result["message"]="هیچ رابطه مستقیم ثبت‌شده‌ای برای جدول شاخص وجود ندارد؛ نام جدول مقصد را برای بررسی وارد کنید."
        return result

    def resolve_related(self,db,snapshot_id,object_no,obj,spec):
        if _approved_relations_exist(db):
            rel=db.execute("""SELECT * FROM source_relationships WHERE snapshot_id=? AND id=?
                AND from_object=? AND decision='approved'""",(snapshot_id,spec.relation_id,object_no)).fetchone()
            if rel:
                for public,dst,c in _related_options(db,snapshot_id,object_no,obj,rel,self.semantic):
                    if public["column"]==spec.column and public["expected_context"]==spec.expected_context:
                        return public,dst,c
        raise SourceConflict("رابطه یا دانش معنایی جدول مقصد دیگر معتبر نیست؛ کاتالوگ و تأییدها را بررسی کنید.")

    def _calendars(self,db,snapshot_id,object_no,obj):
        if not _approved_relations_exist(db):
            return [],False
        options=[]
        for rel in db.execute("""SELECT * FROM source_relationships
                WHERE snapshot_id=? AND from_object=? AND decision='approved'
                ORDER BY to_object,id""",(snapshot_id,object_no)):
            for public,_,_ in _calendar_options(db,snapshot_id,object_no,obj,rel,self.semantic):
                if len(options)>=MAX_RELATED_GROUPS:
                    return options,True
                options.append(public)
        return options,False

    def resolve_calendar(self,db,snapshot_id,object_no,obj,spec):
        if _approved_relations_exist(db):
            rel=db.execute("""SELECT * FROM source_relationships WHERE snapshot_id=? AND id=?
                AND from_object=? AND decision='approved'""",(snapshot_id,spec.relation_id,object_no)).fetchone()
            if rel:
                for public,dst,c in _calendar_options(db,snapshot_id,object_no,obj,rel,self.semantic):
                    if public["column"]==spec.column and public["expected_context"]==spec.expected_context:
                        return public,dst,c
        raise SourceConflict("رابطه تقویم یا دانش معنایی روز معتبر نیست؛ فهرست را دوباره بارگذاری کنید.")

    def list(self,sid,snapshot_id,object_no,*,related_target=None,related_column=None):
        with closing(self._connect()) as db,db:
            db.execute("BEGIN")
            snap,current,obj,sem=self._context(db,sid,snapshot_id,object_no)
            rows=db.execute("SELECT * FROM source_metrics WHERE snapshot_id=? AND object_no=? ORDER BY label_key",
                            (snapshot_id,object_no))
            metrics=[self._public(r,current,obj,sem) for r in rows]
            related,clipped=self._related(db,snapshot_id,object_no,obj) if current else ([],False)
            calendars,calendars_clipped=self._calendars(db,snapshot_id,object_no,obj) if current else ([],False)
            diagnostics=self._related_diagnostics(db,snapshot_id,object_no,obj,current,related_target,related_column)
            return {"snapshot":snap,"current":current,"object_no":object_no,"name":obj["schema"]+"."+obj["name"],"kind":obj["kind"],
                    "table":sem.get(0),"calendar_options":calendars,"calendar_options_truncated":calendars_clipped,"related_groups":related,"related_groups_truncated":clipped,"related_diagnostics":diagnostics,"columns":[{"ordinal":c["ordinal"],"name":c["name"],"type":c["type_schema"]+"."+c["type"],
                    "can_sum":_type(c) in EXACT_NUMERIC,"can_distinct":_type(c) in DISTINCT_TYPES and (_type(c) not in TEXT_TYPES or c["max_length_bytes"]>0),
                    "can_filter":_type(c) in FILTER_TYPES and (_type(c) not in TEXT_TYPES or c["max_length_bytes"]>0),
                    "can_sign":_type(c) in set(INT_RANGES)|{"decimal","numeric"},
                    "can_group":can_group(c,sem.get(c["ordinal"])),"semantic":sem.get(c["ordinal"])} for c in obj["columns"]],
                    "metrics":metrics}

    def save(self,sid,snapshot_id,object_no,spec,metric_id=None):
        with closing(self._connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            _,current,obj,sem=self._context(db,sid,snapshot_id,object_no,write=True)
            old=self._row(db,snapshot_id,object_no,metric_id) if metric_id else None
            p=_definition(spec,obj)
            if (old["revision"] if old else 0)!=spec.expected_revision:
                raise SourceConflict("شاخص یا بازبینی تغییر کرده است؛ فهرست را دوباره بارگذاری کنید.")
            names={_name(n) for n in [spec.label,*spec.aliases]}
            for row in db.execute("SELECT id,payload_json FROM source_metrics WHERE snapshot_id=?",(snapshot_id,)):
                if old and row["id"]==old["id"]:
                    continue
                other=json.loads(row["payload_json"])
                if names&{_name(n) for n in [other["label"],*other["aliases"]]}:
                    raise SourceConflict("عنوان یا مترادف با شاخص دیگری در این نسخه مشترک است.")
            now=int(time.time())
            if old:
                db.execute("""UPDATE source_metrics SET label_key=?,payload_json=?,decision='pending',revision=revision+1,
                           dependencies_json=NULL,decided_at=NULL,updated_at=? WHERE id=?""",
                           (_name(spec.label),_json(p),now,metric_id))
            else:
                if db.execute("SELECT COUNT(*) FROM source_metrics WHERE snapshot_id=?",(snapshot_id,)).fetchone()[0]>=MAX_METRICS:
                    raise SourceConflict("سقف شاخص‌های این نسخه تکمیل شده است.")
                metric_id=uuid4().hex
                db.execute("""INSERT INTO source_metrics(id,snapshot_id,object_no,label_key,payload_json,updated_at)
                    VALUES(?,?,?,?,?,?)""",(metric_id,snapshot_id,object_no,_name(spec.label),_json(p),now))
            return self._public(self._row(db,snapshot_id,object_no,metric_id),current,obj,sem)

    def decide(self,sid,snapshot_id,object_no,metric_id,spec: MetricDecision):
        with closing(self._connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            _,current,obj,sem=self._context(db,sid,snapshot_id,object_no,write=True)
            row=self._row(db,snapshot_id,object_no,metric_id)
            if row["revision"]!=spec.expected_revision:
                raise SourceConflict("شاخص تغییر کرده است؛ فهرست را دوباره بارگذاری کنید.")
            deps=None
            if spec.decision=="approved":
                p=json.loads(row["payload_json"])
                issues,dependencies,_=_check(obj,p,sem)
                if issues:
                    raise SourceConflict("آماده تأیید نیست: "+" | ".join(issues))
                if spec.expected_context!=_context_hash(dependencies):
                    raise SourceConflict("دانش معنایی هنگام بررسی تغییر کرده است؛ فهرست را دوباره بارگذاری کنید.")
                deps=_json(dependencies)
            db.execute("""UPDATE source_metrics SET decision=?,revision=revision+1,dependencies_json=?,decided_at=?
                WHERE id=?""",(spec.decision,deps,int(time.time()) if spec.decision!="pending" else None,metric_id))
            return self._public(self._row(db,snapshot_id,object_no,metric_id),current,obj,sem)
