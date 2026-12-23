from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch, MagicMock
from pydantic import ValidationError
from app.data_sources import SourceInput, SourceStore, SourceConflict, SourceUnavailable, SourceNotFound, probe

SECRET = "very-secret;{credential}"
def spec(**changes):
    return SourceInput(**({"name":"شرکت الف","server":"sql.company.local","database":"Sales",
                           "username":"report_reader","password":SECRET,"schemas":["sale","Store"]}|changes))


class SourceStoreTests(TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        self.store=SourceStore(root/"sources.sqlite3",root/"credentials.key")
        self.store.init_key()

    def test_persistence_and_no_plaintext(self):
        created=self.store.save(spec())
        self.assertEqual(self.store.list(),[created])
        self.assertNotIn(SECRET,str(created))
        self.assertNotIn(SECRET.encode(),self.store.path.read_bytes())
        self.assertNotIn(self.store.key_path.read_bytes(),self.store.path.read_bytes())

    def test_duplicate_and_invalid_values(self):
        self.store.save(spec())
        with self.assertRaises(SourceConflict): self.store.save(spec())
        for fields in ({"username":"SA"},{"server":"sql;UID=sa"},{"schemas":["dbo","DBO"]},{"port":65536},{"schemas":[]},
                       {"password":"bad\x00password"},{"database":" "}):
            with self.subTest(fields=fields), self.assertRaises(ValidationError): spec(**fields)

    def test_missing_or_changed_key_fails(self):
        item=self.store.save(spec())
        self.store.key_path.unlink()
        self.assertFalse(self.store.key_ready())
        with self.assertRaises(SourceConflict): self.store.init_key()
        with self.assertRaises(SourceUnavailable): self.store.test(item["id"])
        with self.assertRaises(SourceUnavailable): self.store.save(spec(name="Other"))
        from cryptography.fernet import Fernet
        self.store.key_path.write_bytes(Fernet.generate_key())
        with self.assertRaises(SourceUnavailable): self.store.test(item["id"])

    def test_no_key_overwrite(self):
        original=self.store.key_path.read_bytes()
        with self.assertRaises(SourceConflict): self.store.init_key()
        self.assertEqual(self.store.key_path.read_bytes(),original)

    def test_update_retains_secret_only_for_same_target_and_resets_test(self):
        item=self.store.save(spec())
        with patch("app.data_sources.probe",return_value=True) as test:
            self.assertEqual(self.store.test(item["id"])["last_test_status"],"connected")
            self.assertEqual(test.call_args.args[1],SECRET)
        updated=self.store.save(spec(name="renamed",password=None),item["id"])
        self.assertIsNone(updated["last_test_status"])
        self.assertEqual(updated["revision"],2)
        with self.assertRaises(SourceConflict): self.store.save(spec(server="other.example",password=None),item["id"])
        with patch("app.data_sources.probe",return_value=False) as test:
            self.assertEqual(self.store.test(item["id"])["last_test_status"],"failed")
            self.assertEqual(test.call_args.args[1],SECRET)

    def test_disabled_untrusted_and_missing(self):
        with self.assertRaises(SourceNotFound): self.store.test("missing")
        item=self.store.save(spec(enabled=False))
        with patch("app.data_sources.probe") as test, self.assertRaises(SourceConflict):
            self.store.test(item["id"])
        test.assert_not_called()
        other=self.store.save(spec(name="TLS",trust_server_certificate=True))
        with self.assertRaises(SourceConflict): self.store.test(other["id"])
        with patch("app.data_sources.probe",return_value=True):
            self.assertEqual(self.store.test(other["id"],allow_untrusted=True)["last_test_status"],"connected")

    def test_stale_probe_cannot_update_new_profile(self):
        item=self.store.save(spec())
        def concurrent(*args):
            self.store.save(spec(name="renamed",password=None),item["id"])
            return True
        with patch("app.data_sources.probe",side_effect=concurrent), self.assertRaises(SourceConflict):
            self.store.test(item["id"])
        self.assertIsNone(self.store.list()[0]["last_test_at"])

    def test_probe_uses_fixed_sql_and_escaped_odbc(self):
        source=spec(database="DB;ext",username="test}user").model_dump(exclude={"password"})
        connection=MagicMock()
        connection.cursor().execute().fetchone.return_value=(1,)
        with patch("app.data_sources.pyodbc.connect",return_value=connection) as connect:
            self.assertTrue(probe(source,SECRET))
        cs=connect.call_args.args[0]
        self.assertIn("DATABASE={DB;ext}",cs)
        self.assertIn("UID={test}}user}",cs)
        self.assertIn("PWD={very-secret;{credential}}}",cs)
        self.assertIn("Encrypt=yes;TrustServerCertificate=no;ApplicationIntent=ReadOnly",cs)
        connection.cursor().execute.assert_called_with("SELECT 1")
        connection.close.assert_called_once()
        with patch("app.data_sources.pyodbc.connect",side_effect=RuntimeError(SECRET)):
            self.assertFalse(probe(source,SECRET))
