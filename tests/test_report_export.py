import unittest
from io import BytesIO
from openpyxl import load_workbook
from app.report_export import ExportReport, make_xlsx

class ExportTests(unittest.TestCase):
    def test_snapshot(self):
        report = ExportReport(title="فروش", columns=["code", "amount"], rows=[{"code":"00123","amount":"1853202213092.000000"},{"code":"=1+1","amount":"123456789012345678.123"}], column_metadata=[{"name":"amount","kind":"amount"}], currency="IRR", truncated=True)
        book = load_workbook(BytesIO(make_xlsx(report)))
        sheet = book["گزارش"]
        self.assertTrue(sheet.sheet_view.rightToLeft)
        self.assertEqual(sheet.max_row, 3)
        self.assertEqual(sheet["A2"].value, "00123")
        self.assertEqual(sheet["A3"].data_type, "s")
        self.assertEqual(sheet["B2"].value, 1853202213092)
        self.assertEqual(sheet["B3"].value, "123456789012345678.123")
        self.assertTrue(book["مشخصات"]["B4"].value)

    def test_empty(self):
        book = load_workbook(BytesIO(make_xlsx(ExportReport(title="empty", columns=["x"], rows=[]))))
        self.assertEqual(book["گزارش"].max_row, 1)
