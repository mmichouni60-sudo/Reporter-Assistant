import unittest
from datetime import date
from app.data_freshness import freshness_metadata

class FreshnessTests(unittest.TestCase):
    def test_snapshot(self):
        result = freshness_metadata(20260924, today=date(2026, 12, 7))
        self.assertEqual(result["watermark_status"], "available")
        self.assertEqual(result["latest_confirmed_sales_date"], "2026-09-24")
        self.assertEqual(result["sales_age_days"], 74)
        self.assertEqual(result["etl_status"], "unknown")
        self.assertIsNone(result["last_successful_etl_at"])
        self.assertFalse(result["completeness_verified"])

    def test_empty(self):
        self.assertEqual(freshness_metadata(None)["watermark_status"], "empty")

    def test_failure(self):
        self.assertEqual(freshness_metadata(None, read_failed=True)["watermark_status"], "error")

    def test_invalid(self):
        self.assertEqual(freshness_metadata(20260230)["watermark_status"], "invalid")
        self.assertIsNone(freshness_metadata(20260230)["sales_age_days"])
