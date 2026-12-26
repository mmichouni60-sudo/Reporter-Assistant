import json
import unittest

from app.conversation import ReportState, context_payload
from app.conversation_reports import (
    conversation_intent, resolve_conversation_report, ConversationClarification,
    state_from_periods,
)


class CalendarCursor:
    dates = {
        14040101: 20250321, 14040922: 20251213, 14041229: 20260320,
        14050101: 20260321, 14050922: 20261213,
    }

    def execute(self, sql, value):
        self.rows = [(j, m) for j, m in self.dates.items()
                     if (j if "WHERE DateID" in sql else m) == value]
        return self

    def fetchall(self):
        return self.rows


class StructuredMemoryTests(unittest.TestCase):
    def setUp(self):
        self.reports = []
        self.watermark = 20261213

    def report(self, question):
        intent = conversation_intent(question, self.reports)
        plan, periods, state = resolve_conversation_report(CalendarCursor(), self.watermark, intent)
        # Round-trip over the same JSON structure used by the browser.
        self.reports = json.loads(json.dumps(context_payload(
            (self.reports + [{"question": question, "title": plan["title"], "state": state}])[-3:]
        ), ensure_ascii=False))
        return plan, periods, state

    def annual_pair(self):
        self.report("مبلغ فروش خالص سال ۱۴۰۵ به تفکیک گروه کالا چقدر است؟")
        self.report("همین گزارش را برای سال ۱۴۰۴ بده.")

    def compare(self):
        self.annual_pair()
        return self.report("حالا این دو سال را با هم مقایسه کن و درصد رشد را نمایش بده.")

    def test_full_six_step_chain(self):
        self.annual_pair()
        self.assertEqual(self.reports[0]["state"]["bounds"], [14050101, 14050922])
        self.assertEqual(self.reports[1]["state"]["bounds"], [14040101, 14041229])
        plan, periods, state = self.report("حالا این دو سال را با هم مقایسه کن و درصد رشد را نمایش بده.")
        self.assertEqual(state.bounds, (14040101, 14040922, 14050101, 14050922))
        self.assertTrue(periods["equal_days"])
        self.assertEqual(periods["current"]["days"], 268)
        self.assertIn("Net_Sales_1404_IRR", plan["sql"])
        self.assertIn("Net_Sales_1405_IRR", plan["sql"])
        self.report("فقط گروه ابزار را نمایش بده.")
        self.report("همین گزارش را به تفکیک کالا نمایش بده.")
        plan, _, final = self.report("فقط ۱۰ کالای دارای بیشترین درصد رشد را نمایش بده.")
        self.assertEqual(final.bounds, state.bounds)
        self.assertEqual(final.group, "ابزار")
        self.assertEqual(final.dimension, "کالا")
        self.assertEqual(final.limit, 10)
        self.assertIn("p.Hierarch1 = N'ابزار'", plan["sql"])
        self.assertIn("GROUP BY p.Company_ID, p.Product_ID, p.Product_Code, p.Product_Name", plan["sql"])
        self.assertIn("ORDER BY Growth_Percent DESC", plan["sql"])
        self.assertIn("NULLIF", plan["sql"])
        self.assertEqual(plan["chart"], "table")

    def test_frozen_period_after_watermark_changes(self):
        _, _, state = self.compare()
        self.watermark = 20261214
        _, _, filtered = self.report("فقط گروه ابزار را نمایش بده.")
        self.assertEqual(filtered.bounds, state.bounds)

    def test_current_annual_is_not_labelled_complete(self):
        plan, periods, _ = self.report("مبلغ فروش خالص سال ۱۴۰۵ به تفکیک گروه کالا چقدر است؟")
        self.assertEqual(periods["current"]["end"], 14050922)
        self.assertNotIn("کامل", plan["title"])
        self.assertIn("1405/09/22", plan["title"])

    def test_reject_unsafe_state(self):
        for kwargs in [
            {"bounds": [14050101, 14050922], "group": "ابزار'; DROP TABLE"},
            {"bounds": [14050101, 14050922], "limit": 201},
            {"bounds": ["14050101", 14050922]},
            {"bounds": [14050101, 14051322]},
            {"bounds": [14050101, 14050922], "sql": "SELECT ..."},
        ]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                ReportState(mode="annual", **kwargs)

    def test_reject_stale_period_beyond_watermark(self):
        _, _, state = self.compare()
        with self.assertRaises(ValueError):
            resolve_conversation_report(CalendarCursor(), 20261212, ("fixed", state))

    def test_unsupported_constraints_not_silently_discarded(self):
        self.annual_pair()
        self.assertIsNone(conversation_intent("حالا این دو سال را با هم مقایسه کن و فقط ماه آذر را نمایش بده", self.reports))
        self.assertIsNone(conversation_intent("فروش ناخالص سال ۱۴۰۵", self.reports))

    def test_missing_context_clarifies(self):
        with self.assertRaises(ConversationClarification):
            conversation_intent("فقط گروه ابزار را نمایش بده.", [])

    def test_no_reuse_older_state_if_last_report_is_unsupported(self):
        self.annual_pair()
        self.reports.append({"question": "گزارش دیگر", "title": "گزارش دیگر"})
        with self.assertRaises(ConversationClarification):
            conversation_intent("فقط گروه ابزار را نمایش بده.", self.reports)

    def test_relative_report_state_uses_resolved_dates(self):
        state = state_from_periods(("ytd", None, "کالا", "افت"), {
            "previous": {"start": 14040101, "end": 14040922},
            "current": {"start": 14050101, "end": 14050922},
        })
        history = [{"title": "گزارش افت", "question": "بیشترین افت فروش کالا", "state": state}]
        _, refined = conversation_intent("فقط گروه ابزار را نمایش بده.", history)
        self.assertEqual(refined.ranking, "افت")
        self.assertEqual(refined.bounds, state.bounds)
