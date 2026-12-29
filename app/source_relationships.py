"""Conservative source-specific relationship proposals and admin review.

Metadata-only generation. An explicit validation action reads at most 200 child
rows into a SQL statement and returns aggregate counts (never key values).
No relation is automatically approved. Live previews separately check the
reviewed relation and its cardinality before publishing a result.
"""
from collections import defaultdict
from contextlib import closing
import hashlib
import json
import re
import threading
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt
from app.data_sources import SourceConflict, SourceNotFound, open_sqlserver
from app.source_catalog import CatalogStore, CatalogReadError, _json

MAX_SUGGESTIONS = 1500
MAX_DECLARED = 5000
MAX_MANUAL = 300
BUCKET_LIMIT = 40
SAMPLE_ROWS = 200
_VALIDATE_LOCK = threading.Lock()
_GENERATE_LOCK = threading.Lock()

Generic = {"id","key","code","ref","number","no"}
Integer = {"tinyint","smallint","int","bigint"}
Comparable = Integer | {"decimal","numeric","char","varchar","nchar","nvarchar","uniqueidentifier","date","datetime","datetime2","smalldatetime"}


class Pair(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(min_length=1,max_length=128)
    target: str = Field(min_length=1,max_length=128)


class ManualRelation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_name: str = Field(min_length=1,max_length=257)
    target_name: str = Field(min_length=1,max_length=257)
    pairs: list[Pair] = Field(min_length=1,max_length=4)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved","rejected","pending"]
    expected_revision: StrictInt = Field(ge=1,le=2**31-1)


def _norm(name):
    return "".join(c for c in name.casefold() if c.isalnum())


def _signature(name):
    # BK/SK are naming hints, not evidence that business and surrogate keys coincide.
    name = _norm(name)
    return name[:-2] if name.endswith(("idbk","idsk","keybk","keysk","codebk","codesk")) else name


def _entity(name):
    words = re.sub(r"([a-z0-9])([A-Z])",r"\1 \2",name)
    parts = re.findall(r"[^\W_]+",words.casefold())
    while parts and parts[0] in {"dim","dimension","tbl","master","lookup","lkp","ref"}:
        parts.pop(0)
    value="".join(parts)
    return value[:-1] if len(value)>4 and value.endswith("s") else value


def _dimension(name):
    return bool(re.match(r"^(?i:dim|dimension|lookup|lkp|master)(?:_|\W|(?=[A-Z]))",name))


def _keylike(sig):
    return any(sig.endswith(s) for s in ("id","key","code","ref","number"))


def compatible(a,b):
    # No conversion/collation manipulation is generated. Reject unsupported and MAX types.
    if a.get("type_schema","sys")!="sys" or b.get("type_schema","sys")!="sys":
        return False
    x,y=a["type"].lower(),b["type"].lower()
    if x not in Comparable or y not in Comparable or -1 in (a.get("max_length_bytes"),b.get("max_length_bytes")):
        return False
    if x in Integer and y in Integer:
        return True
    if x in {"decimal","numeric"} and y in {"decimal","numeric"}:
        return (a.get("precision"),a.get("scale"))==(b.get("precision"),b.get("scale"))
    return x==y


def _qualified(obj):
    return obj["schema"]+"."+obj["name"]


def _make(src,dst,pairs,origin,score,reasons):
    return {"from_object":src,"to_object":dst,"pairs":sorted(pairs,key=lambda p:(p["source"],p["target"])),
            "origin":origin,"score":score,"reasons":reasons}


def _identity(snapshot_id,rel):
    return hashlib.sha256(_json([snapshot_id,rel["from_object"],rel["to_object"],rel["pairs"]]).encode()).hexdigest()[:32]


def discover_relationships(objects):
    """Bounded indexed heuristics. Scores are rule ranks, never probabilities."""
    by_name={(o["schema"],o["name"]):n for n,o in objects.items()}
    declared={}
    buckets=defaultdict(list)
    clipped=False
    for oid,o in objects.items():
        for fk in o["foreign_keys"]:
            tid=by_name.get((fk["target_schema"],fk["target_name"]))
            if tid is None:
                continue
            reasons=["کلید خارجی ثبت‌شده: "+fk["name"]]
            if fk["disabled"]: reasons.append("غیرفعال")
            if fk["not_trusted"]: reasons.append("تأییدنشده توسط SQL")
            r=_make(oid,tid,[{"source":p["source"],"target":p["target"]} for p in fk["columns"]],"declared",100,reasons)
            key=_identity("",r)
            if key in declared:
                declared[key]["reasons"].extend(reasons)
            else:
                declared[key]=r
            if len(declared)>MAX_DECLARED:
                raise SourceConflict("تعداد روابط رسمی از سقف پردازش بیشتر است؛ محدوده Schemaها را کوچک‌تر کنید.")
        if o["kind"]!="table": continue
        singles={k["columns"][0]["name"] for k in o["keys"] if len(k["columns"])==1}
        entity=_entity(o["name"])
        for c in o["columns"]:
            sig=_signature(c["name"])
            unique=c["name"] in singles
            dimension=_dimension(o["name"])
            if not compatible(c,c) or not (unique or (_keylike(sig) and (dimension or sig.startswith(entity)))):
                continue
            if not _keylike(sig) and sig not in Generic: continue
            aliases={}
            if sig not in Generic: aliases[sig]="نام شناسه"
            if sig in Generic and entity: aliases[entity+sig]="نام موجودیت و کلید"
            if entity in {"date","calendar","dimdate"} and sig in {"dateid","datekey","miladidatekey","gregoriandatekey","jalalidatekey","id","key"}:
                aliases["@date"]="الگوی کلید تقویم؛ نوع تقویم باید بررسی شود"
            for alias,reason in aliases.items():
                bucket=buckets[alias]
                # Prioritize actual declared unique constraints and dimension names.
                item=(oid,c,unique,dimension,reason)
                bucket.append(item)
                if len(bucket)>BUCKET_LIMIT:
                    bucket.sort(key=lambda t:(not t[2],not t[3],t[0],t[1]["name"]))
                    bucket.pop()
                    clipped=True
    # Keep only three alternatives per source column, and globally cap proposals.
    import heapq
    proposed=[]
    serial=0
    for oid,o in objects.items():
        if o["kind"]!="table": continue
        source_unique={k["columns"][0]["name"] for k in o["keys"] if len(k["columns"])==1}
        for c in o["columns"]:
            sig=_signature(c["name"])
            # Generic fields such as ID must first carry the source entity name.
            if sig in Generic or not _keylike(sig) or not compatible(c,c): continue
            aliases=[sig]
            if sig.endswith(("dateid","datekey")): aliases.append("@date")
            choices={}
            for alias in aliases:
                for tid,tc,unique,dimension,reason in buckets.get(alias,()):
                    if tid==oid or not compatible(c,tc): continue
                    target=objects[tid]
                    reasons=[reason,"نوع داده سازگار"]
                    score=52 if alias=="@date" else 60
                    if _norm(c["name"])==_norm(tc["name"]): score+=7
                    if unique: score+=15; reasons.append("کلید تک‌ستونی PK/UQ در مقصد")
                    elif dimension: score+=8; reasons.append("نام جدول مقصد شبیه بُعد")
                    if o["schema"]==target["schema"]: score+=4
                    if c["name"] in source_unique: score-=8
                    if _norm(c["name"])!=_signature(c["name"]) or _norm(tc["name"])!=_signature(tc["name"]):
                        reasons.append("پسوند BK/SK؛ هم‌معنایی قطعی نیست")
                    r=_make(oid,tid,[{"source":c["name"],"target":tc["name"]}],"suggested",min(score,96),reasons)
                    key=_identity("",r)
                    if key not in declared and (key not in choices or r["score"]>choices[key]["score"]):
                        choices[key]=r
            if len(choices)>3: clipped=True
            for r in sorted(choices.values(),key=lambda x:(-x["score"],x["to_object"],x["pairs"][0]["target"]))[:3]:
                serial+=1
                item=(r["score"],-serial,r)
                if len(proposed)<MAX_SUGGESTIONS:
                    heapq.heappush(proposed,item)
                else:
                    clipped=True
                    if item[:2]>proposed[0][:2]: heapq.heapreplace(proposed,item)
    result=list(declared.values())+[r for _,_,r in sorted(proposed,reverse=True)]
    return result,clipped


def _quote(name):
    # Identifiers ONLY from resolved snapshot metadata; escape SQL Server delimiters.
    return "["+name.replace("]","]]")+"]"


def _table(obj):
    return _quote(obj["schema"])+"."+_quote(obj["name"])


def validation_sql(src,dst,pairs):
    if src["kind"]!="table" or dst["kind"]!="table":
        raise SourceConflict("اعتبارسنجی زنده فعلاً فقط برای جدول‌های پایه مجاز است.")
    sc={c["name"]:c for c in src["columns"]};tc={c["name"]:c for c in dst["columns"]}
    if not 1<=len(pairs)<=4 or any(p["source"] not in sc or p["target"] not in tc or
        not compatible(sc[p["source"]],tc[p["target"]]) for p in pairs):
        raise SourceConflict("نوع یا تعداد ستون‌های رابطه برای اعتبارسنجی پشتیبانی نمی‌شود.")
    selected=", ".join(f"s.{_quote(p['source'])} AS k{i}" for i,p in enumerate(pairs))
    eligible=" AND ".join(f"a.k{i} IS NOT NULL" for i in range(len(pairs)))
    match=" AND ".join(f"t.{_quote(p['target'])}=a.k{i}" for i,p in enumerate(pairs))
    return f"""WITH sampled AS (SELECT TOP ({SAMPLE_ROWS}) {selected} FROM {_table(src)} AS s)
SELECT COUNT_BIG(*) AS sampled_rows,
 COALESCE(SUM(CASE WHEN {eligible} THEN 1 ELSE 0 END),0) AS non_null_rows,
 COALESCE(SUM(CASE WHEN {eligible} AND h.matches=0 THEN 1 ELSE 0 END),0) AS missing_rows,
 COALESCE(SUM(CASE WHEN {eligible} AND h.matches=1 THEN 1 ELSE 0 END),0) AS matched_once_rows,
 COALESCE(SUM(CASE WHEN {eligible} AND h.matches>=2 THEN 1 ELSE 0 END),0) AS multiple_rows
FROM sampled AS a
OUTER APPLY (SELECT COUNT_BIG(*) AS matches FROM
 (SELECT TOP (2) 1 AS marker FROM {_table(dst)} AS t WHERE {match}) AS hits) AS h
OPTION (MAXDOP 1)"""


def validate_live(source,password,src,dst,pairs):
    sql=validation_sql(src,dst,pairs)
    try:
        with closing(open_sqlserver(source,password)) as conn:
            conn.timeout=15
            row=conn.cursor().execute(sql).fetchone()
            counts=tuple(int(x) for x in row)
        sampled,non_null,missing,once,multiple=counts
        if not (0<=non_null<=sampled<=SAMPLE_ROWS and min(missing,once,multiple)>=0 and missing+once+multiple==non_null):
            raise ValueError("Unexpected validation result")
    except Exception as exc:
        raise CatalogReadError("اعتبارسنجی انجام نشد؛ اتصال، مجوز SQL، سازگاری ستون‌ها یا زمان اجرای کوئری را بررسی کنید.") from exc
    return {"sampled_rows":sampled,"non_null_rows":non_null,"null_rows":sampled-non_null,
            "missing_rows":missing,"matched_once_rows":once,"multiple_rows":multiple,
            "status":"inconclusive" if not non_null else "sample_passed" if once==non_null else "sample_failed"}


class RelationshipStore:
    def __init__(self,sources):
        self.sources=sources
        self.catalog=CatalogStore(sources)

    def _connect(self):
        db=self.catalog._connect()
        try:
            db.execute("""CREATE TABLE IF NOT EXISTS source_relationships(
                id TEXT PRIMARY KEY, snapshot_id TEXT NOT NULL REFERENCES source_catalog_snapshots(id) ON DELETE CASCADE,
                from_object INTEGER NOT NULL, to_object INTEGER NOT NULL, origin TEXT NOT NULL,
                score INTEGER, reasons_json TEXT NOT NULL, pairs_json TEXT NOT NULL,
                decision TEXT NOT NULL DEFAULT 'pending', revision INTEGER NOT NULL DEFAULT 1,
                validation_json TEXT, validated_at INTEGER, decided_at INTEGER,
                FOREIGN KEY(snapshot_id,from_object) REFERENCES source_catalog_objects(snapshot_id,object_no) ON DELETE CASCADE,
                FOREIGN KEY(snapshot_id,to_object) REFERENCES source_catalog_objects(snapshot_id,object_no) ON DELETE CASCADE)""")
            db.execute("""CREATE INDEX IF NOT EXISTS ix_relationships_snapshot ON source_relationships(snapshot_id,origin,decision,score)""")
            db.execute("""CREATE TABLE IF NOT EXISTS source_relationship_runs(
                snapshot_id TEXT PRIMARY KEY REFERENCES source_catalog_snapshots(id) ON DELETE CASCADE,
                generated_at INTEGER NOT NULL, truncated INTEGER NOT NULL)""")
            return db
        except BaseException:
            db.close();raise

    def _context(self,db,sid,snapshot_id,*,write=False):
        snap=self.catalog._snapshot(db,sid,snapshot_id)
        source=self.sources._row(db,sid)
        newest=db.execute("SELECT id FROM source_catalog_snapshots WHERE source_id=? ORDER BY version DESC LIMIT 1",(sid,)).fetchone()
        current=(not snap["stale"] and bool(source["enabled"]) and newest and newest["id"]==snapshot_id)
        if write and not current:
            raise SourceConflict("فقط آخرین نسخه کاتالوگِ منبع فعال قابل بررسی و تغییر است.")
        return snap,bool(current)

    @staticmethod
    def _objects(db,snapshot_id):
        return {r["object_no"]:json.loads(r["detail_json"]) for r in db.execute(
            "SELECT object_no,detail_json FROM source_catalog_objects WHERE snapshot_id=? ORDER BY object_no",(snapshot_id,))}

    @staticmethod
    def _object(db,snapshot_id,oid):
        row=db.execute("SELECT detail_json FROM source_catalog_objects WHERE snapshot_id=? AND object_no=?",(snapshot_id,oid)).fetchone()
        if row is None: raise SourceNotFound("شیء در کاتالوگ یافت نشد.")
        return json.loads(row["detail_json"])

    @staticmethod
    def _row(db,snapshot_id,rid):
        row=db.execute("SELECT * FROM source_relationships WHERE snapshot_id=? AND id=?",(snapshot_id,rid)).fetchone()
        if row is None: raise SourceNotFound("رابطه در این کاتالوگ یافت نشد.")
        return row

    @staticmethod
    def _insert(db,snapshot_id,rel):
        rid=_identity(snapshot_id,rel)
        db.execute("""INSERT OR IGNORE INTO source_relationships(
             id,snapshot_id,from_object,to_object,origin,score,reasons_json,pairs_json)
             VALUES(?,?,?,?,?,?,?,?)""",(rid,snapshot_id,rel["from_object"],rel["to_object"],rel["origin"],
             rel["score"],_json(rel["reasons"]),_json(rel["pairs"])))
        return rid

    def generate(self,sid,snapshot_id):
        if not _GENERATE_LOCK.acquire(blocking=False):
            raise SourceConflict("تولید دیگری در حال اجراست؛ دوباره تلاش کنید.")
        try:
            with closing(self._connect()) as db,db:
                db.execute("BEGIN")
                self._context(db,sid,snapshot_id,write=True)
                objects=self._objects(db,snapshot_id)
            relations,truncated=discover_relationships(objects)
            with closing(self._connect()) as db,db:
                db.execute("BEGIN IMMEDIATE");self._context(db,sid,snapshot_id,write=True)
                before=db.execute("SELECT COUNT(*) FROM source_relationships WHERE snapshot_id=?",(snapshot_id,)).fetchone()[0]
                for r in relations: self._insert(db,snapshot_id,r)
                db.execute("""INSERT INTO source_relationship_runs VALUES(?,?,?)
                    ON CONFLICT(snapshot_id) DO UPDATE SET generated_at=excluded.generated_at,truncated=excluded.truncated""",
                    (snapshot_id,int(time.time()),int(truncated)))
                after=db.execute("SELECT COUNT(*) FROM source_relationships WHERE snapshot_id=?",(snapshot_id,)).fetchone()[0]
                return {"added":after-before,"total":after,"truncated":truncated}
        finally:
            _GENERATE_LOCK.release()

    def manual(self,sid,snapshot_id,spec):
        with closing(self._connect()) as db,db:
            db.execute("BEGIN IMMEDIATE");self._context(db,sid,snapshot_id,write=True)
            def resolve(name):
                rows=db.execute("""SELECT object_no,detail_json FROM source_catalog_objects WHERE snapshot_id=?
                    AND lower(schema_name||'.'||object_name)=lower(?)""",(snapshot_id,name.strip())).fetchall()
                if len(rows)!=1: raise SourceConflict("نام کامل جدول یافت نشد یا مبهم است؛ از نام دقیق Schema.Table استفاده کنید.")
                return rows[0]["object_no"],json.loads(rows[0]["detail_json"])
            a,src=resolve(spec.source_name);b,dst=resolve(spec.target_name)
            if a==b: raise SourceConflict("رابطه دستی به دو جدول متفاوت نیاز دارد.")
            def column(obj,value):
                matches=[c for c in obj["columns"] if c["name"].casefold()==value.strip().casefold()]
                if len(matches)!=1: raise SourceConflict("نام ستون یافت نشد یا مبهم است.")
                return matches[0]
            pairs=[]
            for p in spec.pairs:
                sc,tc=column(src,p.source),column(dst,p.target)
                if not compatible(sc,tc): raise SourceConflict("نوع ستون‌های رابطه سازگار نیست یا پشتیبانی نمی‌شود.")
                pairs.append({"source":sc["name"],"target":tc["name"]})
            if len({x["source"] for x in pairs})!=len(pairs) or len({x["target"] for x in pairs})!=len(pairs):
                raise SourceConflict("ستون تکراری در رابطه مرکب مجاز نیست.")
            rel=_make(a,b,pairs,"manual",None,["تعریف دستی مدیر"])
            rid=_identity(snapshot_id,rel)
            if db.execute("SELECT 1 FROM source_relationships WHERE id=?",(rid,)).fetchone():
                return {"id":rid,"created":False}
            if db.execute("SELECT COUNT(*) FROM source_relationships WHERE snapshot_id=? AND origin='manual'",(snapshot_id,)).fetchone()[0]>=MAX_MANUAL:
                raise SourceConflict("سقف روابط دستی این نسخه تکمیل شده است.")
            return {"id":self._insert(db,snapshot_id,rel),"created":True}

    def list(self,sid,snapshot_id,*,origin=None,decision=None,query=None,offset=0,limit=50):
        with closing(self._connect()) as db,db:
            db.execute("BEGIN");snap,current=self._context(db,sid,snapshot_id)
            run=db.execute("SELECT generated_at,truncated FROM source_relationship_runs WHERE snapshot_id=?",(snapshot_id,)).fetchone()
            where=["r.snapshot_id=?"];params=[snapshot_id]
            for key,val in (("origin",origin),("decision",decision)):
                if val: where.append("r."+key+"=?");params.append(val)
            if query:
                where.append("""(instr(lower(a.schema_name||'.'||a.object_name),lower(?))>0
                    OR instr(lower(b.schema_name||'.'||b.object_name),lower(?))>0
                    OR instr(lower(r.pairs_json),lower(?))>0)""")
                params.extend((query.strip(),)*3)
            joined="""FROM source_relationships r JOIN source_catalog_objects a
                ON a.snapshot_id=r.snapshot_id AND a.object_no=r.from_object JOIN source_catalog_objects b
                ON b.snapshot_id=r.snapshot_id AND b.object_no=r.to_object WHERE """+" AND ".join(where)
            total=db.execute("SELECT COUNT(*) "+joined,params).fetchone()[0]
            rows=db.execute("""SELECT r.*, a.schema_name||'.'||a.object_name AS source_name,
                b.schema_name||'.'||b.object_name AS target_name, a.kind AS source_kind,b.kind AS target_kind """+joined+
                " ORDER BY CASE r.origin WHEN 'declared' THEN 0 WHEN 'manual' THEN 1 ELSE 2 END,r.score DESC,r.id LIMIT ? OFFSET ?",
                (*params,limit,offset)).fetchall()
            counts={r["origin"]:r["n"] for r in db.execute("SELECT origin,COUNT(*) n FROM source_relationships WHERE snapshot_id=? GROUP BY origin",(snapshot_id,))}
            reviewed={r["decision"]:r["n"] for r in db.execute("SELECT decision,COUNT(*) n FROM source_relationships WHERE snapshot_id=? GROUP BY decision",(snapshot_id,))}
            items=[]
            for r in rows:
                items.append({k:r[k] for k in ("id","origin","score","source_name","target_name","source_kind","target_kind","decision","revision","validated_at","decided_at")} |
                    {"reasons":json.loads(r["reasons_json"]),"pairs":json.loads(r["pairs_json"]),
                     "validation":json.loads(r["validation_json"]) if r["validation_json"] else None})
            return {"snapshot":snap,"current":current,"generation":dict(run) if run else None,"counts":counts,
                    "decisions":reviewed,"total":total,"offset":offset,"limit":limit,"relationships":items}

    def validate(self,sid,snapshot_id,rid,*,allow_untrusted=False):
        if not _VALIDATE_LOCK.acquire(blocking=False):
            raise SourceConflict("اعتبارسنجی دیگری در حال اجراست.")
        try:
            with closing(self._connect()) as db,db:
                db.execute("BEGIN");snap,_=self._context(db,sid,snapshot_id,write=True)
                rel=self._row(db,snapshot_id,rid)
                src=self._object(db,snapshot_id,rel["from_object"])
                dst=self._object(db,snapshot_id,rel["to_object"])
                pairs=json.loads(rel["pairs_json"]);rev=rel["revision"]
            source,password=self.sources.connection_profile(sid,allow_untrusted=allow_untrusted,require_test=True)
            if source["revision"]!=snap["source_revision"]:
                raise SourceConflict("تنظیمات منبع تغییر کرده است؛ دوباره اسکن کنید.")
            error=None
            try:
                result=validate_live(source,password,src,dst,pairs)
            except CatalogReadError as exc:
                # A failed recheck must not leave a previous approval looking current.
                error=exc
                result={"status":"error"}
            with closing(self._connect()) as db,db:
                db.execute("BEGIN IMMEDIATE");self._context(db,sid,snapshot_id,write=True)
                if db.execute("""UPDATE source_relationships SET validation_json=?,validated_at=?,
                     decision='pending',decided_at=NULL,revision=revision+1 WHERE id=? AND snapshot_id=? AND revision=?""",
                    (_json(result),int(time.time()),rid,snapshot_id,rev)).rowcount!=1:
                    raise SourceConflict("رابطه در حین اعتبارسنجی تغییر کرده است؛ نتیجه ذخیره نشد.")
            if error is not None: raise error
            return result
        finally:
            _VALIDATE_LOCK.release()

    def decide(self,sid,snapshot_id,rid,spec):
        with closing(self._connect()) as db,db:
            db.execute("BEGIN IMMEDIATE");self._context(db,sid,snapshot_id,write=True)
            row=self._row(db,snapshot_id,rid)
            if row["revision"]!=spec.expected_revision:
                raise SourceConflict("رابطه تغییر کرده است؛ فهرست را به‌روز کنید.")
            result=json.loads(row["validation_json"] or "{}")
            if spec.decision=="approved" and result.get("status")!="sample_passed":
                raise SourceConflict("تأیید مدیر فقط پس از اعتبارسنجی نمونه موفق ممکن است.")
            db.execute("UPDATE source_relationships SET decision=?,decided_at=?,revision=revision+1 WHERE id=?",
                (spec.decision,int(time.time()) if spec.decision!="pending" else None,rid))
            return {"decision":spec.decision,"revision":row["revision"]+1}
