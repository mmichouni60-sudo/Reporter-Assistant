import unittest
from io import BytesIO
from openpyxl import load_workbook
from app.report_formatter import column_metadata
from app.report_export import ExportReport, make_xlsx

class YearMetricsTests(unittest.TestCase):
    def test_year_amount(self):
        sql = "SELECT SUM(CASE WHEN d.jyear=1404 THEN f.Net_Price ELSE 0 END) AS Net_Sales_1404 FROM sale.Fact_Invoice f JOIN sale.Dim_Date d ON f.Creation_Date_ID=d.MiladiDateKey"
        self.assertEqual(column_metadata(sql)[0]["unit"], "IRR")

    def test_unrelated_source(self):
        self.assertEqual(column_metadata("SELECT SUM(Invoice_QTY) AS Net_Sales_1404 FROM sale.Fact_Invoice")[0]["kind"], "unknown")

    def test_export(self):
        r = ExportReport(title="comparison", columns=["Net_Sales_1404","Growth_Percent"], rows=[{"Net_Sales_1404":"123456789.000000","Growth_Percent":"44.885764"}], column_metadata=[{"name":"Net_Sales_1404","kind":"amount","unit":"IRR"},{"name":"Growth_Percent","kind":"percentage","unit":"%"}])
        s = load_workbook(BytesIO(make_xlsx(r)))["گزارش"]
        self.assertIn("۱۴۰۴", s["A1"].value)
        self.assertEqual(s["A2"].value, 123456789)
        self.assertEqual(s["B2"].number_format, "0.00")
        self.assertAlmostEqual(s["B2"].value, 44.885764)
