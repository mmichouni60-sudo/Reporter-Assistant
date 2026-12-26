from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app
from app.auth_store import account_store
from app.audit_log import audit_store
from app.security import RateLimiter

HEADERS={"x-reporter-request":"1"}
PASSWORD="test-password-long"

class SecurityApiTests(TestCase):
    def setUp(self):
        isolated = TemporaryDirectory()
        self.addCleanup(isolated.cleanup)
        for context in (patch.dict("os.environ", {"REPORT_LICENSE_MODE": "development", "REPORT_LICENSE_FILE": ""}),
                        patch("app.licensing.PUBLIC_KEY_PATH", Path(isolated.name)/"absent.pem")):
            context.start()
            self.addCleanup(context.stop)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict("os.environ",{
            "APP_AUTH_MODE":"users","APP_SESSION_SECURE":"no","APP_API_KEY":"old-key",
            "REPORT_USERS_DB":str(Path(temp.name)/"accounts.sqlite3"),
            "REPORT_AUDIT_DB":str(Path(temp.name)/"audit.sqlite3"),
            "REPORT_HISTORY_DB":str(Path(temp.name)/"reports.sqlite3"),
            "APP_ALLOWED_HOSTS":"testserver","REPORT_AUDIT_DAYS":"90","REPORT_AUDIT_MAX_ROWS":"100000",
        })
        env.start(); self.addCleanup(env.stop)
        for target, value in [("app.security.rate_limiter",RateLimiter()),("app.auth_store.PASSWORD_ROUNDS",1000)]:
            mock=patch(target,value); mock.start(); self.addCleanup(mock.stop)
        self.client=TestClient(app)
        self.admin=account_store().create("admin","مدیر",PASSWORD,"admin",bootstrap=True)
        self.viewer=account_store().create("viewer","مشاهده‌گر",PASSWORD,"viewer")

    def login(self,username="admin",password=PASSWORD):
        return self.client.post("/api/auth/login",json={"username":username,"password":password},headers=HEADERS)

    def test_admin_only_audit(self):
        self.assertEqual(self.client.get("/api/audit").status_code,401)
        self.assertEqual(self.login("viewer").status_code,200)
        self.assertEqual(self.client.get("/api/audit").status_code,403)
        self.assertEqual(self.client.get("/audit",follow_redirects=False).headers["location"],"/dashboard")
        self.assertEqual(self.login().status_code,200)
        self.assertEqual(self.client.get("/audit").status_code,200)
        result=self.client.get("/api/audit").json()
        self.assertTrue(any(e["outcome"]=="denied" and e["username"]=="viewer" for e in result["events"]))
        self.assertEqual(self.client.get("/api/audit?action=invalid").status_code,422)

    def test_no_secrets_and_actor_target(self):
        self.assertEqual(self.login("secret-attempt","secret-password").status_code,401)
        response=self.login()
        self.assertEqual(response.status_code,200)
        token=self.client.cookies.get("reporter_session")
        created=self.client.post("/api/users",headers=HEADERS,json={"username":"analyst","display_name":"secret-display","password":"another-secret-password","role":"analyst"})
        self.assertEqual(created.status_code,201)
        events=audit_store().list()["events"]
        self.assertEqual(events[0]["target_id"],created.json()["id"])
        self.assertEqual(events[0]["actor_id"],self.admin["id"])
        self.assertEqual(events[1]["request_id"],response.headers["x-request-id"])
        self.assertEqual(events[2]["outcome"],"denied")
        for secret in ("secret-attempt","secret-password","secret-display",PASSWORD,token):
            self.assertNotIn(secret,str(events))

    def test_report_semantics_and_redaction(self):
        self.login()
        with patch("app.main.ask_ai",return_value={"status":"needs_clarification","message":"secret SQL"}):
            result=self.client.post("/api/assistant/ask",headers=HEADERS,json={"question":"private report question"})
        self.assertEqual(result.status_code,200)
        event=audit_store().list()["events"][0]
        self.assertEqual(event["outcome"],"clarification")
        self.assertEqual(event["action"],"report_run")
        self.assertNotIn("private report",str(event))
        self.assertNotIn("secret SQL",str(event))

    def test_headers_hosts_and_docs(self):
        response=self.client.get("/health")
        self.assertEqual(response.headers["x-frame-options"],"DENY")
        self.assertEqual(response.headers["x-content-type-options"],"nosniff")
        self.assertIn("frame-ancestors 'none'",response.headers["content-security-policy"])
        self.assertEqual(self.client.get("/health",headers={"host":"unexpected.example"}).status_code,400)
        for path in ("/docs","/redoc","/openapi.json"):
            self.assertEqual(self.client.get(path).status_code,404)
        self.assertIn("strict-transport-security",TestClient(app,base_url="https://testserver").get("/health").headers)

    def test_login_throttle(self):
        for _ in range(20): self.login("missing","incorrect")
        result=self.login()
        self.assertEqual(result.status_code,429)
        self.assertEqual(result.headers["retry-after"],"60")
        self.assertEqual(audit_store().list()["events"][0]["outcome"],"rate_limited")

    def test_body_limit_and_report_throttle(self):
        self.assertEqual(self.client.post("/api/auth/login",content=b"x"*16385,headers=HEADERS).status_code,413)
        self.login()
        with patch("app.main.ask_ai",return_value={"status":"needs_clarification"}) as ask:
            for _ in range(12):
                self.assertEqual(self.client.post("/api/assistant/ask",headers=HEADERS,json={"question":"report question"}).status_code,200)
            result=self.client.post("/api/assistant/ask",headers=HEADERS,json={"question":"report question"})
            self.assertEqual(result.status_code,429)
            self.assertEqual(ask.call_count,12)

    def test_audit_failure_does_not_break_login(self):
        with patch("app.security.audit_store",side_effect=OSError("private path")):
            response=self.login()
        self.assertEqual(response.status_code,200)
        self.assertNotIn("private path",response.text)

    def test_chunked_body_and_safe_server_error(self):
        def chunks():
            yield b"x"*9000
            yield b"y"*9000
        self.assertEqual(self.client.post("/api/auth/login",content=chunks(),headers=HEADERS).status_code,413)
        self.login()
        with patch("app.main.ask_ai",side_effect=RuntimeError("private SQL")):
            response=self.client.post("/api/assistant/ask",headers=HEADERS,json={"question":"private report question"})
        self.assertEqual(response.status_code,500)
        self.assertNotIn("private SQL",response.text)
        self.assertEqual(audit_store().list()["events"][0]["outcome"],"error")
