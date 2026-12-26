from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, MagicMock

from app.data_sources import SourceInput, SourceStore, SourceConflict, SourceNotFound
from app.source_catalog import CatalogStore, CatalogReadError, _read, read_catalog

class Cursor:
    def __init__(self,results):
        self.results = list(results)
        self.calls = []
    def execute(self,sql,*params):
        self.calls.append((sql,params))
        self.current=self.results.pop(0)
        return self
    def fetchmany(self,size):
        return self.current[:size]

def rows():
    return [
        [(1,7,"Sales"),(0,1,"dbo")],
        [(20,7,"Report","V "),(11,7,"Invoice","U "),(10,1,"Product","U ")],
        [(11,2,"ProdType","sys","int",4,10,0,False,False,False),
         (10,2,"Type","sys","int",4,10,0,False,False,False),
         (10,1,"ID","sys","int",4,10,0,False,True,False),
         (20,1,"Summary","sys","nvarchar",100,0,0,True,False,False),
         (11,1,"ProdID","sys","int",4,10,0,False,False,False)],
        [(10,100,"PK_Product","PK",2,2),(10,100,"PK_Product","PK",1,1),
         (11,101,"UQ_Invoice","UQ",1,1)],
        [(11,200,"FK_Product",10,2,2,2,True,True),(11,200,"FK_Product",10,1,1,1,True,True)]
    ]

def example():
    conn=MagicMock()
    conn.cursor.return_value=Cursor(rows())
    return _read(conn,["dbo","sales","Absent"])

def spec(**changes):
    return SourceInput(**({"name":"Source","server":"sql.local","database":"Sales","username":"reader",
                           "password":"catalog-secret","schemas":["dbo","sales","Absent"]}|changes))

class DiscoveryTests(TestCase):
    def test_scoped_metadata_and_composite_keys(self):
        conn=MagicMock();cursor=Cursor(rows());conn.cursor.return_value=cursor
        data=_read(conn,["dbo","sales","Absent"])
        self.assertEqual(data["resolved_schemas"],["Sales","dbo"])
        self.assertEqual(data["unresolved_schemas"],["Absent"])
        objects={(x["schema"],x["name"]):x for x in data["objects"]}
        pk=objects["dbo","Product"]["keys"][0]
        self.assertEqual([x["name"] for x in pk["columns"]],["ID","Type"])
        fk=objects["Sales","Invoice"]["foreign_keys"][0]
        self.assertEqual(fk["target_schema"],"dbo")
        self.assertEqual([(x["source"],x["target"]) for x in fk["columns"]],[("ProdID","ID"),("ProdType","Type")])
        self.assertTrue(fk["disabled"] and fk["not_trusted"])
        self.assertEqual(objects["Sales","Report"]["kind"],"view")
        self.assertEqual(cursor.calls[0][1],("dbo","sales","Absent"))
        for sql,params in cursor.calls[1:]:
            self.assertIn("o.schema_id IN (?,?)",sql)
            self.assertEqual(params,(1,7,1,7) if "sys.foreign_keys" in sql else (1,7))
            self.assertNotIn("FROM Sales",sql)
        self.assertIn("ro.schema_id IN (?,?)",cursor.calls[-1][0])
        self.assertEqual(len(cursor.results),0)

    def test_missing_schema_never_queries_other_objects(self):
        conn=MagicMock();cursor=Cursor([[]]);conn.cursor.return_value=cursor
        malicious="scope'; DROP TABLE x;--"
        data=_read(conn,[malicious])
        self.assertEqual(data["objects"],[])
        self.assertEqual(data["unresolved_schemas"],[malicious])
        self.assertNotIn(malicious,cursor.calls[0][0])
        self.assertEqual(cursor.calls[0][1],(malicious,))

    def test_ambiguous_schema_and_out_of_scope_metadata_rejected(self):
        conn=MagicMock();conn.cursor.return_value=Cursor([[(0,1,"dbo"),(1,1,"dbo")]])
        with self.assertRaises(CatalogReadError): _read(conn,["dbo","DBO"])
        conn.cursor.return_value=Cursor([[(0,1,"dbo")],[(3,9,"Hidden","U")]])
        with self.assertRaises(CatalogReadError): _read(conn,["dbo"])

    def test_limit_no_silent_truncation(self):
        conn=MagicMock();conn.cursor.return_value=Cursor([[(0,1,"dbo")],[(1,1,"x","U"),(2,1,"y","U")]])
        with patch("app.source_catalog.MAX_OBJECTS",1),self.assertRaises(SourceConflict):
            _read(conn,["dbo"])

    def test_error_redaction_and_connection_close(self):
        conn=MagicMock();conn.cursor.side_effect=RuntimeError("secret connection string")
        with patch("app.source_catalog.open_sqlserver",return_value=conn),self.assertRaises(CatalogReadError) as ctx:
            read_catalog({"schemas":["dbo"]},"secret")
        self.assertNotIn("secret",str(ctx.exception))
        conn.close.assert_called_once()

    def test_digest_independent_of_metadata_row_order(self):
        first=example()
        conn=MagicMock();conn.cursor.return_value=Cursor([list(reversed(r)) for r in rows()])
        self.assertEqual(first,_read(conn,["dbo","sales","Absent"]))


