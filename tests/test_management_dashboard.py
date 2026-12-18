import unittest
from decimal import Decimal
from unittest.mock import MagicMock, patch

from app.management_dashboard import (
    DASHBOARD_SQL, DashboardDataError, DashboardPeriodError, dashboard_parameters,
    dashboard_periods, load_dashboard, summarize_dashboard, MAX_AGGREGATE_ROWS,
)


def periods():
    return {
        "current": {"start": 14050101, "end": 14050922, "start_miladi": 20260321, "end_miladi": 20261213, "days": 268},
        "previous": {"start": 14040101, "end": 14040922, "start_miladi": 20250321, "end_miladi": 20251213, "days": 268},
        "equal_days": True, "leap_day_clamped": False,
    }


def rows():
    return [
        (1, 1, 1, "ابزار", Decimal("9007199254740993.000001"), Decimal("3.000001"), 5),
        (0, 1, 1, "ابزار", Decimal("4000000000000000"), Decimal("0"), 4),
        (1, 9, 0, None, Decimal("10"), Decimal("5"), 2),
        (0, 9, 2, None, Decimal("3"), Decimal("7"), 2),
        (1, 2, 1, "تاسیسات", Decimal("10"), Decimal("20"), 1),
    ]


class ManagementDashboardTests(unittest.TestCase):
    def test_exact_totals_groups_and_months_reconcile(self):
        r=summarize_dashboard(rows(),periods(),{"watermark_status":"available"})
        o=r["overview"]
        self.assertEqual(o["current"]["net_sales"],"9007199254740985.000000")
        self.assertEqual(o["previous"]["net_sales"],"3999999999999996")
        self.assertEqual(o["current"]["line_count"],8)
        self.assertEqual(o["previous"]["line_count"],6)
        self.assertEqual(o["change_amount"],"5007199254740989.000000")
        self.assertEqual(len(o["monthly"]),9)
        self.assertEqual(o["monthly"][0]["current"]["net_sales"],"9007199254740990.000000")
        self.assertIsNone(o["monthly"][2]["current"]["net_sales"])
        self.assertEqual({g["classification"] for g in r["groups"]},{"known","unclassified","ambiguous"})
        self.assertEqual(sum(Decimal(g["current"]["net_sales"] or "0") for g in r["groups"]),Decimal(o["current"]["net_sales"]))
        self.assertFalse(any("brand" in str(g).lower() for g in r["groups"]))

    def test_growth_requires_data_both_periods_and_positive_baseline(self):
        r=summarize_dashboard([(0,1,1,"الف",10,10,1),(1,1,1,"الف",15,0,1),(1,1,1,"ب",20,0,1),(0,1,1,"ج",1,2,1),(1,1,1,"ج",2,0,1)],periods(),{})
        groups={g["name"]:g for g in r["groups"]}
        self.assertIsNone(groups["الف"]["growth_percent"])
        self.assertIsNone(groups["ب"]["growth_percent"])
        self.assertIsNone(groups["ب"]["change_amount"])
        self.assertIsNone(groups["ج"]["growth_percent"])
        self.assertIsNone(r["overview"]["growth_percent"])
        self.assertEqual(groups["الف"]["change_amount"],"15")

    def test_zero_and_missing_distinct(self):
        r=summarize_dashboard([],periods(),{})
        self.assertIsNone(r["overview"]["current"]["net_sales"])
        self.assertEqual(r["overview"]["current"]["line_count"],0)
        self.assertEqual(r["groups"],[])
        r=summarize_dashboard([(1,1,1,"الف",5,5,2),(0,1,1,"الف",5,0,1)],periods(),{})
        self.assertEqual(r["overview"]["current"]["net_sales"],"0")
        self.assertEqual(r["overview"]["growth_percent"],"-100.00")

    def test_bounds_and_dimension_dedup_in_parameterized_query(self):
        self.assertEqual(dashboard_parameters(periods()),(20260321,20261213,"1405","1404",20260321,20261213,20250321,20251213))
        self.assertEqual(DASHBOARD_SQL.count("?"),len(dashboard_parameters(periods())))
        self.assertIn("GROUP BY Product_ID_BK",DASHBOARD_SQL)
        self.assertIn("LEFT JOIN product_groups",DASHBOARD_SQL)
        self.assertIn("Invoice_Status IN (2,11)",DASHBOARD_SQL)
        self.assertIn("f.Net_Price",DASHBOARD_SQL)
        self.assertNotIn("Effective_Net_Price",DASHBOARD_SQL)

    def test_latest_and_historical_year_resolved_using_calendar(self):
        cursor=MagicMock()
        with patch("app.management_dashboard._lookup",return_value=(14050922,20261213)), patch("app.management_dashboard.comparable_ytd",return_value=periods()) as compare:
            self.assertEqual(dashboard_periods(cursor,20261213),periods())
            compare.assert_called_with(cursor,20261213)
            cursor.execute.return_value.fetchall.return_value=[(14041229,20260320)]
            self.assertEqual(dashboard_periods(cursor,20261213,1404),periods())
            compare.assert_called_with(cursor,20260320)
            with self.assertRaises(DashboardPeriodError):
                dashboard_periods(cursor,20261213,1406)
            cursor.execute.return_value.fetchall.return_value=[]
            with self.assertRaises(DashboardPeriodError):
                dashboard_periods(cursor,20261213,1390)

    def test_reject_oversized_or_invalid_aggregates(self):
        with self.assertRaises(DashboardDataError):
            summarize_dashboard([None]*(MAX_AGGREGATE_ROWS+1),periods(),{})
        with self.assertRaises(DashboardDataError):
            summarize_dashboard([(1,10,1,"الف",1,0,1)],periods(),{})

    def test_single_aggregate_query_and_connection_closed_on_success_and_failure(self):
        conn=MagicMock()
        cursor=conn.cursor.return_value
        cursor.execute.return_value.fetchmany.return_value=rows()
        freshness={"latest_confirmed_sales_date_key":20261213}
        with patch("app.management_dashboard.dashboard_periods",return_value=periods()):
            r=load_dashboard(lambda:conn,freshness)
            self.assertEqual(r["year"],1405)
            conn.close.assert_called_once()
            cursor.execute.assert_called_with(DASHBOARD_SQL,*dashboard_parameters(periods()))
            cursor.execute.return_value.fetchmany.assert_called_with(MAX_AGGREGATE_ROWS+1)
        conn.reset_mock()
        cursor.execute.side_effect=RuntimeError("db issue")
        with self.assertRaises(RuntimeError):
            load_dashboard(lambda:conn,freshness)
        conn.close.assert_called_once()
