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
    def __init__(self, path):
        self.path = Path(path)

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
            conn.execute("""
                CREATE TABLE IF NOT EXISTS reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    question TEXT NOT NULL,
                    title TEXT NOT NULL,
                    row_count INTEGER NOT NULL,
                    snapshot TEXT NOT NULL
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
        if not isinstance(report.get("rows"), list) or len(report["rows"]) > 200:
            raise ValueError("Invalid report rows")
        snapshot = {key: report[key] for key in SNAPSHOT_FIELDS if key in report}
        body = json.dumps(snapshot, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if len(body.encode("utf-8")) > MAX_SNAPSHOT_BYTES:
            raise ValueError("Snapshot exceeds archive size limit")
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._connection() as conn:
            cursor = conn.execute(
                "INSERT INTO reports(created_at, question, title, row_count, snapshot) VALUES (?, ?, ?, ?, ?)",
                (created_at, question, report["title"][:1000], len(report["rows"]), body),
            )
            report_id = cursor.lastrowid
        return {"id": report_id, "created_at": created_at}

    def list(self, limit=25, before_id=None):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Invalid page size")
        if before_id is not None and (type(before_id) is not int or not 1 <= before_id <= 2**63 - 1):
            raise ValueError("Invalid page cursor")
        with self._connection() as conn:
            columns = "SELECT id, created_at, question, title, row_count FROM reports"
            if before_id is None:
                rows = conn.execute(columns + " ORDER BY id DESC LIMIT ?", (limit + 1,)).fetchall()
            else:
                rows = conn.execute(columns + " WHERE id < ? ORDER BY id DESC LIMIT ?", (before_id, limit + 1)).fetchall()
        items = [dict(row) for row in rows[:limit]]
        return {"items": items, "next_before_id": items[-1]["id"] if len(rows) > limit else None}

    def get(self, report_id):
        with self._connection() as conn:
            row = conn.execute(
                "SELECT id, created_at, question, snapshot FROM reports WHERE id = ?", (report_id,)
            ).fetchone()
        if row is None:
            return None
        return {"id": row["id"], "created_at": row["created_at"], "question": row["question"],
                "report": json.loads(row["snapshot"])}

    def delete(self, report_id):
        with self._connection() as conn:
            cursor = conn.execute("DELETE FROM reports WHERE id = ?", (report_id,))
            return cursor.rowcount == 1


def history_store():
    configured = os.getenv("REPORT_HISTORY_DB", "").strip()
    return ReportHistory(Path(configured).expanduser() if configured else DEFAULT_PATH)
