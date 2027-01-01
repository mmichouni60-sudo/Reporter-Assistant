"""Ordered multi-axis previews use approved metadata and cardinality guards."""
from contextlib import closing
from decimal import Decimal
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from pydantic import ValidationError
from app.data_sources import SourceConflict
from app.source_reports import (CalendarRange, PreviewRequest, PreviewUnavailable,
                                ResolvedAxis, compile_preview)
import test_source_time_reports as time_fixtures
import test_source_metrics as fixtures
from test_source_calendar import calendar_data
from test_source_relationships import col, obj


def related(option):
    return {"kind":"related", **{k:option[k] for k in ("relation_id","column","expected_context")}}


class MultiPreviewTests(TestCase):
    setUp=time_fixtures.TimePreviewTests.setUp
    saved=time_fixtures.TimePreviewTests.saved
    listing=time_fixtures.TimePreviewTests.listing
    decide=time_fixtures.TimePreviewTests.decide
    approve_sem=time_fixtures.TimePreviewTests.approve_sem
    approve_dependencies=time_fixtures.TimePreviewTests.approve_dependencies
    confirm_relation=time_fixtures.TimePreviewTests.confirm_relation
    sem_entry=time_fixtures.TimePreviewTests.sem_entry
    confirm=time_fixtures.TimePreviewTests.confirm
    product_option=time_fixtures.TimePreviewTests.product_option
    request=time_fixtures.TimePreviewTests.request
    preview=time_fixtures.TimePreviewTests.preview
    driver=time_fixtures.TimePreviewTests.driver

    def local(self,ordinal=3):
        c=next(c for c in self.listing()["columns"] if c["ordinal"]==ordinal)
        return {"kind":"column","column":ordinal,"revision":c["semantic"]["revision"]}

    def multi_spec(self,axes):
        return PreviewRequest(expected_revision=self.metric["revision"],
                              expected_context=self.metric["review_context"],groupings=axes)

    def test_invalid_request_shapes(self):
        a,b=self.local(),self.local(4)
        base={"expected_revision":1,"expected_context":"0"*64}
        for groups in ([],[a],[a,a],[a,b,a,b],[a,{"kind":"month"}],
                       [a,b|{"sql":"SELECT 1"}],[a,{"kind":"unknown"}]):
            with self.subTest(groups=groups),self.assertRaises(ValidationError):
                PreviewRequest(**base,groupings=groups)
        with self.assertRaises(ValidationError):
            PreviewRequest(**base,groupings=[a,b],group_column=3,group_revision=1)
        cal=self.confirm()
        for groups in ([{"kind":"month"},{"kind":"month"}],[a,{"kind":"month"}]):
            with self.assertRaises(ValidationError):
                self.request(cal,
                             groupings=groups,comparison_range={"start":"1405/01/01","end":"1405/01/02"})

    def test_month_and_product_rows_and_metadata(self):
        cal=self.confirm();p=self.product_option()
        req=self.request(cal,groupings=[{"kind":"month"},related(p)])
        conn,cursor=self.driver([(140501,"ابزار",Decimal("12.34"),3,2,1,1),
                                 (140501,None,Decimal("2"),1,1,0,1),
                                 (140501,None,Decimal("1"),1,1,1,1)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            r=self.preview(req)
        self.assertEqual([x["kind"] for x in r["group_columns"]],["month","related"])
        self.assertEqual(r["time_group"],"month")
        self.assertEqual(r["rows"][0],{"groups":[{"value":"1405/01"},{"value":"ابزار","relation_status":"matched"}],
                                      "value":"12.34","matched_rows":"3","non_null_rows":"2","calendar_days":2})
        self.assertEqual([x["groups"][1]["relation_status"] for x in r["rows"]],["matched","unmatched","matched"])
        self.assertEqual(cursor.execute.call_count,5)
        self.assertIn("TOP (501)",cursor.execute.call_args.args[0])
        self.assertIn("AS d1 ON",cursor.execute.call_args.args[0])
        self.assertEqual(cursor.execute.call_args.args[1:],("0","14050101","14050102","2","11","0","1"))

    def test_three_axes_two_columns_on_one_relation(self):
        self.product_option()
        self.sem_entry(2,3,"category","منطقه")
        opts=self.listing()["related_groups"]
        axes=[self.local(),related(next(o for o in opts if o["column"]==2)),
              related(next(o for o in opts if o["column"]==3))]
        conn,cursor=self.driver([(2,"ابزار",7,Decimal(100),3,3,1,1)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            r=self.preview(self.multi_spec(axes))
        self.assertEqual([g["value"] for g in r["rows"][0]["groups"]],["2","ابزار","7"])
        self.assertEqual(cursor.execute.call_count,3) # fact, product once, aggregate
        self.assertIn("AS d1 ON",cursor.execute.call_args.args[0])
        self.assertIn("AS d2 ON",cursor.execute.call_args.args[0])

    def test_compare_two_axes(self):
        cal=self.confirm();p=self.product_option()
        req=self.request(cal,groupings=[self.local(),related(p)],
                         comparison_range={"start":"1405/01/02","end":"1405/01/03"})
        conn,cursor=self.driver([(2,"ابزار",Decimal("100.125"),5,4,Decimal("150.1875"),6,5,1,1),
                                 (11,None,None,0,0,Decimal("42"),2,2,0,1)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            r=self.preview(req)
        self.assertTrue(r["comparison_range"]["overlap"])
        self.assertEqual(r["rows"][0]["change"],"50.0625")
        self.assertEqual(r["rows"][0]["growth_percent"],"50.00")
        self.assertIsNone(r["rows"][1]["change"])
        self.assertEqual(cursor.execute.call_args.args[1:],("0","0","14050101","14050102","14050102","14050103","2","11","0","1"))

    def test_stale_axis_and_edit_during_execution(self):
        p=self.product_option()
        req=self.multi_spec([self.local(),related(p)])
        with patch("app.source_reports.open_sqlserver") as connect:
            with self.assertRaises(SourceConflict):
                self.preview(self.multi_spec([self.local(),related(p)|{"expected_context":"0"*64}]))
            connect.assert_not_called()
        conn,_=self.driver([(2,"ابزار",Decimal(1),1,1,1)],
                           on_aggregate=lambda:self.sem_entry(2,2,"category","عنوان جدید"))
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            with self.assertRaises(SourceConflict):self.preview(req)

    def test_invalid_join_state_and_duplicate_group_stop(self):
        req=self.multi_spec([self.local(),related(self.product_option())])
        for rows,exception in (([(2,None,Decimal(1),1,1,2)],SourceConflict),
                               ([(2,"x",Decimal(1),1,1,0)],PreviewUnavailable),
                               ([(2,"x",Decimal(1),1,1,3)],PreviewUnavailable),
                               ([(2,"x",Decimal(1),1,1,1)]*2,PreviewUnavailable)):
            conn,_=self.driver(rows)
            with patch("app.source_reports.open_sqlserver",return_value=conn),self.assertRaises(exception):
                self.preview(req)

    def test_month_guard_and_empty_observed_combinations(self):
        req=self.request(self.confirm(),groupings=[{"kind":"month"},self.local()])
        for rows,exception in (([(140501,2,Decimal(1),1,1,2)],SourceConflict),
                               ([(140502,2,Decimal(1),1,1,1)],PreviewUnavailable)):
            conn,_=self.driver(rows)
            with patch("app.source_reports.open_sqlserver",return_value=conn),self.assertRaises(exception):
                self.preview(req)
        conn,_=self.driver([])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            self.assertEqual(self.preview(req)["rows"],[])

    def test_cap_rejects_entire_result(self):
        req=self.multi_spec([self.local(),related(self.product_option())])
        conn,_=self.driver([(2,"x",1,1,1,1),(11,"y",2,1,1,1)])
        with patch("app.source_reports.MAX_MULTI_GROUPS",1),patch("app.source_reports.open_sqlserver",return_value=conn):
            with self.assertRaisesRegex(SourceConflict,"ترکیب گروه‌ها"):self.preview(req)

    def test_relational_fixture_independent_dimensions_and_month(self):
        src,product,cal=calendar_data()["objects"]
        src["columns"].append(col("Customer_ID","bigint",12))
        customer=obj("Dim_Customer",[col("CustomerKey","bigint"),col("Region","nvarchar",2)])
        dimension=({"pairs":[{"source":"Product_ID","target":"Product_ID_BK"}]},product,product["columns"][1])
        dim2=({"pairs":[{"source":"Customer_ID","target":"CustomerKey"}]},customer,customer["columns"][1])
        calendar=({"pairs":[{"source":"Creation_Date_ID","target":"DayLink"}],"encoding":"jalali_yyyymmdd"},cal,cal["columns"][1])
        day=CalendarRange(relation_id="0"*32,column=2,expected_context="0"*64,start="1405/01/30",end="1405/02/01")
        axes=[ResolvedAxis("month","ماه"),ResolvedAxis("related","کالا",dimension=dimension),
              ResolvedAxis("related","منطقه",dimension=dim2)]
        definition=fixtures.signed_spec().model_dump(exclude={"expected_revision"})
        sql,params=compile_preview(src,definition,calendar=calendar,date_range=day,axes=axes)
        sql=sql.replace("TOP (501) ","").replace("COUNT_BIG","COUNT").replace(" OPTION (MAXDOP 1)","")
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("ATTACH DATABASE ':memory:' AS sale")
            db.execute("CREATE TABLE sale.Fact_Invoice (Product_ID INTEGER, Customer_ID INTEGER, Creation_Date_ID INTEGER, Net_Price INTEGER, Invoice_Status INTEGER, Is_Return INTEGER)")
            db.execute("CREATE TABLE sale.Dim_Product (Product_ID_BK INTEGER, Group_Name TEXT)")
            db.execute("CREATE TABLE sale.Dim_Customer (CustomerKey INTEGER, Region TEXT)")
            db.execute("CREATE TABLE sale.CompanyCalendar (DayLink INTEGER, PersianDay INTEGER)")
            db.executemany("INSERT INTO sale.Dim_Product VALUES (?,?)",[(1,"tools"),(2,"parts")])
            db.executemany("INSERT INTO sale.Dim_Customer VALUES (?,?)",[(1,"east"),(2,"west")])
            db.executemany("INSERT INTO sale.CompanyCalendar VALUES (?,?)",[(101,14050130),(102,14050131),(103,14050201)])
            db.executemany("INSERT INTO sale.Fact_Invoice VALUES (?,?,?,?,?,?)",
                [(1,1,101,100,2,0),(1,1,102,20,11,1),(2,2,103,40,2,0),(1,999,103,15,2,0),(1,1,101,1000,0,0)])
            rows=db.execute(sql,params).fetchall()
            self.assertEqual(set(rows),{(140501,"tools","east",80,2,2,1,1,1),
                                        (140502,"parts","west",40,1,1,1,1,1),
                                        (140502,"tools",None,15,1,1,1,0,1)})
            db.execute("INSERT INTO sale.Dim_Customer VALUES (1,'duplicate')")
            rows=db.execute(sql,params).fetchall()
            self.assertTrue(any(r[-2]==2 for r in rows))
            self.assertEqual(sum(r[3] for r in rows),135) # no fan-out even when invalid
