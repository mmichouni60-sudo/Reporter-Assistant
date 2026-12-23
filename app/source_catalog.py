"""Versioned, source-specific SQL Server metadata. No operational rows or AI calls."""
from collections import defaultdict
from contextlib import closing
import hashlib
import json
import threading
import time
from uuid import uuid4

from app.data_sources import SourceConflict, SourceNotFound, SourceUnavailable, open_sqlserver

MAX_OBJECTS = 10000
MAX_COLUMNS = 100000
MAX_KEY_ROWS = 50000      # each of PK/UQ and FK result sets
MAX_PAYLOAD = 32 * 1024 * 1024
RETAIN_VERSIONS = 5
_SCAN_LOCK = threading.Lock()


class CatalogReadError(SourceUnavailable):
    """Fixed, safe message; never include connection strings or driver errors."""


def _rows(cursor, sql, params, limit):
    rows = cursor.execute(sql, *params).fetchmany(limit + 1)
    if len(rows) > limit:
        raise SourceConflict("حجم فراداده از سقف اسکن بیشتر است؛ Schemaهای مجاز را محدود کنید. نسخه ناقص ذخیره نشد.")
    return rows


def _read(connection, requested):
    cursor = connection.cursor()
    # Resolve using the SQL database's collation; exact canonical schema IDs
    # become the boundaries of every subsequent query. No identifier interpolation.
    values = ",".join(f"({i},CAST(? AS nvarchar(128)))" for i in range(len(requested)))
    resolved = _rows(cursor, f"""SELECT r.idx,s.schema_id,s.name
        FROM (VALUES {values}) AS r(idx,requested)
        JOIN sys.schemas s ON s.name=r.requested COLLATE DATABASE_DEFAULT""",
        requested, len(requested))
    ids = {}
    seen_indices = set()
    for idx, sid, name in resolved:
        if idx not in range(len(requested)) or idx in seen_indices or sid in ids:
            raise CatalogReadError("نام Schema مبهم است؛ فهرست مجاز را بررسی کنید.")
        seen_indices.add(idx)
        ids[sid] = name
    missing = [v for i,v in enumerate(requested) if i not in seen_indices]
    objects = {}
    if ids:
        params = tuple(sorted(ids))
        placeholders = ",".join("?" for _ in params)
        scope = f"o.schema_id IN ({placeholders}) AND o.type IN ('U','V') AND o.is_ms_shipped=0"
        for oid, sid, name, kind in _rows(cursor, f"""SELECT TOP ({MAX_OBJECTS+1}) o.object_id,o.schema_id,o.name,RTRIM(o.type)
            FROM sys.objects o WHERE {scope}""", params, MAX_OBJECTS):
            kind = kind.strip()
            if sid not in ids or oid in objects or kind not in ("U","V"):
                raise CatalogReadError("نتیجه فراداده خارج از محدوده یا ناسازگار بود؛ دوباره اسکن کنید.")
            objects[oid] = {"schema":ids[sid],"name":name,"kind":"table" if kind=="U" else "view",
                            "columns":[],"keys":[],"foreign_keys":[]}
        column_names = {}
        for oid,cid,name,ts,tn,length,precision,scale,nullable,identity,computed in _rows(cursor, f"""
            SELECT TOP ({MAX_COLUMNS+1}) c.object_id,c.column_id,c.name,ts.name,t.name,
                c.max_length,c.precision,c.scale,c.is_nullable,c.is_identity,c.is_computed
            FROM sys.columns c JOIN sys.objects o ON o.object_id=c.object_id
            JOIN sys.types t ON t.user_type_id=c.user_type_id
            JOIN sys.schemas ts ON ts.schema_id=t.schema_id
            WHERE {scope}""", params, MAX_COLUMNS):
            if oid not in objects or (oid,cid) in column_names:
                raise CatalogReadError("ساختار هنگام اسکن ناسازگار بود؛ دوباره اسکن کنید.")
            column_names[oid,cid] = name
            objects[oid]["columns"].append({"ordinal":cid,"name":name,"type_schema":ts,"type":tn,
                "max_length_bytes":length,"precision":precision,"scale":scale,"nullable":bool(nullable),
                "identity":bool(identity),"computed":bool(computed)})
        keys = {}
        for oid,kid,name,kind,ordinal,cid in _rows(cursor, f"""
            SELECT TOP ({MAX_KEY_ROWS+1}) k.parent_object_id,k.object_id,k.name,k.type,
                ic.key_ordinal,ic.column_id
            FROM sys.key_constraints k JOIN sys.objects o ON o.object_id=k.parent_object_id
            JOIN sys.index_columns ic ON ic.object_id=k.parent_object_id AND ic.index_id=k.unique_index_id
            WHERE {scope} AND k.type IN ('PK','UQ') AND ic.key_ordinal>0""", params, MAX_KEY_ROWS):
            if (oid,cid) not in column_names or kind not in ("PK","UQ"):
                raise CatalogReadError("کلیدهای ساختار هنگام اسکن ناسازگار بود؛ دوباره اسکن کنید.")
            key = keys.setdefault((oid,kid),{"name":name,"kind":kind,"columns":[]})
            key["columns"].append({"ordinal":ordinal,"name":column_names[oid,cid]})
        for (oid,_), key in keys.items():
            key["columns"].sort(key=lambda c:c["ordinal"])
            objects[oid]["keys"].append(key)
        fks = {}
        for oid,fid,name,ref,ordinal,cid,rcid,disabled,untrusted in _rows(cursor, f"""
            SELECT TOP ({MAX_KEY_ROWS+1}) f.parent_object_id,f.object_id,f.name,f.referenced_object_id,
                fc.constraint_column_id,fc.parent_column_id,fc.referenced_column_id,f.is_disabled,f.is_not_trusted
            FROM sys.foreign_keys f JOIN sys.foreign_key_columns fc ON fc.constraint_object_id=f.object_id
            JOIN sys.objects o ON o.object_id=f.parent_object_id
            JOIN sys.objects ro ON ro.object_id=f.referenced_object_id
            WHERE {scope} AND ro.schema_id IN ({placeholders}) AND ro.type='U' AND ro.is_ms_shipped=0""",
            params+params, MAX_KEY_ROWS):
            if (oid,cid) not in column_names or (ref,rcid) not in column_names:
                raise CatalogReadError("روابط ساختار هنگام اسکن ناسازگار بود؛ دوباره اسکن کنید.")
            target = objects[ref]
            fk = fks.setdefault((oid,fid),{"name":name,"target_schema":target["schema"],"target_name":target["name"],
                    "disabled":bool(disabled),"not_trusted":bool(untrusted),"columns":[]})
            fk["columns"].append({"ordinal":ordinal,"source":column_names[oid,cid],"target":column_names[ref,rcid]})
        for (oid,_), fk in fks.items():
            fk["columns"].sort(key=lambda c:c["ordinal"])
            objects[oid]["foreign_keys"].append(fk)
    result = list(objects.values())
    for item in result:
        if not item["columns"]:
            raise CatalogReadError("ستون‌های یکی از اشیا قابل مشاهده نبود؛ نسخه ناقص ذخیره نشد.")
        item["columns"].sort(key=lambda c:c["ordinal"])
        item["keys"].sort(key=lambda k:(k["kind"],k["name"]))
        item["foreign_keys"].sort(key=lambda k:k["name"])
    result.sort(key=lambda o:(o["schema"],o["name"],o["kind"]))
    if len({(o["schema"],o["name"]) for o in result}) != len(result):
        raise CatalogReadError("نام اشیای اسکن‌شده ناسازگار بود؛ دوباره اسکن کنید.")
    return {"requested_schemas":requested,"resolved_schemas":sorted(ids.values()),
            "unresolved_schemas":missing,"objects":result}


