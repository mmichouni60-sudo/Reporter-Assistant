from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from fastapi.testclient import TestClient

from app.main import app
from app.security import RateLimiter
from app.management_dashboard import DashboardPeriodError


class ManagementDashboardApiTests(TestCase):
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
        self.client=TestClient(app)
        env=patch.dict("os.environ",{"APP_API_KEY":"test-key","APP_AUTH_MODE":"legacy"})
        env.start()
        self.addCleanup(env.stop)
        self.headers={"x-api-key":"test-key"}

    def test_requires_key_before_query(self):
        with patch("app.main.watermark_cache.get") as watermark,patch("app.main.load_dashboard") as load:
            self.assertEqual(self.client.get("/api/reports/dashboard").status_code,401)
            self.assertEqual(self.client.get("/api/reports/dashboard",headers={"x-api-key":"wrong"}).status_code,401)
            watermark.assert_not_called()
            load.assert_not_called()

    def test_validated_year_and_default_response_no_cache(self):
        f={"watermark_status":"available","latest_confirmed_sales_date_key":20261213}
        with patch("app.main.watermark_cache.get",return_value=f),patch("app.main.load_dashboard",return_value={"year":1405}) as load:
            r=self.client.get("/api/reports/dashboard",headers=self.headers)
            self.assertEqual(r.status_code,200)
            self.assertEqual(r.headers["cache-control"],"no-store")
            self.assertEqual(r.json()["year"],1405)
            self.assertIsNone(load.call_args.args[2])
            self.client.get("/api/reports/dashboard?year=1404",headers=self.headers)
            self.assertEqual(load.call_args.args[2],1404)
            self.assertEqual(self.client.get("/api/reports/dashboard?year=1299",headers=self.headers).status_code,422)

    def test_missing_watermark_and_errors_are_safe(self):
        with patch("app.main.watermark_cache.get",return_value={"watermark_status":"error"}),patch("app.main.load_dashboard") as load:
            self.assertEqual(self.client.get("/api/reports/dashboard",headers=self.headers).status_code,503)
            load.assert_not_called()
        f={"watermark_status":"available","latest_confirmed_sales_date_key":20261213}
        with patch("app.main.watermark_cache.get",return_value=f),patch("app.main.load_dashboard",side_effect=DashboardPeriodError("تاریخ نامعتبر")):
            self.assertEqual(self.client.get("/api/reports/dashboard",headers=self.headers).status_code,422)
        with patch("app.main.watermark_cache.get",return_value=f),patch("app.main.load_dashboard",side_effect=RuntimeError("secret host")):
            r=self.client.get("/api/reports/dashboard",headers=self.headers)
            self.assertEqual(r.status_code,503)
            self.assertNotIn("secret host",r.text)

    def test_dashboard_html_and_assets(self):
        r=self.client.get("/dashboard")
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.headers["cache-control"],"no-store")
        self.assertIn("dashboard.js?v=20261220-users1",r.text)
        self.assertIn("dashboard-group",r.text)
        self.assertEqual(self.client.get("/ui-assets/js/dashboard.js?v=20261220-users1").status_code,200)
        self.assertEqual(self.client.get("/ui-assets/css/dashboard.css?v=20261220-users1").status_code,200)
