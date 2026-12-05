"""Reevaluate trusted recruitment evidence without changing verification or activity."""

from datetime import date, datetime, time, timedelta
import re

from .date_parser import (ACTIVITY_CANCELLED, DATE_TOKEN, Period, SEOUL, extract_schedule_text,
                          parse_period, recruitment_state, seoul_now)


KEYS = ("apply_start", "apply_end", "apply_start_time", "apply_end_time")
ACTIVE = {"OPEN", "FIRST_COME", "ALWAYS_OPEN"}
TODAY_DISPLAYS = {"DEADLINE_TODAY", "DEADLINE_TODAY_TIME_UNKNOWN"}
DATE_METADATA = re.compile(r"(?:게시|작성|등록|수정|갱신|업로드)\s*(?:일시|일자|일|날짜)")


def recruitment_priority(status, display):
    if status in ACTIVE:
        return 0 if display in TODAY_DISPLAYS else 1
    return {"UNKNOWN": 2, "CLOSED": 3}.get(status, 4)


def next_recruitment_transition(context, now):
    if not context or context.get("conflicted"):
        return None
    bounds = context["bounds"]
    now = seoul_now(now)
    changes = [
        datetime.combine(date.fromisoformat(bounds[f"apply_{bound}"]),
                         time.fromisoformat(bounds[f"apply_{bound}_time"]), tzinfo=SEOUL)
        for bound in ("start", "end")
        if bounds[f"apply_{bound}"] and bounds[f"apply_{bound}_time"]
    ]
    if start := context.get("program_start"):
        if now.date() < start:
            changes.append(datetime.combine(start, time.min, tzinfo=SEOUL))
        elif now.date() == start:
            changes.append(datetime.combine(start + timedelta(days=1), time.min, tzinfo=SEOUL))
    return min((change for change in changes if change > now), default=None)


def serialized(value):
    return value.isoformat() if isinstance(value, (date, time)) else value or None


def _reviewed_program_day(record, candidates, reviews):
    """Recover a single activity day from scoped source evidence."""
    days = {serialized(record.get(key)) for key in ("program_start", "program_end")} - {None}
    trusted = set()
    for item in candidates:
        source = item.get("source") or ""
        if not source or source.startswith("ocr:") or item.get("review_reasons"):
            continue
        start, end = item.get("start"), item.get("end")
        days.update(filter(None, (start, end)))
        if start and end in (None, start):
            trusted.add(start)
    stored_start = serialized(record.get("program_start"))
    for review in reviews:
        for fact in review.get("facts") or []:
            if fact.get("scope") != "program" or fact.get("status") != "CONFIRMED":
                continue
            field, source, quote = (fact.get(key) for key in ("field", "source", "quote"))
            if not isinstance(quote, str):
                continue
            if field == "location" and source == "html":
                # Some notices put the event date and venue in a single field.
                raw_dates = [item.raw for item in extract_schedule_text(quote.splitlines())
                             if item.kind == "program" and "장소" in item.raw]
            elif field == "event_schedule" and (
                source == "html" or source == "poster" and fact.get("review") == "POSTER_TRANSCRIPTION"
            ):
                raw_dates = [item.raw for item in extract_schedule_text(quote.splitlines())
                             if item.kind == "program"]
                if not raw_dates and DATE_TOKEN.match(quote.lstrip()) and not DATE_METADATA.search(quote):
                    raw_dates = [quote]
            else:
                continue
            for raw in raw_dates:
                period = parse_period(raw)
                if not period.reasons and period.start:
                    days.add(period.start.isoformat())
                    if period.end:
                        days.add(period.end.isoformat())
                    if period.end in (None, period.start):
                        trusted.add(period.start.isoformat())
        for fact in review.get("deferred") or []:
            if (fact.get("field") != "event_schedule" or fact.get("scope") != "program"
                    or fact.get("source") != "poster" or fact.get("reason") != "IMAGE_REVIEW"):
                continue
            # A poster awaiting visual review can corroborate a stored activity date,
            # but cannot supply a date by itself. Additional explicit days prevent inference.
            quote = (fact.get("quote") or "").strip()
            explicit_days = {
                parsed.start.isoformat()
                for token in DATE_TOKEN.finditer(quote)
                if len(token["year"] or "") == 4
                and (parsed := parse_period(token[0])).start and not parsed.reasons
            }
            days.update(explicit_days)
            if (stored_start and explicit_days == {stored_start} and DATE_TOKEN.match(quote)
                    and not DATE_METADATA.search(quote)):
                period = parse_period(quote)
                if (not period.reasons and serialized(period.start) == stored_start
                        and serialized(period.end) in (None, stored_start)):
                    trusted.add(stored_start)
    if len(days) == 1 and trusted == days:
        try:
            return date.fromisoformat(next(iter(days)))
        except ValueError:
            return None
    return None


