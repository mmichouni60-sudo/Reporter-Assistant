from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, MagicMock

from app.data_sources import SourceStore, SourceInput, SourceConflict, SourceNotFound
from app.source_catalog import CatalogStore, CatalogReadError
from app.source_relationships import (RelationshipStore, ManualRelation, Decision, discover_relationships,
                                      validation_sql, validate_live, compatible)

def col(name,typ="int",ordinal=1):
    return {"name":name,"ordinal":ordinal,"type_schema":"sys","type":typ,"max_length_bytes":4,
            "precision":10,"scale":0,"nullable":False,"identity":False,"computed":False}

def obj(name,columns,*,schema="sale",kind="table",keys=(),fks=()):
    return {"schema":schema,"name":name,"kind":kind,"columns":columns,
            "keys":[{"kind":"PK","name":"PK_"+name,"columns":[{"ordinal":i+1,"name":c} for i,c in enumerate(key)]} for key in keys],
            "foreign_keys":list(fks)}

def fixture():
    objects=[
        obj("Fact_Invoice",[col("Creation_Date_ID"),col("Product_ID",ordinal=2),col("Amount","decimal",3),col("Customer_ID",ordinal=4)]),
        obj("Dim_Date",[col("MiladiDateKey"),col("DateID",ordinal=2)],keys=[["MiladiDateKey"]]),
        obj("Dim_Product",[col("Product_ID_BK"),col("Product_Code","varchar",2)]),
        obj("Other_Fact",[col("ID"),col("Product_ID"),col("Amount")],keys=[["ID"]]),
        obj("Dim_Customer",[col("Customer_ID","varchar")],keys=[["Customer_ID"]]),
        obj("Report_View",[col("Product_ID")],kind="view")
    ]
    return {"requested_schemas":["sale"],"resolved_schemas":["sale"],"unresolved_schemas":[],"objects":objects}

def good():
    return {"sampled_rows":200,"non_null_rows":190,"null_rows":10,"missing_rows":0,
            "matched_once_rows":190,"multiple_rows":0,"status":"sample_passed"}

