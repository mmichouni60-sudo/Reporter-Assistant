"""Calendar month grouping and two-period conditional aggregates."""
from contextlib import closing
from datetime import date
from decimal import Decimal
import re
import sqlite3
from unittest import TestCase
from unittest.mock import MagicMock, patch

from pydantic import ValidationError

from app.data_sources import SourceConflict
from app.source_metrics import MetricEdit
from app.source_reports import (CalendarRange, DateBounds, PreviewRequest, PreviewUnavailable,
                                compile_preview, _comparison_values, _METADATA_FIELDS)
import test_source_calendar as calendar_fixtures
from test_source_calendar import calendar_data
import test_source_metrics as fixtures


def bounds(start="1405/01/02",end="1405/01/03"):
    return {"start":start,"end":end}


class TimePreviewTests(TestCase):
    # Reuse setup/helpers without inheriting tests or importing a TestCase directly.
    setUp=calendar_fixtures.CalendarTests.setUp
    saved=calendar_fixtures.CalendarTests.saved
    listing=calendar_fixtures.CalendarTests.listing
    decide=calendar_fixtures.CalendarTests.decide
    approve_sem=calendar_fixtures.CalendarTests.approve_sem
    approve_dependencies=calendar_fixtures.CalendarTests.approve_dependencies
    confirm_relation=calendar_fixtures.CalendarTests.confirm_relation
    sem_entry=calendar_fixtures.CalendarTests.sem_entry
    confirm=calendar_fixtures.CalendarTests.confirm
    product_option=calendar_fixtures.CalendarTests.product_option
    request=calendar_fixtures.CalendarTests.request
    preview=calendar_fixtures.CalendarTests.preview

    def driver(self, rows, *, first=None, second=None, on_aggregate=None):
        first=[(14050101,),(14050102,)] if first is None else first
        second=[(14050102,),(14050103,)] if second is None else second
        conn=MagicMock()
        cursor=conn.cursor.return_value
        periods=iter([first,second])
        def execute(sql,*params):
            if "FROM sys.tables" in sql:
                o=next(o for o in self.data["objects"] if (o["schema"],o["name"])==params)
                result=[tuple(c[f] for f in _METADATA_FIELDS) for c in o["columns"]]
            elif re.match(r"SELECT TOP \(\d+\) (?:CAST\()?t\.",sql):
                result=next(periods)
            else:
                if on_aggregate:on_aggregate()
                result=rows
            cursor.fetchmany.return_value=result
            return cursor
        cursor.execute.side_effect=execute
        return conn,cursor

    def test_request_modes_cannot_bypass_calendar_or_combine_groupings(self):
        opt=self.confirm()
        base={"expected_revision":1,"expected_context":"0"*64}
        for extra in ({"time_group":"month"},{"comparison_range":bounds()},{"time_group":"year"}):
            with self.assertRaises(ValidationError):PreviewRequest(**(base|extra))
        for extra in ({"time_group":"month","comparison_range":bounds()},
                      {"time_group":"month","group_column":3,"group_revision":1},
                      {"time_group":"month","related_group":{k:opt[k] for k in ("relation_id","column","expected_context")}},
                      {"comparison_range":bounds("1405/01/03","1405/01/02")},
                      {"comparison_range":bounds()|{"sql":"SELECT 1"}}):
            with self.assertRaises(ValidationError):self.request(opt,**extra)

    def test_monthly_empty_months_partial_days_and_year_label(self):
        opt=self.confirm()
        req=self.request(opt,{"start":"1404/12/29","end":"1405/01/02"},time_group="month")
        conn,cursor=self.driver([(140501,Decimal("100.23"),3,2,1)],first=[(14041229,),(14050101,),(14050102,)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            result=self.preview(req)
        self.assertEqual(result["group_label"],"ماه شمسی")
        self.assertEqual(result["date_range"]["days"],3)
        self.assertEqual(result["time_group"],"month")
        self.assertEqual(result["rows"],[
            {"group":"1404/12","calendar_days":1,"value":None,"matched_rows":"0","non_null_rows":"0"},
            {"group":"1405/01","calendar_days":2,"value":"100.23","matched_rows":"3","non_null_rows":"2"}])
        self.assertIn("(cal.[group_value]/100)",cursor.execute.call_args.args[0])
        self.assertEqual(cursor.execute.call_args.args[1:],("0","14041229","14050102","2","11","0","1"))

    def test_monthly_empty_count_is_zero_and_native_month_is_from_approved_date(self):
        self.confirm();self.sem_entry(3,3,"gregorian_day","تاریخ میلادی")
        opt=next(o for o in self.listing()["calendar_options"] if o["encoding"]=="gregorian_date")
        self.metric=self.decide(self.saved(MetricEdit(label="ردیف فروش",calculation="count_rows",expected_revision=0)))
        req=self.request(opt,{"start":"2024/02/29","end":"2024/03/01"},time_group="month")
        conn,cursor=self.driver([],first=[(date(2024,2,29),),(date(2024,3,1),)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            result=self.preview(req)
        self.assertEqual(result["group_label"],"ماه میلادی")
        self.assertEqual([r["group"] for r in result["rows"]],["2024/02","2024/03"])
        self.assertEqual([r["value"] for r in result["rows"]],["0","0"])
        self.assertIn("YEAR(cal.[group_value])*100+MONTH(cal.[group_value])",cursor.execute.call_args.args[0])

    def test_monthly_invalid_date_unknown_month_and_duplicate_result_rejected(self):
        req=self.request(self.confirm(),time_group="month")
        for rows,exception in ([(None,Decimal(10),1,1,2)],SourceConflict), ([(140502,Decimal(10),1,1,1)],PreviewUnavailable), ([(140501,Decimal(10),1,1,1)]*2,PreviewUnavailable):
            conn,_=self.driver(rows)
            with patch("app.source_reports.open_sqlserver",return_value=conn):
                with self.assertRaises(exception):self.preview(req)

    def test_month_limit_preflight_includes_empty_months(self):
        req=self.request(self.confirm(),{"start":"1405/01/31","end":"1405/02/01"},time_group="month")
        conn,cursor=self.driver([],first=[(14050131,),(14050201,)])
        with patch("app.source_reports.MAX_GROUPS",1),patch("app.source_reports.open_sqlserver",return_value=conn):
            with self.assertRaisesRegex(SourceConflict,"تعداد ماه"):self.preview(req)
        self.assertEqual(cursor.execute.call_count,3)

    def test_comparison_grouped_one_statement_counts_and_exact_change(self):
        opt=self.confirm();group=self.product_option()
        req=self.request(opt,related_group={k:group[k] for k in ("relation_id","column","expected_context")},
                         comparison_range=bounds())
        conn,cursor=self.driver([
            ("ابزار",Decimal("100.125"),5,4,Decimal("150.1875"),6,5,1,1),
            (None,None,0,0,Decimal("42"),2,2,0,1),
            (None,Decimal("-5"),1,1,Decimal("2"),1,1,1,1)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            result=self.preview(req)
        self.assertEqual(cursor.execute.call_count,6)
        self.assertEqual(cursor.execute.call_args.args[1:],("0","0","14050101","14050102","14050102","14050103","2","11","0","1"))
        sql=cursor.execute.call_args.args[0]
        self.assertIn("SUM(CASE WHEN cal.[group_value] BETWEEN bounds.[start_day]",sql)
        self.assertIn("SUM(CASE WHEN cal.[group_value] BETWEEN bounds.[compare_start]",sql)
        self.assertEqual(sql.count("AS cal ON"),1)
        self.assertEqual(result["comparison_range"],{"start":"1405/01/02","end":"1405/01/03","days":2,"equal_days":True,"overlap":True})
        a,b,c=result["rows"]
        self.assertEqual((a["change"],a["growth_percent"],a["comparison_matched_rows"]),("50.0625","50.00","6"))
        self.assertEqual(b["relation_status"],"unmatched")
        self.assertIsNone(b["change"]);self.assertIsNone(b["growth_percent"])
        self.assertEqual(c["change"],"7");self.assertIsNone(c["growth_percent"])

    def test_compare_different_length_and_empty_both_periods(self):
        req=self.request(self.confirm(),comparison_range=bounds("1405/01/03","1405/01/03"))
        conn,_=self.driver([],second=[(14050103,)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            result=self.preview(req)
        self.assertFalse(result["comparison_range"]["equal_days"])
        self.assertFalse(result["comparison_range"]["overlap"])
        r=result["rows"][0]
        self.assertIsNone(r["value"]);self.assertIsNone(r["comparison_value"])
        self.assertEqual((r["matched_rows"],r["comparison_matched_rows"]),("0","0"))
        self.assertIsNone(r["change"]);self.assertIsNone(r["growth_percent"])

    def test_comparison_bad_second_range_or_gap_blocks_before_aggregate(self):
        opt=self.confirm()
        with patch("app.source_reports.open_sqlserver") as connect:
            with self.assertRaises(SourceConflict):
                self.preview(self.request(opt,comparison_range=bounds("1405/07/31","1405/08/01")))
            connect.assert_not_called()
        req=self.request(opt,comparison_range=bounds("1405/01/02","1405/01/04"))
        conn,cursor=self.driver([],second=[(14050102,),(14050104,)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            with self.assertRaisesRegex(SourceConflict,"فاصله"):self.preview(req)
        self.assertEqual(cursor.execute.call_count,4)

    def test_comparison_rejects_bad_calendar_or_dimension_and_stale_review(self):
        opt=self.confirm();group=self.product_option()
        req=self.request(opt,comparison_range=bounds(),
                         related_group={k:group[k] for k in ("relation_id","column","expected_context")})
        for row in (("x",Decimal(1),1,1,Decimal(2),1,1,1,2),
                    ("x",Decimal(1),1,1,Decimal(2),1,1,2,1)):
            conn,_=self.driver([row])
            with patch("app.source_reports.open_sqlserver",return_value=conn):
                with self.assertRaises(SourceConflict):self.preview(req)
        conn,_=self.driver([("x",Decimal(1),1,1,Decimal(2),1,1,1,1)],
                           on_aggregate=lambda:self.sem_entry(3,2,"jalali_day","عنوان جدید"))
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            with self.assertRaises(SourceConflict):self.preview(req)

    def test_exact_delta_growth_and_zero_or_negative_baseline(self):
        self.assertEqual(_comparison_values("99999999999999999999999999999999999999","10000000000000000000000000000000000001"),
                         ("-89999999999999999999999999999999999998","-90.00"))
        self.assertEqual(_comparison_values("3","4"),("1","33.33"))
        self.assertEqual(_comparison_values("0","5"),("5",None))
        self.assertEqual(_comparison_values("-10","5"),("15",None))
        self.assertEqual(_comparison_values("100","0"),("-100","-100.00"))
        self.assertEqual(_comparison_values("100","100"),("0","0.00"))
        self.assertEqual(_comparison_values(None,"5"),(None,None))

    def test_relational_fixture_monthly_and_overlapping_comparison_all_calculations(self):
        src,product,cal=calendar_data()["objects"]
        day=CalendarRange(relation_id="0"*32,column=2,expected_context="0"*64,start="1405/01/30",end="1405/02/01")
        compare=DateBounds(start="1405/02/01",end="1405/02/02")
        dimension=({"pairs":[{"source":"Product_ID","target":"Product_ID_BK"}]},product,product["columns"][1])
        calendar=({"pairs":[{"source":"Creation_Date_ID","target":"DayLink"}],"encoding":"jalali_yyyymmdd"},cal,cal["columns"][1])
        def adapt(sql):
            return sql.replace("TOP (101) ","").replace("COUNT_BIG","COUNT").replace(" OPTION (MAXDOP 1)","")
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("ATTACH DATABASE ':memory:' AS sale")
            db.execute("CREATE TABLE sale.Fact_Invoice (Invoice_ID INTEGER, Product_ID INTEGER, Creation_Date_ID INTEGER, Net_Price INTEGER, Invoice_Status INTEGER, Is_Return INTEGER)")
            db.execute("CREATE TABLE sale.Dim_Product (Product_ID_BK INTEGER, Group_Name TEXT COLLATE NOCASE)")
            db.execute("CREATE TABLE sale.CompanyCalendar (DayLink INTEGER, PersianDay INTEGER)")
            db.executemany("INSERT INTO sale.Dim_Product VALUES (?,?)",[(1,"tools"),(2,"parts"),(3,"other")])
            db.executemany("INSERT INTO sale.CompanyCalendar VALUES (?,?)",[(101,14050130),(102,14050131),(103,14050201),(104,14050202)])
            db.executemany("INSERT INTO sale.Fact_Invoice VALUES (?,?,?,?,?,?)",
                [(7,1,101,100,2,0),(7,1,102,20,11,1),(8,1,103,40,2,0),(8,1,104,50,2,0),(9,2,104,10,2,0),(9,3,101,15,2,0),(10,1,101,1000,0,0)])
            signed=fixtures.signed_spec().model_dump(exclude={"expected_revision"})
            sql,params=compile_preview(src,signed,calendar=calendar,date_range=day,time_group="month")
            self.assertEqual(db.execute(adapt(sql),params).fetchall(),[(140501,95,3,3,1),(140502,40,1,1,1)])
            sql,params=compile_preview(src,signed,dimension=dimension,calendar=calendar,date_range=day,comparison_range=compare)
            self.assertEqual(db.execute(adapt(sql),params).fetchall(),[
                ("other",15,1,1,None,0,0,1,1),("parts",None,0,0,10,1,1,1,1),("tools",120,3,3,90,2,2,1,1)])
            for calc,ordinal,expected in (("count_rows",None,(4,3)),("count_distinct",1,(3,2)),("sum",2,(175,100))):
                spec=MetricEdit(label=calc,calculation=calc,value_column=ordinal,conditions=[{"column":3,"values":["2","11"]}],
                                aggregation_confirmed=calc=="sum",expected_revision=0).model_dump(exclude={"expected_revision"})
                q,p=compile_preview(src,spec,calendar=calendar,date_range=day,comparison_range=compare)
                r=db.execute(adapt(q),p).fetchone()
                self.assertEqual((r[0],r[3]),expected)
            db.execute("INSERT INTO sale.CompanyCalendar VALUES (103,14050201)")
            self.assertTrue(any(r[-1]==2 for r in db.execute(adapt(sql),params).fetchall()))
            db.execute("INSERT INTO sale.Fact_Invoice VALUES (11,1,999,1,2,0)")
            self.assertTrue(any(r[-1]==2 for r in db.execute(adapt(sql),params).fetchall()))
