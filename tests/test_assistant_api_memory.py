"""Check the real FastAPI request/response memory contract (no DWH needed)."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.security import RateLimiter


class AssistantApiMemoryTests(TestCase):
    def setUp(self):
        isolated = TemporaryDirectory()
        self.addCleanup(isolated.cleanup)
        for context in (patch.dict("os.environ", {"REPORT_LICENSE_MODE": "development", "REPORT_LICENSE_FILE": ""}),
                        patch("app.licensing.PUBLIC_KEY_PATH", Path(isolated.name)/"absent.pem")):
            context.start()
            self.addCleanup(context.stop)
        limiter = patch("app.security.rate_limiter", RateLimiter())
        limiter.start()
        self.addCleanup(limiter.stop)
        audit_temp = TemporaryDirectory()
        self.addCleanup(audit_temp.cleanup)
        audit_env = patch.dict("os.environ", {"REPORT_AUDIT_DB": str(Path(audit_temp.name)/"audit.sqlite3"), "APP_ALLOWED_HOSTS": "testserver"})
        audit_env.start()
        self.addCleanup(audit_env.stop)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        archive = patch.dict("os.environ", {"APP_AUTH_MODE": "legacy", "REPORT_HISTORY_DB": str(Path(temp.name) / "history.sqlite3")})
        archive.start()
        self.addCleanup(archive.stop)
        self.client = TestClient(app)
        self.headers = {"x-api-key": "test-key"}
        self.payload = {
            "question": "همین گزارش را برای سال ۱۴۰۴ بده.",
            "previous_questions": ["فروش خالص سال ۱۴۰۵"],
            "previous_reports": [{
                "question": "فروش خالص سال ۱۴۰۵",
                "title": "گزارش سال ۱۴۰۵",
                "state": {"mode": "annual", "bounds": [14050101, 14050922], "dimension": "گروه کالا"},
            }],
        }

    def test_structured_state_reaches_engine_and_count_returns_to_ui(self):
        expected = {"status": "ok", "title": "گزارش", "columns": [], "rows": [], "report_state": {
            "mode": "annual", "bounds": [14040101, 14041229], "dimension": "گروه کالا",
        }}
        with patch.dict("os.environ", {"APP_API_KEY": "test-key"}), patch("app.main.ask_ai", return_value=expected) as ask:
            response = self.client.post("/api/assistant/ask", json=self.payload, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["report_state"], expected["report_state"])
        self.assertEqual(response.json()["memory_context"], {
            "received_questions": 1, "received_reports": 1, "received_structured_reports": 1,
        })
        self.assertEqual(ask.call_args.kwargs["previous_reports"][0].state.bounds, (14050101, 14050922))

    def test_legacy_context_counts_titles_but_not_structured_state(self):
        self.payload["previous_reports"][0].pop("state")
        with patch.dict("os.environ", {"APP_API_KEY": "test-key"}), patch("app.main.ask_ai", return_value={
            "status": "needs_clarification", "message": "ابتدا گزارش را اجرا کنید.",
        }):
            response = self.client.post("/api/assistant/ask", json=self.payload, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["memory_context"]["received_reports"], 1)
        self.assertEqual(response.json()["memory_context"]["received_structured_reports"], 0)

    def test_assistant_html_is_not_cached_and_loads_versioned_script(self):
        response = self.client.get("/assistant")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertIn("assistant.js?v=20261220-users1", response.text)
