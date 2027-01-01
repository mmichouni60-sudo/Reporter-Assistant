"""Local, bounded security activity journal; never records request contents."""
import ipaddress
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "data" / "audit.sqlite3"
ACTIONS = ("login", "logout", "password_change", "user_list", "user_create",
           "user_update", "user_reset", "report_run", "report_rerun", "report_list",
           "report_read", "report_open", "report_delete", "report_favorite",
           "dashboard", "monthly_sales", "export_xlsx", "diagnostics", "audit_read",
           "source_list", "source_create", "source_update", "source_test", "catalog_list", "catalog_scan", "catalog_read",
           "relationship_list", "relationship_generate", "relationship_manual", "relationship_validate", "relationship_decide",
           "semantic_generate", "semantic_read", "semantic_edit", "semantic_decide", "metric_list", "metric_create", "metric_edit", "metric_decide", "metric_preview", "learned_sources", "learned_plan", "learned_run", "learned_history_list", "learned_history_open", "learned_history_replan", "learned_history_delete", "learned_export_xlsx")
OUTCOMES = ("success", "denied", "invalid", "not_found", "rate_limited",
            "clarification", "error")


def safe_ip(value):
    try:
        # Keep only a real address, never arbitrary header strings.
        return str(ipaddress.ip_address(value)) if value and "%" not in value else None
    except (ValueError, TypeError):
        return None


def safe_target(value):
    value = str(value) if value is not None else ""
    return value if re.fullmatch(r"(?:[a-f0-9]{32}|[1-9][0-9]{0,18})", value) else None


class AuditLog:
    def __init__(self, path, *, days=90, max_rows=100_000, clock=time.time):
        self.path = Path(path)
        self.days = max(1, min(365, days))
        self.max_rows = max(1, min(1_000_000, max_rows))
        self.clock = clock

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=3)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _schema(conn):
        conn.execute("""CREATE TABLE IF NOT EXISTS audit_events(
            id INTEGER PRIMARY KEY AUTOINCREMENT, occurred_at INTEGER NOT NULL,
            action TEXT NOT NULL, outcome TEXT NOT NULL, http_status INTEGER NOT NULL,
            actor_id TEXT, username TEXT, role TEXT, client_ip TEXT, target_id TEXT,
            duration_ms INTEGER NOT NULL, request_id TEXT NOT NULL)""")
        conn.execute("CREATE INDEX IF NOT EXISTS ix_audit_time ON audit_events(occurred_at)")

    def _prune(self, conn, now):
        conn.execute("DELETE FROM audit_events WHERE occurred_at < ?", (now - self.days * 86400,))
        conn.execute("""DELETE FROM audit_events WHERE id <=
            (SELECT id FROM audit_events ORDER BY id DESC LIMIT 1 OFFSET ?)""", (self.max_rows,))

    def record(self, *, action, outcome, status, principal=None, client_ip=None,
               target_id=None, duration_ms=0, request_id):
        if action not in ACTIONS or outcome not in OUTCOMES:
            raise ValueError("Invalid audit event")
        if not re.fullmatch(r"[a-f0-9]{32}", request_id):
            raise ValueError("Invalid request ID")
        now = int(self.clock())
        actor = safe_target(principal.id) if principal else None
        username = principal.username if principal and re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,63}", principal.username) else None
        role = principal.role if principal and principal.role in ("admin", "analyst", "viewer", "legacy") else None
        with closing(self._connect()) as conn, conn:
            self._schema(conn)
            conn.execute("""INSERT INTO audit_events(occurred_at,action,outcome,http_status,actor_id,
                username,role,client_ip,target_id,duration_ms,request_id)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (now, action, outcome, status, actor, username, role, safe_ip(client_ip),
                 safe_target(target_id), max(0, min(2**31-1, int(duration_ms))), request_id))
            self._prune(conn, now)

    def list(self, *, limit=50, before_id=None, action=None, outcome=None, username=None):
        if not 1 <= limit <= 100 or (before_id is not None and not 1 <= before_id < 2**63):
            raise ValueError("Invalid audit page")
        if action is not None and action not in ACTIONS or outcome is not None and outcome not in OUTCOMES:
            raise ValueError("Invalid audit filter")
        now = int(self.clock())
        clauses, args = ["occurred_at >= ?"], [now - self.days * 86400]
        for field, value in (("id", before_id), ("action", action), ("outcome", outcome), ("username", username)):
            if value is not None:
                clauses.append(field + (" < ?" if field == "id" else " = ?"))
                args.append(value)
        with closing(self._connect()) as conn, conn:
            self._schema(conn)
            self._prune(conn, now)
            events = [dict(row) for row in conn.execute(
                "SELECT * FROM audit_events WHERE " + " AND ".join(clauses) +
                " ORDER BY id DESC LIMIT ?", (*args, limit + 1))]
        more = len(events) > limit
        events = events[:limit]
        return {"events": events, "next_before_id": events[-1]["id"] if more else None,
                "retention_days": self.days, "max_rows": self.max_rows}


def audit_store():
    path = os.getenv("REPORT_AUDIT_DB", "").strip()
    return AuditLog(Path(path).expanduser() if path else DEFAULT_PATH,
                    days=int(os.getenv("REPORT_AUDIT_DAYS", "90")),
                    max_rows=int(os.getenv("REPORT_AUDIT_MAX_ROWS", "100000")))