class DiscoveryTests(TestCase):
    def test_date_business_key_and_type_compatibility(self):
        objects=dict(enumerate(fixture()["objects"],1))
        rels,clipped=discover_relationships(objects)
        pairs={(r["from_object"],r["to_object"],tuple((p["source"],p["target"]) for p in r["pairs"])) for r in rels}
        self.assertIn((1,2,(("Creation_Date_ID","MiladiDateKey"),)),pairs)
        self.assertIn((1,3,(("Product_ID","Product_ID_BK"),)),pairs)
        self.assertFalse(any(r["to_object"]==5 or r["to_object"]==6 or r["from_object"]==6 for r in rels))
        self.assertFalse(any(p["source"]=="Amount" for r in rels for p in r["pairs"]))
        self.assertTrue(all(r["origin"]=="suggested" for r in rels))

    def test_declared_composite_preserved_and_flagged(self):
        data=fixture()
        data["objects"][0]["foreign_keys"].append({"name":"FK_date","target_schema":"sale","target_name":"Dim_Date",
            "disabled":True,"not_trusted":True,"columns":[{"source":"Creation_Date_ID","target":"MiladiDateKey","ordinal":1},
                {"source":"Product_ID","target":"DateID","ordinal":2}]})
        rels,_=discover_relationships(dict(enumerate(data["objects"],1)))
        declared=[r for r in rels if r["origin"]=="declared"]
        self.assertEqual(len(declared),1);self.assertEqual(len(declared[0]["pairs"]),2)
        self.assertIn("غیرفعال",declared[0]["reasons"])

    def test_type_rules_and_bounded_proposals(self):
        self.assertTrue(compatible(col("x","int"),col("y","bigint")))
        self.assertFalse(compatible(col("x","int"),col("y","varchar")))
        self.assertFalse(compatible(col("x","float"),col("y","float")))
        with patch("app.source_relationships.MAX_SUGGESTIONS",1):
            rels,clipped=discover_relationships(dict(enumerate(fixture()["objects"],1)))
        self.assertTrue(clipped);self.assertEqual(len(rels),1)

    def test_sql_only_quoted_catalog_identifiers_and_bounded_sample(self):
        src=obj("Fact]Name",[col("Ref]ID")],schema="weird]schema")
        dst=obj("Target",[col("Key")])
        sql=validation_sql(src,dst,[{"source":"Ref]ID","target":"Key"}])
        self.assertIn("[weird]]schema].[Fact]]Name]",sql)
        self.assertIn("s.[Ref]]ID]",sql)
        self.assertIn("TOP (200)",sql);self.assertIn("TOP (2)",sql)
        self.assertIn("MAXDOP 1",sql);self.assertIn("COUNT_BIG",sql)
        with self.assertRaises(SourceConflict):validation_sql(src,dst,[{"source":"Ref]ID;drop","target":"Key"}])

    def test_validation_counts_and_redaction(self):
        src,dst=fixture()["objects"][:2];pairs=[{"source":"Creation_Date_ID","target":"MiladiDateKey"}]
        conn=MagicMock()
        conn.cursor.return_value.execute.return_value.fetchone.return_value=(200,190,1,188,1)
        with patch("app.source_relationships.open_sqlserver",return_value=conn):
            result=validate_live({}, "secret",src,dst,pairs)
        self.assertEqual(result["status"],"sample_failed");self.assertEqual(result["null_rows"],10)
        self.assertEqual(conn.timeout,15);conn.close.assert_called_once()
        with patch("app.source_relationships.open_sqlserver",side_effect=RuntimeError("secret")),self.assertRaises(CatalogReadError) as ctx:
            validate_live({},"secret",src,dst,pairs)
        self.assertNotIn("secret",str(ctx.exception))
        conn.cursor.return_value.execute.return_value.fetchone.return_value=(0,0,0,0,0)
        with patch("app.source_relationships.open_sqlserver",return_value=conn):
            self.assertEqual(validate_live({},"secret",src,dst,pairs)["status"],"inconclusive")


