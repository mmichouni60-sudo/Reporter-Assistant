from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app
from app.auth_store import account_store
from app.data_sources import source_store
from app.audit_log import audit_store
from app.security import RateLimiter

PASSWORD="test-password-long"
SECRET="database-secret-no-log"
HEADERS={"x-reporter-request":"1"}
BODY={"name":"Test","server":"sql.local","database":"Sales","username":"reader","password":SECRET,"schemas":["dbo"]}

class SourceApiTests(TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup);root=Path(temp.name)
        env={"APP_AUTH_MODE":"users","APP_SESSION_SECURE":"no","APP_ALLOWED_HOSTS":"testserver",
             "REPORT_LICENSE_MODE":"development","REPORT_LICENSE_FILE":"",
             "REPORT_USERS_DB":str(root/"users.sqlite3"),"REPORT_AUDIT_DB":str(root/"audit.sqlite3"),
             "REPORT_SOURCES_DB":str(root/"sources.sqlite3"),"REPORT_SOURCES_KEY_FILE":str(root/"sources.key"),
             "REPORT_SOURCE_ALLOW_UNTRUSTED_TLS":"no"}
        for ctx in (patch.dict("os.environ",env),patch("app.licensing.PUBLIC_KEY_PATH",root/"absent.pem"),
                    patch("app.security.rate_limiter",RateLimiter()),patch("app.auth_store.PASSWORD_ROUNDS",1000)):
            ctx.start();self.addCleanup(ctx.stop)
        self.client=TestClient(app)
        account_store().create("admin","Admin",PASSWORD,"admin",bootstrap=True)
        account_store().create("viewer","Viewer",PASSWORD,"viewer")
        source_store().init_key()

    def login(self,username="admin"):
        self.assertEqual(self.client.post("/api/auth/login",json={"username":username,"password":PASSWORD},headers=HEADERS).status_code,200)

    def test_permission_and_csrf(self):
        self.assertEqual(self.client.get("/api/data-sources").status_code,401)
        self.login("viewer")
        self.assertEqual(self.client.get("/api/data-sources").status_code,403)
        self.assertEqual(self.client.post("/api/data-sources",headers=HEADERS,json=BODY).status_code,403)
        self.assertEqual(self.client.get("/sources",follow_redirects=False).headers["location"],"/dashboard")
        self.login()
        self.assertEqual(self.client.get("/sources").status_code,200)
        self.assertEqual(self.client.post("/api/data-sources",json=BODY).status_code,403)

    def test_source_registration_and_audit_redaction(self):
        self.login()
        response=self.client.post("/api/data-sources",headers=HEADERS,json=BODY)
        self.assertEqual(response.status_code,201,response.text)
        item=response.json()
        self.assertEqual(item["engine"],"sqlserver")
        self.assertNotIn(SECRET,response.text)
        listing=self.client.get("/api/data-sources")
        self.assertNotIn(SECRET,listing.text)
        self.assertTrue(listing.json()["key_initialized"])
        with patch("app.data_sources.probe",return_value=False):
            response=self.client.post("/api/data-sources/"+item["id"]+"/test",headers=HEADERS)
        self.assertEqual(response.json()["last_test_status"],"failed")
        events=audit_store().list()["events"]
        self.assertEqual(events[0]["action"],"source_test")
        self.assertEqual(events[0]["outcome"],"error")
        self.assertEqual(events[0]["target_id"],item["id"])
        self.assertNotIn(SECRET,str(events))

    def test_reject_invalid_secret_and_untrusted_certificate(self):
        self.login()
        for body in (BODY|{"password":SECRET+"\x00"}, BODY|{"trust_server_certificate":True}, BODY|{"oops":SECRET}):
            response=self.client.post("/api/data-sources",headers=HEADERS,json=body)
            self.assertEqual(response.status_code,422,response.text)
            self.assertNotIn(SECRET,response.text)
        self.assertEqual(self.client.get("/api/data-sources").json()["sources"],[])

    def test_edit_test_and_disable(self):
        self.login()
        item=self.client.post("/api/data-sources",headers=HEADERS,json=BODY).json()
        uri="/api/data-sources/"+item["id"]
        with patch("app.data_sources.probe",return_value=True):
            result=self.client.post(uri+"/test",headers=HEADERS)
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json()["last_test_status"],"connected")
        changed=self.client.put(uri,headers=HEADERS,json=BODY|{"password":None,"enabled":False})
        self.assertEqual(changed.status_code,200,changed.text)
        self.assertIsNone(changed.json()["last_test_status"])
        self.assertEqual(self.client.post(uri+"/test",headers=HEADERS).status_code,409)
        self.assertEqual(self.client.put(uri,headers=HEADERS,json=BODY|{"password":None,"server":"other.local"}).status_code,409)
