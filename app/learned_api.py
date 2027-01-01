"""Separate admin-only pilot endpoints; existing assistant and history unchanged."""
from fastapi import APIRouter, Depends, HTTPException, Request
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
    return {"status":"ok","report":report}
