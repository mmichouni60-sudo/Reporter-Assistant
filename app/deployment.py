"""Single-node Windows/intranet deployment and local SQLite recovery tools.

The commands do not change DWH data, firewall policy, or operating-system tasks.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import ssl
import tempfile
import time
from urllib.parse import urlsplit
from app.report_history import learned_history_path
from app.licensing import runtime_license, LicenseError
from urllib.request import build_opener, HTTPSHandler, HTTPRedirectHandler, ProxyHandler

ROOT = Path(__file__).resolve().parents[1]
DATABASES = {
    "users.sqlite3": ("REPORT_USERS_DB", ("users", "sessions")),
    "report_history.sqlite3": ("REPORT_HISTORY_DB", ("reports", "report_usage")),
    "report_history.sqlite3.learned.sqlite3": (None, ("reports", "report_usage")),
    "audit.sqlite3": ("REPORT_AUDIT_DB", ("audit_events",)),
    "data_sources.sqlite3": ("REPORT_SOURCES_DB", ("data_sources",)),
}
REQUIRED = ("users.sqlite3",)
BACKUP_VERSION = 3


class DeploymentError(Exception):
    """Fixed, safe operator-facing messages (never raw database/SSL errors)."""


def data_paths(env):
    paths = {name: Path(env.get(key, "").strip() or ROOT / "data" / name).expanduser().resolve()
             for name, (key, _) in DATABASES.items() if key is not None}
    paths["report_history.sqlite3.learned.sqlite3"] = learned_history_path(paths["report_history.sqlite3"])
    if len(set(paths.values())) != len(paths):
        raise DeploymentError("Each SQLite database must have its own path.")
    return paths


def _ro(path):
    if not path.is_file():
        raise DeploymentError("SQLite source is missing.")
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


def _check_database(path, name, require_admin=False, no_sessions=False):
    with closing(_ro(path)) as conn:
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise DeploymentError("SQLite quick_check failed: " + name)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not set(DATABASES[name][1]).issubset(tables):
            raise DeploymentError("Unexpected SQLite schema: " + name)
        if name == "data_sources.sqlite3":
            catalog_tables = {"source_catalog_snapshots", "source_catalog_objects"}
            if tables & catalog_tables and (not catalog_tables.issubset(tables)
                    or conn.execute("PRAGMA foreign_key_check").fetchone()):
                raise DeploymentError("Incomplete or inconsistent source catalog.")
            relation_tables = {"source_relationships", "source_relationship_runs"}
            if tables & relation_tables and (not (catalog_tables | relation_tables).issubset(tables)
                    or conn.execute("PRAGMA foreign_key_check").fetchone()):
                raise DeploymentError("Incomplete or inconsistent relationship catalog.")
            if "source_semantics" in tables and (not catalog_tables.issubset(tables)
                    or conn.execute("PRAGMA foreign_key_check").fetchone()):
                raise DeploymentError("Incomplete or inconsistent semantic catalog.")
            if "source_metrics" in tables and (not (catalog_tables|{"source_semantics"}).issubset(tables)
                    or conn.execute("PRAGMA foreign_key_check").fetchone()):
                raise DeploymentError("Incomplete or inconsistent metric catalog.")
        if require_admin and not conn.execute("SELECT 1 FROM users WHERE role='admin' AND active=1 LIMIT 1").fetchone():
            raise DeploymentError("No active application administrator; bootstrap or recover an account first.")
        if no_sessions and conn.execute("SELECT 1 FROM sessions LIMIT 1").fetchone():
            raise DeploymentError("Recovered account database contains sessions.")


def _sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _copy_database(source, destination, name):
    deadline = time.monotonic() + 120
    def progress(status, remaining, total):
        if time.monotonic() > deadline:
            raise DeploymentError("SQLite backup timed out: " + name)

    # Backup API reads a transactionally consistent database even with live writers.
    # This is not a transaction spanning the independent databases.
    fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    with closing(_ro(source)) as src, closing(sqlite3.connect(destination, timeout=5)) as dst:
        src.backup(dst, pages=128, progress=progress, sleep=0.1)
        dst.execute("PRAGMA journal_mode=DELETE")
        if name == "users.sqlite3":
            # Never reactivate old sessions when this backup is restored.
            with dst:
                dst.execute("PRAGMA secure_delete=ON")
                dst.execute("DELETE FROM sessions")
            dst.execute("VACUUM")
    _check_database(destination, name, require_admin=name in REQUIRED, no_sessions=name in REQUIRED)


def create_backup(paths, destination):
    destination = Path(destination).resolve()
    if destination.is_relative_to(ROOT):
        raise DeploymentError("Backup destination must be outside the project repository.")
    for path in paths.values():
        if destination == path or destination.is_relative_to(path):
            raise DeploymentError("Backup destination cannot be a database file.")
    # Use a unique staging directory; never replace an existing snapshot.
    _private_dir(destination)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(4)
    final = destination / ("reporter-" + stamp)
    stage = destination / (".partial-" + stamp)
    stage.mkdir(mode=0o700)
    try:
        entries = {}
        for name in DATABASES:
            source = paths[name]
            if not source.is_file():
                if name in REQUIRED or source.exists():
                    raise DeploymentError("Required SQLite source unavailable: " + name)
                entries[name] = {"status": "not_created"}
                continue
            copied = stage / name
            _copy_database(source, copied, name)
            entries[name] = {"status": "ok", "bytes": copied.stat().st_size, "sha256": _sha(copied)}
        with (stage / "manifest.json").open("x", encoding="utf-8") as file:
            json.dump({"version": BACKUP_VERSION, "created_utc": datetime.now(timezone.utc).isoformat(),
                       "accounts_sessions_removed": True, "databases": entries}, file, indent=2)
        verify_backup(stage)
        stage.rename(final)
        return final
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def verify_backup(directory):
    directory = Path(directory)
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file() or manifest_path.is_symlink() or manifest_path.stat().st_size > 65536:
        raise DeploymentError("Missing or invalid backup manifest.")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries = manifest["databases"]
        if manifest["version"] not in (1, 2, BACKUP_VERSION) or manifest["accounts_sessions_removed"] is not True:
            raise ValueError
        expected = set(DATABASES)
        if manifest["version"] < 3:
            expected.remove("report_history.sqlite3.learned.sqlite3")
        if manifest["version"] == 1:
            expected.remove("data_sources.sqlite3")
        if not isinstance(entries, dict) or set(entries) != expected:
            raise ValueError
        for name, entry in entries.items():
            path = directory / name
            if entry == {"status": "not_created"} and name not in REQUIRED:
                if path.exists() or path.is_symlink():
                    raise ValueError
                continue
            if (not path.is_file() or path.is_symlink() or entry.get("status") != "ok"
                    or entry.get("bytes") != path.stat().st_size or entry.get("sha256") != _sha(path)):
                raise ValueError
            # A normal backup contains standalone files, not live WAL sidecars.
            if any((directory / (name + suffix)).exists() for suffix in ("-wal", "-shm", "-journal")):
                raise ValueError
            _check_database(path, name, require_admin=name in REQUIRED, no_sessions=name in REQUIRED)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise DeploymentError("Backup manifest or checksum verification failed.") from exc
    return manifest


def recover_backup(source, target):
    """Prepare a separate, verified data directory. Never overwrite live data."""
    source, target = Path(source).resolve(), Path(target).resolve()
    if target.exists() or target.is_relative_to(source):
        raise DeploymentError("Recovery target must be a new directory outside the backup.")
    manifest = verify_backup(source)
    _private_dir(target.parent)
    stage = target.parent / (".recovery-" + secrets.token_hex(8))
    stage.mkdir(mode=0o700)
    try:
        for name, entry in manifest["databases"].items():
            if entry["status"] == "ok":
                copy = stage / name
                shutil.copyfile(source / name, copy)
                if _sha(copy) != entry["sha256"]:
                    raise DeploymentError("Recovery copy checksum mismatch.")
                _check_database(copy, name, require_admin=name in REQUIRED, no_sessions=name in REQUIRED)
        # Recheck just before publishing, never use replace().
        if target.exists():
            raise DeploymentError("Recovery target already exists.")
        stage.rename(target)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return target


def _valid_host(value):
    # Deployment is deliberately limited to exact DNS names or IPv4 addresses.
    return bool(value and len(value) <= 253 and all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in value.lower().split(".")))


def production_config(env):
    if env.get("APP_AUTH_MODE", "").strip().lower() != "users":
        raise DeploymentError("APP_AUTH_MODE must be users.")
    if env.get("APP_SESSION_SECURE", "").strip().lower() != "yes":
        raise DeploymentError("APP_SESSION_SECURE must be yes.")
    if env.get("DB_TRUST_SERVER_CERTIFICATE", "no").strip().lower() != "no":
        raise DeploymentError("Production requires DB_TRUST_SERVER_CERTIFICATE=no and a trusted SQL Server certificate.")
    if env.get("REPORT_SOURCE_ALLOW_UNTRUSTED_TLS", "no").strip().lower() != "no":
        raise DeploymentError("Production requires REPORT_SOURCE_ALLOW_UNTRUSTED_TLS=no.")
    for key in ("DB_SERVER", "DB_NAME", "DB_USER", "DB_PASSWORD", "OPENAI_API_KEY", "OPENAI_MODEL"):
        if not env.get(key, "").strip() or env[key].startswith("replace_"):
            raise DeploymentError("Missing required setting: " + key)
    if env["DB_USER"].lower().strip() == "sa":
        raise DeploymentError("Use a dedicated read-only DWH login, not sa.")
    hostname = env.get("REPORT_DEPLOY_HOSTNAME", "").strip().lower()
    allowed = [x.strip().lower() for x in env.get("APP_ALLOWED_HOSTS", "").split(",")]
    if not _valid_host(hostname) or not all(_valid_host(x) for x in allowed) or hostname not in allowed:
        raise DeploymentError("Set REPORT_DEPLOY_HOSTNAME and exact APP_ALLOWED_HOSTS (no wildcard/port).")
    try:
        address = ipaddress.IPv4Address(env.get("REPORT_DEPLOY_BIND", "127.0.0.1"))
        port = int(env.get("REPORT_DEPLOY_PORT", "8443"))
    except ValueError as exc:
        raise DeploymentError("Invalid bind IPv4 address or port.") from exc
    private = any(address in ipaddress.IPv4Network(network) for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
    if not (address.is_loopback or private) or not 1 <= port <= 65535:
        raise DeploymentError("Bind only to a specific private IPv4 address or loopback; never 0.0.0.0.")
    cert, key = [Path(env.get(setting, "").strip()).expanduser().resolve() for setting in
                 ("REPORT_DEPLOY_TLS_CERT", "REPORT_DEPLOY_TLS_KEY")]
    if not cert.is_file() or not key.is_file() or cert == key:
        raise DeploymentError("Set separate TLS certificate-chain and private-key PEM files.")
    # Validate that the key matches the chain. Trust and SAN are checked by probe.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    try:
        context.load_cert_chain(str(cert), str(key), password=lambda: "")
    except (ssl.SSLError, OSError, ValueError) as exc:
        raise DeploymentError("TLS certificate/key invalid, mismatched, encrypted, or unreadable.") from exc
    logs = Path(env.get("REPORT_DEPLOY_LOG_DIR", "").strip() or ROOT / "data" / "logs").expanduser().resolve()
    return {"host": str(address), "port": port, "hostname": hostname, "cert": cert, "key": key, "logs": logs}


def preflight(env, check_dwh=True):
    config = production_config(env)
    try:
        license = runtime_license(env, required=True)
    except LicenseError as exc:
        raise DeploymentError(str(exc)) from exc
    paths = data_paths(env)
    for name, path in paths.items():
        if path.is_file():
            _check_database(path, name, require_admin=name in REQUIRED)
        elif name in REQUIRED or path.exists():
            raise DeploymentError("Missing required SQLite database: " + name)
    # The source registry is optional; a populated one requires its original key.
    if paths["data_sources.sqlite3"].is_file():
        from app.data_sources import SourceStore, SourceUnavailable, source_paths
        try:
            db, source_key = source_paths(env)
            with closing(_ro(db)) as registry:
                has_sources = registry.execute("SELECT 1 FROM data_sources LIMIT 1").fetchone()
            if has_sources and not SourceStore(db, source_key).key_ready():
                raise DeploymentError("Existing source registry requires its original credential key.")
        except SourceUnavailable as exc:
            raise DeploymentError("Invalid source registry paths.") from exc
    # Check permissions with a short-lived, empty file; never mutate database rows.
    for directory in {config["logs"], *(path.parent for path in paths.values())}:
        _private_dir(directory)
        with tempfile.NamedTemporaryFile(dir=directory):
            pass
    for path in paths.values():
        if path.is_file():
            with path.open("r+b"):
                pass
    # Verify installed packages, ODBC driver and SQL connection without exposing details.
    try:
        import pyodbc
        from app.main import connect
        if "ODBC Driver 18 for SQL Server" not in pyodbc.drivers():
            raise DeploymentError("ODBC Driver 18 for SQL Server not installed.")
        if check_dwh:
            with closing(connect()) as conn:
                conn.timeout = 10
                cursor = conn.cursor()
                if cursor.execute("SELECT 1").fetchone()[0] != 1:
                    raise DeploymentError("DWH probe failed.")
    except DeploymentError:
        raise
    except Exception as exc:
        raise DeploymentError("Application dependencies or encrypted DWH connection unavailable (" + type(exc).__name__ + ").") from exc
    with closing(_ro(paths["users.sqlite3"])) as db:
        active_count = db.execute("SELECT COUNT(*) FROM users WHERE active=1").fetchone()[0]
    if active_count > license.max_active_users:
        print("Warning: active accounts exceed license; report access restricted until corrected.", flush=True)
    return config


def serve(config):
    import uvicorn
    _private_dir(config["logs"])
    # Uvicorn access logs are disabled; rotate app/server diagnostic logs.
    log = RotatingFileHandler(config["logs"] / "reporter.log", maxBytes=5*1024*1024,
                              backupCount=5, encoding="utf-8")
    log.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    class NoTraceback(logging.Filter):
        def filter(self, record):
            record.exc_info = None
            record.exc_text = None
            record.stack_info = None
            return True
    log.addFilter(NoTraceback())
    logger = logging.getLogger("uvicorn")
    logger.handlers = [log, logging.StreamHandler()]
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for name in ("uvicorn.error", "uvicorn.access"):
        child = logging.getLogger(name)
        child.handlers.clear()
        child.propagate = True
    uvicorn.run("app.main:app", host=config["host"], port=config["port"],
                ssl_certfile=str(config["cert"]), ssl_keyfile=str(config["key"]),
                ssl_keyfile_password="", workers=1, proxy_headers=False, access_log=False,
                server_header=False, limit_concurrency=32, timeout_keep_alive=5,
                timeout_graceful_shutdown=30, log_config=None)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def probe(url, ca_file=None):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None or parsed.path not in ("", "/", "/health") or parsed.query or parsed.fragment:
        raise DeploymentError("Provide the HTTPS base URL or /health, without credentials or query.")
    context = ssl.create_default_context(cafile=ca_file)
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context), _NoRedirect())
    try:
        with opener.open("https://" + parsed.netloc + "/health", timeout=10) as response:
            if response.status != 200 or json.loads(response.read(4096)) != {"status": "ok"}:
                raise DeploymentError("Unexpected health response.")
    except DeploymentError:
        raise
    except Exception as exc:
        raise DeploymentError("HTTPS health probe failed (" + type(exc).__name__ + "). Check DNS, trust, certificate SAN, firewall and server.") from exc


def main():
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("check", help="Validate production configuration and SELECT 1")
    sub.add_parser("serve", help="Run verified single-worker HTTPS service")
    backup = sub.add_parser("backup", help="Create a verified SQLite snapshot directory")
    backup.add_argument("--destination", required=True, type=Path)
    verify = sub.add_parser("verify", help="Validate backup hashes and SQLite databases")
    verify.add_argument("directory", type=Path)
    recover = sub.add_parser("recover", help="Stage recovery into a NEW directory; never overwrite")
    recover.add_argument("directory", type=Path)
    recover.add_argument("--target", required=True, type=Path)
    health = sub.add_parser("probe", help="Verify HTTPS connection and health")
    health.add_argument("url")
    health.add_argument("--ca-file")
    args = parser.parse_args()
    try:
        if args.action in ("serve", "check"):
            config = preflight(os.environ)
            print("Preflight passed: signed license, users mode, TLS key pair, SQLite, dependencies, encrypted DWH probe.", flush=True)
            if args.action == "serve":
                serve(config)
        elif args.action == "backup":
            path = create_backup(data_paths(os.environ), args.destination)
            print("Verified backup saved:", path)
        elif args.action == "verify":
            verify_backup(args.directory)
            print("Backup verification passed.")
        elif args.action == "recover":
            print("Verified recovery files staged:", recover_backup(args.directory, args.target))
        else:
            probe(args.url, args.ca_file)
            print("HTTPS health verification passed.")
    except DeploymentError as exc:
        parser.exit(1, str(exc) + "\n")
    except (OSError, sqlite3.Error, ValueError, ImportError) as exc:
        parser.exit(1, "Deployment operation failed (" + type(exc).__name__ + "). Check local configuration and permissions.\n")


if __name__ == "__main__":
    main()
