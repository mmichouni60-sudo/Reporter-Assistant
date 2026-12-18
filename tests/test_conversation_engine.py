"""Integration with the actual SQL allowlist and assistant response contract."""
from unittest import TestCase
from unittest.mock import MagicMock, patch

from app.assistant_engine import ask
from app.conversation import ReportState


class ConversationEngineTests(TestCase):
    def test_ranked_follow_up_uses_fixed_template_without_model(self):
        state = ReportState(mode="ytd", bounds=(14040101, 14040922, 14050101, 14050922),
                            dimension="کالا", group="ابزار")
        previous = [{"question": "همین گزارش را به تفکیک کالا نمایش بده.",
                     "title": "مقایسه فروش گروه ابزار", "state": state}]
        factory = MagicMock()
        cursor = factory.return_value.__enter__.return_value.cursor.return_value
        cursor.execute.return_value = cursor
        cursor.fetchall.side_effect = [[(14040101, 20250321)], [(14040922, 20251213)],
                                       [(14050101, 20260321)], [(14050922, 20261213)]]
        cursor.description = [(c,) for c in ("Product_Code", "Product_Name", "Net_Sales_1404_IRR",
                                              "Net_Sales_1405_IRR", "Growth_Percent")]
        cursor.fetchmany.return_value = [("123", "کالای آزمایشی", 100, 120, 20)]
        with patch("app.assistant_engine.watermark_cache.get", return_value={
            "watermark_status": "available", "latest_confirmed_sales_date_key": 20261213,
            "completeness_verified": False,
        }), patch("app.assistant_engine.OpenAI") as model:
            response = ask("فقط ۱۰ کالای دارای بیشترین درصد رشد را نمایش بده.", factory,
                           previous_reports=previous)
        model.assert_not_called()
        self.assertEqual(response["status"], "ok")
        self.assertEqual(response["report_state"]["limit"], 10)
        self.assertEqual(response["report_state"]["group"], "ابزار")
        self.assertEqual(response["report_state"]["bounds"], list(state.bounds))
        self.assertIn("TOP 10", response["sql"].replace("TOP (10)", "TOP 10"))
        self.assertIn("N'ابزار'", response["sql"])
        self.assertIn("Growth_Percent DESC", response["sql"])
        self.assertIsNone(response["planning_model"])
        cursor.fetchmany.assert_called_once_with(11)

    def test_replay_uses_fixed_bounds_without_interpreting_question_or_calling_model(self):
        state = ReportState(mode="annual", bounds=(14050101, 14050922), dimension="گروه کالا")
        factory = MagicMock()
        cursor = factory.return_value.__enter__.return_value.cursor.return_value
        cursor.execute.return_value = cursor
        cursor.fetchall.side_effect = [[(14050101, 20260321)], [(14050922, 20261213)]]
        cursor.description = [("Hierarch1",), ("Net_Sales_IRR",)]
        cursor.fetchmany.return_value = [("ابزار", 123)]
        with patch("app.assistant_engine.watermark_cache.get", return_value={
            "watermark_status": "available", "latest_confirmed_sales_date_key": 20261214,
            "completeness_verified": False,
        }), patch("app.assistant_engine.OpenAI") as model, patch("app.assistant_engine.relative_intent") as relative:
            response = ask("همین گزارش را برای سال ۱۴۰۴ بده.", factory, replay_state=state)
        model.assert_not_called()
        relative.assert_not_called()
        self.assertEqual(response["status"], "ok")
        self.assertEqual(response["report_state"]["bounds"], [14050101, 14050922])
        self.assertIn("14050922", response["sql"])
        self.assertNotIn("14050923", response["sql"])
