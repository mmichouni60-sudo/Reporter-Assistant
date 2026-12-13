import json
import unittest
from app.assistant_engine import conversation_input

class ConversationTests(unittest.TestCase):
    def test_independent_question(self):
        self.assertEqual(conversation_input("فروش سال ۱۴۰۵"), "فروش سال ۱۴۰۵")

    def test_follow_up(self):
        payload = json.loads(conversation_input("برای سال ۱۴۰۴", ["فروش سال ۱۴۰۵"]))
        self.assertEqual(payload["current_question"], "برای سال ۱۴۰۴")
        self.assertEqual(payload["previous_user_questions"], ["فروش سال ۱۴۰۵"])

    def test_limits(self):
        for history in [["valid"] * 4, ["x" * 1001], [""]]:
            with self.assertRaises(ValueError):
                conversation_input("current question", history)
