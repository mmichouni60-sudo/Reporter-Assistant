import unittest
from app.report_period import comparable_ytd, rolling_days

class CalendarCursor:
    dates = {14040101:20250321,14040922:20251213,14050101:20260321,14050922:20261213,14050921:20261212}
    def execute(self, sql, value):
        self.rows = [(j,m) for j,m in self.dates.items() if (j if "WHERE DateID" in sql else m)==value]
        return self
    def fetchall(self):
        return self.rows

class ReportPeriodTests(unittest.TestCase):
    def test_comparable(self):
        result = comparable_ytd(CalendarCursor(),20261213)
        self.assertEqual(result["previous"]["end"],14040922)
        self.assertEqual(result["current"]["days"],268)
        self.assertTrue(result["equal_days"])
    def test_rolling(self):
        result = rolling_days(CalendarCursor(),20261213,2)
        self.assertEqual(result.start,14050921)
        self.assertEqual(result.days,2)
    def test_missing(self):
        with self.assertRaises(ValueError):
            comparable_ytd(CalendarCursor(),20261214)
    def test_invalid_window(self):
        with self.assertRaises(ValueError):
            rolling_days(CalendarCursor(),20261213,0)