class CatalogTests(TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
        root=Path(temp.name);self.sources=SourceStore(root/"registry.sqlite3",root/"key")
        self.sources.init_key()
        self.source=self.sources.save(spec())
        self.store=CatalogStore(self.sources)

    def test_scan_requires_successful_connection(self):
        with patch("app.source_catalog.read_catalog") as read,self.assertRaises(SourceConflict):
            self.store.scan(self.source["id"])
        read.assert_not_called()

    def check(self,source=None,allow_untrusted=False):
        with patch("app.data_sources.probe",return_value=True):
            self.sources.test((source or self.source)["id"],allow_untrusted=allow_untrusted)

    def scan(self,data=None,source=None,allow_untrusted=False):
        with patch("app.source_catalog.read_catalog",return_value=example() if data is None else data):
            return self.store.scan((source or self.source)["id"],allow_untrusted=allow_untrusted)

    def test_versions_persist_and_unchanged_scan_deduplicates(self):
        self.check()
        first=self.scan()
        self.assertFalse(first["unchanged"])
        second=self.scan()
        self.assertTrue(second["unchanged"])
        self.assertEqual(first["snapshot"]["id"],second["snapshot"]["id"])
        data=example();data["objects"][0]["columns"][0]["nullable"]=True
        third=self.scan(data)
        self.assertEqual(third["snapshot"]["version"],2)
        versions=CatalogStore(self.sources).list(self.source["id"])["snapshots"]
        self.assertEqual([s["version"] for s in versions],[2,1])
        self.assertEqual(versions[0]["column_count"],5)
        self.assertEqual(versions[0]["foreign_key_count"],1)
        self.assertNotEqual(versions[0]["fingerprint"],versions[1]["fingerprint"])

    def test_filter_page_detail_and_source_isolation(self):
        self.check();snap=self.scan()["snapshot"];sid=self.source["id"]
        self.assertEqual(snap["object_count"],3)
        page=self.store.objects(sid,snap["id"],kind="table",limit=1,offset=1)
        self.assertEqual(page["total"],2)
        self.assertEqual(len(page["objects"]),1)
        q=self.store.objects(sid,snap["id"],schema="Sales",query="VOICE")
        self.assertEqual(q["total"],1)
        detail=self.store.detail(sid,snap["id"],q["objects"][0]["object_no"])
        self.assertEqual(detail["object"]["name"],"Invoice")
        self.assertNotIn("catalog-secret",str(detail))
        other=self.sources.save(spec(name="Other"))
        with self.assertRaises(SourceNotFound): self.store.objects(other["id"],snap["id"])
        with self.assertRaises(SourceNotFound): self.store.detail(sid,snap["id"],99)

    def test_stale_after_config_edit_and_new_revision(self):
        self.check();snap=self.scan()["snapshot"]
        self.sources.save(spec(name="changed",password=None),self.source["id"])
        self.assertTrue(self.store.list(self.source["id"])["snapshots"][0]["stale"])
        with self.assertRaises(SourceConflict): self.scan()
        self.check()
        new=self.scan()["snapshot"]
        self.assertEqual(new["version"],2)
        self.assertFalse(new["stale"])
        self.assertEqual(new["fingerprint"],snap["fingerprint"])

    def test_concurrent_edit_never_publishes(self):
        self.check()
        def edit(*args):
            self.sources.save(spec(name="changed",password=None),self.source["id"])
            return example()
        with patch("app.source_catalog.read_catalog",side_effect=edit),self.assertRaises(SourceConflict):
            self.store.scan(self.source["id"])
        self.assertEqual(self.store.list(self.source["id"])["snapshots"],[])

    def test_failed_or_over_limit_scan_preserves_previous(self):
        self.check();first=self.scan()["snapshot"]
        with patch("app.source_catalog.read_catalog",side_effect=CatalogReadError("Error")),self.assertRaises(CatalogReadError):
            self.store.scan(self.source["id"])
        with patch("app.source_catalog.MAX_PAYLOAD",1),self.assertRaises(SourceConflict):self.scan()
        self.assertEqual(self.store.list(self.source["id"])["snapshots"],[first])

    def test_retention_and_cascade(self):
        self.check()
        first=self.scan()["snapshot"]
        for n in range(6):
            data=example();data["objects"][0]["columns"][0]["max_length_bytes"]=n+10
            self.scan(data)
        self.assertEqual([s["version"] for s in self.store.list(self.source["id"])["snapshots"]],[7,6,5,4,3])
        from contextlib import closing
        with closing(self.store._connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM source_catalog_objects WHERE snapshot_id=?",(first["id"],)).fetchone()[0],0)

    def test_local_tls_policy_and_disabled_source(self):
        tls=self.sources.save(spec(name="Local TLS",trust_server_certificate=True))
        self.check(tls,True)
        with self.assertRaises(SourceConflict): self.scan(source=tls)
        self.assertEqual(self.scan(source=tls,allow_untrusted=True)["snapshot"]["version"],1)
        disabled=self.sources.save(spec(name="Disabled",enabled=False))
        with self.assertRaises(SourceConflict): self.scan(source=disabled)

    def test_search_schema_qualified_name(self):
        self.check();snap=self.scan()["snapshot"];sid=self.source["id"]
        self.assertEqual(self.store.objects(sid,snap["id"],query="sales.Invoice")["total"],1)
        self.assertEqual(self.store.objects(sid,snap["id"],query="Sales")["total"],2)
