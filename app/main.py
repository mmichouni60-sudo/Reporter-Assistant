from app.conversation import ReportContext, ReportState
from app.report_history import history_store
from fastapi.encoders import jsonable_encoder
from fastapi import Path as ApiPath
from fastapi.responses import JSONResponse, Response
import logging
import os
import pyodbc
from dotenv import load_dotenv
from fastapi import FastAPI, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, StrictBool, ValidationError
from typing import Literal
from app.assistant_engine import ask as ask_ai
from app.schema_catalog import discover as discover_schema
from app.data_freshness import watermark_cache
from app.management_dashboard import load_dashboard, DashboardPeriodError
from decimal import Decimal
from pathlib import Path
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from app.access_control import auth_mode, session_user, require, PERMISSIONS, router as access_router
from app.auth_store import Principal
from app.source_api import router as source_router
from app.learned_api import router as learned_router
from app.audit_log import audit_store, ACTIONS, OUTCOMES
from app.security import SecurityMiddleware, report_outcome
from html import escape

load_dotenv()
app = FastAPI(title="Reporter Assistant", version="0.1.0")
app.include_router(access_router)
app.include_router(source_router)
app.include_router(learned_router)
app.add_middleware(SecurityMiddleware)


@app.exception_handler(RequestValidationError)
async def safe_validation(request: Request, exc: RequestValidationError):
    # FastAPI normally includes the invalid input in the error body; never echo passwords.
    if request.url.path.startswith(("/api/data-sources","/api/assistant/learned")):
        return JSONResponse({"detail": "مشخصات منبع داده معتبر نیست."}, status_code=422,
                            headers={"Cache-Control": "no-store"})
    if request.url.path.startswith(("/api/auth/", "/api/users")):
        return JSONResponse({"detail": "ورودی حساب کاربری معتبر نیست."}, status_code=422,
                            headers={"Cache-Control": "no-store"})
    return await request_validation_exception_handler(request, exc)


def connect():
    values = {k: os.getenv(k, "") for k in ("DB_SERVER", "DB_NAME", "DB_USER", "DB_PASSWORD")}
    if not all(values.values()):
        raise HTTPException(503, "Database configuration is incomplete")
    return pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};"
        + "SERVER=" + values["DB_SERVER"] + ";DATABASE=" + values["DB_NAME"]
        + ";UID=" + values["DB_USER"] + ";PWD=" + values["DB_PASSWORD"]
        + ";Encrypt=yes;TrustServerCertificate=" + ("yes" if os.getenv("DB_TRUST_SERVER_CERTIFICATE", "no").lower() in ("yes", "true", "1") else "no") + ";ApplicationIntent=ReadOnly",
        timeout=5
    )

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/api/db/test")
def db_test(principal: Principal = Depends(require("diagnostics"))):
    try:
        with connect() as connection:
            row = connection.cursor().execute("SELECT DB_NAME(), @@SERVERNAME").fetchone()
            return {"connected": True, "database": row[0], "server": row[1]}
    except pyodbc.Error:
        raise HTTPException(503, "Database connection failed")

@app.get("/api/schema/tables")
def tables(principal: Principal = Depends(require("diagnostics"))):
    try:
        with connect() as connection:
            rows = connection.cursor().execute(
                "SELECT TABLE_SCHEMA, TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_TYPE='BASE TABLE' ORDER BY TABLE_SCHEMA, TABLE_NAME"
            ).fetchall()
            return [{"schema": r[0], "table": r[1]} for r in rows]
    except pyodbc.Error:
        raise HTTPException(503, "Database metadata unavailable")

@app.get("/api/schema/columns")
def columns(schema: str, table: str, principal: Principal = Depends(require("diagnostics"))):
    sql = """SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE
             FROM INFORMATION_SCHEMA.COLUMNS
             WHERE TABLE_SCHEMA=? AND TABLE_NAME=?
             ORDER BY ORDINAL_POSITION"""
    try:
        with connect() as connection:
            rows = connection.cursor().execute(sql, schema, table).fetchall()
            return [{"name": r[0], "type": r[1], "nullable": r[2] == "YES"} for r in rows]
    except pyodbc.Error:
        raise HTTPException(503, "Database metadata unavailable")

