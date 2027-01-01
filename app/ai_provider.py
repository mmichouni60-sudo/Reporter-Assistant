"""Bounded model failover; never log prompts, credentials or provider bodies."""
import os
import logging
import json
from fastapi import HTTPException

logger = logging.getLogger("uvicorn.error")

def models():
    primary = os.getenv("OPENAI_MODEL", "").strip()
    fallback = os.getenv("OPENAI_FALLBACK_MODEL", "").strip()
    return list(dict.fromkeys(m for m in (primary, fallback) if m))

def request_plan(client, *, validator=None, **kwargs):
    candidates = models()
    if not candidates:
        raise HTTPException(503, "مدل هوش مصنوعی تنظیم نشده است")
    for index, model in enumerate(candidates):
        try:
            response = client.responses.create(model=model, **kwargs)
            plan = json.loads(response.output_text)
            if validator is not None:
                plan = validator(plan)
            elif not isinstance(plan, dict) or any(not isinstance(plan.get(k), str) for k in ("sql", "title", "chart", "clarification")) or plan["chart"] not in {"table", "bar", "line", "none"}:
                raise ValueError("Invalid plan")
            return plan, model
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            code = getattr(exc, "code", None)
            missing = status == 404 and code == "model_not_found"
            logger.warning("AI request failed: type=%s status=%s model_missing=%s attempt=%s", type(exc).__name__, status if isinstance(status, int) else None, missing, index + 1)
            if missing and index + 1 < len(candidates):
                continue
            if missing:
                detail = "مدل هوش مصنوعی در دسترس نیست؛ تنظیمات مدل را بررسی کنید."
            elif status == 401 or status == 403:
                detail = "دسترسی سرویس هوش مصنوعی برقرار نیست؛ مدیر سامانه تنظیمات را بررسی کند."
            elif status == 429:
                detail = "محدودیت درخواست یا اعتبار سرویس هوش مصنوعی."
            else:
                detail = "پردازش هوش مصنوعی ناموفق بود؛ لاگ سرور را بررسی کنید."
            raise HTTPException(502, detail) from exc

