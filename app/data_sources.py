"""Company-local source profiles and guarded connection factory."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, StrictInt, field_validator
import pyodbc

ROOT = Path(__file__).resolve().parents[1]
MAX_SOURCES = 50

class SourceConflict(Exception): pass
class SourceNotFound(Exception): pass
class SourceUnavailable(Exception): pass


def source_paths(env=None):
    env = os.environ if env is None else env
    db = Path(env.get("REPORT_SOURCES_DB", "").strip() or ROOT/"data"/"data_sources.sqlite3").expanduser().resolve()
    key = Path(env.get("REPORT_SOURCES_KEY_FILE", "").strip() or ROOT/"data"/"source_credentials.key").expanduser().resolve()
    other_paths = {Path(env.get(setting, "").strip() or ROOT/"data"/filename).expanduser().resolve()
                   for setting, filename in (("REPORT_USERS_DB", "users.sqlite3"),
                                             ("REPORT_HISTORY_DB", "report_history.sqlite3"),
                                             ("REPORT_AUDIT_DB", "audit.sqlite3"))}
    if db == key or db in other_paths or key in other_paths:
        raise SourceUnavailable("مسیر کلید و دیتابیس منابع باید مستقل باشد.")
    return db, key


def clean(value):
    value = value.strip()
    if not value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("Invalid text")
    return value


class SourceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    server: str = Field(min_length=1, max_length=253)
    port: StrictInt = Field(default=1433, ge=1, le=65535)
    database: str = Field(min_length=1, max_length=128)
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr | None = Field(default=None, min_length=1, max_length=512)
    schemas: list[str] = Field(min_length=1, max_length=50)
    enabled: StrictBool = True
    trust_server_certificate: StrictBool = False

    @field_validator("name", "database", "username")
    @classmethod
    def validate_text(cls, value):
        return clean(value)

    @field_validator("server")
    @classmethod
    def validate_server(cls, value):
        value = value.strip().lower()
        if not value or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                                for part in value.split(".")):
            raise ValueError("Use a DNS name or IPv4 address and separate port")
        return value

    @field_validator("username")
    @classmethod
    def reject_sa(cls, value):
        if value.casefold() == "sa":
            raise ValueError("Use a restricted reader account")
        return value

    @field_validator("password")
    @classmethod
    def validate_password(cls, value):
        if value is not None and any(ord(c) < 32 or ord(c) == 127 for c in value.get_secret_value()):
            raise ValueError("Invalid password")
        return value

    @field_validator("schemas")
    @classmethod
    def validate_schemas(cls, value):
        value = [clean(v) for v in value]
        if any(len(v) > 128 for v in value) or len({v.casefold() for v in value}) != len(value):
            raise ValueError("Invalid or duplicate schemas")
        return value


class SourceStore:
    def __init__(self, path, key_path):
        self.path, self.key_path = Path(path), Path(key_path)

    def _connect(self):
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("""CREATE TABLE IF NOT EXISTS data_sources(
              id TEXT PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE,
              server TEXT NOT NULL, port INTEGER NOT NULL, database_name TEXT NOT NULL,
              username TEXT NOT NULL, password_cipher BLOB NOT NULL,
              schemas_json TEXT NOT NULL, enabled INTEGER NOT NULL, trust_tls INTEGER NOT NULL,
              revision INTEGER NOT NULL, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
              last_test_at INTEGER, last_test_status TEXT)""")
        except BaseException:
            conn.close()
            raise
        return conn

    def _cipher(self):
        try:
            with self.key_path.open("rb") as f:
                key = f.read(129)
            return Fernet(key)
        except (OSError, ValueError) as exc:
            raise SourceUnavailable("کلید رمزگذاری منابع داده موجود یا معتبر نیست.") from exc

    def key_ready(self):
        try:
            self._cipher()
            return True
        except SourceUnavailable:
            return False

    def init_key(self):
        # Serialize initialization with writes to the registry; never replace a lost key.
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM data_sources LIMIT 1").fetchone():
                raise SourceConflict("منابع ثبت‌شده وجود دارند؛ کلید اصلی را بازیابی کنید.")
            self.key_path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            try:
                fd = os.open(self.key_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError as exc:
                raise SourceConflict("کلید از قبل موجود است؛ بازنویسی نشد.") from exc
            with os.fdopen(fd, "wb") as stream:
                stream.write(Fernet.generate_key())
                stream.flush()
                os.fsync(stream.fileno())

    @staticmethod
    def _public(row):
        return {"id": row["id"], "name": row["name"], "engine": "sqlserver",
                "server": row["server"], "port": row["port"], "database": row["database_name"],
                "username": row["username"], "schemas": json.loads(row["schemas_json"]),
                "enabled": bool(row["enabled"]), "trust_server_certificate": bool(row["trust_tls"]),
                "revision": row["revision"], "last_test_at": row["last_test_at"],
                "last_test_status": row["last_test_status"]}

    @staticmethod
    def _row(db, source_id):
        row = db.execute("SELECT * FROM data_sources WHERE id=?", (source_id,)).fetchone()
        if row is None:
            raise SourceNotFound("منبع داده یافت نشد.")
        return row

    def list(self):
        with closing(self._connect()) as db:
            return [self._public(r) for r in db.execute("SELECT * FROM data_sources ORDER BY name,id")]

    def save(self, spec, source_id=None):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            old = self._row(db, source_id) if source_id else None
            if old is None and db.execute("SELECT COUNT(*) FROM data_sources").fetchone()[0] >= MAX_SOURCES:
                raise SourceConflict("سقف منابع داده تکمیل شده است.")
            target = (spec.server, spec.port, spec.database, spec.username, int(spec.trust_server_certificate))
            if spec.password is None:
                if old is None or target != tuple(old[k] for k in ("server","port","database_name","username","trust_tls")):
                    raise SourceConflict("برای مقصد یا حساب جدید رمز عبور را وارد کنید.")
                encrypted = old["password_cipher"]
            else:
                encrypted = self._cipher().encrypt(spec.password.get_secret_value().encode("utf-8"))
            values = (spec.name, *target[:4], encrypted, json.dumps(spec.schemas, ensure_ascii=False),
                      int(spec.enabled), target[4])
            try:
                if old is None:
                    source_id = uuid4().hex
                    db.execute("""INSERT INTO data_sources(id,name,server,port,database_name,username,password_cipher,
                               schemas_json,enabled,trust_tls,revision,created_at,updated_at)
                               VALUES(?,?,?,?,?,?,?,?,?,?,1,?,?)""", (source_id, *values, now, now))
                else:
                    db.execute("""UPDATE data_sources SET name=?,server=?,port=?,database_name=?,username=?,
                               password_cipher=?,schemas_json=?,enabled=?,trust_tls=?,revision=revision+1,
                               updated_at=?,last_test_at=NULL,last_test_status=NULL WHERE id=?""", (*values, now, source_id))
            except sqlite3.IntegrityError as exc:
                raise SourceConflict("نام منبع داده تکراری است.") from exc
            return self._public(self._row(db, source_id))

    def connection_profile(self, source_id, *, allow_untrusted=False, require_test=False):
        with closing(self._connect()) as db:
            row = self._row(db, source_id)
        if not row["enabled"]:
            raise SourceConflict("منبع داده غیرفعال است.")
        if row["trust_tls"] and not allow_untrusted:
            raise SourceConflict("عدم اعتبارسنجی گواهی فقط برای آزمون و شناخت محلی مجاز است.")
        if require_test and row["last_test_status"] != "connected":
            raise SourceConflict("ابتدا آزمون اتصال همین نسخه منبع را با موفقیت انجام دهید.")
        try:
            password = self._cipher().decrypt(row["password_cipher"]).decode("utf-8")
        except (InvalidToken, UnicodeError) as exc:
            raise SourceUnavailable("رمز منبع با کلید موجود قابل بازیابی نیست.") from exc
        return self._public(row), password

    def test(self, source_id, *, allow_untrusted=False):
        source, password = self.connection_profile(source_id, allow_untrusted=allow_untrusted)
        status = "connected" if probe(source, password) else "failed"
        with closing(self._connect()) as db, db:
            changed = db.execute("UPDATE data_sources SET last_test_at=?,last_test_status=? WHERE id=? AND revision=?",
                                 (int(time.time()), status, source_id, source["revision"])).rowcount
            if changed != 1:
                raise SourceConflict("مشخصات در حین آزمون تغییر کرد؛ دوباره آزمون کنید.")
            return self._public(self._row(db, source_id))


def _odbc(value):
    return "{" + value.replace("}", "}}") + "}"


def open_sqlserver(source, password):
    # ApplicationIntent is routing intent, NOT a permission boundary.
    cs = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=" + _odbc(f"tcp:{source['server']},{source['port']}")
          + ";DATABASE=" + _odbc(source["database"]) + ";UID=" + _odbc(source["username"])
          + ";PWD=" + _odbc(password) + ";Encrypt=yes;TrustServerCertificate="
          + ("yes" if source["trust_server_certificate"] else "no") + ";ApplicationIntent=ReadOnly")
    return pyodbc.connect(cs, timeout=5, autocommit=True)


def probe(source, password):
    try:
        with closing(open_sqlserver(source, password)) as conn:
            conn.timeout = 5
            return conn.cursor().execute("SELECT 1").fetchone()[0] == 1
    except Exception:
        # Never return or log driver errors containing the connection string.
        return False


def source_store():
    return SourceStore(*source_paths())


def main():
    from dotenv import load_dotenv
    load_dotenv()
    parser = argparse.ArgumentParser(description="Initialize the separate source credential key.")
    parser.add_argument("command", choices=["init-key"])
    parser.parse_args()
    try:
        source_store().init_key()
    except (SourceConflict, SourceUnavailable) as exc:
        parser.exit(1, str(exc) + "\n")
    except (OSError, sqlite3.Error):
        parser.exit(1, "Unable to initialize source key or registry.\n")
    print("Source credential key initialized. Keep it private; back it up separately.")


if __name__ == "__main__":
    main()