def read_catalog(source, password):
    try:
        with closing(open_sqlserver(source,password)) as conn:
            conn.timeout = 20
            return _read(conn, source["schemas"])
    except (SourceConflict, CatalogReadError):
        raise
    except Exception as exc:
        raise CatalogReadError("اسکن فراداده ناموفق بود؛ اتصال، مجوز مشاهده ساختار و محدودیت زمان را بررسی کنید.") from exc


def _json(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"))


class CatalogStore:
    def __init__(self, sources):
        self.sources = sources

    def _connect(self):
        db = self.sources._connect()
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("""CREATE TABLE IF NOT EXISTS source_catalog_snapshots(
                id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES data_sources(id),
                source_revision INTEGER NOT NULL, version INTEGER NOT NULL, fingerprint TEXT NOT NULL,
                created_at INTEGER NOT NULL, checked_at INTEGER NOT NULL, summary_json TEXT NOT NULL,
                UNIQUE(source_id,version))""")
            db.execute("""CREATE TABLE IF NOT EXISTS source_catalog_objects(
                snapshot_id TEXT NOT NULL REFERENCES source_catalog_snapshots(id) ON DELETE CASCADE,
                object_no INTEGER NOT NULL, schema_name TEXT NOT NULL, object_name TEXT NOT NULL,
                kind TEXT NOT NULL, column_count INTEGER NOT NULL, key_count INTEGER NOT NULL,
                fk_count INTEGER NOT NULL, detail_json TEXT NOT NULL,
                PRIMARY KEY(snapshot_id,object_no))""")
            db.execute("""CREATE INDEX IF NOT EXISTS ix_catalog_objects
                ON source_catalog_objects(snapshot_id,schema_name,object_name)""")
            return db
        except BaseException:
            db.close()
            raise

    @staticmethod
    def _public(row, revision):
        return {"id":row["id"],"version":row["version"],"source_revision":row["source_revision"],
                "stale":row["source_revision"]!=revision,"fingerprint":row["fingerprint"],
                "created_at":row["created_at"],"checked_at":row["checked_at"],
                **json.loads(row["summary_json"])}

    def list(self, source_id):
        with closing(self._connect()) as db,db:
            db.execute("BEGIN")
            source = self.sources._row(db,source_id)
            rows = db.execute("SELECT * FROM source_catalog_snapshots WHERE source_id=? ORDER BY version DESC",
                              (source_id,)).fetchall()
            return {"source_id":source_id,"source_revision":source["revision"],"snapshots":[self._public(r,source["revision"]) for r in rows]}

    def scan(self, source_id, *, allow_untrusted=False):
        if not _SCAN_LOCK.acquire(blocking=False):
            raise SourceConflict("اسکن دیگری در حال اجراست؛ پس از اتمام دوباره تلاش کنید.")
        try:
            source,password = self.sources.connection_profile(source_id,allow_untrusted=allow_untrusted,require_test=True)
            data = read_catalog(source,password)
            return self._save(source,data)
        finally:
            _SCAN_LOCK.release()

    def _save(self, source, data):
        objects = data["objects"]
        summary = {k:v for k,v in data.items() if k!="objects"}
        summary.update(table_count=sum(o["kind"]=="table" for o in objects),
                       view_count=sum(o["kind"]=="view" for o in objects),
                       object_count=len(objects),column_count=sum(len(o["columns"]) for o in objects),
                       primary_key_count=sum(k["kind"]=="PK" for o in objects for k in o["keys"]),
                       unique_key_count=sum(k["kind"]=="UQ" for o in objects for k in o["keys"]),
                       foreign_key_count=sum(len(o["foreign_keys"]) for o in objects))
        canonical = _json(data).encode("utf-8")
        if len(canonical)>MAX_PAYLOAD:
            raise SourceConflict("حجم کاتالوگ از حد مجاز بیشتر است؛ Schemaها را محدود کنید. نسخه ناقص ذخیره نشد.")
        fingerprint = hashlib.sha256(canonical).hexdigest()
        records = [(i,o["schema"],o["name"],o["kind"],len(o["columns"]),len(o["keys"]),len(o["foreign_keys"]),_json(o))
                   for i,o in enumerate(objects,1)]
        with closing(self._connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            current = self.sources._row(db,source["id"])
            if current["revision"]!=source["revision"] or not current["enabled"]:
                raise SourceConflict("تنظیمات منبع در حین اسکن تغییر کرده است؛ نسخه ذخیره نشد.")
            previous = db.execute("SELECT * FROM source_catalog_snapshots WHERE source_id=? ORDER BY version DESC LIMIT 1",
                                  (source["id"],)).fetchone()
            now = int(time.time())
            if previous and previous["source_revision"]==source["revision"] and previous["fingerprint"]==fingerprint:
                snapshot_id = previous["id"]
                db.execute("UPDATE source_catalog_snapshots SET checked_at=? WHERE id=?",(now,snapshot_id))
                unchanged = True
            else:
                snapshot_id = uuid4().hex
                version = previous["version"]+1 if previous else 1
                db.execute("INSERT INTO source_catalog_snapshots VALUES(?,?,?,?,?,?,?,?)",
                    (snapshot_id,source["id"],source["revision"],version,fingerprint,now,now,_json(summary)))
                db.executemany("INSERT INTO source_catalog_objects VALUES(?,?,?,?,?,?,?,?,?)",
                               [(snapshot_id,*record) for record in records])
                # Keep the latest five complete versions; FK cascade removes their object rows.
                db.execute("""DELETE FROM source_catalog_snapshots WHERE source_id=? AND version<=?""",
                           (source["id"],version-RETAIN_VERSIONS))
                unchanged = False
            row = db.execute("SELECT * FROM source_catalog_snapshots WHERE id=?",(snapshot_id,)).fetchone()
            return {"snapshot":self._public(row,current["revision"]),"unchanged":unchanged}

    def _snapshot(self, db, source_id, snapshot_id):
        source = self.sources._row(db,source_id)
        row = db.execute("SELECT * FROM source_catalog_snapshots WHERE source_id=? AND id=?",
                         (source_id,snapshot_id)).fetchone()
        if row is None:
            raise SourceNotFound("نسخه کاتالوگ یافت نشد.")
        return self._public(row,source["revision"])

    def objects(self, source_id, snapshot_id, *, schema=None,kind=None,query=None,offset=0,limit=50):
        with closing(self._connect()) as db,db:
            db.execute("BEGIN")
            snapshot = self._snapshot(db,source_id,snapshot_id)
            conditions=["snapshot_id=?"]
            params=[snapshot_id]
            if schema:
                conditions.append("schema_name=?"); params.append(schema)
            if kind:
                conditions.append("kind=?"); params.append(kind)
            if query:
                conditions.append("(instr(lower(object_name),lower(?))>0 OR instr(lower(schema_name),lower(?))>0)")
                params.extend((query,query))
            where=" AND ".join(conditions)
            total=db.execute(f"SELECT COUNT(*) FROM source_catalog_objects WHERE {where}",params).fetchone()[0]
            rows=db.execute(f"""SELECT object_no,schema_name,object_name,kind,column_count,key_count,fk_count
                FROM source_catalog_objects WHERE {where} ORDER BY object_no LIMIT ? OFFSET ?""",
                (*params,limit,offset)).fetchall()
            return {"snapshot":snapshot,"total":total,"offset":offset,"limit":limit,
                    "objects":[dict(r) for r in rows]}

    def detail(self,source_id,snapshot_id,object_no):
        with closing(self._connect()) as db,db:
            db.execute("BEGIN")
            snapshot=self._snapshot(db,source_id,snapshot_id)
            row=db.execute("SELECT detail_json FROM source_catalog_objects WHERE snapshot_id=? AND object_no=?",
                           (snapshot_id,object_no)).fetchone()
            if row is None:
                raise SourceNotFound("شیء یافت نشد.")
            return {"snapshot":snapshot,"object":json.loads(row["detail_json"])}
