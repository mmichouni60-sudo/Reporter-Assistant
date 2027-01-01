"""Separate admin-only pilot endpoints; existing assistant and history unchanged."""
import logging
import sqlite3
from fastapi import APIRouter, Depends, HTTPException, Request, Query, Path, Response
from app.learned_history import learned_history, restore_plan
from app.report_export import LearnedExportReport, make_xlsx
from pydantic import BaseModel, ConfigDict, Field

from app.access_control import require
from app.auth_store import Principal
from app.learned_reports import available_sources, prepare, pending, Prepared, PLAN_TTL
from app.source_api import operation, local_tls_allowed


class PlanInput(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)
    source_id: str=Field(pattern=r"^[a-f0-9]{32}$")
    question: str=Field(min_length=5,max_length=1000)


class ConfirmInput(BaseModel):
    model_config=ConfigDict(extra="forbid")
    token: str=Field(pattern=r"^[a-f0-9]{32}$")


def pilot_admin(principal: Principal=Depends(require("assistant"))):
    if principal.role!="admin":
        raise HTTPException(403,"گفت‌وگوی منابع یادگرفته‌شده فعلاً فقط برای مدیر در دسترس است.")
    return principal


router=APIRouter(prefix="/api/assistant/learned")


@router.get("/sources")
def list_learned(request: Request, principal: Principal=Depends(pilot_admin)):
    return operation(lambda store:{"sources":available_sources(store,allow_untrusted=local_tls_allowed(request))})


@router.post("/plan")
def plan_learned(spec: PlanInput,request: Request,principal: Principal=Depends(pilot_admin)):
    request.state.audit_target=spec.source_id
    result=operation(lambda store:prepare(spec.question,store,spec.source_id,allow_untrusted=local_tls_allowed(request)))
    if not isinstance(result,Prepared):
        request.state.audit_outcome="clarification"
        return result
    token=operation(lambda _:pending.issue(principal.id,result))
    return {"status":"needs_confirmation","token":token,"expires_in":PLAN_TTL,"review":result.review}


@router.post("/run")
def run_learned(spec: ConfirmInput,request: Request,principal: Principal=Depends(pilot_admin)):
    plan=operation(lambda _:pending.take(principal.id,spec.token))
    request.state.audit_target=plan.candidate.metric["id"]
    report=operation(lambda store:plan.run(store,allow_untrusted=local_tls_allowed(request)))
    storage={"status":"unavailable"}
    try:
        history=learned_history(principal.id)
        saved=history.save_run(plan,report)
        storage={"status":"saved",**saved}
        if plan.replay_id is not None:
            history.record_rerun(plan.replay_id)
    except (OSError,sqlite3.Error,ValueError,KeyError,AttributeError) as exc:
        logging.getLogger("uvicorn.error").warning("Learned history save failed: %s",type(exc).__name__)
    return {"status":"ok","report":report,"history_storage":storage}


def archive_operation(fn):
    try:
        return fn()
    except (OSError,sqlite3.Error,ValueError) as exc:
        logging.getLogger("uvicorn.error").warning("Learned history operation failed: %s",type(exc).__name__)
        raise HTTPException(503,"تاریخچه گزارش‌های منابع در دسترس نیست.") from exc


def require_entry(entry):
    if entry is None:
        raise HTTPException(404,"گزارش یافت نشد.")
    return entry


@router.get("/history")
def list_history(limit: int=Query(25,ge=1,le=100),
                 before_id: int|None=Query(None,ge=1,le=2**63-1),
                 principal: Principal=Depends(pilot_admin)):
    return archive_operation(lambda:learned_history(principal.id).list(limit,before_id))


@router.post("/history/{report_id}/open")
def open_history(request: Request,report_id: int=Path(ge=1,le=2**63-1),
                 principal: Principal=Depends(pilot_admin)):
    request.state.audit_target=str(report_id)
    entry=require_entry(archive_operation(lambda:learned_history(principal.id).open(report_id)))
    # Stored technical plan stays server-side.
    entry["report"].pop("report_state",None)
    return entry


@router.post("/history/{report_id}/replan")
def replan_history(request: Request,report_id: int=Path(ge=1,le=2**63-1),
                   principal: Principal=Depends(pilot_admin)):
    request.state.audit_target=str(report_id)
    entry=require_entry(archive_operation(lambda:learned_history(principal.id).get(report_id)))
    plan=operation(lambda store:restore_plan(store,entry,allow_untrusted=local_tls_allowed(request)))
    token=operation(lambda _:pending.issue(principal.id,plan))
    return {"status":"needs_confirmation","token":token,"expires_in":PLAN_TTL,"review":plan.review}


@router.delete("/history/{report_id}",status_code=204)
def delete_history(request: Request,report_id: int=Path(ge=1,le=2**63-1),
                   principal: Principal=Depends(pilot_admin)):
    request.state.audit_target=str(report_id)
    if not archive_operation(lambda:learned_history(principal.id).delete(report_id)):
        raise HTTPException(404,"گزارش یافت نشد.")
    return Response(status_code=204)


@router.post("/export/xlsx")
def export_learned(report: LearnedExportReport,principal: Principal=Depends(pilot_admin)):
    return Response(make_xlsx(report),media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition":'attachment; filename="learned-report.xlsx"',"Cache-Control":"no-store"})
