"""Bounded request controls and structured auditing for HTTP APIs."""
import logging
import ipaddress
import os
import re
import secrets
import threading
import time
from collections import deque
from urllib.parse import urlsplit

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

from app.audit_log import audit_store, safe_ip
from app.licensing import runtime_license, LicenseError

ROUTES = (
    ("POST", r"/api/auth/login", "login"), ("POST", r"/api/auth/logout", "logout"),
    ("POST", r"/api/auth/password", "password_change"), ("GET", r"/api/users", "user_list"),
    ("POST", r"/api/users", "user_create"), ("PUT", r"/api/users/([^/]+)", "user_update"),
    ("POST", r"/api/users/([^/]+)/password", "user_reset"),
    ("POST", r"/api/assistant/ask", "report_run"),
    ("GET", r"/api/assistant/learned/sources", "learned_sources"),
    ("POST", r"/api/assistant/learned/plan", "learned_plan"),
    ("POST", r"/api/assistant/learned/run", "learned_run"),
    ("GET", r"/api/assistant/learned/history", "learned_history_list"),
    ("POST", r"/api/assistant/learned/history/([^/]+)/open", "learned_history_open"),
    ("POST", r"/api/assistant/learned/history/([^/]+)/replan", "learned_history_replan"),
    ("DELETE", r"/api/assistant/learned/history/([^/]+)", "learned_history_delete"),
    ("POST", r"/api/assistant/learned/export/xlsx", "learned_export_xlsx"),
    ("GET", r"/api/reports/history", "report_list"),
    ("GET", r"/api/reports/history/([^/]+)", "report_read"),
    ("POST", r"/api/reports/history/([^/]+)/open", "report_open"),
    ("POST", r"/api/reports/history/([^/]+)/rerun", "report_rerun"),
    ("PUT", r"/api/reports/history/([^/]+)/favorite", "report_favorite"),
    ("DELETE", r"/api/reports/history/([^/]+)", "report_delete"),
    ("GET", r"/api/reports/dashboard", "dashboard"),
    ("GET", r"/api/reports/sales/monthly", "monthly_sales"),
    ("POST", r"/api/reports/export/xlsx", "export_xlsx"),
    ("GET", r"/api/(?:db/test|schema/(?:tables|columns|relationships|catalog))", "diagnostics"),
    ("GET", r"/api/audit", "audit_read"),
    ("GET", r"/api/data-sources", "source_list"),
    ("POST", r"/api/data-sources", "source_create"),
    ("PUT", r"/api/data-sources/([^/]+)", "source_update"),
    ("POST", r"/api/data-sources/([^/]+)/test", "source_test"),
    ("GET", r"/api/data-sources/([^/]+)/catalog", "catalog_list"),
    ("POST", r"/api/data-sources/([^/]+)/catalog/scan", "catalog_scan"),
    ("GET", r"/api/data-sources/([^/]+)/catalog/[^/]+/objects(?:/[^/]+)?", "catalog_read"),
    ("GET", r"/api/data-sources/([^/]+)/catalog/[^/]+/relationships", "relationship_list"),
    ("POST", r"/api/data-sources/([^/]+)/catalog/[^/]+/relationships/generate", "relationship_generate"),
    ("POST", r"/api/data-sources/([^/]+)/catalog/[^/]+/relationships/manual", "relationship_manual"),
    ("POST", r"/api/data-sources/([^/]+)/catalog/[^/]+/relationships/[^/]+/validate", "relationship_validate"),
    ("PUT", r"/api/data-sources/([^/]+)/catalog/[^/]+/relationships/[^/]+/decision", "relationship_decide"),
    ("POST", r"/api/data-sources/([^/]+)/catalog/[^/]+/semantics/generate", "semantic_generate"),
    ("GET", r"/api/data-sources/([^/]+)/catalog/[^/]+/objects/[^/]+/semantics", "semantic_read"),
    ("PUT", r"/api/data-sources/([^/]+)/catalog/[^/]+/objects/[^/]+/semantics/[^/]+", "semantic_edit"),
    ("PUT", r"/api/data-sources/([^/]+)/catalog/[^/]+/objects/[^/]+/semantics/[^/]+/decision", "semantic_decide"),
    ("GET", r"/api/data-sources/([^/]+)/catalog/[^/]+/objects/[^/]+/metrics", "metric_list"),
    ("POST", r"/api/data-sources/([^/]+)/catalog/[^/]+/objects/[^/]+/metrics", "metric_create"),
    ("PUT", r"/api/data-sources/([^/]+)/catalog/[^/]+/objects/[^/]+/metrics/[^/]+", "metric_edit"),
    ("PUT", r"/api/data-sources/([^/]+)/catalog/[^/]+/objects/[^/]+/metrics/[^/]+/decision", "metric_decide"),
    ("POST", r"/api/data-sources/([^/]+)/catalog/[^/]+/objects/[^/]+/metrics/[^/]+/preview", "metric_preview"),
)
ROUTES = tuple((method, re.compile(pattern), action) for method, pattern, action in ROUTES)
HEAVY = {"report_run": ("report", 12), "report_rerun": ("report", 12),
         "learned_plan": ("report", 12), "learned_run": ("metric_preview", 6), "learned_history_replan": ("report", 12), "learned_export_xlsx": ("export", 30),
         "monthly_sales": ("dashboard", 30), "dashboard": ("dashboard", 30),
         "export_xlsx": ("export", 30), "diagnostics": ("diagnostics", 30), "source_test": ("source_test", 12), "catalog_scan": ("catalog_scan", 3), "relationship_generate": ("relationship_generate", 3),
         "relationship_validate": ("relationship_validate", 6), "semantic_generate": ("semantic_generate", 3), "metric_preview": ("metric_preview", 6)}