@app.get("/api/schema/relationships")
def relationships(principal: Principal = Depends(require("diagnostics"))):
    sql = """SELECT fk.name, ps.name, pt.name, pc.name, rs.name, rt.name, rc.name
             FROM sys.foreign_key_columns fkc
             JOIN sys.foreign_keys fk ON fk.object_id=fkc.constraint_object_id
             JOIN sys.tables pt ON pt.object_id=fkc.parent_object_id
             JOIN sys.schemas ps ON ps.schema_id=pt.schema_id
             JOIN sys.columns pc ON pc.object_id=pt.object_id AND pc.column_id=fkc.parent_column_id
             JOIN sys.tables rt ON rt.object_id=fkc.referenced_object_id
             JOIN sys.schemas rs ON rs.schema_id=rt.schema_id
             JOIN sys.columns rc ON rc.object_id=rt.object_id AND rc.column_id=fkc.referenced_column_id"""
    try:
        with connect() as connection:
            rows = connection.cursor().execute(sql).fetchall()
            return [{"foreign_key": r[0],
                     "from": {"schema": r[1], "table": r[2], "column": r[3]},
                     "to": {"schema": r[4], "table": r[5], "column": r[6]}} for r in rows]
    except pyodbc.Error:
        raise HTTPException(503, "Database metadata unavailable")

@app.get("/api/reports/sales/monthly")
def monthly_sales(year: int = Query(..., ge=1300, le=1600), principal: Principal = Depends(require("dashboard"))):
    """Monthly confirmed sales in IRR, using the Persian calendar."""
    sql = """
    SELECT d.jyear, d.jmonthN,
           SUM(CASE WHEN f.Is_Return=0 THEN ISNULL(f.Net_Price,0) ELSE 0 END) AS Gross_Sales,
           SUM(CASE WHEN f.Is_Return=1 THEN ISNULL(f.Net_Price,0) ELSE 0 END) AS Return_Amount,
           SUM(CASE WHEN f.Is_Return=0 THEN ISNULL(f.Net_Price,0)
                    WHEN f.Is_Return=1 THEN -ISNULL(f.Net_Price,0) ELSE 0 END) AS Net_Sales,
           SUM(CASE WHEN f.Is_Return=0 THEN ISNULL(f.Invoice_QTY,0)
                    WHEN f.Is_Return=1 THEN -ISNULL(f.Invoice_QTY,0) ELSE 0 END) AS Net_Qty
    FROM sale.Fact_Invoice AS f
    INNER JOIN sale.Dim_Date AS d ON f.Creation_Date_ID=d.MiladiDateKey
    WHERE d.jyear=? AND f.Invoice_Status IN (2,11)
    GROUP BY d.jyear,d.jmonthN
    ORDER BY d.jyear,d.jmonthN
    """
    try:
        with connect() as connection:
            rows = connection.cursor().execute(sql, year).fetchall()
            return {
                "year": year,
                "currency": "IRR",
                "months": [
                    {"year": int(r[0]), "month": int(r[1]),
                     "gross_sales": str(r[2] or Decimal(0)),
                     "return_amount": str(r[3] or Decimal(0)),
                     "net_sales": str(r[4] or Decimal(0)),
                     "net_qty": str(r[5] or Decimal(0))}
                    for r in rows
                ]
            }
    except pyodbc.Error:
        raise HTTPException(503, "Sales report unavailable")

@app.get("/dashboard", include_in_schema=False)
def dashboard(request: Request):
    return app_page(request, "dashboard.html", "dashboard")


@app.get("/api/reports/dashboard")
def management_dashboard(year: int | None = Query(None, ge=1300, le=1600),
                         principal: Principal = Depends(require("dashboard"))):
    freshness = watermark_cache.get(connect)
    if freshness["watermark_status"] != "available":
        raise HTTPException(503, "تاریخ آخرین فروش مشخص نیست؛ داشبورد قابل محاسبه نیست.")
    try:
        result = load_dashboard(connect, freshness, year)
    except DashboardPeriodError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logging.getLogger("uvicorn.error").warning("Management dashboard failed: %s", type(exc).__name__)
        raise HTTPException(503, "دریافت داشبورد فروش ناموفق بود. دوباره تلاش کنید.") from exc
    return JSONResponse(result, headers={"Cache-Control": "no-store"})

class AssistantQuestion(BaseModel):
    question: str = Field(min_length=5, max_length=1000)
    previous_questions: list[str] = Field(default_factory=list, max_length=3)
    previous_reports: list[ReportContext] = Field(default_factory=list, max_length=3)

def scoped_history(principal):
    return history_store(principal.id or None, include_legacy=principal.role == "admin")


def archive_result(question, result, principal):
    if result.get("status") == "ok":
        try:
            saved = scoped_history(principal).save(question, jsonable_encoder(result))
            result = {**result, "history_storage": {"status": "saved", **saved}}
        except Exception as exc:
            # Report execution succeeded even if the local archive is unavailable.
            # Do not log report data, file paths, SQL, or credentials.
            logging.getLogger("uvicorn.error").warning("Report history save failed: %s", type(exc).__name__)
            result = {**result, "history_storage": {"status": "unavailable"}}
    return result


