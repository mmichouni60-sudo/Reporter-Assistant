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


from unittest.mock import MagicMock, Mock
from concurrent.futures import ThreadPoolExecutor
from app.data_freshness import WatermarkCache

class WatermarkCacheTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.cache = WatermarkCache(clock=lambda: self.now)
        self.factory = MagicMock()
        self.cursor = self.factory.return_value.__enter__.return_value.cursor.return_value
        self.cursor.execute.return_value.fetchone.return_value = (20260924,)

    def test_expiry(self):
        self.assertEqual(self.cache.get(self.factory)["watermark_status"], "available")
        self.now = 299
        self.cache.get(self.factory)
        self.assertEqual(self.factory.call_count, 1)
        self.now = 300
        self.cursor.execute.return_value.fetchone.return_value = (20260925,)
        self.assertEqual(self.cache.get(self.factory)["latest_confirmed_sales_date_key"], 20260925)
        self.assertEqual(self.factory.call_count, 2)

    def test_retry(self):
        self.factory.side_effect = RuntimeError("test")
        self.assertEqual(self.cache.get(self.factory)["watermark_status"], "error")
        self.now = 29
        self.cache.get(self.factory)
        self.assertEqual(self.factory.call_count, 1)
        self.now = 30
        self.factory.side_effect = None
        self.assertEqual(self.cache.get(self.factory)["watermark_status"], "available")

    def test_concurrent_requests(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: self.cache.get(self.factory), range(20)))
        self.assertEqual(self.factory.call_count, 1)
        self.assertTrue(all(r["watermark_status"] == "available" for r in results))

    def test_factory_isolation(self):
        other = Mock(side_effect=RuntimeError("test"))
        self.cache.get(self.factory)
        self.assertEqual(self.cache.get(other)["watermark_status"], "error")
        self.assertEqual(self.cache.get(self.factory)["watermark_status"], "available")
