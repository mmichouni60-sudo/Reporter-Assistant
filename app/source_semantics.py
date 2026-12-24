"""Per-catalog semantic dictionary. Metadata-only hints, never executable rules."""
from contextlib import closing
import hashlib
import json
import re
import time
import unicodedata
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, field_validator

from app.data_sources import SourceConflict, SourceNotFound
from app.source_catalog import CatalogStore, _json
from app.source_relationships import Decision

TABLE_ROLES = ("fact", "dimension", "lookup", "bridge", "other")
COLUMN_ROLES = ("identifier", "reference", "date", "date_key", "amount", "quantity",
                "unit", "status", "flag", "category", "description", "percentage", "other")
Role = Literal["fact", "dimension", "lookup", "bridge", "identifier", "reference",
               "date", "date_key", "amount", "quantity", "unit", "status", "flag",
               "category", "description", "percentage", "other"]
NUMERIC = {"tinyint","smallint","int","bigint","decimal","numeric","money","smallmoney","float","real"}
DATES = {"date","datetime","datetime2","smalldatetime","datetimeoffset"}
MAX_PROPOSALS = 10000
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class SemanticEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str = Field(min_length=1,max_length=150)
    role: Role
    description: str = Field(default="",max_length=1000)
    aliases: list[Text] = Field(default_factory=list,max_length=8)
    unit: str = Field(default="",max_length=80)
    grain: str = Field(default="",max_length=300)
    expected_revision: StrictInt = Field(ge=0,le=2**31-1)

    @field_validator("label","description","unit","grain","aliases")
    @classmethod
    def clean_text(cls, value):
        values = value if isinstance(value,list) else [value]
        if any(any(unicodedata.category(c) in {"Cc","Cs"} and c not in "\n\t" for c in v) for v in values):
            raise ValueError("Invalid text")
        if isinstance(value,list) and len({v.casefold() for v in value}) != len(value):
            raise ValueError("Duplicate aliases")
        return value


def _words(name):
    name = re.sub(r"([a-z0-9])([A-Z])",r"\1 \2",name)
    return re.findall(r"[^\W_]+",name.casefold())


def _hint(label,role,reason):
    return {"label":label[:150],"role":role,"description":"","aliases":[],"unit":"","grain":"",
            "reason":reason}


def table_hint(obj):
    words = _words(obj["name"])
    first = words[0] if words else ""
    role = {"fact":"fact","dim":"dimension","dimension":"dimension","lookup":"lookup",
            "lkp":"lookup","bridge":"bridge"}.get(first)
    if not role:
        return None
    return _hint(obj["name"],role,"الگوی نام شیء؛ نقش و دانه‌بندی باید بررسی شود.")


def column_hint(obj,c,approved_references=()):
    words = _words(c["name"])
    joined = "".join(words)
    typ = c["type"].lower() if c.get("type_schema")=="sys" else ""
    keys = [k for k in obj["keys"] if len(k["columns"])==1 and k["columns"][0]["name"]==c["name"]]
    foreign = any(p["source"]==c["name"] for fk in obj["foreign_keys"] for p in fk["columns"])
    labels = {
        "amount":"مبلغ", "netprice":"قیمت یا مبلغ خالص", "effectivenetprice":"مبلغ یا قیمت خالص مؤثر",
        "invoiceqty":"تعداد فاکتور", "productid":"شناسه کالا","productcode":"کد کالا",
        "creationdateid":"کلید تاریخ ایجاد","miladidatekey":"کلید تاریخ میلادی",
        "invoicestatus":"وضعیت فاکتور","isreturn":"نشانگر برگشت","jalali1":"تاریخ شمسی (نمایش)",
        "hierarch1":"سطح اول سلسله‌مراتب",
    }
    label = labels.get(joined,c["name"])
    reason = "الگوی نام ستون و نوع داده؛ معنی، واحد و قواعد محاسبه قطعی نیست."
    role = None
    if "date" in joined and any(joined.endswith(v) for v in ("id","key")):
        role = "date_key"
    elif typ in DATES:
        role = "date";reason = "نوع تاریخ در فراداده؛ تقویم و نقش تجاری نیازمند بررسی است."
    elif c["name"] in approved_references:
        role = "reference";reason = "مبدأ رابطه تأییدشده مدیر پس از آزمون نمونه؛ معنی تجاری باید بررسی شود."
    elif foreign:
        role = "reference";reason = "ستون مبدأ کلید خارجی رسمی؛ معنای تجاری نیازمند بررسی است."
    elif keys or c.get("identity"):
        role = "identifier";reason = "شواهد کلید تک‌ستونی یا Identity؛ معنای تجاری نیازمند بررسی است."
    elif typ=="bit" or (joined.startswith(("is","has")) and words and words[0] in {"is","has"}):
        role = "flag"
    elif any(w in words for w in ("status","state")):
        role = "status"
    elif any(w in words for w in ("unit","uom")) and not any(w in words for w in ("price","cost","fee")):
        role = "unit"
    elif typ in NUMERIC and any(w in words for w in ("percent","percentage","pct","rate")):
        role = "percentage" if any(w in words for w in ("percent","percentage","pct")) else None
    elif typ in NUMERIC and any(w in words for w in ("amount","price","cost","fee","revenue","profit","discount","tax")):
        role = "amount"
    elif typ in NUMERIC and any(w in words for w in ("qty","quantity","count","weight","volume")):
        role = "quantity"
    elif (any(joined.endswith(v) for v in ("id","idbk","idsk","key","code","ref"))):
        role = "identifier"
    elif any(w in words for w in ("category","group","hierarchy","hierarch")) or joined=="hierarch1":
        role = "category"
    elif any(w in words for w in ("name","title","description","label")) or joined=="jalali1":
        role = "description"
    return _hint(label,role,reason) if role else None


