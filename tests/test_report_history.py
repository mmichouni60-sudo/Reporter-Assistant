from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from app.report_history import ReportHistory, history_store, MAX_SNAPSHOT_BYTES


def sample():
    return {"status": "ok", "title": "فروش خالص", "chart": "bar",
            "columns": ["Hierarch1", "Net_Sales_IRR"],
            "rows": [{"Hierarch1": "ابزار", "Net_Sales_IRR": "3437470291542.000"}],
            "column_metadata": [{"name": "Net_Sales_IRR", "kind": "amount", "unit": "IRR"}],
            "report_state": {"mode": "annual", "bounds": [14050101, 14050922], "dimension": "گروه کالا"},
            "data_freshness": {"latest_confirmed_sales_date_key": 20261213}, "row_count": 1,
            "sql": "SELECT ...", "truncated": False}


class ReportHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "archive" / "reports.sqlite3"
        self.store = ReportHistory(self.path)

    def test_empty_and_lazy_file_creation(self):
        self.assertFalse(self.path.exists())
        self.assertEqual(self.store.list(), {"items": [], "next_before_id": None})
        self.assertTrue(self.path.is_file())

    def test_saved_snapshot_survives_new_process(self):
        result = self.store.save("فروش سال ۱۴۰۵", sample())
        code = ("import json,sys; from app.report_history import ReportHistory; "
                "print(json.dumps(ReportHistory(sys.argv[1]).get(int(sys.argv[2])),ensure_ascii=True))")
        output = subprocess.check_output([sys.executable, "-c", code, str(self.path), str(result["id"])], text=True)
        read = json.loads(output)
        self.assertEqual(read["report"], sample())
        self.assertEqual(read["created_at"], result["created_at"])
        self.assertEqual(read["question"], "فروش سال ۱۴۰۵")

    def test_archived_state_can_drive_related_report(self):
        from app.conversation_reports import conversation_intent
        report_id = self.store.save("فروش سال ۱۴۰۵", sample())["id"]
        saved = ReportHistory(self.path).get(report_id)
        context = [{"question": saved["question"], "title": saved["report"]["title"],
                    "state": saved["report"]["report_state"]}]
        self.assertEqual(conversation_intent("همین گزارش را برای سال ۱۴۰۴ بده.", context),
                         ("annual", 1404, "گروه کالا", None))

    def test_order_pagination_and_metadata_only(self):
        ids = [self.store.save("گزارش شماره " + str(i), sample())["id"] for i in range(5)]
        first = self.store.list(2)
        self.assertEqual([item["id"] for item in first["items"]], ids[3:][::-1])
        self.assertNotIn("report", first["items"][0])
        self.assertNotIn("rows", first["items"][0])
        second = self.store.list(2, first["next_before_id"])
        third = self.store.list(2, second["next_before_id"])
        self.assertEqual([item["id"] for item in second["items"]], ids[1:3][::-1])
        self.assertEqual([item["id"] for item in third["items"]], ids[:1])
        self.assertIsNone(third["next_before_id"])

    def test_deletion_persists_and_ids_are_not_reused(self):
        first = self.store.save("فروش سال ۱۴۰۵", sample())["id"]
        self.assertTrue(self.store.delete(first))
        other = ReportHistory(self.path)
        self.assertIsNone(other.get(first))
        self.assertFalse(other.delete(first))
        self.assertGreater(other.save("فروش سال ۱۴۰۴", sample())["id"], first)

    def test_only_allowlisted_fields_are_saved(self):
        report = {**sample(), "api_key": "test-secret", "previous_reports": ["ignored"],
                  "memory_context": {"received_reports": 3}}
        report_id = self.store.save("فروش سال ۱۴۰۵", report)["id"]
        self.assertEqual(self.store.get(report_id)["report"], sample())

    def test_reject_unsuccessful_invalid_or_oversized_reports(self):
        for report in [
            {**sample(), "status": "needs_clarification"},
            {**sample(), "rows": [{}] * 201},
            {**sample(), "title": ""},
            {**sample(), "rows": [{"value": "x" * MAX_SNAPSHOT_BYTES}]},
        ]:
            with self.subTest(status=report["status"]), self.assertRaises(ValueError):
                self.store.save("فروش سال ۱۴۰۵", report)
        self.assertEqual(self.store.list()["items"], [])

    def test_invalid_page_parameters(self):
        for args in [(0,), (101,), (True,), (25, 0), (25, 2**63)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.store.list(*args)

    def test_configured_path(self):
        with patch.dict(os.environ, {"REPORT_HISTORY_DB": str(self.path)}):
            self.assertEqual(history_store().path, self.path)

    def test_existing_archive_is_migrated_without_losing_snapshot(self):
        import sqlite3
        self.path.parent.mkdir(parents=True)
        # A connection's context manager commits/rolls back but does not close it.
        # Close explicitly before accessing the migrated archive or removing it on Windows.
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("CREATE TABLE reports (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, question TEXT NOT NULL, title TEXT NOT NULL, row_count INTEGER NOT NULL, snapshot TEXT NOT NULL)")
            conn.execute("INSERT INTO reports(created_at, question, title, row_count, snapshot) VALUES (?, ?, ?, ?, ?)",
                         ("2026-12-17T17:00:00+00:00", "فروش سال ۱۴۰۵", sample()["title"], 1, json.dumps(sample())))
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")
        saved = self.store.get(1)
        self.assertEqual(saved["report"], sample())
        self.assertFalse(saved["favorite"])
        self.assertTrue(saved["can_rerun"])
        self.assertEqual(saved["usage_count"], 0)
        self.assertTrue(self.store.set_favorite(1, True))
        self.assertTrue(ReportHistory(self.path).get(1)["favorite"])

    def test_favorite_is_idempotent_and_filters_with_pagination(self):
        ids = [self.store.save("گزارش شماره " + str(i), sample())["id"] for i in range(3)]
        self.assertTrue(self.store.set_favorite(ids[0], True))
        self.assertTrue(self.store.set_favorite(ids[0], True))
        self.assertTrue(self.store.set_favorite(ids[2], True))
        first = self.store.list(1, view="favorites")
        self.assertEqual(first["items"][0]["id"], ids[2])
        self.assertEqual(self.store.list(1, first["next_before_id"], "favorites")["items"][0]["id"], ids[0])
        self.assertTrue(self.store.set_favorite(ids[2], False))
        self.assertEqual([r["id"] for r in self.store.list(view="favorites")["items"]], [ids[0]])
        self.assertFalse(self.store.set_favorite(999, True))

    def test_popularity_counts_open_and_successful_replay_only(self):
        first = self.store.save("فروش سال ۱۴۰۵", sample())["id"]
        second = self.store.save("فروش سال ۱۴۰۴", {**sample(), "report_state": None})["id"]
        self.assertEqual(self.store.list(view="popular")["items"], [])
        self.store.get(first)
        self.store.set_favorite(first, True)
        self.assertEqual(self.store.get(first)["usage_count"], 0)
        self.assertFalse(self.store.get(second)["can_rerun"])
        self.assertEqual(self.store.open(first)["usage_count"], 1)
        self.assertTrue(self.store.record_rerun(first))
        self.assertEqual(self.store.open(second)["usage_count"], 1)
        self.assertEqual([r["id"] for r in self.store.list(view="popular")["items"]], [first, second])
        self.assertEqual(self.store.get(first)["rerun"], 1)
        self.assertIsNone(self.store.open(999))
        self.assertFalse(self.store.record_rerun(999))
        self.assertTrue(self.store.delete(first))
        self.assertEqual(self.store.list(view="favorites")["items"], [])
        self.assertEqual([r["id"] for r in self.store.list(view="popular")["items"]], [second])
        with self.assertRaises(ValueError):
            self.store.list(25, second, "popular")