@app.post("/api/assistant/ask")
def assistant_ask(payload: AssistantQuestion, request: Request, principal: Principal = Depends(require("assistant"))):
    if any(not 5 <= len(q) <= 1000 for q in payload.previous_questions):
        raise HTTPException(422, 'Invalid conversation context')
    result = archive_result(payload.question, ask_ai(payload.question, connect,
        previous_questions=payload.previous_questions, previous_reports=payload.previous_reports), principal)
    report_outcome(request, result)
    request.state.audit_target = result.get("history_storage", {}).get("id")
    # Safe diagnostic: counts only, never report content or credentials.
    return {**result, "memory_context": {
        "received_questions": len(payload.previous_questions),
        "received_reports": len(payload.previous_reports),
        "received_structured_reports": sum(report.state is not None for report in payload.previous_reports),
    }}

# Every operation is explicitly scoped to the authenticated user. Older rows
# without an owner are only accessible to administrators (or legacy mode).
@app.get("/api/reports/history")
def list_report_history(limit: int = Query(25, ge=1, le=100),
                        before_id: int | None = Query(None, ge=1, le=2**63-1),
                        view: Literal["all", "favorites", "popular"] = "all",
                        principal: Principal = Depends(require("assistant"))):
    if view == "popular" and before_id is not None:
        raise HTTPException(422, "Popular reports return a ranked top list without a cursor")
    try:
        result = scoped_history(principal).list(limit, before_id, view)
    except Exception as exc:
        logging.getLogger("uvicorn.error").warning("Report history read failed: %s", type(exc).__name__)
        raise HTTPException(503, "تاریخچه گزارش‌ها در دسترس نیست.") from exc
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.get("/api/reports/history/{report_id}")
def get_report_history(report_id: int = ApiPath(ge=1, le=2**63-1),
                       principal: Principal = Depends(require("assistant"))):
    try:
        result = scoped_history(principal).get(report_id)
    except Exception as exc:
        logging.getLogger("uvicorn.error").warning("Report history read failed: %s", type(exc).__name__)
        raise HTTPException(503, "تاریخچه گزارش‌ها در دسترس نیست.") from exc
    if result is None:
        raise HTTPException(404, "گزارش ذخیره‌شده یافت نشد.")
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


class FavoriteChange(BaseModel):
    favorite: StrictBool


@app.put("/api/reports/history/{report_id}/favorite")
def favorite_report(payload: FavoriteChange, report_id: int = ApiPath(ge=1, le=2**63-1),
                    principal: Principal = Depends(require("assistant"))):
    try:
        updated = scoped_history(principal).set_favorite(report_id, payload.favorite)
    except Exception as exc:
        logging.getLogger("uvicorn.error").warning("Report favorite update failed: %s", type(exc).__name__)
        raise HTTPException(503, "تغییر وضعیت منتخب ناموفق بود.") from exc
    if not updated:
        raise HTTPException(404, "گزارش ذخیره‌شده یافت نشد.")
    return JSONResponse({"favorite": payload.favorite}, headers={"Cache-Control": "no-store"})


@app.post("/api/reports/history/{report_id}/open")
def open_report(report_id: int = ApiPath(ge=1, le=2**63-1),
                principal: Principal = Depends(require("assistant"))):
    try:
        result = scoped_history(principal).open(report_id)
    except Exception as exc:
        logging.getLogger("uvicorn.error").warning("Report history open failed: %s", type(exc).__name__)
        raise HTTPException(503, "بازکردن گزارش ذخیره‌شده ناموفق بود.") from exc
    if result is None:
        raise HTTPException(404, "گزارش ذخیره‌شده یافت نشد.")
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/reports/history/{report_id}/rerun")
def rerun_report(request: Request, report_id: int = ApiPath(ge=1, le=2**63-1),
                 principal: Principal = Depends(require("assistant"))):
    try:
        source = scoped_history(principal).get(report_id)
    except Exception as exc:
        logging.getLogger("uvicorn.error").warning("Report replay read failed: %s", type(exc).__name__)
        raise HTTPException(503, "گزارش ذخیره‌شده در دسترس نیست.") from exc
    if source is None:
        raise HTTPException(404, "گزارش ذخیره‌شده یافت نشد.")
    try:
        state = ReportState.model_validate(source["report"].get("report_state"))
    except ValidationError as exc:
        raise HTTPException(409, "این گزارش پارامتر ساختاریافته معتبر برای اجرای مجدد ندارد.") from exc
    result = ask_ai(source["question"], connect, replay_state=state)
    if result.get("status") == "ok":
        result = archive_result(source["question"], result, principal)
        try:
            scoped_history(principal).record_rerun(report_id)
        except Exception as exc:
            logging.getLogger("uvicorn.error").warning("Report replay count failed: %s", type(exc).__name__)
    report_outcome(request, result)
    return JSONResponse(jsonable_encoder({"question": source["question"], "report": result}), headers={"Cache-Control": "no-store"})