def _id(snapshot_id,object_no,ordinal):
    return hashlib.sha256(_json([snapshot_id,object_no,ordinal]).encode()).hexdigest()[:32]


class SemanticStore:
    def __init__(self,sources):
        self.sources=sources
        self.catalog=CatalogStore(sources)

    def _connect(self):
        db=self.catalog._connect()
        try:
            db.execute("""CREATE TABLE IF NOT EXISTS source_semantics(
                id TEXT PRIMARY KEY, snapshot_id TEXT NOT NULL, object_no INTEGER NOT NULL,
                column_ordinal INTEGER NOT NULL CHECK(column_ordinal>=0), payload_json TEXT NOT NULL,
                origin TEXT NOT NULL, decision TEXT NOT NULL DEFAULT 'pending',
                revision INTEGER NOT NULL DEFAULT 1, updated_at INTEGER NOT NULL, decided_at INTEGER,
                UNIQUE(snapshot_id,object_no,column_ordinal),
                FOREIGN KEY(snapshot_id,object_no) REFERENCES source_catalog_objects(snapshot_id,object_no) ON DELETE CASCADE)""")
            return db
        except BaseException:
            db.close();raise

    def _context(self,db,sid,snapshot_id,write=False):
        snap=self.catalog._snapshot(db,sid,snapshot_id)
        source=self.sources._row(db,sid)
        newest=db.execute("SELECT id FROM source_catalog_snapshots WHERE source_id=? ORDER BY version DESC LIMIT 1",(sid,)).fetchone()
        current=bool(source["enabled"] and not snap["stale"] and newest and newest["id"]==snapshot_id)
        if write and not current:
            raise SourceConflict("فقط آخرین نسخه کاتالوگ منبع فعال قابل تغییر است.")
        return snap,current

    @staticmethod
    def _object(db,snapshot_id,object_no):
        row=db.execute("SELECT detail_json FROM source_catalog_objects WHERE snapshot_id=? AND object_no=?",(snapshot_id,object_no)).fetchone()
        if row is None:
            raise SourceNotFound("شیء یافت نشد.")
        return json.loads(row["detail_json"])

    @staticmethod
    def _column(obj,ordinal):
        if ordinal==0:
            return None
        for c in obj["columns"]:
            if c["ordinal"]==ordinal:
                return c
        raise SourceNotFound("ستون در این شیء یافت نشد.")

    @staticmethod
    def _row(db,rid):
        return db.execute("SELECT * FROM source_semantics WHERE id=?",(rid,)).fetchone()

    @staticmethod
    def _public(row):
        if row is None:
            return None
        return {k:row[k] for k in ("id","column_ordinal","origin","decision","revision","updated_at","decided_at")} | json.loads(row["payload_json"])

    def generate(self,sid,snapshot_id):
        # A single local SQLite transaction; no SQL Server connection or AI request.
        # Existing manual entries and all review decisions are never overwritten.
        with closing(self._connect()) as db,db:
            db.execute("BEGIN IMMEDIATE");self._context(db,sid,snapshot_id,write=True)
            existing={r[0] for r in db.execute("SELECT id FROM source_semantics WHERE snapshot_id=?",(snapshot_id,))}
            remaining=max(0,MAX_PROPOSALS-len(existing))
            added=0;truncated=False;now=int(time.time())
            # Use approved sample-checked relationships only as extra role hints.
            # Approval of a relationship is not approval of any semantic entry.
            references={}
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_relationships'").fetchone():
                for rel in db.execute("""SELECT from_object,pairs_json,validation_json FROM source_relationships
                    WHERE snapshot_id=? AND decision='approved'""",(snapshot_id,)):
                    if json.loads(rel["validation_json"] or "{}").get("status")=="sample_passed":
                        references.setdefault(rel["from_object"],set()).update(p["source"] for p in json.loads(rel["pairs_json"]))

            for row in db.execute("SELECT object_no,detail_json FROM source_catalog_objects WHERE snapshot_id=? ORDER BY object_no",(snapshot_id,)):
                obj=json.loads(row["detail_json"]);no=row["object_no"]
                hints=[(0,table_hint(obj))]+[(c["ordinal"],column_hint(obj,c,references.get(no,()))) for c in obj["columns"]]
                for ordinal,hint in hints:
                    rid=_id(snapshot_id,no,ordinal)
                    if hint is None or rid in existing:
                        continue
                    if added>=remaining:
                        truncated=True;break
                    db.execute("""INSERT INTO source_semantics(id,snapshot_id,object_no,column_ordinal,payload_json,origin,updated_at)
                        VALUES(?,?,?,?,?,'suggested',?)""",(rid,snapshot_id,no,ordinal,_json(hint),now))
                    added+=1
                if truncated:
                    break
            return {"added":added,"total":len(existing)+added,"truncated":truncated}

    def object(self,sid,snapshot_id,object_no):
        with closing(self._connect()) as db,db:
            db.execute("BEGIN");snap,current=self._context(db,sid,snapshot_id)
            obj=self._object(db,snapshot_id,object_no)
            entries={r["column_ordinal"]:self._public(r) for r in db.execute(
                "SELECT * FROM source_semantics WHERE snapshot_id=? AND object_no=?",(snapshot_id,object_no))}
            counts={r["decision"]:r["n"] for r in db.execute(
                "SELECT decision,COUNT(*) n FROM source_semantics WHERE snapshot_id=? GROUP BY decision",(snapshot_id,))}
            return {"snapshot":snap,"current":current,"object_no":object_no,
                    "name":obj["schema"]+"."+obj["name"],"kind":obj["kind"],"counts":counts,
                    "table":entries.get(0),"columns":[{"ordinal":c["ordinal"],"name":c["name"],
                    "type":c["type_schema"]+"."+c["type"],"semantic":entries.get(c["ordinal"])} for c in obj["columns"]]}

    def edit(self,sid,snapshot_id,object_no,ordinal,spec):
        with closing(self._connect()) as db,db:
            db.execute("BEGIN IMMEDIATE");self._context(db,sid,snapshot_id,write=True)
            obj=self._object(db,snapshot_id,object_no);c=self._column(obj,ordinal)
            if c is None:
                if spec.role not in TABLE_ROLES or spec.unit:
                    raise SourceConflict("نقش جدول یا واحد نامعتبر است؛ واحد فقط برای ستون است.")
            elif spec.role not in COLUMN_ROLES or spec.grain:
                raise SourceConflict("نقش ستون یا دانه‌بندی نامعتبر است؛ دانه‌بندی فقط برای جدول است.")
            # Descriptive knowledge can document unusual storage, but numeric/date roles
            # must not silently classify text or user-defined types as measures/dates.
            if c is not None and (spec.role in {"amount","quantity","percentage","date"}):
                allowed=DATES if spec.role=="date" else NUMERIC
                if c.get("type_schema")!="sys" or c["type"].lower() not in allowed:
                    raise SourceConflict("نوع فیزیکی ستون با نقش عددی یا تاریخ سازگار نیست.")
            rid=_id(snapshot_id,object_no,ordinal);old=self._row(db,rid)
            if (old["revision"] if old else 0)!=spec.expected_revision:
                raise SourceConflict("دانش تغییر کرده است؛ فهرست را دوباره بارگذاری کنید.")
            payload=spec.model_dump(exclude={"expected_revision"})|{"reason":"تعریف یا اصلاح دستی مدیر"}
            now=int(time.time())
            if old:
                db.execute("""UPDATE source_semantics SET payload_json=?,origin='manual',decision='pending',
                    revision=revision+1,updated_at=?,decided_at=NULL WHERE id=?""",(_json(payload),now,rid))
            else:
                db.execute("""INSERT INTO source_semantics(id,snapshot_id,object_no,column_ordinal,payload_json,origin,updated_at)
                    VALUES(?,?,?,?,?,'manual',?)""",(rid,snapshot_id,object_no,ordinal,_json(payload),now))
            return self._public(self._row(db,rid))

    def decide(self,sid,snapshot_id,object_no,ordinal,spec: Decision):
        with closing(self._connect()) as db,db:
            db.execute("BEGIN IMMEDIATE");self._context(db,sid,snapshot_id,write=True)
            obj=self._object(db,snapshot_id,object_no);self._column(obj,ordinal)
            rid=_id(snapshot_id,object_no,ordinal);old=self._row(db,rid)
            if old is None:
                raise SourceNotFound("تعریف معنایی یافت نشد.")
            if old["revision"]!=spec.expected_revision:
                raise SourceConflict("دانش تغییر کرده است؛ فهرست را دوباره بارگذاری کنید.")
            db.execute("""UPDATE source_semantics SET decision=?,revision=revision+1,decided_at=? WHERE id=?""",
                (spec.decision,int(time.time()) if spec.decision!="pending" else None,rid))
            return self._public(self._row(db,rid))
