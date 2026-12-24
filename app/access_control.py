"""Server-enforced application roles, cookie sessions, and account administration."""
import hmac
import logging
import os
import sqlite3
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from app.security import guard_principal
from app.licensing import LicenseError
from app.auth_store import (
    AccountConflict, AccountNotFound, Principal, SESSION_SECONDS, account_store,
)

COOKIE = "reporter_session"
REQUEST_HEADER = "x-reporter-request"
PERMISSIONS = {
    "admin": frozenset({"assistant", "dashboard", "export", "diagnostics", "users", "account", "audit", "sources"}),
    "analyst": frozenset({"assistant", "dashboard", "export", "account"}),
    "viewer": frozenset({"dashboard", "export", "account"}),
    "legacy": frozenset({"assistant", "dashboard", "export", "diagnostics"}),
}
LEGACY = Principal("", "legacy", "کلید API", "legacy")


def auth_mode():
    mode = os.getenv("APP_AUTH_MODE", "legacy").strip().lower()
    if mode not in ("legacy", "users"):
        raise HTTPException(503, "تنظیم احراز هویت معتبر نیست.")
    return mode


def secure_cookie():
    return os.getenv("APP_SESSION_SECURE", "yes").strip().lower() not in ("no", "false", "0")


def _storage_error(exc):
    logging.getLogger("uvicorn.error").warning("Account storage failure: %s", type(exc).__name__)
    return HTTPException(503, "سامانه حساب‌های کاربری در دسترس نیست.")


def session_user(request):
    if auth_mode() != "users":
        return None
    try:
        user = account_store().resolve(request.cookies.get(COOKIE))
        if user is not None:
            request.state.audit_principal = user
        return user
    except LicenseError as exc:
        raise HTTPException(503, str(exc)) from exc
    except (OSError, sqlite3.Error) as exc:
        raise _storage_error(exc) from exc


def protect_mutation(request):
    # SameSite=Strict + a custom request header (no cross-origin CORS allowed).
    # HTML forms cannot send this header. API clients must explicitly supply it.
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get(REQUEST_HEADER) != "1":
        raise HTTPException(403, "درخواست معتبر نیست.")


def authenticate(request):
    if auth_mode() == "legacy":
        configured = os.getenv("APP_API_KEY", "")
        supplied = request.headers.get("x-api-key", "")
        if not configured or not hmac.compare_digest(configured.encode("utf-8"), supplied.encode("utf-8")):
            raise HTTPException(401, "Unauthorized")
        request.state.audit_principal = LEGACY
        return LEGACY
    user = session_user(request)
    if user is None:
        raise HTTPException(401, "ابتدا وارد حساب کاربری شوید.")
    protect_mutation(request)
    return user


def require(permission):
    def dependency(request: Request):
        principal = authenticate(request)
        if permission not in PERMISSIONS.get(principal.role, ()):
            raise HTTPException(403, "سطح دسترسی کافی ندارید.")
        if getattr(request.state, "verified_license", None) is not None and (permission in ("assistant","dashboard","export")
                or (permission == "sources" and getattr(request.state,"audit_action",None) == "metric_preview")):
            usage = _operation(lambda store: store.license_status())
            if usage.get("over_limit"):
                raise HTTPException(403, "تعداد حساب‌های فعال بیش از سقف لایسنس است؛ مدیر باید حساب‌ها را کاهش دهد.")
        guard_principal(request, principal)
        return principal
    return dependency


def _users_mode():
    if auth_mode() != "users":
        raise HTTPException(409, "حالت حساب‌های کاربری فعال نیست.")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Input):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class NewUser(Input):
    username: str = Field(min_length=3, max_length=64)
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=12, max_length=128)
    role: Literal["admin", "analyst", "viewer"]


class UpdateUser(Input):
    display_name: str = Field(min_length=1, max_length=100)
    role: Literal["admin", "analyst", "viewer"]
    active: StrictBool


class ResetPassword(Input):
    password: str = Field(min_length=12, max_length=128)


class ChangePassword(Input):
    current_password: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=12, max_length=128)


def _result(value, status=200):
    return JSONResponse(value, status_code=status, headers={"Cache-Control": "no-store"})


def _clear_cookie(response):
    response.delete_cookie(COOKIE, path="/", httponly=True, secure=secure_cookie(), samesite="strict")
    return response


def _operation(operation):
    try:
        return operation(account_store())
    except AccountNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except AccountConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except LicenseError as exc:
        raise HTTPException(503, str(exc)) from exc
    except (OSError, sqlite3.Error) as exc:
        raise _storage_error(exc) from exc


router = APIRouter()


@router.post("/api/auth/login")
def login(payload: Login, request: Request):
    _users_mode()
    protect_mutation(request)
    login_result = _operation(lambda store: store.login(payload.username, payload.password))
    if login_result is None:
        raise HTTPException(401, "نام کاربری یا رمز عبور معتبر نیست یا ورود موقتاً محدود شده است.")
    token, user = login_result
    request.state.audit_principal = user
    old_token = request.cookies.get(COOKIE)
    if old_token:
        _operation(lambda store: store.logout(old_token))
    response = _result({"user": user.public()})
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, path="/", httponly=True,
                        secure=secure_cookie(), samesite="strict")
    return response


@router.get("/api/auth/session")
def session(request: Request):
    if auth_mode() == "legacy":
        return _result({"mode": "legacy", "user": None})
    user = session_user(request)
    if user is None:
        raise HTTPException(401, "ابتدا وارد حساب کاربری شوید.")
    return _result({"mode": "users", "user": user.public()})


@router.post("/api/auth/logout")
def logout(request: Request):
    _users_mode()
    protect_mutation(request)
    session_user(request)
    _operation(lambda store: store.logout(request.cookies.get(COOKIE)))
    return _clear_cookie(_result({"status": "ok"}))


@router.post("/api/auth/password")
def change_password(payload: ChangePassword, request: Request, principal: Principal = Depends(require("account"))):
    _operation(lambda store: store.reset_password(principal.id, payload.password,
                                                  current_password=payload.current_password,
                                                  expected_token=request.cookies.get(COOKIE)))
    return _clear_cookie(_result({"status": "ok"}))


@router.get("/api/users")
def list_users(principal: Principal = Depends(require("users"))):
    return _result(_operation(lambda store: {"users": store.list(), "license": store.license_status()}))


@router.post("/api/users", status_code=201)
def create_user(payload: NewUser, request: Request, principal: Principal = Depends(require("users"))):
    user = _operation(lambda store: store.create(payload.username, payload.display_name, payload.password, payload.role))
    request.state.audit_target = user["id"]
    return _result(user, 201)


@router.put("/api/users/{user_id}")
def update_user(user_id: str, payload: UpdateUser, principal: Principal = Depends(require("users"))):
    return _result(_operation(lambda store: store.update(user_id, **payload.model_dump())))


@router.post("/api/users/{user_id}/password")
def reset_user_password(user_id: str, payload: ResetPassword, principal: Principal = Depends(require("users"))):
    _operation(lambda store: store.reset_password(user_id, payload.password))
    return _result({"status": "ok"})