@app.delete("/api/reports/history/{report_id}", status_code=204)
def delete_report_history(report_id: int = ApiPath(ge=1, le=2**63-1),
                          principal: Principal = Depends(require("assistant"))):
    try:
        deleted = scoped_history(principal).delete(report_id)
    except Exception as exc:
        logging.getLogger("uvicorn.error").warning("Report history delete failed: %s", type(exc).__name__)
        raise HTTPException(503, "حذف گزارش ذخیره‌شده ناموفق بود.") from exc
    if not deleted:
        raise HTTPException(404, "گزارش ذخیره‌شده یافت نشد.")
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@app.get("/api/schema/catalog")
def schema_catalog(schema: str | None = Query(default=None, min_length=1, max_length=128),
                   principal: Principal = Depends(require("diagnostics"))):
    """Read-only table/column/FK discovery; no business rows."""
    return discover_schema(connect, schema)


UI_DIR = Path(__file__).with_name("ui")
app.mount("/ui-assets/css", StaticFiles(directory=UI_DIR / "css"), name="ui-css")
app.mount("/ui-assets/js", StaticFiles(directory=UI_DIR / "js"), name="ui-js")

@app.get("/assistant", include_in_schema=False)
def assistant_page(request: Request):
    return app_page(request, "assistant.html", "assistant")


def app_page(request, filename, permission):
    mode = auth_mode()
    headers = {"Cache-Control": "no-store"}
    if mode == "legacy":
        if permission in ("users", "account", "audit", "sources"):
            return RedirectResponse("/assistant", status_code=303, headers=headers)
        return FileResponse(UI_DIR / filename, media_type="text/html", headers=headers)
    user = session_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303, headers=headers)
    if permission not in PERMISSIONS.get(user.role, ()):
        return RedirectResponse("/dashboard", status_code=303, headers=headers)
    source = (UI_DIR / filename).read_text(encoding="utf-8")
    # Only server-validated role/name are written; escape arbitrary display names.
    source = source.replace('data-auth-mode="legacy"', 'data-auth-mode="users" data-role="' + user.role +
                            '" data-display-name="' + escape(user.display_name, quote=True) + '"', 1)
    return HTMLResponse(source, headers=headers)


@app.get("/login", include_in_schema=False)
def login_page(request: Request):
    if auth_mode() == "legacy":
        return RedirectResponse("/assistant", status_code=303, headers={"Cache-Control": "no-store"})
    user = session_user(request)
    if user is not None:
        return RedirectResponse("/dashboard" if user.role == "viewer" else "/assistant", status_code=303,
                                headers={"Cache-Control": "no-store"})
    return FileResponse(UI_DIR / "login.html", media_type="text/html", headers={"Cache-Control": "no-store"})


@app.get("/users", include_in_schema=False)
def users_page(request: Request):
    return app_page(request, "users.html", "users")


@app.get("/account", include_in_schema=False)
def account_page(request: Request):
    return app_page(request, "account.html", "account")



from app.report_export import ExportReport, make_xlsx

@app.post("/api/reports/export/xlsx")
def export_xlsx(report: ExportReport, principal: Principal = Depends(require("export"))):
    return Response(make_xlsx(report), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": 'attachment; filename="report.xlsx"', "Cache-Control": "no-store"})

@app.get("/audit", include_in_schema=False)
def audit_page(request: Request):
    return app_page(request, "audit.html", "audit")


@app.get("/api/audit")
def audit_events(limit: int = Query(50, ge=1, le=100),
                 before_id: int | None = Query(None, ge=1, le=2**63-1),
                 action: str | None = Query(None, max_length=32),
                 outcome: str | None = Query(None, max_length=32),
                 username: str | None = Query(None, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{2,63}$"),
                 principal: Principal = Depends(require("audit"))):
    if (action is not None and action not in ACTIONS) or (outcome is not None and outcome not in OUTCOMES):
        raise HTTPException(422, "فیلتر رویداد معتبر نیست.")
    try:
        return audit_store().list(limit=limit, before_id=before_id, action=action,
                                  outcome=outcome, username=username.lower() if username else None)
    except Exception as exc:
        logging.getLogger("uvicorn.error").error("Audit read failed: %s", type(exc).__name__)
        raise HTTPException(503, "تاریخچه رویدادها در دسترس نیست.") from exc


@app.get("/sources", include_in_schema=False)
def sources_page(request: Request):
    return app_page(request, "sources.html", "sources")