class RelationshipStoreTests(TestCase):
    def setUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup)
        root=Path(t.name);self.sources=SourceStore(root/"registry.sqlite3",root/"key")
        self.sources.init_key()
        self.spec=SourceInput(name="Source",server="sql.local",database="DWH",username="reader",password="secret",schemas=["sale"])
        self.source=self.sources.save(self.spec)
        self.sid=self.source["id"]
        self.catalog=CatalogStore(self.sources)
        self.snap=self.catalog._save(self.source,fixture())["snapshot"]["id"]
        self.store=RelationshipStore(self.sources)

    def check(self):
        with patch("app.data_sources.probe",return_value=True): self.sources.test(self.sid)

    def manual(self,src="sale.Fact_Invoice",dst="sale.Dim_Date",scol="Creation_Date_ID",tcol="MiladiDateKey"):
        return self.store.manual(self.sid,self.snap,ManualRelation(source_name=src,target_name=dst,pairs=[{"source":scol,"target":tcol}]))

    def list(self,**kwargs):
        return self.store.list(self.sid,self.snap,**kwargs)

    def validate(self,rid,result=None):
        with patch("app.source_relationships.validate_live",return_value=good() if result is None else result):
            return self.store.validate(self.sid,self.snap,rid)

    def test_generation_metadata_only_and_repeated_preserves_review(self):
        with patch("app.source_relationships.open_sqlserver") as connect:
            first=self.store.generate(self.sid,self.snap)
            second=self.store.generate(self.sid,self.snap)
        connect.assert_not_called()
        self.assertGreater(first["added"],0);self.assertEqual(second["added"],0)
        items=self.list(query="sale.Fact_Invoice")["relationships"]
        self.assertTrue(items);self.assertTrue(all(r["decision"]=="pending" for r in items))
        r=items[0]
        self.store.decide(self.sid,self.snap,r["id"],Decision(decision="rejected",expected_revision=r["revision"]))
        self.store.generate(self.sid,self.snap)
        self.assertEqual(self.list(decision="rejected")["total"],1)

    def test_manual_canonical_names_scope_and_duplicate(self):
        rid=self.manual()["id"]
        self.assertEqual(self.manual(src="SALE.FACT_INVOICE")["id"],rid)
        self.assertEqual(self.list(origin="manual")["total"],1)
        for kwargs in ({"dst":"secret.Table"},{"scol":"Missing"},{"tcol":"Missing"},
                       {"dst":"sale.Dim_Customer","tcol":"Customer_ID"},{"dst":"sale.Fact_Invoice","tcol":"Product_ID"}):
            with self.subTest(kwargs=kwargs),self.assertRaises(SourceConflict):self.manual(**kwargs)

    def test_no_approval_without_successful_sample_and_recheck_clears(self):
        rid=self.manual()["id"]
        with self.assertRaises(SourceConflict): self.store.decide(self.sid,self.snap,rid,Decision(decision="approved",expected_revision=1))
        with self.assertRaises(SourceConflict): self.validate(rid)
        self.check();self.validate(rid)
        self.store.decide(self.sid,self.snap,rid,Decision(decision="approved",expected_revision=2))
        self.assertEqual(self.list(decision="approved")["total"],1)
        failed=good()|{"status":"sample_failed","matched_once_rows":188,"multiple_rows":2}
        self.validate(rid,failed);self.assertEqual(self.list(decision="pending")["total"],1)
        with self.assertRaises(SourceConflict):self.store.decide(self.sid,self.snap,rid,Decision(decision="approved",expected_revision=4))

    def test_failed_live_recheck_invalidates_prior_approval(self):
        rid=self.manual()["id"];self.check();self.validate(rid)
        self.store.decide(self.sid,self.snap,rid,Decision(decision="approved",expected_revision=2))
        with patch("app.source_relationships.validate_live",side_effect=CatalogReadError("Error")),self.assertRaises(CatalogReadError):
            self.store.validate(self.sid,self.snap,rid)
        r=self.list()["relationships"][0]
        self.assertEqual(r["decision"],"pending");self.assertEqual(r["validation"]["status"],"error")

    def test_stale_snapshot_and_cross_source_isolation(self):
        rid=self.manual()["id"];other=self.sources.save(self.spec.model_copy(update={"name":"Other"}))
        with self.assertRaises(SourceNotFound): self.store.list(other["id"],self.snap)
        data=fixture();data["objects"][0]["columns"][0]["nullable"]=True
        self.catalog._save(self.source,data)
        self.assertFalse(self.list()["current"])
        with self.assertRaises(SourceConflict):self.store.generate(self.sid,self.snap)
        with self.assertRaises(SourceConflict):self.store.decide(self.sid,self.snap,rid,Decision(decision="rejected",expected_revision=1))

    def test_concurrent_revision_change_rejects_validation_result(self):
        rid=self.manual()["id"];self.check()
        def change(*args):
            self.store.decide(self.sid,self.snap,rid,Decision(decision="rejected",expected_revision=1))
            return good()
        with patch("app.source_relationships.validate_live",side_effect=change),self.assertRaises(SourceConflict):
            self.store.validate(self.sid,self.snap,rid)
        r=self.list()["relationships"][0]
        self.assertEqual(r["decision"],"rejected");self.assertIsNone(r["validation"])

    def test_snapshot_retention_cascades_relationships(self):
        rid=self.manual()["id"];self.store.generate(self.sid,self.snap)
        for i in range(5):
            data=fixture();data["objects"][0]["columns"][0]["max_length_bytes"]=10+i
            self.catalog._save(self.source,data)
        from contextlib import closing
        with closing(self.store._connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM source_relationships WHERE snapshot_id=?",(self.snap,)).fetchone()[0],0)
            self.assertIsNone(db.execute("SELECT 1 FROM source_relationship_runs WHERE snapshot_id=?",(self.snap,)).fetchone())
