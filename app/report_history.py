"""Server-owned, persistent report snapshots. No DWH or model calls on read."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3


DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "report_history.sqlite3"
MAX_SNAPSHOT_BYTES = 2 * 1024 * 1024
# Explicitly exclude credentials, previous conversation, and API diagnostics.
SNAPSHOT_FIELDS = (
    "status", "title", "chart", "currency", "column_metadata", "data_freshness",
    "report_periods", "report_state", "columns", "rows", "row_count",
    "truncated", "sql", "sql_repaired", "planning_model",
)


class ReportHistory:
    snapshot_fields = SNAPSHOT_FIELDS
    max_rows = 200
    max_snapshot_bytes = MAX_SNAPSHOT_BYTES

    def __init__(self, path, owner_id=None, *, include_legacy=False):
        self.path = Path(path)
        self.owner_id = owner_id
        self.include_legacy = include_legacy and owner_id is not None

    def _scope(self, column):
        predicate = column + " IS ?"
        if self.include_legacy:
            predicate = "(" + predicate + " OR " + column + " IS NULL)"
        return predicate, (self.owner_id,)

    @contextmanager
    def _connection(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Create a private file on POSIX; Windows uses the parent directory ACL.
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        with closing(sqlite3.connect(self.path, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    question TEXT NOT NULL,
                    title TEXT NOT NULL,
                    row_count INTEGER NOT NULL,
                    snapshot TEXT NOT NULL,
                    owner_id TEXT
                )
            """)
            # Additive migration: old rows retain NULL ownership, visible to admins
            # in users mode (or the legacy key in explicit legacy mode) only.
            if not any(row[1] == "owner_id" for row in conn.execute("PRAGMA table_info(reports)")):
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    if not any(row[1] == "owner_id" for row in conn.execute("PRAGMA table_info(reports)")):
                        conn.execute("ALTER TABLE reports ADD COLUMN owner_id TEXT")
            conn.execute("CREATE INDEX IF NOT EXISTS reports_owner_idx ON reports(owner_id,id)")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS report_usage (
                    report_id INTEGER PRIMARY KEY REFERENCES reports(id) ON DELETE CASCADE,
                    favorite INTEGER NOT NULL DEFAULT 0 CHECK(favorite IN (0,1)),
                    opened INTEGER NOT NULL DEFAULT 0,
                    rerun INTEGER NOT NULL DEFAULT 0
                )
            """)
            with conn:
                yield conn

    def save(self, question, report):
        if report.get("status") != "ok":
            raise ValueError("Only successful reports can be archived")
        if not isinstance(question, str) or not 5 <= len(question) <= 1000:
            raise ValueError("Invalid question")
        if not isinstance(report.get("title"), str) or not report["title"].strip():
            raise ValueError("Invalid report title")
        if not isinstance(report.get("rows"), list) or len(report["rows"]) > self.max_rows:
            raise ValueError("Invalid report rows")
        snapshot = {key: report[key] for key in self.snapshot_fields if key in report}
        body = json.dumps(snapshot, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if len(body.encode("utf-8")) > self.max_snapshot_bytes:
            raise ValueError("Snapshot exceeds archive size limit")
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._connection() as conn:
            cursor = conn.execute(
                "INSERT INTO reports(created_at, question, title, row_count, snapshot, owner_id) VALUES (?, ?, ?, ?, ?, ?)",
                (created_at, question, report["title"][:1000], len(report["rows"]), body, self.owner_id),
            )
            report_id = cursor.lastrowid
        return {"id": report_id, "created_at": created_at}

    @staticmethod
    def _meta(row):
        return {**dict(row), "favorite": bool(row["favorite"]), "can_rerun": bool(row["can_rerun"])}

    _META_SQL = """
        r.id, r.created_at, r.question, r.title, r.row_count,
        COALESCE(u.favorite, 0) AS favorite,
        COALESCE(u.opened, 0) AS opened,
        COALESCE(u.rerun, 0) AS rerun,
        COALESCE(u.opened, 0) + COALESCE(u.rerun, 0) AS usage_count,
        CASE WHEN json_type(r.snapshot, '$.report_state') = 'object' THEN 1 ELSE 0 END AS can_rerun
    """
    _JOIN_SQL = " FROM reports r LEFT JOIN report_usage u ON u.report_id = r.id"

    def list(self, limit=25, before_id=None, view="all"):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Invalid page size")
        if before_id is not None and (type(before_id) is not int or not 1 <= before_id <= 2**63 - 1):
            raise ValueError("Invalid page cursor")
        if view not in ("all", "favorites", "popular") or (view == "popular" and before_id is not None):
            raise ValueError("Invalid history view or cursor")
        scope, owner = self._scope("r.owner_id")
        predicates, params = [scope], list(owner)
        if view == "favorites":
            predicates.append("u.favorite = 1")
        elif view == "popular":
            predicates.append("COALESCE(u.opened, 0) + COALESCE(u.rerun, 0) > 0")
        if before_id is not None:
            predicates.append("r.id < ?")
            params.append(before_id)
        where = " WHERE " + " AND ".join(predicates) if predicates else ""
        order = "usage_count DESC, r.id DESC" if view == "popular" else "r.id DESC"
        with self._connection() as conn:
            rows = conn.execute("SELECT " + self._META_SQL + self._JOIN_SQL + where +
                                " ORDER BY " + order + " LIMIT ?", (*params, limit + 1)).fetchall()
        items = [self._meta(row) for row in rows[:limit]]
        return {"items": items, "next_before_id": items[-1]["id"] if view != "popular" and len(rows) > limit else None}

    def _get(self, conn, report_id):
        scope, owner = self._scope("r.owner_id")
        row = conn.execute("SELECT " + self._META_SQL + ", r.snapshot" + self._JOIN_SQL +
                           " WHERE r.id = ? AND " + scope, (report_id, *owner)).fetchone()
        if row is None:
            return None
        result = self._meta(row)
        result["report"] = json.loads(result.pop("snapshot"))
        return result

    def get(self, report_id):
        with self._connection() as conn:
            return self._get(conn, report_id)

    def set_favorite(self, report_id, favorite):
        if type(favorite) is not bool:
            raise ValueError("Favorite must be boolean")
        scope, owner = self._scope("owner_id")
        with self._connection() as conn:
            cursor = conn.execute("""
                INSERT INTO report_usage(report_id, favorite)
                SELECT id, ? FROM reports WHERE id = ? AND """ + scope + """
                ON CONFLICT(report_id) DO UPDATE SET favorite = excluded.favorite
                """, (int(favorite), report_id, *owner))
            return cursor.rowcount == 1

    def open(self, report_id):
        """Count an explicit user open (GET remains read-only)."""
        scope, owner = self._scope("owner_id")
        with self._connection() as conn:
            conn.execute("""
                INSERT INTO report_usage(report_id, opened)
                SELECT id, 1 FROM reports WHERE id = ? AND """ + scope + """
                ON CONFLICT(report_id) DO UPDATE SET opened = opened + 1
                """, (report_id, *owner))
            return self._get(conn, report_id)

    def record_rerun(self, report_id):
        scope, owner = self._scope("owner_id")
        with self._connection() as conn:
            cursor = conn.execute("""
                INSERT INTO report_usage(report_id, rerun)
                SELECT id, 1 FROM reports WHERE id = ? AND """ + scope + """
                ON CONFLICT(report_id) DO UPDATE SET rerun = rerun + 1
                """, (report_id, *owner))
            return cursor.rowcount == 1

    def delete(self, report_id):
        scope, owner = self._scope("owner_id")
        with self._connection() as conn:
            cursor = conn.execute("DELETE FROM reports WHERE id = ? AND " + scope, (report_id, *owner))
            return cursor.rowcount == 1


def history_store(owner_id=None, *, include_legacy=False):
    configured = os.getenv("REPORT_HISTORY_DB", "").strip()
    return ReportHistory(Path(configured).expanduser() if configured else DEFAULT_PATH, owner_id, include_legacy=include_legacy)


def learned_history_path(base):
    base = Path(base).expanduser().resolve()
    return base.with_name(base.name + ".learned.sqlite3")
