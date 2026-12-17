"""Deterministic follow-ups for supported net-sales reports.

The browser carries only bounded report parameters. Every date is resolved again
against the calendar and current sales watermark before executing SQL.
"""
import re
from dataclasses import asdict
from datetime import timedelta

from app.conversation import ReportContext, ReportState
from app.report_period import _lookup, _period, _date, _key, explicit_comparison
from app.period_reports import render_period_report


class ConversationClarification(ValueError):
    pass


_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _normalized(question):
    return " ".join(question.translate(_DIGITS).replace("\u200c", " ").strip(" ؟?!.،").split())


def _state(report):
    return ReportContext.model_validate(report).state


def _require(state):
    if state is None:
        raise ConversationClarification("ابتدا گزارش فروش خالص موردنظر را اجرا کنید و گزینه سؤال مرتبط را فعال نگه دارید.")
    return state


def conversation_intent(question, previous_reports=()):
    """Recognize only complete supported phrases, never discard unknown constraints."""
    q = _normalized(question)
    annual = re.fullmatch(r"(?:مبلغ )?فروش خالص سال (1[34][0-9]{2})(?: به تفکیک (گروه کالا|کالا))?(?: چقدر است| را نمایش بده| را بده)?", q)
    if annual:
        return "annual", int(annual[1]), annual[2], None

    year = re.fullmatch(r"(?:همین گزارش (?:را )?)?برای سال (1[34][0-9]{2})(?: بده| نمایش بده| را نمایش بده)?", q)
    compare = re.fullmatch(r"(?:حالا )?این دو سال را (?:با هم )?مقایسه کن(?: و درصد رشد را نمایش بده)?", q)
    # Keep the original spelling of the filter value (including Persian digits/ZWNJ).
    group = re.fullmatch(r"فقط گروه (.+?) را (?:نمایش بده|نشان بده|بده)", question.strip(" ؟?!.،\t\n"))
    dimension = re.fullmatch(r"همین گزارش را به تفکیک (گروه کالا|کالا) (?:نمایش بده|نشان بده|بده)", q)
    top = re.fullmatch(r"فقط ([0-9]{1,3}) (کالای|گروه کالای) دارای بیشترین درصد (رشد|افت) را (?:نمایش بده|نشان بده|بده)", q)
    if not any((year, compare, group, dimension, top)):
        return None
    if len(previous_reports) > 3:
        raise ValueError("Too many previous reports")
    last = _state(previous_reports[-1]) if previous_reports else None
    if compare:
        if len(previous_reports) < 2:
            raise ConversationClarification("ابتدا دو گزارش فروش خالص سالانه را اجرا کنید.")
        prior = _state(previous_reports[-2])
        if not prior or not last or prior.mode != "annual" or last.mode != "annual":
            raise ConversationClarification("برای مقایسه دو سال، ابتدا دو گزارش فروش خالص سالانه با تفکیک یکسان اجرا کنید.")
        if (prior.dimension, prior.group) != (last.dimension, last.group) or prior.bounds[0]//10000 == last.bounds[0]//10000:
            raise ConversationClarification("دو گزارش باید مربوط به سال‌های متفاوت و دارای فیلتر و تفکیک یکسان باشند.")
        earlier, later = sorted((prior, last), key=lambda s: s.bounds[0])
        # Use the common Persian month/day covered by both successful reports.
        cutoff = min(earlier.bounds[1] % 10000, later.bounds[1] % 10000)
        bounds = (earlier.bounds[0], earlier.bounds[0]//10000*10000+cutoff,
                  later.bounds[0], later.bounds[0]//10000*10000+cutoff)
        try:
            return "fixed", ReportState(mode="ytd", bounds=bounds, dimension=last.dimension, group=last.group)
        except ValueError as exc:
            raise ConversationClarification("بازه مقایسه باید حداکثر پنج سال تقویمی را پوشش دهد.") from exc
    last = _require(last)
    if year:
        if last.mode != "annual":
            raise ConversationClarification("برای تغییر سال، ابتدا یک گزارش فروش خالص سالانه اجرا کنید.")
        return "annual", int(year[1]), last.dimension, last.group
    changes = {}
    if group:
        changes["group"] = group[1].strip()
    elif dimension:
        changes["dimension"] = dimension[1]
    elif top:
        if last.mode not in ("ytd", "consecutive", "explicit"):
            raise ConversationClarification("برای رتبه‌بندی درصد رشد یا افت، ابتدا گزارش مقایسه‌ای اجرا کنید.")
        changes.update(dimension="کالا" if top[2] == "کالای" else "گروه کالا", ranking=top[3], limit=int(top[1]))
    # Validate updates (model_copy(update=...) alone would bypass validation).
    try:
        return "fixed", ReportState.model_validate({**last.model_dump(), **changes})
    except ValueError as exc:
        raise ConversationClarification("نام گروه یا تعداد رتبه‌ها معتبر نیست؛ تعداد باید بین ۱ و ۲۰۰ باشد.") from exc


def _annual_end(cursor, watermark, year):
    latest, _ = _lookup(cursor, "MiladiDateKey", watermark)
    latest_year = latest//10000
    if year > latest_year:
        raise ConversationClarification("برای سال درخواستی هنوز فروش تأییدشده‌ای در دسترس نیست.")
    if year == latest_year:
        return latest
    _, next_year = _lookup(cursor, "DateID", (year+1)*10000+101)
    last_day, _ = _lookup(cursor, "MiladiDateKey", _key(_date(next_year)-timedelta(days=1)))
    if last_day//10000 != year:
        raise ValueError("Calendar year boundary mismatch")
    return last_day


def resolve_conversation_report(cursor, watermark, intent):
    if intent[0] == "annual":
        _, year, dimension, group = intent
        state = ReportState(mode="annual", bounds=(year*10000+101, _annual_end(cursor, watermark, year)),
                            dimension=dimension, group=group)
    else:
        state = intent[1]
    if len(state.bounds) == 4:
        periods = explicit_comparison(cursor, watermark, state.bounds)
    else:
        period = _period(cursor, *state.bounds)
        if period.end_miladi > watermark:
            raise ConversationClarification("بازه گزارش از آخرین تاریخ فروش تأییدشده فراتر می‌رود.")
        periods = {"current": asdict(period)}
    plan = render_period_report(periods, state.mode, state.dimension, state.ranking, state.group)
    if state.limit is not None:
        plan["title"] = f"{state.limit} مورد - " + plan["title"]
    return plan, periods, state


def state_from_periods(intent, periods):
    """Capture the exact resolved ranges, not relative expressions like 'today'."""
    mode = intent[0]
    bounds = ()
    for key in ("previous", "current"):
        if key in periods:
            bounds += (periods[key]["start"], periods[key]["end"])
    return ReportState(mode=mode, bounds=bounds,
                       dimension=intent[2] if len(intent) >= 3 else None,
                       ranking=intent[3] if len(intent) >= 4 else None)
