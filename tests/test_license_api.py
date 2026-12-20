from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from app.auth_store import account_store
from app.licensing import new_payload, signed_document
from app.main import app
from app.security import RateLimiter

PASSWORD="test-password-long"
HEADERS={"x-reporter-request":"1"}


class LicenseApiTests(TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        self.key=Ed25519PrivateKey.generate()
        self.anchor=root/"anchor.pem"
        self.anchor.write_bytes(self.key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
        self.license=root/"license.json"
        self.renew(2)
        env={"APP_AUTH_MODE":"users","APP_SESSION_SECURE":"no","APP_ALLOWED_HOSTS":"testserver",
             "REPORT_LICENSE_MODE":"required","REPORT_LICENSE_FILE":str(self.license),
             "REPORT_USERS_DB":str(root/"users.sqlite3"),"REPORT_AUDIT_DB":str(root/"audit.sqlite3"),"REPORT_HISTORY_DB":str(root/"history.sqlite3")}
        for context in (patch.dict("os.environ",env),patch("app.licensing.PUBLIC_KEY_PATH",self.anchor),
                        patch("app.security.rate_limiter",RateLimiter()),patch("app.auth_store.PASSWORD_ROUNDS",1000)):
            context.start();self.addCleanup(context.stop)
        self.admin=account_store().create("admin","Admin",PASSWORD,"admin",bootstrap=True)
        self.client=TestClient(app)
        self.assertEqual(self.client.post("/api/auth/login",headers=HEADERS,json={"username":"admin","password":PASSWORD}).status_code,200)

    def renew(self, seats):
        self.license.write_bytes(signed_document(self.key,new_payload("Customer",seats)))

    def create(self, name):
        return self.client.post("/api/users",headers=HEADERS,json={"username":name,"display_name":name,"password":PASSWORD,"role":"viewer"})

    def test_admin_cannot_exceed_or_modify_license(self):
        self.assertEqual(self.create("user1").status_code,201)
        self.assertEqual(self.create("user2").status_code,409)
        result=self.client.get("/api/users").json()["license"]
        self.assertEqual(result["max_active_users"],2)
        self.assertEqual(result["available_users"],0)
        self.assertEqual(self.client.put("/api/license",headers=HEADERS,json={"max_active_users":99}).status_code,404)
        self.renew(3)
        self.assertEqual(self.create("user2").status_code,201)

    def test_invalid_missing_license_and_legacy_fail_closed(self):
        self.license.write_text("{}")
        self.assertEqual(self.client.get("/api/users").status_code,503)
        self.assertEqual(self.client.get("/health").status_code,503)
        self.renew(2)
        with patch.dict("os.environ",{"APP_AUTH_MODE":"legacy","REPORT_LICENSE_MODE":"development"}):
            self.assertEqual(self.client.get("/health").status_code,503)
        self.license.unlink()
        self.assertEqual(self.client.get("/login").status_code,503)

    def test_reduced_license_blocks_reports_allows_remediation(self):
        user=self.create("user1").json()
        self.renew(1)
        self.assertTrue(self.client.get("/api/users").json()["license"]["over_limit"])
        with patch("app.main.ask_ai") as ask:
            response=self.client.post("/api/assistant/ask",headers=HEADERS,json={"question":"report question"})
            self.assertEqual(response.status_code,403)
            ask.assert_not_called()
        result=self.client.put("/api/users/"+user["id"],headers=HEADERS,json={"display_name":"User","role":"viewer","active":False})
        self.assertEqual(result.status_code,200)
        with patch("app.main.ask_ai",return_value={"status":"needs_clarification"}):
            self.assertEqual(self.client.post("/api/assistant/ask",headers=HEADERS,json={"question":"report question"}).status_code,200)

    def test_external_client_requires_license_and_tls(self):
        async def external(scope,receive,send):
            if scope["type"]=="http":
                scope={**scope,"client":("192.168.10.8",50000)}
            await app(scope,receive,send)
        self.assertEqual(TestClient(external).get("/health").status_code,403)
        with patch.dict("os.environ",{"APP_SESSION_SECURE":"yes"}):
            self.assertEqual(TestClient(external,base_url="https://testserver").get("/health").status_code,200)
        with patch("app.licensing.PUBLIC_KEY_PATH",self.anchor.with_name("absent.pem")), patch.dict("os.environ",{"REPORT_LICENSE_MODE":"development"}):
            self.assertEqual(TestClient(external).get("/health").status_code,503)
