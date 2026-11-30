import unittest
from decimal import Decimal
from unittest.mock import Mock
from app.report_calculator import growth_percent, share_percent, average
from app.data_freshness import read_watermark, freshness_metadata
from app.report_formatter import column_metadata
from app.business_rules import report_currency

class ReportModulesTests(unittest.TestCase):
    def test_growth(self):
        self.assertEqual(growth_percent("200", "100"), Decimal("100"))

    def test_zero_growth_base(self):
        self.assertIsNone(growth_percent(10, 0))

    def test_share(self):
        self.assertEqual(share_percent(25, 100), Decimal("25"))

    def test_zero_share_base(self):
        self.assertIsNone(share_percent(25, 0))

    def test_average(self):
        self.assertEqual(average(["0.1", "0.2", None]), Decimal("0.15"))

    def test_empty_average(self):
        self.assertIsNone(average([]))

    def test_watermark(self):
        cursor = Mock()
        cursor.execute.return_value.fetchone.return_value = (20261020,)
        self.assertEqual(read_watermark(cursor), 20261020)
        self.assertFalse(freshness_metadata(20261020)["completeness_verified"])

    def test_missing_watermark(self):
        cursor = Mock()
        cursor.execute.return_value.fetchone.return_value = (None,)
        self.assertIsNone(read_watermark(cursor))

    def test_amount_metadata(self):
        sql = "SELECT SUM(f.Net_Price) AS Net_Sales_IRR FROM sale.Fact_Invoice f"
        self.assertEqual(column_metadata(sql)[0]["unit"], "IRR")
        self.assertEqual(report_currency(sql), "IRR")

    def test_quantity_metadata(self):
        sql = "SELECT SUM(f.Invoice_QTY) AS Net_QTY FROM sale.Fact_Invoice f"
        self.assertEqual(column_metadata(sql)[0]["kind"], "quantity")
        self.assertIsNone(report_currency(sql))

    def test_percentage_metadata(self):
        sql = "SELECT SUM(f.Net_Price) AS Growth_Percent FROM sale.Fact_Invoice f"
        self.assertEqual(column_metadata(sql)[0]["unit"], "%")

if __name__ == "__main__":
    unittest.main()
