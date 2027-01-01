from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app.deployment import (DATABASES, DeploymentError, create_backup, data_paths,
                            production_config, probe, recover_backup, verify_backup)


class DeploymentTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "data"
        self.data.mkdir()
        self.paths = {name: self.data/name for name in DATABASES}
        for name, (_, tables) in DATABASES.items():
            with closing(sqlite3.connect(self.paths[name])) as db, db:
                for table in tables:
                    if table == "users":
                        db.execute("CREATE TABLE users(id TEXT, role TEXT, active INTEGER)")
                        db.execute("INSERT INTO users VALUES ('u','admin',1)")
                    elif table == "sessions":
                        db.execute("CREATE TABLE sessions(token_hash TEXT)")
                        db.execute("INSERT INTO sessions VALUES ('old-session')")
                    else:
                        db.execute("CREATE TABLE " + table + "(id INTEGER)")
                        db.execute("INSERT INTO " + table + " VALUES (1)")
        self.destination = self.root/"backup"

    def backup(self):
        return create_backup(self.paths, self.destination)

    def test_backup_preserves_data_and_removes_only_copied_sessions(self):
        snapshot = self.backup()
        manifest = verify_backup(snapshot)
        self.assertEqual(len(manifest["databases"]),5)
        self.assertTrue(manifest["accounts_sessions_removed"])
        for name, expected in (("users.sqlite3",0),("report_history.sqlite3",1),("audit.sqlite3",1)):
            table = {"users.sqlite3":"sessions","report_history.sqlite3":"reports","audit.sqlite3":"audit_events"}[name]
            with closing(sqlite3.connect(snapshot/name)) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM "+table).fetchone()[0],expected)
        with closing(sqlite3.connect(self.paths["users.sqlite3"])) as live:
            self.assertEqual(live.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],1)
        self.assertNotEqual(snapshot,self.backup())

    def test_version_one_backup_still_restorable(self):
        snapshot=self.backup()
        manifest=verify_backup(snapshot)
        manifest["version"]=1
        manifest["databases"].pop("data_sources.sqlite3")
        manifest["databases"].pop("report_history.sqlite3.learned.sqlite3")
        (snapshot/"report_history.sqlite3.learned.sqlite3").unlink()
        (snapshot/"data_sources.sqlite3").unlink()
        (snapshot/"manifest.json").write_text(json.dumps(manifest))
        self.assertEqual(verify_backup(snapshot)["version"],1)
        recovered=recover_backup(snapshot,self.root/"old-recovered")
        self.assertFalse((recovered/"data_sources.sqlite3").exists())

    def test_learned_archive_backup_and_version_two_recovery(self):
        name="report_history.sqlite3.learned.sqlite3"
        path=data_paths({"REPORT_HISTORY_DB":str(self.data/"custom.db")})[name]
        self.assertEqual(path,self.data/"custom.db.learned.sqlite3")
        snapshot=self.backup()
        recovered=recover_backup(snapshot,self.root/"new-with-learned")
        self.assertTrue((recovered/name).is_file())
        manifest=verify_backup(snapshot)
        manifest["version"]=2
        manifest["databases"].pop(name)
        (snapshot/name).unlink()
        (snapshot/"manifest.json").write_text(json.dumps(manifest))
        self.assertEqual(verify_backup(snapshot)["version"],2)
        recovered=recover_backup(snapshot,self.root/"old-v2")
        self.assertFalse((recovered/name).exists())

    def test_live_wal_snapshot_contains_committed_rows(self):
        with closing(sqlite3.connect(self.paths["audit.sqlite3"])) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("INSERT INTO audit_events VALUES (2)")
            writer.commit()
            snapshot=self.backup()
            with closing(sqlite3.connect(snapshot/"audit.sqlite3")) as copied:
                self.assertEqual(copied.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0],2)

    def test_recover_new_directory_never_overwrites(self):
        snapshot=self.backup()
        recovered=recover_backup(snapshot,self.root/"recovered")
        self.assertTrue((recovered/"users.sqlite3").is_file())
        with closing(sqlite3.connect(recovered/"users.sqlite3")) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],0)
        with self.assertRaises(DeploymentError):
            recover_backup(snapshot,self.data)
        with self.assertRaises(DeploymentError):
            recover_backup(snapshot,recovered)

    def test_tampering_and_path_injection_rejected(self):
        snapshot=self.backup()
        manifest_file=snapshot/"manifest.json"
        original=json.loads(manifest_file.read_text())
        changed=json.loads(manifest_file.read_text())
        changed["databases"]["../unsafe.sqlite3"]=changed["databases"].pop("audit.sqlite3")
        manifest_file.write_text(json.dumps(changed))
        with self.assertRaises(DeploymentError): verify_backup(snapshot)
        manifest_file.write_text(json.dumps(original))
        with (snapshot/"audit.sqlite3").open("ab") as file: file.write(b"changed")
        with self.assertRaises(DeploymentError): recover_backup(snapshot,self.root/"invalid")
        self.assertFalse((self.root/"invalid").exists())

    def test_optional_db_missing_and_required_accounts_missing(self):
        self.paths["audit.sqlite3"].unlink()
        snapshot=self.backup()
        self.assertEqual(verify_backup(snapshot)["databases"]["audit.sqlite3"],{"status":"not_created"})
        self.paths["users.sqlite3"].unlink()
        with self.assertRaises(DeploymentError): self.backup()
        self.assertFalse(any(self.destination.glob(".partial-*")))

    def test_active_admin_required_and_failure_never_publishes(self):
        with closing(sqlite3.connect(self.paths["users.sqlite3"])) as conn, conn:
            conn.execute("UPDATE users SET active=0")
        with self.assertRaises(DeploymentError): self.backup()
        self.assertEqual(list(self.destination.iterdir()),[])

    def test_resolved_paths_prevent_collision(self):
        with self.assertRaises(DeploymentError):
            data_paths({"REPORT_USERS_DB":str(self.paths["users.sqlite3"]),
                        "REPORT_HISTORY_DB":str(self.paths["users.sqlite3"])})
        self.assertEqual(data_paths({"REPORT_USERS_DB":str(self.paths["users.sqlite3"])})["users.sqlite3"],self.paths["users.sqlite3"])

    def settings(self):
        cert=self.root/"cert.pem"; key=self.root/"key.pem"
        cert.touch(); key.touch()
        return {"APP_AUTH_MODE":"users","APP_SESSION_SECURE":"yes","DB_TRUST_SERVER_CERTIFICATE":"no",
                "DB_SERVER":"sql.local","DB_NAME":"DWH","DB_USER":"reader","DB_PASSWORD":"secret",
                "OPENAI_API_KEY":"secret","OPENAI_MODEL":"model",
                "REPORT_DEPLOY_HOSTNAME":"reporter.company.local","APP_ALLOWED_HOSTS":"reporter.company.local",
                "REPORT_DEPLOY_BIND":"192.168.10.20","REPORT_DEPLOY_TLS_CERT":str(cert),"REPORT_DEPLOY_TLS_KEY":str(key)}

    def test_production_safe_defaults_and_tls_validation(self):
        env=self.settings()
        with patch("app.deployment.ssl.SSLContext") as context:
            config=production_config(env)
            self.assertEqual(config["host"],"192.168.10.20")
            self.assertEqual(config["port"],8443)
            context.return_value.load_cert_chain.assert_called_once()
            context.return_value.load_cert_chain.side_effect=OSError("secret key path")
            with self.assertRaisesRegex(DeploymentError,"TLS certificate/key invalid"):
                production_config(env)

    def test_insecure_settings_fail_closed(self):
        env=self.settings()
        for change in ({"APP_AUTH_MODE":"legacy"},{"APP_SESSION_SECURE":"no"},
                       {"DB_TRUST_SERVER_CERTIFICATE":"yes"},{"DB_USER":"sa"},
                       {"APP_ALLOWED_HOSTS":"*"},{"APP_ALLOWED_HOSTS":"other.local"},
                       {"REPORT_DEPLOY_BIND":"0.0.0.0"},{"REPORT_DEPLOY_BIND":"8.8.8.8"},
                       {"REPORT_DEPLOY_PORT":"0"},{"OPENAI_API_KEY":"replace_me"}):
            with self.subTest(change=change), self.assertRaises(DeploymentError):
                production_config({**env,**change})

    def test_probe_rejects_http_credentials_and_unexpected_paths(self):
        for url in ("http://localhost","https://user:pass@localhost","https://localhost/api/users","https://localhost/?secret=1"):
            with self.subTest(url=url), self.assertRaises(DeploymentError):
                probe(url)

    def test_backup_copies_catalog_with_registry(self):
        from app.data_sources import SourceStore
        from app.source_catalog import CatalogStore
        from test_source_catalog import spec,example
        source_db=self.paths["data_sources.sqlite3"]
        source_db.unlink()
        key=self.root/"source.key"
        sources=SourceStore(source_db,key)
        sources.init_key()
        item=sources.save(spec())
        snap=CatalogStore(sources)._save(item,example())["snapshot"]
        from app.source_relationships import RelationshipStore, ManualRelation, Decision
        relationships=RelationshipStore(sources)
        mapping=ManualRelation(source_name="Sales.Invoice",target_name="dbo.Product",
                               pairs=[{"source":"ProdID","target":"ID"}])
        rid=relationships.manual(item["id"],snap["id"],mapping)["id"]
        relationships.decide(item["id"],snap["id"],rid,Decision(decision="rejected",expected_revision=1))
        from app.source_semantics import SemanticStore, SemanticEdit
        semantics=SemanticStore(sources)
        saved=semantics.edit(item["id"],snap["id"],1,0,SemanticEdit(label="داده تجاری",role="fact",grain="یک ردیف تجاری",expected_revision=0))
        semantics.decide(item["id"],snap["id"],1,0,Decision(decision="approved",expected_revision=saved["revision"]))
        from app.source_metrics import MetricStore, MetricEdit, MetricDecision
        metrics=MetricStore(sources)
        metric=metrics.save(item["id"],snap["id"],1,MetricEdit(label="تعداد",calculation="count_rows",expected_revision=0))
        approved=metrics.decide(item["id"],snap["id"],1,metric["id"],MetricDecision(decision="approved",
            expected_revision=metric["revision"],expected_context=metric["review_context"]))
        self.assertTrue(approved["usable"])
        backup=self.backup()
        self.assertFalse((backup/key.name).exists())
        recovered=recover_backup(backup,self.root/"catalog-recovered")
        restored=CatalogStore(SourceStore(recovered/"data_sources.sqlite3",key))
        self.assertEqual(restored.list(item["id"])["snapshots"][0]["id"],snap["id"])
        self.assertEqual(restored.objects(item["id"],snap["id"])["total"],3)
        restored_relations=RelationshipStore(SourceStore(recovered/"data_sources.sqlite3",key))
        self.assertEqual(restored_relations.list(item["id"],snap["id"],decision="rejected")["relationships"][0]["id"],rid)
        restored_semantics=SemanticStore(SourceStore(recovered/"data_sources.sqlite3",key))
        self.assertEqual(restored_semantics.object(item["id"],snap["id"],1)["table"]["decision"],"approved")
        restored_metrics=MetricStore(SourceStore(recovered/"data_sources.sqlite3",key))
        self.assertTrue(restored_metrics.list(item["id"],snap["id"],1)["metrics"][0]["usable"])
