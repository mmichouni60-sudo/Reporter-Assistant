"""Direct dimension preview: selection, compilation, cardinality and revocation."""
from contextlib import closing
from decimal import Decimal
import sqlite3
from unittest import TestCase
from unittest.mock import MagicMock, patch

from pydantic import ValidationError

from app.data_sources import SourceConflict, SourceNotFound
from app.source_metrics import MAX_RELATED_GROUPS, related_pairs
from app.source_relationships import Decision, ManualRelation, RelationshipStore
from app.source_reports import PreviewRequest, SourcePreview, compile_preview, _METADATA_FIELDS
from app.source_semantics import SemanticEdit
import test_source_metrics as fixtures
from test_source_relationships import col, obj, good


def dataset():
    data=fixtures.metric_data()
    data["objects"][0]["columns"].append(col("Product_ID","bigint",10))
    label=col("Group_Name","nvarchar",2)
    label["max_length_bytes"]=200
    data["objects"][1]=obj("Dim_Product",[col("Product_ID_BK","bigint",1),label,col("Region_ID","int",3)])
    return data


class DimensionTests(TestCase):
    saved=fixtures.MetricTests.saved
    listing=fixtures.MetricTests.listing
    decide=fixtures.MetricTests.decide
    approve_sem=fixtures.MetricTests.approve_sem
    approve_dependencies=fixtures.MetricTests.approve_dependencies

    def setUp(self):
        fixtures.MetricTests.setUp(self)
        self.data=dataset()
        self.snap=self.catalog._save(self.source,self.data)["snapshot"]["id"]
        self.sem.generate(self.sid,self.snap)
        self.rel=RelationshipStore(self.sources)
        self.approve_dependencies()
        with patch("app.data_sources.probe",return_value=True):
            self.sources.test(self.sid)
        self.metric=self.decide(self.saved())
        self.rid=self.rel.manual(self.sid,self.snap,ManualRelation(source_name="sale.Fact_Invoice",
            target_name="sale.Dim_Product",pairs=[{"source":"Product_ID","target":"Product_ID_BK"}]))["id"]

    def confirm_relation(self):
        with patch("app.source_relationships.validate_live",return_value=good()):
            self.rel.validate(self.sid,self.snap,self.rid)
        revision=self.rel.list(self.sid,self.snap)["relationships"][0]["revision"]
        self.rel.decide(self.sid,self.snap,self.rid,Decision(decision="approved",expected_revision=revision))

    def confirm_semantic(self,ordinal,role,label,**kwargs):
        listing=self.sem.object(self.sid,self.snap,2)
        old=listing["table"] if ordinal==0 else next(c["semantic"] for c in listing["columns"] if c["ordinal"]==ordinal)
        saved=self.sem.edit(self.sid,self.snap,2,ordinal,SemanticEdit(label=label,role=role,
                        expected_revision=old["revision"] if old else 0,**kwargs))
        return self.sem.decide(self.sid,self.snap,2,ordinal,Decision(decision="approved",expected_revision=saved["revision"]))

    def confirm(self):
        self.confirm_relation()
        self.confirm_semantic(0,"dimension","کالا",grain="یک ردیف برای هر کالا")
        self.confirm_semantic(2,"category","گروه کالا")
        return self.listing()["related_groups"][0]

    def request(self,option,**overrides):
        req={"relation_id":option["relation_id"],"column":option["column"],"expected_context":option["expected_context"]}
        return PreviewRequest(expected_revision=self.metric["revision"],expected_context=self.metric["review_context"],
                              related_group=req|overrides)

    def preview(self,request):
        return SourcePreview(self.sources).run(self.sid,self.snap,1,self.metric["id"],request)

    def driver(self,rows,*,drift=False,on_query=None):
        data=self.data["objects"]
        conn=MagicMock()
        cursor=conn.cursor.return_value
        def execute(sql,*params):
            if "FROM sys.tables" in sql:
                o=next(o for o in data if (o["schema"],o["name"])==params)
                result=[] if drift and o["name"]=="Dim_Product" else [tuple(c[f] for f in _METADATA_FIELDS) for c in o["columns"]]
            else:
                if on_query:on_query()
                result=rows
            cursor.fetchmany.return_value=result
            return cursor
        cursor.execute.side_effect=execute
        return conn,cursor

    def test_only_approved_outgoing_relation_and_reviewed_dimension_grain_and_group(self):
        self.assertEqual(self.listing()["related_groups"],[])
        self.confirm_relation()
        self.assertEqual(self.listing()["related_groups"],[])
        self.confirm_semantic(0,"dimension","کالا")
        self.confirm_semantic(2,"category","گروه کالا")
        self.assertEqual(self.listing()["related_groups"],[])
        self.confirm_semantic(0,"dimension","کالا",grain="یک ردیف برای هر کالا")
        item=self.listing()["related_groups"][0]
        self.assertEqual(item["table"],"sale.Dim_Product")
        self.assertEqual(item["column_name"],"Group_Name")
        self.assertEqual(item["title"],"گروه کالا")
        self.assertEqual(item["relation_id"],self.rid)
        self.confirm_semantic(1,"category","کد کالا")
        self.assertEqual(len(self.listing()["related_groups"]),1)  # key itself cannot be grouping column
        self.confirm_semantic(2,"description","نام مشتری")
        self.assertEqual(self.listing()["related_groups"],[])

    def test_preview_live_metadata_both_tables_and_unmatched_retained(self):
        req=self.request(self.confirm())
        conn,cursor=self.driver([(None,Decimal("10"),2,2,0),(None,Decimal("2"),1,1,1),("ابزار",Decimal("11.25"),5,4,1)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            result=self.preview(req)
        self.assertEqual(result["related_table"],"sale.Dim_Product")
        self.assertEqual(result["group_label"],"گروه کالا")
        self.assertEqual([r["relation_status"] for r in result["rows"]],["unmatched","matched","matched"])
        self.assertIsNone(result["rows"][0]["group"])
        self.assertEqual(result["rows"][0]["value"],"10")
        self.assertEqual(result["rows"][2]["value"],"11.25")
        self.assertEqual(cursor.execute.call_count,3)
        self.assertEqual(cursor.execute.call_args_list[1].args[1:],("sale","Dim_Product"))
        self.assertIn("LEFT JOIN (SELECT t.[Product_ID_BK] AS [k0], MIN(t.[Group_Name])",cursor.execute.call_args.args[0])
        self.assertEqual(cursor.execute.call_args.args[1:],("0","2","11","0","1"))
        conn.close.assert_called_once();cursor.close.assert_called_once()

    def test_duplicate_relevant_destination_key_never_yields_report(self):
        req=self.request(self.confirm())
        conn,cursor=self.driver([("ابزار",Decimal("10"),2,2,1),("duplicate",Decimal("2"),1,1,2)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            with self.assertRaisesRegex(SourceConflict,"بیش از یک کلید مقصد"):self.preview(req)
        conn.close.assert_called_once()

    def test_stale_relation_or_group_or_table_blocks_before_sql(self):
        opt=self.confirm();req=self.request(opt)
        self.confirm_semantic(0,"dimension","کالای جدید",grain="یک ردیف برای هر کالا")
        with patch("app.source_reports.open_sqlserver") as connect:
            with self.assertRaises(SourceConflict): self.preview(req)
            new=self.listing()["related_groups"][0]
            self.assertNotEqual(new["expected_context"],opt["expected_context"])
            self.confirm_semantic(2,"category","دسته جدید")
            with self.assertRaises(SourceConflict):self.preview(self.request(new))
            newer=self.listing()["related_groups"][0]
            self.confirm_relation()
            with self.assertRaises(SourceConflict):self.preview(self.request(newer))
            connect.assert_not_called()

    def test_revoke_during_read_rejects_result(self):
        opt=self.confirm()
        def revoke():
            revision=self.rel.list(self.sid,self.snap)["relationships"][0]["revision"]
            self.rel.decide(self.sid,self.snap,self.rid,Decision(decision="rejected",expected_revision=revision))
        conn,_=self.driver([("ابزار",Decimal("5"),1,1,1)],on_query=revoke)
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            with self.assertRaises(SourceConflict):self.preview(self.request(opt))

    def test_target_drift_blocks_before_aggregate(self):
        req=self.request(self.confirm());conn,cursor=self.driver([],drift=True)
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            with self.assertRaisesRegex(SourceConflict,"اسکن"):self.preview(req)
        self.assertEqual(cursor.execute.call_count,2)

    def test_forged_relation_or_column_and_mixed_group_request(self):
        opt=self.confirm()
        with patch("app.source_reports.open_sqlserver") as connect:
            for change in ({"relation_id":"f"*32},{"column":1},{"expected_context":"0"*64}):
                with self.assertRaises(SourceConflict):self.preview(self.request(opt,**change))
            connect.assert_not_called()
        with self.assertRaises(ValidationError):
            PreviewRequest(expected_revision=1,expected_context="0"*64,group_column=1,group_revision=1,
                           related_group={"relation_id":"0"*32,"column":2,"expected_context":"0"*64})
        with self.assertRaises(ValidationError):
            PreviewRequest(expected_revision=1,expected_context="0"*64,
                           related_group={"relation_id":"bad","column":2,"expected_context":"0"*64})

    def test_multicolumn_exact_key_and_quote_safety(self):
        src,dst=dataset()["objects"]
        src["columns"].append(col("Region]ID","int",11))
        dst["columns"][2]["name"]="Region]ID"
        dst["name"]="Odd]Dimension";dst["schema"]="a]b"
        pairs=[{"source":"Product_ID","target":"Product_ID_BK"},{"source":"Region]ID","target":"Region]ID"}]
        definition=fixtures.signed_spec().model_dump(exclude={"expected_revision"})
        sql,params=compile_preview(src,definition,dimension=({"pairs":pairs},dst,dst["columns"][1]))
        self.assertIn("[a]]b].[Odd]]Dimension]",sql)
        self.assertIn("GROUP BY t.[Product_ID_BK], t.[Region]]ID]",sql)
        self.assertIn("f.[Product_ID]=d.[k0] AND f.[Region]]ID]=d.[k1]",sql)
        self.assertIn("WHERE t.[Product_ID_BK] IS NOT NULL AND t.[Region]]ID] IS NOT NULL",sql)
        self.assertEqual(params,["0","2","11","0","1"])
        dst["columns"][2]["type"]="varchar"
        self.assertFalse(related_pairs(src,dst,pairs))
        with self.assertRaises(SourceConflict):compile_preview(src,definition,dimension=({"pairs":pairs},dst,dst["columns"][1]))

    def test_integer_bit_group_and_sql_cardinality_on_fixture(self):
        # Execute the generated relational expression on SQLite after replacing only
        # SQL Server-specific dialect tokens. Real SQL Server is tested by the user.
        src,dst=dataset()["objects"]
        pairs=[{"source":"Product_ID","target":"Product_ID_BK"}]
        definition=fixtures.signed_spec().model_dump(exclude={"expected_revision"})
        sql,params=compile_preview(src,definition,dimension=({"pairs":pairs},dst,dst["columns"][1]))
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("ATTACH DATABASE ':memory:' AS sale")
            db.execute("CREATE TABLE sale.Fact_Invoice (Product_ID INTEGER, Net_Price INTEGER, Invoice_Status INTEGER, Is_Return INTEGER)")
            db.execute("CREATE TABLE sale.Dim_Product (Product_ID_BK INTEGER, Group_Name TEXT)")
            db.executemany("INSERT INTO sale.Fact_Invoice VALUES (?,?,?,?)",[(1,100,2,0),(1,20,11,1),(2,40,2,0),(3,5,2,0),(None,7,2,0),(4,9,2,0),(1,500,0,0)])
            db.executemany("INSERT INTO sale.Dim_Product VALUES (?,?)",[(1,"tools"),(2,None),(4,"tools"),(99,"x"),(99,"y")])
            query=sql.replace("TOP (101) ","").replace("COUNT_BIG","COUNT").replace(" OPTION (MAXDOP 1)","")
            rows=db.execute(query,params).fetchall()
            self.assertEqual(sum(r[1] for r in rows),141)
            self.assertEqual(sum(r[2] for r in rows),6)
            self.assertIn((None,12,2,2,0),rows)
            self.assertIn((None,40,1,1,1),rows)
            self.assertIn(("tools",89,3,3,1),rows)
            db.execute("INSERT INTO sale.Dim_Product VALUES (1,'other')")
            rows=db.execute(query,params).fetchall()
            self.assertEqual(sum(r[1] for r in rows),141)  # no multiplication even with duplicate
            self.assertEqual(sum(r[2] for r in rows),6)
            self.assertTrue(any(r[4]==2 for r in rows))
        dst["columns"][1]["type"]="bit"
        sql,_=compile_preview(src,definition,dimension=({"pairs":pairs},dst,dst["columns"][1]))
        self.assertIn("MIN(CAST(t.[Group_Name] AS tinyint))",sql)

    def test_cap_discovery_and_snapshot_isolation(self):
        self.confirm();self.confirm_semantic(3,"category","منطقه")
        with patch("app.source_metrics.MAX_RELATED_GROUPS",1):
            result=self.listing()
            self.assertEqual(len(result["related_groups"]),1)
            self.assertTrue(result["related_groups_truncated"])
        old=result["related_groups"][0]
        data=dataset();data["objects"][1]["columns"].append(col("New",ordinal=4))
        self.catalog._save(self.source,data)
        self.assertEqual(self.listing()["related_groups"],[])
        with patch("app.source_reports.open_sqlserver") as connect:
            with self.assertRaises(SourceConflict):self.preview(self.request(old))
            connect.assert_not_called()

    def diagnostic(self, target="sale.Dim_Product", column="Group_Name"):
        return self.store.list(self.sid,self.snap,1,related_target=target,related_column=column)["related_diagnostics"]

    def test_diagnostics_show_exact_prerequisites_and_ready_state(self):
        with patch("app.source_reports.open_sqlserver") as connect:
            first=self.diagnostic()["items"][0]
            self.assertEqual(first["direction"],"outgoing")
            self.assertEqual(first["decision"],"pending")
            self.assertTrue(any("رابطه تأیید" in issue for issue in first["issues"]))
            self.assertTrue(any("آزمون نمونه" in issue for issue in first["issues"]))
            self.assertFalse(first["columns"][0]["eligible"])
            self.confirm_relation()
            second=self.diagnostic()["items"][0]
            self.assertEqual(second["validation"],"sample_passed")
            self.assertTrue(any("جدول مقصد" in issue for issue in second["issues"]))
            self.confirm_semantic(0,"dimension","کالا",grain="یک ردیف")
            third=self.diagnostic()["items"][0]
            self.assertEqual(third["issues"],[])
            self.assertTrue(third["columns"][0]["issues"])
            self.confirm_semantic(2,"category","گروه کالا")
            last=self.diagnostic()["items"][0]
            self.assertTrue(last["columns"][0]["eligible"])
            self.assertEqual(last["columns"][0]["issues"],[])
            self.assertEqual(len(self.listing()["related_groups"]),1)
            connect.assert_not_called()

    def test_diagnostics_missing_and_reversed_relationship(self):
        with closing(self.rel._connect()) as db,db:
            db.execute("DELETE FROM source_relationships WHERE id=?",(self.rid,))
        missing=self.diagnostic()["items"][0]
        self.assertEqual(missing["direction"],"missing")
        self.assertTrue(any("رابطه مستقیم ثبت نشده" in issue for issue in missing["issues"]))
        self.assertEqual(missing["target_object_no"],2)
        self.rid=self.rel.manual(self.sid,self.snap,ManualRelation(source_name="sale.Dim_Product",
            target_name="sale.Fact_Invoice",pairs=[{"source":"Product_ID_BK","target":"Product_ID"}]))["id"]
        self.confirm_relation()
        self.confirm_semantic(0,"dimension","کالا",grain="یک ردیف")
        self.confirm_semantic(2,"category","گروه")
        reverse=self.diagnostic()["items"][0]
        self.assertEqual(reverse["direction"],"incoming")
        self.assertTrue(any("جهت رابطه" in issue for issue in reverse["issues"]))
        self.assertFalse(reverse["columns"][0]["eligible"])
        self.assertEqual(self.listing()["related_groups"],[])

    def test_diagnostics_metadata_boundaries_and_no_relaxed_eligibility(self):
        self.confirm()
        with closing(self.store._connect()) as db,db:
            # Simulate another company's catalog where a text column is too wide.
            import json
            dst=self.data["objects"][1]
            dst["columns"][1]["max_length_bytes"]=2000
            db.execute("UPDATE source_catalog_objects SET detail_json=? WHERE snapshot_id=? AND object_no=2",
                       (json.dumps(dst),self.snap))
        item=self.diagnostic()["items"][0]
        self.assertEqual(item["columns"][0]["max_length_bytes"],2000)
        self.assertTrue(any("طول فیزیکی" in issue for issue in item["columns"][0]["issues"]))
        self.assertEqual(self.listing()["related_groups"],[])
        self.assertTrue(self.diagnostic(column="not_found")["items"][0]["column_not_found"])
        self.assertIn("یافت نشد",self.diagnostic(target="absent")["message"])
        self.assertIn("ابتدا نام جدول",self.diagnostic(target="")["message"])
        self.assertIn("خود جدول",self.diagnostic(target="sale.Fact_Invoice")["message"])

    def test_diagnostics_default_is_bounded_and_stale_version_read_only(self):
        with patch("app.source_metrics.MAX_DIAGNOSTIC_RELATIONS",1):
            self.rel.manual(self.sid,self.snap,ManualRelation(source_name="sale.Dim_Product",
                target_name="sale.Fact_Invoice",pairs=[{"source":"Product_ID_BK","target":"Product_ID"}]))
            result=self.listing()["related_diagnostics"]
            self.assertEqual(result["total"],2)
            self.assertTrue(result["truncated"])
            self.assertEqual(len(result["items"]),1)
        changed=dataset()
        changed["objects"][1]["columns"].append(col("Extra",ordinal=4))
        self.catalog._save(self.source,changed)
        diagnostic=self.diagnostic()
        self.assertEqual(diagnostic["items"],[])
        self.assertIn("نسخه فعلی",diagnostic["message"])