def _trusted_program_start(record, context):
    evidence = record.get("evidence") or {}
    schedule = evidence.get("schedule") or {}
    conflicts = schedule.get("conflicts") or {}
    storage = (evidence.get("storage") or {}).get("conflicts") or {}
    candidates = schedule.get("candidates") or {}
    errors = evidence.get("schedule_errors") or {}
    reviews = [evidence[key] for key in ("luna_v2", "luna_full") if evidence.get(key)]
    review_fields = {"application_period", "event_schedule", "learning_period"}
    if (context.get("conflicted") or "apply" in conflicts or "program" in conflicts
            or {"apply", "program"} & errors.keys()
            or {*KEYS, "program_start", "program_end"} & storage.keys()
            or any(record.get(key) or context["bounds"].get(key) for key in KEYS)
            or any(item.get("start") or item.get("end") for item in candidates.get("apply", []))
            or any(item.get("field") in review_fields
                   for review in reviews for item in review.get("conflict_candidates") or [])
            or any((review.get("states") or {}).get(field, {}).get("status") == "CONFLICT"
                   for review in reviews for field in review_fields)):
        return None
    start = serialized(record.get("program_start"))
    end = serialized(record.get("program_end"))
    if start and end and start > end:
        return None
    if start and end and start != end and any(item.get("start") == start and item.get("source")
           and not item["source"].startswith("ocr:") and not item.get("review_reasons")
           for item in candidates.get("program", [])):
        return date.fromisoformat(start)
    details = [item for item in record.get("schedule_details") or []
               if isinstance(item, dict) and item.get("kind") in {"program", "program_start", "program_session", "event"}]
    if ((evidence.get("schedule_evidence") or {}).get("apply")
            or any(isinstance(item, dict) and item.get("kind") in {"apply", "apply_start", "apply_end", "apply_session"}
                   for item in record.get("schedule_details") or [])
            or any(fact.get("field") == "application_period" and fact.get("status") == "CONFIRMED"
                   for review in reviews for fact in review.get("facts") or [])):
        return None
    return _reviewed_program_day(record, [*candidates.get("program", []), *details], reviews)


def _application_context(record):
    evidence = record.get("evidence") or {}
    schedule = evidence.get("schedule") or {}
    apply_conflicts = (schedule.get("conflicts") or {}).get("apply") or {}
    audited = evidence.get("recruitment_audit")
    if (audited and "standing" not in apply_conflicts
            and audited.get("stored_bounds") == {key: serialized(record.get(key)) for key in KEYS}):
        return audited
    if not schedule:
        return None
    basis = schedule.get("recruitment_status") or {}
    storage = (evidence.get("storage") or {}).get("conflicts", {})
    conflicts = bool((schedule.get("conflicts") or {}).get("apply")
                     or set(KEYS) & storage.keys()
                     or basis.get("source") in {"conflicting_period", "ocr_only_date"})
    candidates = (schedule.get("candidates") or {}).get("apply", [])
    confirmed = {}
    for key in KEYS:
        value = serialized(record.get(key))
        bound = key.removeprefix("apply_")
        confirmed[key] = value if value and any(candidate.get(bound) == value and
            not candidate.get("source", "").startswith("ocr:") for candidate in candidates) else None
    return {"bounds": confirmed, "conflicted": conflicts, "basis": basis,
            "as_of": (schedule.get("status_as_of") or "")[:10],
            "published": serialized(record.get("created_date"))}


def trusted_context(record):
    context = _application_context(record)
    if context is None and record.get("recruitment_status") in {"CANCELLED", "FIRST_COME", "ALWAYS_OPEN"}:
        return None
    bounds = context or {"bounds": dict.fromkeys(KEYS), "published": serialized(record.get("created_date"))}
    start = _trusted_program_start(record, bounds)
    return {**bounds, "program_start": start} if start else context


def current_recruitment(record, now=None, *, context=None):
    now = seoul_now(now)
    if context is None:
        context = trusted_context(record)
    if context is None:
        return record.get("recruitment_status") or "UNKNOWN", None
    schedule = (record.get("evidence") or {}).get("schedule") or {}
    notice_basis = schedule.get("recruitment_status") or {}
    if notice_basis.get("source") == "notice_text" and notice_basis.get("value") in {"CLOSED", "CANCELLED"}:
        return notice_basis["value"], None
    basis = context.get("basis") or {}
    if basis.get("source") == "notice_text" and basis.get("value") in {"CLOSED", "CANCELLED"}:
        return basis["value"], None
    bounds = context["bounds"]
    if not any(record.get(key) or bounds[key] for key in KEYS):
        activity = schedule.get("activity_status") or {}
        if (activity.get("source") == "notice_text" and activity.get("value") == "CANCELLED"
                or ACTIVITY_CANCELLED.search(record["title"])):
            return "CANCELLED", None
    period = Period(*(parser.fromisoformat(bounds[key]) if bounds[key] else None
                      for key, parser in zip(KEYS, (date, date, time, time))))
    if period.start and period.end and period.start > period.end:
        return "UNKNOWN", None
    title = record["title"]
    if basis.get("value") in {"ALWAYS_OPEN", "FIRST_COME"} and basis.get("raw"):
        title += "\n" + basis["raw"]
    live = basis.get("raw", "") if (
        basis.get("source") == "live_source_status" and context.get("as_of") == now.date().isoformat()) else ""
    published = date.fromisoformat(context["published"]) if context.get("published") else None
    status, reason, _ = recruitment_state(period, title=title, published=published,
                                           live_status=live, now=now, conflicted=context.get("conflicted", False))
    display = None
    if period.end == now.date() and (status in ACTIVE or reason.get("raw") == "date_only"):
        display = "DEADLINE_TODAY" if period.end_time is not None else "DEADLINE_TODAY_TIME_UNKNOWN"
    start = context.get("program_start")
    if start and status == "UNKNOWN" and reason.get("source") in {
        "insufficient_application_evidence", "unverified_recruitment_wording",
    }:
        # An activity-based estimate leaves the confirmed application bounds empty.
        if now.date() < start:
            return "OPEN", None
        if now.date() == start:
            return "OPEN", "DEADLINE_TODAY_TIME_UNKNOWN"
        return "CLOSED", None
    return status, display
