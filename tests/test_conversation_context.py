import json
import unittest
from app.conversation import context_payload
from app.assistant_engine import conversation_input


class ConversationContextTests(unittest.TestCase):
    def test_successful_report_context(self):
        report = {"question": "فروش سال ۱۴۰۵", "title": "فروش خالص سال ۱۴۰۵"}
        payload = json.loads(conversation_input("همین گزارش برای سال قبل", [], [report]))
        self.assertEqual(payload["previous_reports"], [report])

    def test_reject_extra_fields(self):
        with self.assertRaises(ValueError):
            context_payload([{"question": "فروش سال ۱۴۰۵", "title": "فروش", "rows": []}])

    def test_context_limit(self):
        with self.assertRaises(ValueError):
            context_payload([{"question": "فروش سال ۱۴۰۵", "title": "فروش"}] * 4)

    def test_legacy_question(self):
        self.assertEqual(conversation_input("فروش سال ۱۴۰۵"), "فروش سال ۱۴۰۵")
