import unittest
from app.report_formatter import column_metadata

class CompactAliasTests(unittest.TestCase):
    def test_compact_sales(self):
        self.assertEqual(column_metadata("SELECT SUM(f.Net_Price) AS NetSales1405 FROM sale.Fact_Invoice f")[0]["kind"], "amount")

    def test_compact_growth(self):
        self.assertEqual(column_metadata("SELECT 12.5 AS GrowthPercent")[0]["kind"], "percentage")

    def test_unrelated_sales_alias(self):
        self.assertEqual(column_metadata("SELECT SUM(f.Invoice_QTY) AS NetSales1405 FROM sale.Fact_Invoice f")[0]["kind"], "unknown")
