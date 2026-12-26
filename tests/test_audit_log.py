from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from app.audit_log import AuditLog, safe_ip, safe_target
from app.auth_store import Principal
from app.security import RateLimiter

class AuditTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.now = 1800000000
        self.store = AuditLog(Path(temp.name)/"audit.sqlite3", days=1, max_rows=3, clock=lambda:self.now)
        self.user = Principal("a"*32,"admin","not stored","admin")

    def record(self, action="login", outcome="success", **kw):
        self.store.record(action=action, outcome=outcome, status=200, principal=self.user,
                          request_id="b"*32, **kw)

    def test_persistence_filters_and_cursor(self):
        self.record("login")
        self.record("report_run")
        self.record("login","denied")
        first = self.store.list(limit=1)
        self.assertEqual(first["events"][0]["outcome"],"denied")
        rest = self.store.list(limit=2,before_id=first["next_before_id"])
        self.assertEqual([x["action"] for x in rest["events"]],["report_run","login"])
        self.assertEqual(len(self.store.list(action="login",username="admin")["events"]),2)
        self.assertEqual(len(self.store.list(outcome="denied")["events"]),1)
        self.assertEqual(AuditLog(self.store.path, clock=lambda:self.now).list()["events"][0]["username"],"admin")

    def test_retention_and_cap(self):
        for _ in range(5): self.record()
        self.assertEqual(len(self.store.list()["events"]),3)
        self.now += 86401
        self.assertEqual(self.store.list()["events"],[])
        self.record()
        self.assertEqual(len(self.store.list()["events"]),1)

    def test_no_arbitrary_metadata(self):
        self.record(client_ip="secret-header",target_id="secret-path")
        event=self.store.list()["events"][0]
        self.assertIsNone(event["client_ip"])
        self.assertIsNone(event["target_id"])
        self.assertNotIn("not stored",str(event))
        self.assertEqual(safe_ip("127.0.0.1"),"127.0.0.1")
        self.assertEqual(safe_target(22),"22")
        with self.assertRaises(ValueError): self.record("arbitrary")
        with self.assertRaises(ValueError): self.store.list(action="arbitrary")

    def test_limiter_bounded_and_expires(self):
        limiter=RateLimiter(max_keys=2,clock=lambda:self.now)
        self.assertTrue(limiter.allow("a",2))
        self.assertTrue(limiter.allow("a",2))
        self.assertFalse(limiter.allow("a",2))
        self.assertTrue(limiter.allow("b",2))
        self.assertFalse(limiter.allow("c",2))
        self.now+=60
        self.assertTrue(limiter.allow("c",2))
