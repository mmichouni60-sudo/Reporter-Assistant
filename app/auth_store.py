"""Local account/session storage; independent from DWH and report snapshots."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
import argparse
import getpass
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
from app.licensing import runtime_license, LicenseError

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "users.sqlite3"
PASSWORD_ROUNDS = 600_000
SESSION_SECONDS = 8 * 60 * 60
LOCK_SECONDS = 10 * 60
MAX_FAILURES = 5
ROLES = ("admin", "analyst", "viewer")


class AccountConflict(ValueError):
    pass


class AccountNotFound(ValueError):
    pass


@dataclass(frozen=True)
class Principal:
    id: str
    username: str
    display_name: str
    role: str

    def public(self):
        return {"id": self.id, "username": self.username, "display_name": self.display_name, "role": self.role}


def normalize_username(value):
    value = value.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,63}", value):
        raise ValueError("نام کاربری باید ۳ تا ۶۴ حرف یا رقم انگلیسی باشد.")
    return value


def validate_password(password):
    if not isinstance(password, str) or not 12 <= len(password) <= 128 or not password.strip():
        raise ValueError("رمز عبور باید بین ۱۲ تا ۱۲۸ نویسه باشد.")


def _derive(password, salt, rounds):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)


def password_hash(password):
    validate_password(password)
    salt = secrets.token_bytes(16)
    return f"pbkdf2_sha256${PASSWORD_ROUNDS}${salt.hex()}${_derive(password, salt, PASSWORD_ROUNDS).hex()}"


def verify_password(password, stored):
    if not isinstance(password, str) or len(password) > 128:
        return False
    try:
        algorithm, rounds, salt, expected = stored.split("$")
        rounds = int(rounds)
        if algorithm != "pbkdf2_sha256" or not 1 <= rounds <= 2_000_000:
            return False
        return hmac.compare_digest(_derive(password, bytes.fromhex(salt), rounds), bytes.fromhex(expected))
    except (ValueError, TypeError):
        return False


def _token_digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _valid_token(token):
    return isinstance(token, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]{43}", token))


def _principal(row):
    return Principal(row["id"], row["username"], row["display_name"], row["role"])


class AccountStore:
    def __init__(self, path, clock=time.time, *, license=None):
        self.path = Path(path)
        self.clock = clock
        self.license = license

    @contextmanager
    def _connection(self, write=False):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        with closing(sqlite3.connect(self.path, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("""CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL, password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('admin','analyst','viewer')),
                active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
                failed_attempts INTEGER NOT NULL DEFAULT 0,
                last_failed INTEGER NOT NULL DEFAULT 0,
                locked_until INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL
            )""")
            conn.execute("CREATE INDEX IF NOT EXISTS sessions_user_idx ON sessions(user_id)")
            with conn:
                if write:
                    conn.execute("BEGIN IMMEDIATE")
                yield conn

    @staticmethod
    def _public(row):
        return {**_principal(row).public(), "active": bool(row["active"]), "created_at": row["created_at"]}

    @staticmethod
    def _active_count(conn):
        return conn.execute("SELECT COUNT(*) FROM users WHERE active=1").fetchone()[0]

    def _check_new_seat(self, conn):
        # Must run under the same BEGIN IMMEDIATE transaction as create/activation.
        if self.license and self._active_count(conn) >= self.license.max_active_users:
            raise AccountConflict("سقف حساب‌های فعال لایسنس تکمیل شده است.")

    def license_status(self):
        with self._connection() as conn:
            active = self._active_count(conn)
            return self.license.public(active) if self.license else {"mode":"development","active_users":active}

    def create(self, username, display_name, password, role, *, bootstrap=False):
        username = normalize_username(username)
        display_name = display_name.strip()
        if not display_name or len(display_name) > 100 or role not in ROLES:
            raise ValueError("نام نمایشی یا نقش معتبر نیست.")
        hashed = password_hash(password)
        with self._connection(write=True) as conn:
            if bootstrap and (role != "admin" or conn.execute("SELECT 1 FROM users LIMIT 1").fetchone()):
                raise AccountConflict("حساب اولیه قبلاً ایجاد شده است.")
            self._check_new_seat(conn)
            user_id = secrets.token_hex(16)
            try:
                conn.execute("INSERT INTO users(id,username,display_name,password_hash,role,created_at) VALUES (?,?,?,?,?,?)",
                             (user_id, username, display_name, hashed, role, int(self.clock())))
            except sqlite3.IntegrityError as exc:
                raise AccountConflict("نام کاربری قبلاً ثبت شده است.") from exc
            return self._public(conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())

    def list(self):
        with self._connection() as conn:
            return [self._public(r) for r in conn.execute("SELECT * FROM users ORDER BY username")]

    def _get(self, conn, user_id):
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise AccountNotFound("کاربر یافت نشد.")
        return row

    def update(self, user_id, *, display_name, role, active):
        display_name = display_name.strip()
        if not display_name or len(display_name) > 100 or role not in ROLES or type(active) is not bool:
            raise ValueError("مشخصات کاربر نامعتبر است.")
        with self._connection(write=True) as conn:
            row = self._get(conn, user_id)
            if row["role"] == "admin" and row["active"] and (role != "admin" or not active):
                count = conn.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1").fetchone()[0]
                if count <= 1:
                    raise AccountConflict("آخرین مدیر فعال را نمی‌توان غیرفعال کرد یا تغییر نقش داد.")
            if active and not row["active"]:
                self._check_new_seat(conn)
            changed = row["role"] != role or bool(row["active"]) != active
            conn.execute("UPDATE users SET display_name=?, role=?, active=? WHERE id=?",
                         (display_name, role, int(active), user_id))
            if changed:
                conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            return self._public(self._get(conn, user_id))

    def reset_password(self, user_id, password, *, current_password=None, expected_token=None):
        hashed = password_hash(password)
        with self._connection(write=True) as conn:
            row = self._get(conn, user_id)
            if current_password is not None:
                # Bind the password change to a still-valid authenticated session.
                session = conn.execute("SELECT 1 FROM sessions WHERE user_id=? AND token_hash=? AND expires_at>?",
                                       (user_id, _token_digest(expected_token), int(self.clock()))).fetchone() if _valid_token(expected_token) else None
                if not session or not row["active"] or not verify_password(current_password, row["password_hash"]):
                    raise AccountConflict("رمز فعلی یا نشست معتبر نیست.")
            conn.execute("UPDATE users SET password_hash=?,failed_attempts=0,last_failed=0,locked_until=0 WHERE id=?", (hashed, user_id))
            conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))

    def login(self, username, password):
        try:
            username = normalize_username(username)
        except ValueError:
            username = ""
        if not isinstance(password, str) or len(password) > 128:
            return None
        now = int(self.clock())
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        # Do not keep a SQLite write lock while doing expensive password hashing.
        dummy = f"pbkdf2_sha256${PASSWORD_ROUNDS}${'00'*16}${'00'*32}"
        ok = verify_password(password, row["password_hash"] if row else dummy)
        if not row:
            return None
        with self._connection(write=True) as conn:
            current = self._get(conn, row["id"])
            if not current["active"] or current["locked_until"] > now or current["password_hash"] != row["password_hash"]:
                return None
            if not ok:
                previous = current["failed_attempts"] if now-current["last_failed"] < LOCK_SECONDS and not current["locked_until"] else 0
                failed = previous+1
                conn.execute("UPDATE users SET failed_attempts=?,last_failed=?,locked_until=? WHERE id=?",
                             (failed, now, now+LOCK_SECONDS if failed >= MAX_FAILURES else 0, row["id"]))
                return None
            conn.execute("UPDATE users SET failed_attempts=0,last_failed=0,locked_until=0 WHERE id=?", (row["id"],))
            conn.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
            token=secrets.token_urlsafe(32)
            conn.execute("INSERT INTO sessions(token_hash,user_id,expires_at) VALUES (?,?,?)",
                         (_token_digest(token), row["id"], now+SESSION_SECONDS))
            return token, _principal(current)

    def resolve(self, token):
        if not _valid_token(token):
            return None
        with self._connection() as conn:
            row = conn.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>? AND u.active=1",
                               (_token_digest(token), int(self.clock()))).fetchone()
            return _principal(row) if row else None

    def logout(self, token):
        if _valid_token(token):
            with self._connection(write=True) as conn:
                conn.execute("DELETE FROM sessions WHERE token_hash=?", (_token_digest(token),))


def account_store():
    configured = os.getenv("REPORT_USERS_DB", "").strip()
    return AccountStore(Path(configured).expanduser() if configured else DEFAULT_PATH, license=runtime_license())


def main():
    from dotenv import load_dotenv
    load_dotenv()
    parser=argparse.ArgumentParser(description="Provision or recover a local Reporter Assistant administrator.")
    parser.add_argument("action", choices=("bootstrap", "reset-admin-password"))
    parser.add_argument("--username", default="admin")
    parser.add_argument("--display-name", default="مدیر سامانه")
    args=parser.parse_args()
    password=getpass.getpass("Password (12+ characters): ")
    if password != getpass.getpass("Confirm password: "):
        parser.exit(1, "Passwords do not match.\n")
    try:
        store=account_store()
        if args.action=="bootstrap":
            store.create(args.username,args.display_name,password,"admin",bootstrap=True)
        else:
            username=normalize_username(args.username)
            user=next((u for u in store.list() if u["username"]==username and u["role"]=="admin" and u["active"]),None)
            if user is None:
                raise ValueError("Active administrator not found.")
            store.reset_password(user["id"],password)
        print("Administrator credentials saved. No password was printed.")
    except (ValueError, LicenseError, OSError, sqlite3.Error) as exc:
        parser.exit(1, str(exc)+"\n" if isinstance(exc, (ValueError, LicenseError)) else "Account storage unavailable.\n")


if __name__ == "__main__":
    main()
