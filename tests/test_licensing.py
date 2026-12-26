from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.auth_store import AccountConflict, AccountStore
from app.licensing import (LicenseError, canonical, new_payload, runtime_license,
                           signed_document, utc_today, verify_document)
from tools.license_issuer import generate, issue


class LicenseTests(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.key=Ed25519PrivateKey.generate()
        self.pub=self.key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        self.today=utc_today()

    def document(self, seats=2, expires=None):
        return signed_document(self.key, new_payload("Test Customer", seats, expires))

    def test_signed_permanent_license_and_tamper(self):
        doc=self.document()
        self.assertEqual(verify_document(doc,self.pub).max_active_users,2)
        self.assertIsNone(verify_document(doc,self.pub).valid_until)
        tampered=json.loads(doc)
        tampered["payload"]["max_active_users"]=100
        with self.assertRaises(LicenseError): verify_document(canonical(tampered),self.pub)
        foreign=Ed25519PrivateKey.generate()
        with self.assertRaises(LicenseError):
            verify_document(signed_document(foreign,new_payload("Test Customer",100)),self.pub)

    def test_expiration_inclusive_utc_and_no_future(self):
        expires=self.today.isoformat()
        doc=self.document(expires=expires)
        self.assertEqual(verify_document(doc,self.pub,self.today).valid_until,expires)
        with self.assertRaises(LicenseError): verify_document(doc,self.pub,self.today+timedelta(days=1))
        with self.assertRaises(LicenseError): verify_document(doc,self.pub,self.today-timedelta(days=1))

    def test_schema_rejects_bool_zero_duplicates(self):
        for count in (True,0,-1,100001):
            with self.assertRaises(LicenseError): new_payload("Customer",count)
        with self.assertRaises(LicenseError): verify_document(b'{"payload":{},"payload":{},"signature":"xx"}',self.pub)

    def test_enrolled_release_requires_license_even_with_dev_env(self):
        anchor=self.root/"public.pem"; anchor.write_bytes(self.pub)
        doc=self.root/"license.json"
        with patch("app.licensing.PUBLIC_KEY_PATH",anchor):
            with self.assertRaises(LicenseError): runtime_license({"REPORT_LICENSE_MODE":"development","REPORT_LICENSE_FILE":str(doc)})
            doc.write_bytes(self.document())
            self.assertEqual(runtime_license({"REPORT_LICENSE_MODE":"development","REPORT_LICENSE_FILE":str(doc)}).max_active_users,2)
            doc.write_text("{}")
            with self.assertRaises(LicenseError): runtime_license({"REPORT_LICENSE_FILE":str(doc)})
        with patch("app.licensing.PUBLIC_KEY_PATH",self.root/"missing.pem"):
            self.assertIsNone(runtime_license({"REPORT_LICENSE_MODE":"development"}))
            with self.assertRaises(LicenseError): runtime_license({"REPORT_LICENSE_MODE":"development"},required=True)

    def test_owner_issuer_encrypted_key_and_no_overwrite(self):
        private=self.root/"private.pem"; public=self.root/"public.pem"; output=self.root/"license.json"
        password="a-strong-owner-passphrase"
        generate(private,public,password)
        self.assertIn(b"ENCRYPTED PRIVATE KEY",private.read_bytes())
        with self.assertRaises(TypeError): serialization.load_pem_private_key(private.read_bytes(),password=None)
        with self.assertRaises(LicenseError): generate(private,public,password)
        issue(private,password,"Customer",5,None,output)
        self.assertEqual(verify_document(output.read_bytes(),public.read_bytes()).max_active_users,5)
        with self.assertRaises(FileExistsError): issue(private,password,"Customer",50,None,output)

    def test_active_seats_create_deactivate_reactivate(self):
        license=verify_document(self.document(),self.pub)
        with patch("app.auth_store.PASSWORD_ROUNDS",1000):
            store=AccountStore(self.root/"users.sqlite3",license=license)
            admin=store.create("admin","Admin","test-password-long","admin",bootstrap=True)
            user=store.create("user1","User","test-password-long","viewer")
            self.assertEqual(store.license_status()["available_users"],0)
            with self.assertRaises(AccountConflict): store.create("user2","User","test-password-long","viewer")
            store.update(user["id"],display_name="User",role="viewer",active=False)
            store.create("user2","User","test-password-long","viewer")
            with self.assertRaises(AccountConflict): store.update(user["id"],display_name="User",role="viewer",active=True)
            self.assertEqual(store.license_status()["active_users"],2)

    def test_atomic_seat_race(self):
        license=verify_document(self.document(),self.pub)
        with patch("app.auth_store.PASSWORD_ROUNDS",1000):
            store=AccountStore(self.root/"users.sqlite3",license=license)
            store.create("admin","Admin","test-password-long","admin",bootstrap=True)
            def create(n):
                try:
                    AccountStore(store.path,license=license).create("user"+str(n),"User","test-password-long","viewer")
                    return True
                except AccountConflict:
                    return False
            with ThreadPoolExecutor(max_workers=4) as executor:
                self.assertEqual(sum(executor.map(create,range(8))),1)
            self.assertEqual(store.license_status()["active_users"],2)
