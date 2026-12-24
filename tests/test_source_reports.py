from decimal import Decimal
from unittest import TestCase
from unittest.mock import MagicMock, patch

from pydantic import ValidationError

from app.data_sources import SourceConflict, SourceNotFound
from app.source_metrics import MetricEdit
from app.source_reports import (PreviewRequest, SourcePreview, PreviewUnavailable,
                                compile_preview, _METADATA_FIELDS, MAX_GROUPS, QUERY_TIMEOUT)
import test_source_metrics as fixtures


class PreviewTests(TestCase):
    # Reuse setup helpers, not the earlier test cases.
    setUp = fixtures.MetricTests.setUp
    saved = fixtures.MetricTests.saved
    listing = fixtures.MetricTests.listing
    decide = fixtures.MetricTests.decide
    approve_sem = fixtures.MetricTests.approve_sem
    approve_dependencies = fixtures.MetricTests.approve_dependencies

    def _tested(self):
        with patch("app.data_sources.probe",return_value=True):
            self.sources.test(self.sid)

    def approved(self):
        self.approve_dependencies()
        self._tested()
        return self.decide(self.saved())

    def request(self,m,**kwargs):
        return PreviewRequest(**({"expected_revision":m["revision"],"expected_context":m["review_context"]}|kwargs))

    def preview(self,m,spec=None,**kwargs):
        return SourcePreview(self.sources).run(self.sid,self.snap,1,m["id"],spec or self.request(m),**kwargs)

    def driver(self, rows, *, metadata=None, on_query=None):
        obj=fixtures.metric_data()["objects"][0]
        if metadata is None:
            metadata=[tuple(c[field] for field in _METADATA_FIELDS) for c in obj["columns"]]
        conn=MagicMock()
        cursor=conn.cursor.return_value
        def execute(sql,*params):
            if "FROM sys.tables" in sql:
                cursor.fetchmany.return_value=metadata
            else:
                if on_query: on_query()
                cursor.fetchmany.return_value=rows
            return cursor
        cursor.execute.side_effect=execute
        return conn,cursor

    def test_signed_sum_sql_bound_exact_decimal_and_counts(self):
        m=self.approved()
        conn,cursor=self.driver([(Decimal("1234567890123456789.1200"),42,40)])
        with patch("app.source_reports.open_sqlserver",return_value=conn) as connect:
            result=self.preview(m)
        self.assertEqual(result["label"],"فروش خالص")
        self.assertEqual(result["unit"],"ریال")
        self.assertEqual(result["rows"],[{"group":None,"value":"1234567890123456789.1200","matched_rows":"42","non_null_rows":"40"}])
        meta,agg=cursor.execute.call_args_list
        self.assertEqual(meta.args[1:],("sale","Fact_Invoice"))
        sql,*params=agg.args
        self.assertIn("SUM(CASE WHEN f.[Is_Return] IN (CAST(? AS bit))",sql)
        self.assertIn("ELSE -CAST(f.[Net_Price] AS decimal(38,0)) END",sql)
        self.assertIn("WHERE f.[Invoice_Status] IN (CAST(? AS int),CAST(? AS int)) AND f.[Is_Return] IN (CAST(? AS bit),CAST(? AS bit))",sql)
        self.assertEqual(params,["0","2","11","0","1"])
        self.assertEqual(conn.timeout,QUERY_TIMEOUT)
        self.assertIn("OPTION (MAXDOP 1)",sql)
        self.assertEqual(cursor.execute.call_count,2)
        conn.close.assert_called_once();cursor.close.assert_called_once()
        self.assertEqual(connect.call_args.args[0]["id"],self.sid)
        self.assertNotIn("sql",result);self.assertNotIn("secret",str(result))

    def test_compiler_escapes_catalog_identifiers_and_binds_text_and_decimal(self):
        obj=fixtures.metric_data()["objects"][0]
        obj["schema"]="a]b";obj["name"]="Odd]Name"
        obj["columns"][7]["name"]="x]y"
        obj["columns"][1]["scale"]=4
        value="x'); DROP TABLE Z;--"
        spec=fixtures.signed_spec(conditions=[{"column":8,"values":[value]},{"column":9,"values":["0001.20"]}])
        sql,params=compile_preview(obj,spec.model_dump(exclude={"expected_revision"}))
        self.assertIn("FROM [a]]b].[Odd]]Name] AS f",sql)
        self.assertIn("f.[x]]y] IN (?)",sql)
        self.assertIn("CAST(? AS decimal(6,2))",sql)
        self.assertIn("decimal(38,4)",sql)
        self.assertNotIn(value,sql)
        self.assertEqual(params,["0",value,"1.2","0","1"])
        obj["columns"][1]["computed"]=True
        with self.assertRaises(SourceConflict):compile_preview(obj,spec.model_dump(exclude={"expected_revision"}))

    def test_all_calculations_and_empty_sum_vs_zero_count(self):
        self.approve_dependencies();self.approve_sem(1,"identifier","شناسه");self._tested()
        for calc,col,value,aggregate in [("sum",2,None,"SUM(CAST(f.[Net_Price] AS decimal(38,0)))"),
                                        ("count_rows",None,0,"COUNT_BIG(*) AS [metric_value]"),
                                        ("count_distinct",1,0,"COUNT_BIG(DISTINCT f.[Invoice_ID])")]:
            m=self.decide(self.saved(MetricEdit(label=calc,calculation=calc,value_column=col,
                                               aggregation_confirmed=calc=="sum",expected_revision=0)))
            conn,cursor=self.driver([(value,0,0)])
            with patch("app.source_reports.open_sqlserver",return_value=conn):
                result=self.preview(m)
            self.assertIn(aggregate,cursor.execute.call_args.args[0])
            self.assertEqual(result["rows"][0]["value"],None if value is None else "0")

    def test_group_only_approved_semantic_roles_and_limits(self):
        m=self.approved()
        s=self.approve_sem(8,"category","گروه")
        self.assertTrue(next(c for c in self.listing()["columns"] if c["ordinal"]==8)["can_group"])
        req=self.request(m,group_column=8,group_revision=s["revision"])
        conn,cursor=self.driver([(None,Decimal("0"),1,1),("ابزار",Decimal("10.2"),4,3)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            result=self.preview(m,req)
        sql=cursor.execute.call_args.args[0]
        self.assertIn("SELECT TOP (101) f.[Customer_Name]",sql)
        self.assertIn("GROUP BY f.[Customer_Name] ORDER BY f.[Customer_Name]",sql)
        self.assertEqual(result["group_label"],"گروه")
        self.assertIsNone(result["rows"][0]["group"]);self.assertEqual(result["rows"][1]["group"],"ابزار")
        self.assertEqual(result["rows"][1]["value"],"10.2")
        conn,cursor=self.driver([("x",Decimal("1"),1,1)]*(MAX_GROUPS+1))
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            with self.assertRaisesRegex(SourceConflict,"۱۰۰"):self.preview(m,req)
        self.approve_sem(8,"description","نام مشتری")
        with patch("app.source_reports.open_sqlserver") as connect:
            with self.assertRaises(SourceConflict):self.preview(m,req)
            connect.assert_not_called()

    def test_pending_rejected_stale_wrong_version_and_unknown_scope(self):
        self.approve_dependencies();self._tested();m=self.saved()
        with patch("app.source_reports.open_sqlserver") as connect:
            with self.assertRaises(SourceConflict):self.preview(m)
            m=self.decide(m)
            with self.assertRaises(SourceConflict):self.preview(m,self.request(m,expected_revision=1))
            self.approve_sem(2,"amount","مبلغ جدید",unit="ریال")
            with self.assertRaises(SourceConflict):self.preview(m)
            m=self.decide(self.listing()["metrics"][0])
            other=self.sources.save(self.spec.model_copy(update={"name":"Other"}))
            with self.assertRaises(SourceNotFound):
                SourcePreview(self.sources).run(other["id"],self.snap,1,m["id"],self.request(m))
            changed=fixtures.metric_data()
            changed["objects"][0]["columns"].append(fixtures.col("Extra",ordinal=10))
            self.catalog._save(self.source,changed)
            with self.assertRaises(SourceConflict):self.preview(m)
            connect.assert_not_called()

    def test_untested_or_disabled_source_never_connects(self):
        self.approve_dependencies();m=self.decide(self.saved())
        with patch("app.source_reports.open_sqlserver") as connect:
            with self.assertRaises(SourceConflict):self.preview(m)
            self.sources.save(self.spec.model_copy(update={"enabled":False}),self.sid)
            with self.assertRaises(SourceConflict):self.preview(m)
            connect.assert_not_called()

    def test_drift_blocks_query_and_closes_connection(self):
        m=self.approved()
        conn,cursor=self.driver([],metadata=[])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            with self.assertRaisesRegex(SourceConflict,"اسکن"):self.preview(m)
        self.assertEqual(cursor.execute.call_count,1)
        conn.close.assert_called_once();cursor.close.assert_called_once()

    def test_revocation_during_sql_discards_result_and_allows_next_attempt(self):
        m=self.approved()
        conn,cursor=self.driver([(Decimal("10"),3,3)],on_query=lambda:self.decide(m,"rejected"))
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            with self.assertRaises(SourceConflict):self.preview(m)
        current=self.decide(self.listing()["metrics"][0])
        conn,cursor=self.driver([(Decimal("10"),3,3)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            self.assertEqual(self.preview(current)["rows"][0]["value"],"10")

    def test_driver_error_redaction_and_next_request(self):
        m=self.approved()
        with patch("app.source_reports.open_sqlserver",side_effect=RuntimeError("secret SQL data")):
            with self.assertRaises(PreviewUnavailable) as err:self.preview(m)
        self.assertNotIn("secret",str(err.exception))
        conn,cursor=self.driver([(Decimal("0"),1,1)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            self.assertEqual(self.preview(m)["rows"][0]["value"],"0")

    def test_only_structured_request(self):
        m={"expected_revision":2,"expected_context":"a"*64}
        for extra in ({"sql":"SELECT *"}, {"expected_revision":True},{"group_column":1},
                      {"group_revision":1},{"group_column":0,"group_revision":1},{"expected_context":"x"}):
            with self.assertRaises(ValidationError):PreviewRequest(**(m|extra))

    def test_process_concurrency_bound(self):
        from app.source_reports import _PREVIEW_LOCK
        m=self.approved()
        with patch("app.source_reports.open_sqlserver") as connect:
            _PREVIEW_LOCK.acquire()
            try:
                with self.assertRaises(SourceConflict):self.preview(m)
            finally:_PREVIEW_LOCK.release()
            connect.assert_not_called()
