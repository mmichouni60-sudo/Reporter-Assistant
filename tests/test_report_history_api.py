from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
from app.main import app
from app.security import RateLimiter


class ReportHistoryApiTests(TestCase):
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
        env = patch.dict("os.environ", {
            "APP_API_KEY": "test-key",
            "APP_AUTH_MODE": "legacy",
            "REPORT_HISTORY_DB": str(Path(temp.name) / "history.sqlite3"),
        })
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)
        self.headers = {"x-api-key": "test-key"}
        self.question = {"question": "فروش خالص سال ۱۴۰۵"}
        self.report = {"status": "ok", "title": "فروش خالص", "chart": "table",
                       "columns": ["Net_Sales_IRR"], "rows": [{"Net_Sales_IRR": "12345.678"}],
                       "report_state": {"mode": "annual", "bounds": [14050101, 14050922]},
                       "data_freshness": {"latest_confirmed_sales_date_key": 20261213}}

    def save(self):
        with patch("app.main.ask_ai", return_value=self.report):
            response = self.client.post("/api/assistant/ask", json=self.question, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        storage = response.json()["history_storage"]
        self.assertEqual(storage["status"], "saved")
        return storage["id"]

    def test_save_reopen_without_dwh_or_model_and_delete(self):
        report_id = self.save()
        with patch("app.main.ask_ai", side_effect=AssertionError("no model")), patch("app.main.connect", side_effect=AssertionError("no DWH")):
            client = TestClient(app)
            listed = client.get("/api/reports/history", headers=self.headers)
            self.assertEqual(listed.status_code, 200)
            self.assertEqual(listed.json()["items"][0]["id"], report_id)
            self.assertEqual(listed.headers["cache-control"], "no-store")
            path = f"/api/reports/history/{report_id}"
            saved = client.get(path, headers=self.headers)
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(saved.json()["report"], self.report)
            self.assertEqual(saved.json()["question"], self.question["question"])
            self.assertEqual(saved.headers["cache-control"], "no-store")
            self.assertEqual(client.delete(path, headers=self.headers).status_code, 204)
            self.assertEqual(client.get(path, headers=self.headers).status_code, 404)
            self.assertEqual(client.delete(path, headers=self.headers).status_code, 404)

    def test_all_history_routes_require_key(self):
        report_id = self.save()
        for method, path in [("GET", "/api/reports/history"), ("GET", f"/api/reports/history/{report_id}"),
                             ("DELETE", f"/api/reports/history/{report_id}")]:
            with self.subTest(method=method, path=path):
                self.assertEqual(self.client.request(method, path).status_code, 401)
                self.assertEqual(self.client.request(method, path, headers={"x-api-key": "wrong"}).status_code, 401)
        self.assertEqual(self.client.get(f"/api/reports/history/{report_id}", headers=self.headers).status_code, 200)

    def test_clarification_is_not_saved(self):
        with patch("app.main.ask_ai", return_value={"status": "needs_clarification", "message": "توضیح لازم است"}):
            response = self.client.post("/api/assistant/ask", json=self.question, headers=self.headers)
        self.assertEqual(response.json()["status"], "needs_clarification")
        self.assertNotIn("history_storage", response.json())
        self.assertEqual(self.client.get("/api/reports/history", headers=self.headers).json()["items"], [])

    def test_archive_failure_preserves_report_response(self):
        with patch("app.main.ask_ai", return_value=self.report), patch("app.main.history_store", side_effect=OSError("failed")):
            response = self.client.post("/api/assistant/ask", json=self.question, headers=self.headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["rows"], self.report["rows"])
            self.assertEqual(response.json()["history_storage"]["status"], "unavailable")
            self.assertEqual(self.client.get("/api/reports/history", headers=self.headers).status_code, 503)

    def test_page_validation(self):
        for path in ["/api/reports/history?limit=101", "/api/reports/history?before_id=0", "/api/reports/history/0"]:
            self.assertEqual(self.client.get(path, headers=self.headers).status_code, 422)

    def test_favorite_and_open_require_key_and_update_usage(self):
        report_id = self.save()
        path = f"/api/reports/history/{report_id}"
        for method, suffix, body in [("PUT", "/favorite", {"favorite": True}), ("POST", "/open", None), ("POST", "/rerun", None)]:
            response = self.client.request(method, path + suffix, json=body)
            self.assertEqual(response.status_code, 401, response.text)
        self.assertEqual(self.client.put(path + "/favorite", json={"favorite": "true"}, headers=self.headers).status_code, 422)
        self.assertEqual(self.client.put(path + "/favorite", json={"favorite": True}, headers=self.headers).json(), {"favorite": True})
        favorites = self.client.get("/api/reports/history?view=favorites", headers=self.headers).json()["items"]
        self.assertEqual(favorites[0]["id"], report_id)
        self.assertEqual(self.client.get(path, headers=self.headers).json()["usage_count"], 0)
        opened = self.client.post(path + "/open", headers=self.headers)
        self.assertEqual(opened.status_code, 200, opened.text)
        self.assertEqual(opened.json()["usage_count"], 1)
        self.assertEqual(self.client.get("/api/reports/history?view=popular", headers=self.headers).json()["items"][0]["id"], report_id)
        self.assertEqual(self.client.put(path + "/favorite", json={"favorite": False}, headers=self.headers).json(), {"favorite": False})
        self.assertEqual(self.client.get("/api/reports/history?view=favorites", headers=self.headers).json()["items"], [])

    def test_rerun_uses_validated_saved_parameters_and_creates_new_snapshot(self):
        report_id = self.save()
        updated = {**self.report, "rows": [{"Net_Sales_IRR": "987.65"}]}
        path = f"/api/reports/history/{report_id}"
        with patch("app.main.ask_ai", return_value=updated) as ask:
            response = self.client.post(path + "/rerun", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        state = ask.call_args.kwargs["replay_state"]
        self.assertEqual(state.bounds, (14050101, 14050922))
        self.assertEqual(state.mode, "annual")
        new_id = response.json()["report"]["history_storage"]["id"]
        self.assertNotEqual(new_id, report_id)
        old = self.client.get(path, headers=self.headers).json()
        self.assertEqual(old["report"]["rows"], self.report["rows"])
        self.assertEqual(old["usage_count"], 1)
        self.assertEqual(self.client.get(f"/api/reports/history/{new_id}", headers=self.headers).json()["report"]["rows"], updated["rows"])

    def test_legacy_or_failed_replay_does_not_count_or_execute_arbitrary_sql(self):
        self.report["report_state"] = None
        self.report["sql"] = "SELECT stored text"
        legacy = self.save()
        with patch("app.main.ask_ai") as ask:
            response = self.client.post(f"/api/reports/history/{legacy}/rerun", headers=self.headers)
            self.assertEqual(response.status_code, 409)
            ask.assert_not_called()
        self.report["report_state"] = {"mode": "annual", "bounds": [14050101, 14050922]}
        valid = self.save()
        with patch("app.main.ask_ai", return_value={"status": "needs_clarification", "message": "بازه نامعتبر"}):
            result = self.client.post(f"/api/reports/history/{valid}/rerun", headers=self.headers).json()
            self.assertEqual(result["report"]["status"], "needs_clarification")
        self.assertEqual(self.client.get(f"/api/reports/history/{valid}", headers=self.headers).json()["usage_count"], 0)
        self.assertEqual(self.client.get("/api/reports/history?view=popular&before_id=1", headers=self.headers).status_code, 422)
