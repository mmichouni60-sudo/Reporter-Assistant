from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
from app.auth_store import account_store
from app.main import app
from app.security import RateLimiter
from app.report_history import history_store

PASSWORD="a-long-test-password"
NEW="a-new-password-for-test"
CSRF={"x-reporter-request":"1"}
REPORT={"status":"ok","title":"نتیجه","chart":"table","columns":["value"],"rows":[{"value":"10"}],
        "report_state":{"mode":"annual","bounds":[14050101,14050922]}}


class AccessControlApiTests(TestCase):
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
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env=patch.dict("os.environ",{"APP_AUTH_MODE":"users","APP_API_KEY":"old-key","APP_SESSION_SECURE":"no",
                    "REPORT_USERS_DB":str(Path(temp.name)/"users.sqlite3"),"REPORT_HISTORY_DB":str(Path(temp.name)/"reports.sqlite3")})
        env.start()
        self.addCleanup(env.stop)
        rounds=patch("app.auth_store.PASSWORD_ROUNDS",1000)
        rounds.start()
        self.addCleanup(rounds.stop)
        store=account_store()
        self.admin=store.create("admin","مدیر",PASSWORD,"admin",bootstrap=True)
        self.analyst=store.create("analyst","کارشناس",PASSWORD,"analyst")
        self.other=store.create("other","کارشناس دیگر",PASSWORD,"analyst")
        self.viewer=store.create("viewer","مشاهده‌گر",PASSWORD,"viewer")
        self.client=TestClient(app)

    def signed(self,username,password=PASSWORD,base_url="http://testserver"):
        client=TestClient(app,base_url=base_url)
        result=client.post("/api/auth/login",json={"username":username,"password":password},headers=CSRF)
        self.assertEqual(result.status_code,200,result.text)
        self.assertNotIn("token",result.json())
        self.assertNotIn("password",result.text)
        return client

    def save(self, client):
        with patch("app.main.ask_ai",return_value=REPORT):
            r=client.post("/api/assistant/ask",headers=CSRF,json={"question":"گزارش فروش"})
        self.assertEqual(r.status_code,200,r.text)
        return r.json()["history_storage"]["id"]

    def test_api_key_cannot_bypass_users_mode_and_pages_require_login(self):
        for method,path,body in [
            ("GET","/api/reports/dashboard",None),("GET","/api/reports/history",None),
            ("POST","/api/assistant/ask",{"question":"گزارش فروش"}),
            ("GET","/api/db/test",None),("GET","/api/schema/tables",None),
            ("GET","/api/users",None),
        ]:
            with self.subTest(path=path):
                self.assertEqual(self.client.request(method,path,headers={"x-api-key":"old-key"},json=body).status_code,401)
        for path in ("/assistant","/dashboard","/users","/account"):
            r=self.client.get(path,follow_redirects=False)
            self.assertEqual(r.status_code,303)
            self.assertEqual(r.headers["location"],"/login")
        self.assertEqual(self.client.get("/login").status_code,200)

    def test_role_permissions_and_direct_api_enforcement(self):
        viewer=self.signed("viewer")
        analyst=self.signed("analyst")
        admin=self.signed("admin")
        with patch("app.main.ask_ai") as ask,patch("app.main.connect") as connect:
            self.assertEqual(viewer.post("/api/assistant/ask",json={"question":"گزارش فروش"},headers=CSRF).status_code,403)
            self.assertEqual(viewer.get("/api/reports/history").status_code,403)
            self.assertEqual(viewer.get("/api/schema/tables").status_code,403)
            self.assertEqual(analyst.get("/api/db/test").status_code,403)
            self.assertEqual(analyst.get("/api/users").status_code,403)
            ask.assert_not_called();connect.assert_not_called()
        self.assertEqual(admin.get("/api/users").status_code,200)
        for client in (viewer,analyst,admin):
            with patch("app.main.watermark_cache.get",return_value={"watermark_status":"available"}),patch("app.main.load_dashboard",return_value={"year":1405}):
                self.assertEqual(client.get("/api/reports/dashboard").status_code,200)
        self.assertEqual(viewer.get("/assistant",follow_redirects=False).headers["location"],"/dashboard")
        self.assertEqual(viewer.get("/users",follow_redirects=False).headers["location"],"/dashboard")
        html=admin.get("/users")
        self.assertEqual(html.status_code,200)
        self.assertIn('data-auth-mode="users" data-role="admin"', html.text)
        self.assertEqual(html.headers["cache-control"],"no-store")

    def test_csrf_required_for_cookie_mutations_and_invalid_inputs_not_echoed(self):
        payload={"username":"admin","password":PASSWORD}
        self.assertEqual(self.client.post("/api/auth/login",json=payload).status_code,403)
        admin=self.signed("admin")
        self.assertEqual(admin.post("/api/assistant/ask",json={"question":"گزارش فروش"}).status_code,403)
        self.assertEqual(admin.post("/api/auth/logout").status_code,403)
        bad="shortpass"
        r=admin.post("/api/users",headers=CSRF,json={"username":"new","display_name":"New","password":bad,"role":"viewer"})
        self.assertEqual(r.status_code,422)
        self.assertNotIn(bad,r.text)
        self.assertEqual(admin.get("/api/auth/session").status_code,200)

    def test_create_update_reset_and_logout_invalidate_sessions(self):
        admin=self.signed("admin")
        new=admin.post("/api/users",headers=CSRF,json={"username":"new","display_name":"New","password":PASSWORD,"role":"analyst"})
        self.assertEqual(new.status_code,201,new.text)
        user_id=new.json()["id"]
        self.assertNotIn("password_hash",admin.get("/api/users").text)
        session=self.signed("new")
        updated=admin.put("/api/users/"+user_id,headers=CSRF,json={"display_name":"New","role":"viewer","active":True})
        self.assertEqual(updated.status_code,200)
        self.assertEqual(session.get("/api/auth/session").status_code,401)
        session=self.signed("new")
        r=admin.post("/api/users/"+user_id+"/password",headers=CSRF,json={"password":NEW})
        self.assertEqual(r.status_code,200)
        self.assertEqual(session.get("/api/auth/session").status_code,401)
        session=self.signed("new",NEW)
        token=session.cookies.get("reporter_session")
        self.assertEqual(session.post("/api/auth/logout",headers=CSRF).status_code,200)
        self.assertEqual(session.get("/api/auth/session").status_code,401)
        self.assertIsNone(account_store().resolve(token))

    def test_password_change_rejects_wrong_current_and_revokes_sessions(self):
        a,b=self.signed("analyst"),self.signed("analyst")
        path="/api/auth/password"
        self.assertEqual(a.post(path,headers=CSRF,json={"current_password":"wrong","password":NEW}).status_code,409)
        self.assertEqual(a.post(path,headers=CSRF,json={"current_password":PASSWORD,"password":NEW}).status_code,200)
        for client in (a,b):
            self.assertEqual(client.get("/api/auth/session").status_code,401)
        self.signed("analyst",NEW)

    def test_history_idor_all_operations_and_admin_legacy_scope(self):
        a,b,admin=self.signed("analyst"),self.signed("other"),self.signed("admin")
        aid,bid=self.save(a),self.save(b)
        legacy_id=history_store().save("گزارش قدیمی",REPORT)["id"]
        self.assertEqual([x["id"] for x in a.get("/api/reports/history").json()["items"]],[aid])
        self.assertEqual([x["id"] for x in admin.get("/api/reports/history").json()["items"]],[legacy_id])
        path=f"/api/reports/history/{bid}"
        with patch("app.main.ask_ai") as ask:
            for method,suffix,body in [("GET","",None),("POST","/open",None),("POST","/rerun",None),
                                       ("PUT","/favorite",{"favorite":True}),("DELETE","",None)]:
                self.assertEqual(a.request(method,path+suffix,headers=CSRF,json=body).status_code,404)
            ask.assert_not_called()
        self.assertEqual(admin.get(path).status_code,404)
        self.assertEqual(a.get(f"/api/reports/history/{legacy_id}").status_code,404)
        self.assertEqual(b.get(path).json()["usage_count"],0)
        with patch("app.main.ask_ai",return_value=REPORT):
            r=a.post(f"/api/reports/history/{aid}/rerun",headers=CSRF)
            self.assertEqual(r.status_code,200,r.text)
            new_id=r.json()["report"]["history_storage"]["id"]
        self.assertEqual(b.get(f"/api/reports/history/{new_id}").status_code,404)
        self.assertEqual(a.get(f"/api/reports/history/{new_id}").status_code,200)
        with patch.dict("os.environ",{"APP_AUTH_MODE":"legacy"}):
            self.assertEqual(self.client.get(path,headers={"x-api-key":"old-key"}).status_code,404)
            self.assertEqual(self.client.get(f"/api/reports/history/{legacy_id}",headers={"x-api-key":"old-key"}).status_code,200)

    def test_secure_http_only_cookie_and_no_plaintext_password(self):
        with patch.dict("os.environ",{"APP_SESSION_SECURE":"yes"}):
            client=TestClient(app,base_url="https://testserver")
            r=client.post("/api/auth/login",headers=CSRF,json={"username":"admin","password":PASSWORD})
            self.assertEqual(r.status_code,200)
            cookie=r.headers["set-cookie"].lower()
            for attribute in ("httponly","secure","samesite=strict","max-age=28800"):
                self.assertIn(attribute,cookie)
            self.assertEqual(client.get("/api/auth/session").status_code,200)
        self.assertNotIn(PASSWORD,r.text)

    def test_last_admin_cannot_be_removed_and_bad_mode_fails_closed(self):
        admin=self.signed("admin")
        r=admin.put("/api/users/"+self.admin["id"],headers=CSRF,json={"display_name":"Admin","role":"viewer","active":False})
        self.assertEqual(r.status_code,409)
        self.assertEqual(admin.get("/api/auth/session").status_code,200)
        with patch.dict("os.environ",{"APP_AUTH_MODE":"typo"}):
            self.assertEqual(admin.get("/api/reports/history",headers={"x-api-key":"old-key"}).status_code,503)
