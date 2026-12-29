"""Approved calendar-range previews, including independent product grouping."""
from contextlib import closing
from datetime import date
from decimal import Decimal
import re
import sqlite3
from unittest import TestCase
from unittest.mock import MagicMock, patch

from pydantic import ValidationError

from app.data_sources import SourceConflict
from app.source_relationships import Decision, ManualRelation, RelationshipStore
from app.source_reports import CalendarRange, PreviewRequest, SourcePreview, compile_preview, _METADATA_FIELDS
from app.source_semantics import SemanticEdit
from test_source_relationships import col, obj, good
from test_source_dimensions import dataset
import test_source_metrics as fixtures


def calendar_data():
    data=dataset()
    data["objects"][0]["columns"].append(col("Creation_Date_ID","int",11))
    data["objects"].append(obj("CompanyCalendar",[
        col("DayLink"),col("PersianDay","int",2),col("GregorianDay","date",3),
        col("DayText","nvarchar",4)]))
    return data


class CalendarTests(TestCase):
    saved=fixtures.MetricTests.saved
    listing=fixtures.MetricTests.listing
    decide=fixtures.MetricTests.decide
    approve_sem=fixtures.MetricTests.approve_sem
    approve_dependencies=fixtures.MetricTests.approve_dependencies

    def setUp(self):
        fixtures.MetricTests.setUp(self)
        self.data=calendar_data()
        self.snap=self.catalog._save(self.source,self.data)["snapshot"]["id"]
        self.sem.generate(self.sid,self.snap)
        self.rel=RelationshipStore(self.sources)
        self.approve_dependencies()
        with patch("app.data_sources.probe",return_value=True):
            self.sources.test(self.sid)
        self.metric=self.decide(self.saved())
        self.rid=self.rel.manual(self.sid,self.snap,ManualRelation(source_name="sale.Fact_Invoice",
            target_name="sale.CompanyCalendar",pairs=[{"source":"Creation_Date_ID","target":"DayLink"}]))["id"]

    def confirm_relation(self,rid=None):
        rid=rid or self.rid
        with patch("app.source_relationships.validate_live",return_value=good()):
            self.rel.validate(self.sid,self.snap,rid)
        revision=next(r["revision"] for r in self.rel.list(self.sid,self.snap)["relationships"] if r["id"]==rid)
        self.rel.decide(self.sid,self.snap,rid,Decision(decision="approved",expected_revision=revision))

    def sem_entry(self,number,ordinal,role,label,**kwargs):
        listing=self.sem.object(self.sid,self.snap,number)
        old=listing["table"] if ordinal==0 else next(c["semantic"] for c in listing["columns"] if c["ordinal"]==ordinal)
        saved=self.sem.edit(self.sid,self.snap,number,ordinal,SemanticEdit(label=label,role=role,
                        expected_revision=old["revision"] if old else 0,**kwargs))
        return self.sem.decide(self.sid,self.snap,number,ordinal,Decision(decision="approved",expected_revision=saved["revision"]))

    def confirm(self):
        self.confirm_relation()
        self.sem_entry(3,0,"dimension","تقویم",grain="یک ردیف برای هر روز")
        self.sem_entry(3,2,"jalali_day","روز شمسی")
        return self.listing()["calendar_options"][0]

    def product_option(self):
        rid=self.rel.manual(self.sid,self.snap,ManualRelation(source_name="sale.Fact_Invoice",
            target_name="sale.Dim_Product",pairs=[{"source":"Product_ID","target":"Product_ID_BK"}]))["id"]
        self.confirm_relation(rid)
        self.sem_entry(2,0,"dimension","کالا",grain="یک ردیف برای هر کالا")
        self.sem_entry(2,2,"category","گروه کالا")
        return self.listing()["related_groups"][0]

    def request(self,option,changes=None,**kwargs):
        req={k:option[k] for k in ("relation_id","column","expected_context")}
        req.update(start="۱۴۰۵/۰۱/۰۱",end="14050102")
        req.update(changes or {})
        return PreviewRequest(expected_revision=self.metric["revision"],expected_context=self.metric["review_context"],
                              date_range=req,**kwargs)

    def preview(self,request):
        return SourcePreview(self.sources).run(self.sid,self.snap,1,self.metric["id"],request)

    def driver(self,rows,*,days=None,drift=False,on_aggregate=None):
        if days is None:days=[(14050101,),(14050102,)]
        conn=MagicMock()
        cursor=conn.cursor.return_value
        def execute(sql,*params):
            if "FROM sys.tables" in sql:
                o=next(o for o in self.data["objects"] if (o["schema"],o["name"])==params)
                result=[] if drift and o["name"]=="CompanyCalendar" else [tuple(c[f] for f in _METADATA_FIELDS) for c in o["columns"]]
            elif re.match(r"SELECT TOP \(\d+\) (?:CAST\()?t\.",sql):
                result=days
            else:
                if on_aggregate:on_aggregate()
                result=rows
            cursor.fetchmany.return_value=result
            return cursor
        cursor.execute.side_effect=execute
        return conn,cursor

    def test_calendar_requires_explicit_reviewed_encoding_grain_and_relation(self):
        self.assertEqual(self.listing()["calendar_options"],[])
        self.confirm_relation()
        self.sem_entry(3,0,"dimension","تقویم")
        self.sem_entry(3,2,"jalali_day","روز شمسی")
        self.assertEqual(self.listing()["calendar_options"],[])
        self.sem_entry(3,0,"dimension","تقویم",grain="روز")
        self.sem_entry(3,2,"date_key","کلید")
        self.assertEqual(self.listing()["calendar_options"],[])
        self.sem_entry(3,2,"jalali_day","روز شمسی")
        opt=self.listing()["calendar_options"][0]
        self.assertEqual(opt["table"],"sale.CompanyCalendar")
        self.assertEqual(opt["encoding"],"jalali_yyyymmdd")
        self.sem_entry(3,3,"gregorian_day","روز میلادی")
        self.assertEqual({o["encoding"] for o in self.listing()["calendar_options"]},
                         {"gregorian_date","jalali_yyyymmdd"})
        with self.assertRaises(SourceConflict):
            self.sem_entry(3,4,"jalali_day","روز متنی")

    def test_inclusive_dates_and_parameter_order_with_related_group(self):
        cal=self.confirm();group=self.product_option()
        req=self.request(cal,related_group={k:group[k] for k in ("relation_id","column","expected_context")})
        conn,cursor=self.driver([("ابزار",Decimal("123.0001"),5,5,1,1)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            result=self.preview(req)
        self.assertEqual(result["date_range"]["days"],2)
        self.assertEqual(result["date_range"]["start"],"1405/01/01")
        self.assertEqual(result["date_range"]["table"],"sale.CompanyCalendar")
        self.assertEqual(result["related_table"],"sale.Dim_Product")
        self.assertEqual(result["rows"][0]["value"],"123.0001")
        self.assertEqual(cursor.execute.call_count,5)
        self.assertEqual(cursor.execute.call_args.args[1:],("0","14050101","14050102","2","11","0","1"))
        sql=cursor.execute.call_args.args[0]
        self.assertIn("AS d ON",sql);self.assertIn("AS cal ON",sql)
        self.assertIn("BETWEEN bounds.[start_day] AND bounds.[end_day]",sql)
        self.assertNotIn("14050101",sql)
        conn.close.assert_called_once()

    def test_no_date_mapping_or_duplicate_date_stops_whole_report(self):
        req=self.request(self.confirm())
        for rows in ([(Decimal(1),1,1,2)],[(Decimal(10),3,3,1),(Decimal(1),1,1,2)]):
            conn,_=self.driver(rows)
            with patch("app.source_reports.open_sqlserver",return_value=conn):
                with self.assertRaisesRegex(SourceConflict,"تاریخ بعضی ردیف"):self.preview(req)

    def test_range_requires_contiguous_unique_days_and_both_endpoints(self):
        req=self.request(self.confirm(),{"end":"1405/01/03"})
        for days in ([],[(14050101,),(14050103,)],[(14050101,),(14050102,),(14050102,),(14050103,)],
                     [(14050101,),(14050102,)]):
            conn,cursor=self.driver([],days=days)
            with patch("app.source_reports.open_sqlserver",return_value=conn):
                with self.assertRaises(SourceConflict):self.preview(req)
            self.assertEqual(cursor.execute.call_count,3)

    def test_jalali_month_and_year_transition_from_calendar(self):
        opt=self.confirm()
        for start,end,days in (("1405/06/31","1405/07/01",[(14050631,),(14050701,)]),
                               ("1404/12/29","1405/01/01",[(14041229,),(14050101,)]),
                               ("1403/12/29","1404/01/01",[(14031229,),(14031230,),(14040101,)])):
            req=self.request(opt,{"start":start,"end":end})
            conn,_=self.driver([],days=days)
            with patch("app.source_reports.open_sqlserver",return_value=conn):
                result=self.preview(req)
            self.assertEqual(result["date_range"]["days"],len(days))
            self.assertIsNone(result["rows"][0]["value"])
            self.assertEqual(result["rows"][0]["matched_rows"],"0")

    def test_invalid_bounds_and_forged_context_before_sql(self):
        opt=self.confirm()
        with patch("app.source_reports.open_sqlserver") as connect:
            for changes in ({"start":"1405/00/01"},{"end":"1405/07/31"},{"start":"1390/01/01"},
                            {"expected_context":"0"*64},{"column":1}):
                with self.assertRaises(SourceConflict):self.preview(self.request(opt,changes))
            connect.assert_not_called()
        for changes in ({"start":"1405/01/03"},{"end":"12; DROP"},{"end":14050103}):
            with self.assertRaises(ValidationError):self.request(opt,changes)

    def test_native_gregorian_dates_and_invalid_leap_day(self):
        self.confirm();self.sem_entry(3,3,"gregorian_day","روز میلادی")
        opt=next(o for o in self.listing()["calendar_options"] if o["encoding"]=="gregorian_date")
        req=self.request(opt,{"start":"2024-02-28","end":"2024/03/01"})
        conn,cursor=self.driver([(Decimal(0),1,1,1)],days=[(date(2024,2,28),),(date(2024,2,29),),(date(2024,3,1),)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            result=self.preview(req)
        self.assertEqual(result["date_range"]["days"],3)
        self.assertIn("MIN(CAST(t.[GregorianDay] AS date))",cursor.execute.call_args.args[0])
        self.assertEqual(cursor.execute.call_args.args[1:4],("0","2024-02-28","2024-03-01"))
        with patch("app.source_reports.open_sqlserver") as connect:
            with self.assertRaises(SourceConflict):self.preview(self.request(opt,{"start":"2025/02/29","end":"2025/03/01"}))
            connect.assert_not_called()

    def test_revocation_or_drift_blocks_result(self):
        opt=self.confirm();req=self.request(opt)
        conn,cursor=self.driver([],drift=True)
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            with self.assertRaisesRegex(SourceConflict,"اسکن"):self.preview(req)
        self.assertEqual(cursor.execute.call_count,2)
        conn,_=self.driver([(Decimal(1),1,1,1)],on_aggregate=lambda:self.sem_entry(3,2,"jalali_day","عنوان جدید"))
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            with self.assertRaises(SourceConflict):self.preview(req)
        with patch("app.source_reports.open_sqlserver") as connect:
            with self.assertRaises(SourceConflict):self.preview(req)
            connect.assert_not_called()

    def test_calendar_cap_and_snapshot_scope(self):
        opt=self.confirm()
        self.sem_entry(3,3,"gregorian_day","روز میلادی")
        with patch("app.source_metrics.MAX_RELATED_GROUPS",1):
            result=self.listing()
            self.assertEqual(len(result["calendar_options"]),1)
            self.assertTrue(result["calendar_options_truncated"])
        data=calendar_data();data["objects"][2]["columns"].append(col("Extra",ordinal=5))
        self.catalog._save(self.source,data)
        self.assertEqual(self.listing()["calendar_options"],[])
        with patch("app.source_reports.open_sqlserver") as connect:
            with self.assertRaises(SourceConflict):self.preview(self.request(opt))
            connect.assert_not_called()

    def test_range_size_limit(self):
        req=self.request(self.confirm())
        with patch("app.source_reports.MAX_CALENDAR_DAYS",1):
            # Mock fetch with two rows; no aggregation must happen.
            conn,cursor=self.driver([])
            with patch("app.source_reports.open_sqlserver",return_value=conn):
                with self.assertRaisesRegex(SourceConflict,"۳۶۶۰"):self.preview(req)
            self.assertEqual(cursor.execute.call_count,3)

    def test_sql_fixture_filter_and_group_no_fanout(self):
        src,product,cal=calendar_data()["objects"]
        day=CalendarRange(relation_id="0"*32,column=2,expected_context="0"*64,start="1405/01/01",end="1405/01/02")
        dimension=({"pairs":[{"source":"Product_ID","target":"Product_ID_BK"}]},product,product["columns"][1])
        calendar=({"pairs":[{"source":"Creation_Date_ID","target":"DayLink"}],"encoding":"jalali_yyyymmdd"},cal,cal["columns"][1])
        sql,params=compile_preview(src,fixtures.signed_spec().model_dump(exclude={"expected_revision"}),
                                  dimension=dimension,calendar=calendar,date_range=day)
        # SQL Server dialect tokens only are adapted to SQLite for relational testing.
        query=sql.replace("TOP (101) ","").replace("COUNT_BIG","COUNT").replace(" OPTION (MAXDOP 1)","")
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("ATTACH DATABASE ':memory:' AS sale")
            db.execute("CREATE TABLE sale.Fact_Invoice (Product_ID INTEGER, Creation_Date_ID INTEGER, Net_Price INTEGER, Invoice_Status INTEGER, Is_Return INTEGER)")
            db.execute("CREATE TABLE sale.Dim_Product (Product_ID_BK INTEGER, Group_Name TEXT)")
            db.execute("CREATE TABLE sale.CompanyCalendar (DayLink INTEGER, PersianDay INTEGER)")
            db.executemany("INSERT INTO sale.Dim_Product VALUES (?,?)",[(1,"tools"),(2,"parts")])
            db.executemany("INSERT INTO sale.CompanyCalendar VALUES (?,?)",[(101,14050101),(102,14050102),(103,14050103)])
            db.executemany("INSERT INTO sale.Fact_Invoice VALUES (?,?,?,?,?)",
                [(1,101,100,2,0),(1,102,20,11,1),(2,102,40,2,0),(2,103,50,2,0),(1,101,1000,0,0)])
            rows=db.execute(query,params).fetchall()
            self.assertEqual(rows,[("parts",40,1,1,1,1),("tools",80,2,2,1,1)])
            db.execute("INSERT INTO sale.CompanyCalendar VALUES (101,14050101)")
            rows=db.execute(query,params).fetchall()
            self.assertEqual(sum(r[1] for r in rows),120)
            self.assertTrue(any(r[-1]==2 for r in rows))
            db.execute("INSERT INTO sale.Fact_Invoice VALUES (1,999,1,2,0)")
            rows=db.execute(query,params).fetchall()
            self.assertEqual(sum(r[2] for r in rows if r[-1]==2),2)
