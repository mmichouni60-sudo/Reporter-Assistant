import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
from fastapi import HTTPException
from app.ai_provider import request_plan

class MissingModel(Exception):
    status_code = 404
    code = "model_not_found"

@patch.dict("os.environ", {"OPENAI_MODEL":"primary", "OPENAI_FALLBACK_MODEL":"backup"})
class ProviderTests(unittest.TestCase):
    def client(self):
        c = Mock()
        c.responses.create.return_value = SimpleNamespace(output_text='{"sql":"","title":"","chart":"none","clarification":"test"}')
        return c

    def test_primary(self):
        c = self.client()
        self.assertEqual(request_plan(c)[1], "primary")
        c.responses.create.assert_called_once_with(model="primary")

    def test_missing_model_fallback(self):
        c = self.client()
        c.responses.create.side_effect = [MissingModel(), c.responses.create.return_value]
        self.assertEqual(request_plan(c)[1], "backup")
        self.assertEqual(c.responses.create.call_count, 2)

    def test_network_no_fallback(self):
        c = self.client()
        c.responses.create.side_effect = RuntimeError("secret")
        with self.assertRaises(HTTPException) as ctx:
            request_plan(c)
        self.assertNotIn("secret", ctx.exception.detail)
        c.responses.create.assert_called_once()

    def test_invalid_plan(self):
        c = self.client()
        c.responses.create.return_value.output_text = "{}"
        with self.assertRaises(HTTPException):
            request_plan(c)
        c.responses.create.assert_called_once()
