import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app.auth_store import (AccountStore, AccountConflict, AccountNotFound, SESSION_SECONDS,
                            LOCK_SECONDS, MAX_FAILURES, password_hash, verify_password)
from app.report_history import ReportHistory

PASSWORD = "a-long-test-password"
NEW = "new-long-test-password"

class AuthStoreTests(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/"accounts.sqlite3"
        self.now=10000
        self.store=AccountStore(self.path,lambda:self.now)
        rounds=patch("app.auth_store.PASSWORD_ROUNDS",1000)
        rounds.start()
        self.addCleanup(rounds.stop)

    def create(self,name="analyst",role="analyst"):
        return self.store.create(name,"کاربر "+name,PASSWORD,role)

    def test_hash_salted_and_verifies_without_plaintext(self):
        first,second=password_hash(PASSWORD),password_hash(PASSWORD)
        self.assertNotEqual(first,second)
        self.assertNotIn(PASSWORD,first)
        self.assertTrue(verify_password(PASSWORD,first))
        self.assertFalse(verify_password("wrong",first))
        self.assertFalse(verify_password(PASSWORD,"malformed"))

    def test_bootstrap_only_once_and_login_case_normalized(self):
        admin=self.store.create("Admin","مدیر",PASSWORD,"admin",bootstrap=True)
        self.assertEqual(admin["username"],"admin")
        with self.assertRaises(AccountConflict):
            self.store.create("other","مدیر دیگر",PASSWORD,"admin",bootstrap=True)
        with self.assertRaises(AccountConflict):
            self.create("ADMIN")
        token,user=self.store.login("ADMIN",PASSWORD)
        self.assertEqual(user.id,admin["id"])
        self.assertEqual(self.store.resolve(token),user)

    def test_tokens_hashed_expire_and_logout(self):
        user=self.create()
        one,_=self.store.login(user["username"],PASSWORD)
        two,_=self.store.login(user["username"],PASSWORD)
        self.assertNotEqual(one,two)
        with closing(sqlite3.connect(self.path)) as conn:
            tokens=conn.execute("SELECT token_hash FROM sessions").fetchall()
            self.assertTrue(all(len(r[0])==64 and r[0] not in (one,two) for r in tokens))
            self.assertNotIn(PASSWORD,conn.execute("SELECT password_hash FROM users").fetchone()[0])
        self.store.logout(one)
        self.assertIsNone(self.store.resolve(one))
        self.assertIsNotNone(self.store.resolve(two))
        self.now+=SESSION_SECONDS
        self.assertIsNone(self.store.resolve(two))

    def test_lockout_and_password_reset(self):
        user=self.create()
        for _ in range(MAX_FAILURES):
            self.assertIsNone(self.store.login(user["username"],"wrong"))
        self.assertIsNone(self.store.login(user["username"],PASSWORD))
        self.now+=LOCK_SECONDS+1
        self.assertIsNotNone(self.store.login(user["username"],PASSWORD))
        self.store.reset_password(user["id"],NEW)
        self.assertIsNone(self.store.login(user["username"],PASSWORD))
        self.assertIsNotNone(self.store.login(user["username"],NEW))
        self.assertIsNone(self.store.login("nonexistent",PASSWORD))

    def test_role_disable_and_password_changes_revoke_all_sessions(self):
        user=self.create()
        token,_=self.store.login(user["username"],PASSWORD)
        self.store.update(user["id"],display_name="New",role="viewer",active=True)
        self.assertIsNone(self.store.resolve(token))
        token,_=self.store.login(user["username"],PASSWORD)
        self.store.reset_password(user["id"],NEW)
        self.assertIsNone(self.store.resolve(token))
        token,_=self.store.login(user["username"],NEW)
        self.store.update(user["id"],display_name="New",role="viewer",active=False)
        self.assertIsNone(self.store.resolve(token))
        self.assertIsNone(self.store.login(user["username"],NEW))

    def test_last_active_admin_and_invalid_roles(self):
        admin=self.create("admin","admin")
        for role,active in [("admin",False),("analyst",True)]:
            with self.assertRaises(AccountConflict):
                self.store.update(admin["id"],display_name="A",role=role,active=active)
        other=self.create("admin2","admin")
        self.store.update(admin["id"],display_name="A",role="analyst",active=True)
        with self.assertRaises(AccountConflict):
            self.store.update(other["id"],display_name="B",role="viewer",active=False)
        with self.assertRaises(ValueError):
            self.create("Invalid space","admin")
        with self.assertRaises(ValueError):
            self.create("invalid","superuser")
        with self.assertRaises(AccountNotFound):
            self.store.reset_password("not-found",NEW)

    def test_self_password_requires_current_password_and_valid_session(self):
        u=self.create()
        token,_=self.store.login(u["username"],PASSWORD)
        with self.assertRaises(AccountConflict):
            self.store.reset_password(u["id"],NEW,current_password="wrong",expected_token=token)
        with self.assertRaises(AccountConflict):
            self.store.reset_password(u["id"],NEW,current_password=PASSWORD,expected_token="bad")
        self.store.reset_password(u["id"],NEW,current_password=PASSWORD,expected_token=token)
        self.assertIsNone(self.store.resolve(token))
        self.assertIsNotNone(self.store.login(u["username"],NEW))

class HistoryOwnershipTests(TestCase):
    def test_every_operation_scoped_and_legacy_preserved(self):
        with TemporaryDirectory() as temp:
            path=Path(temp)/"history.sqlite3"
            legacy=ReportHistory(path)
            a=ReportHistory(path,"a")
            b=ReportHistory(path,"b")
            admin=ReportHistory(path,"admin",include_legacy=True)
            data={"status":"ok","title":"نتیجه","rows":[]}
            unowned=legacy.save("گزارش قدیمی",data)["id"]
            aid=a.save("گزارش کاربر الف",data)["id"]
            bid=b.save("گزارش کاربر ب",data)["id"]
            admin_id=admin.save("گزارش مدیر",data)["id"]
            self.assertEqual([x["id"] for x in legacy.list()["items"]],[unowned])
            self.assertEqual([x["id"] for x in admin.list()["items"]],[admin_id,unowned])
            self.assertEqual([x["id"] for x in a.list()["items"]],[aid])
            for denied in (unowned,bid,admin_id):
                self.assertIsNone(a.get(denied))
                self.assertIsNone(a.open(denied))
                self.assertFalse(a.set_favorite(denied,True))
                self.assertFalse(a.record_rerun(denied))
                self.assertFalse(a.delete(denied))
            self.assertTrue(a.set_favorite(aid,True))
            self.assertEqual(a.open(aid)["usage_count"],1)
            self.assertEqual([x["id"] for x in a.list(view="favorites")["items"]],[aid])
            self.assertEqual([x["id"] for x in a.list(view="popular")["items"]],[aid])
            self.assertEqual(b.list(view="popular")["items"],[])
            self.assertIsNone(admin.get(bid))
            self.assertEqual(b.get(bid)["usage_count"],0)