class RateLimiter:
    """Process-local sliding window; bounded memory even with arbitrary clients."""
    def __init__(self, *, max_keys=4096, clock=time.monotonic):
        self.buckets = {}
        self.max_keys = max_keys
        self.clock = clock
        self.lock = threading.Lock()

    def allow(self, key, limit):
        with self.lock:
            now = self.clock()
            if key not in self.buckets:
                if len(self.buckets) >= self.max_keys:
                    self.buckets = {k: v for k, v in self.buckets.items() if v and v[-1] > now - 60}
                    if len(self.buckets) >= self.max_keys:
                        return False
                self.buckets[key] = deque()
            bucket = self.buckets[key]
            while bucket and bucket[0] <= now - 60:
                bucket.popleft()
            if len(bucket) >= limit:
                return False
            bucket.append(now)
            return True


rate_limiter = RateLimiter()


def classify(method, path):
    for expected, pattern, action in ROUTES:
        match = pattern.fullmatch(path)
        if expected == method and match:
            return action, match.group(1) if match.lastindex else None
    return None, None


def guard_principal(request, principal):
    action = getattr(request.state, "audit_action", None)
    if action in HEAVY:
        bucket, limit = HEAVY[action]
        if not rate_limiter.allow(("actor", principal.id or "legacy", bucket), limit):
            raise HTTPException(429, "تعداد درخواست‌ها بیش از حد مجاز است. کمی صبر کنید.",
                                headers={"Retry-After": "60"})


def report_outcome(request, result):
    status = result.get("status")
    request.state.audit_outcome = ("success" if status == "ok" else
                                   "clarification" if status == "needs_clarification" else "error")


def outcome_for(status):
    if status == 429:
        return "rate_limited"
    if status in (401, 403):
        return "denied"
    if status == 404:
        return "not_found"
    if status >= 500:
        return "error"
    if status >= 400:
        return "invalid"
    return "success"


def host_allowed(host):
    configured = os.getenv("APP_ALLOWED_HOSTS", "").strip()
    if not configured:
        return True
    try:
        # urllib parses IPv6 literals and strips the optional port.
        parsed = urlsplit("//" + host)
        return bool(parsed.hostname and parsed.username is None and not parsed.path and
                    not parsed.query and not parsed.fragment and
                    parsed.hostname.lower() in {h.strip().lower().strip("[]") for h in configured.split(",")})
    except ValueError:
        return False


def body_limit(action):
    if action in ("metric_create", "metric_edit"):
        return 64 * 1024
    if action in ("export_xlsx", "learned_export_xlsx"):
        return 4 * 1024 * 1024
    if action in ("login", "logout", "password_change", "user_create", "user_update", "user_reset", "source_create", "source_update", "source_test", "catalog_scan", "relationship_generate", "relationship_manual", "relationship_validate", "relationship_decide", "semantic_generate", "semantic_edit", "semantic_decide", "metric_create", "metric_edit", "metric_decide", "metric_preview", "learned_plan", "learned_run"):
        return 16 * 1024
    return 256 * 1024


class SecurityMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path, method = scope["path"], scope["method"]
        api = path.startswith("/api/")
        action, target = classify(method, path)
        state = scope.setdefault("state", {})
        state.update(audit_action=action, audit_target=target)
        client = safe_ip((scope.get("client") or (None,))[0])
        request_id = secrets.token_hex(16)
        started = time.monotonic()
        status = 500
        sent = False
        completed = False
        docs = path in ("/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json")

        async def secured_send(message):
            nonlocal status, sent, completed
            if message["type"] == "http.response.start":
                sent = True
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
                if not docs:
                    headers["Content-Security-Policy"] = ("default-src 'self'; script-src 'self'; "
                        "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; "
                        "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
                if api or docs or path in ("/assistant", "/dashboard", "/login", "/users", "/account", "/audit", "/sources"):
                    headers["Cache-Control"] = "no-store"
                if scope.get("scheme") == "https":
                    headers["Strict-Transport-Security"] = "max-age=31536000"
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                completed = True
            await send(message)

        async def reject(code, detail, headers=None):
            await JSONResponse({"detail": detail}, status_code=code, headers=headers)(scope, receive, secured_send)

        try:
            headers = Headers(scope=scope)
            if not host_allowed(headers.get("host", "")):
                return await reject(400, "میزبان درخواست معتبر نیست.")
            try:
                license = await run_in_threadpool(runtime_license)
            except LicenseError as exc:
                return await reject(503, str(exc))
            state["verified_license"] = license
            if license is None and client is not None and not ipaddress.ip_address(client).is_loopback:
                return await reject(503, "اجرای شبکه‌ای به لایسنس معتبر نیاز دارد.")
            if license is not None:
                if os.getenv("APP_AUTH_MODE", "legacy").strip().lower() != "users":
                    return await reject(503, "نسخه دارای لایسنس فقط در حالت حساب کاربری اجرا می‌شود.")
                if client is not None and not ipaddress.ip_address(client).is_loopback and (
                    scope.get("scheme") != "https" or os.getenv("APP_SESSION_SECURE", "yes").strip().lower() != "yes"
                    or not os.getenv("APP_ALLOWED_HOSTS", "").strip()
                ):
                    return await reject(403, "دسترسی شبکه‌ای فقط با HTTPS، نشست امن و فهرست میزبان‌های مجاز ممکن است.")
            if docs and os.getenv("APP_AUTH_MODE", "legacy").strip().lower() != "legacy":
                return await reject(404, "یافت نشد.")
            if api:
                if not rate_limiter.allow(("ip", client or "unknown", "api"), 240) or (
                    action == "login" and not rate_limiter.allow(("ip", client or "unknown", "login"), 20)):
                    return await reject(429, "تعداد درخواست‌ها بیش از حد مجاز است. کمی صبر کنید.", {"Retry-After": "60"})
                if method in ("POST", "PUT", "PATCH"):
                    limit = body_limit(action)
                    try:
                        length = int(headers.get("content-length", "0"))
                        if length < 0:
                            raise ValueError
                    except ValueError:
                        return await reject(400, "طول درخواست معتبر نیست.")
                    if length > limit:
                        return await reject(413, "حجم درخواست بیش از حد مجاز است.")
                    data = bytearray()
                    while True:
                        message = await receive()
                        if message["type"] == "http.disconnect":
                            return
                        chunk = message.get("body", b"")
                        if len(data) + len(chunk) > limit:
                            return await reject(413, "حجم درخواست بیش از حد مجاز است.")
                        data.extend(chunk)
                        if not message.get("more_body", False):
                            break
                    original_receive = receive
                    pending = True

                    async def replay():
                        nonlocal pending
                        if pending:
                            pending = False
                            return {"type": "http.request", "body": bytes(data), "more_body": False}
                        return await original_receive()
                    receive = replay
            await self.app(scope, receive, secured_send)
        except Exception as exc:
            if not api or sent:
                raise
            logging.getLogger("uvicorn.error").warning("API request failed: %s", type(exc).__name__)
            await reject(500, "خطای داخلی سرویس.")
        finally:
            # Unknown paths and static assets are deliberately not journaled.
            if action and completed:
                result = state.get("audit_outcome", "success") if status < 400 else outcome_for(status)
                try:
                    await run_in_threadpool(audit_store().record, action=action, outcome=result,
                        status=status, principal=state.get("audit_principal"), client_ip=client,
                        target_id=state.get("audit_target"), duration_ms=int((time.monotonic()-started)*1000),
                        request_id=request_id)
                except Exception as exc:
                    logging.getLogger("uvicorn.error").error("Audit storage failure: %s", type(exc).__name__)
