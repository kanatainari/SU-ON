"""Reevaluate trusted recruitment evidence without changing verification or activity."""

from datetime import date, datetime, time

from .date_parser import Period, SEOUL, recruitment_state, seoul_now


KEYS = ("apply_start", "apply_end", "apply_start_time", "apply_end_time")
ACTIVE = {"OPEN", "FIRST_COME", "ALWAYS_OPEN"}
TODAY_DISPLAYS = {"DEADLINE_TODAY", "DEADLINE_TODAY_TIME_UNKNOWN"}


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
    return min((change for change in changes if change > now), default=None)


def serialized(value):
    return value.isoformat() if isinstance(value, (date, time)) else value or None


def trusted_context(record):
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


def current_recruitment(record, now=None):
    now = seoul_now(now)
    context = trusted_context(record)
    if context is None:
        return record.get("recruitment_status") or "UNKNOWN", None
    basis = context.get("basis") or {}
    if basis.get("source") == "notice_text" and basis.get("value") in {"CLOSED", "CANCELLED"}:
        return basis["value"], None
    bounds = context["bounds"]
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
    return status, display
