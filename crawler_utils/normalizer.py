"""Adapt legacy crawler dictionaries to the common program model."""

from collections.abc import Mapping
from datetime import date, datetime, time
import re

from .config import DATE_FIELDS, JSON_FIELDS, LIST_FIELDS, STATUS_VALUES, TIMESTAMP_FIELDS, TIME_FIELDS
from .models import NormalizedProgram, Program, ValidationIssue
from .validator import (
    TEXT_FIELDS, is_json, reversed_periods, source_snapshot, validate_date, validate_program,
)


def nonblank(value):
    if isinstance(value, str):
        return value.strip() or None
    return value


def parse_temporal(value, kind):
    if isinstance(value, str):
        if kind is date:
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                raise ValueError
            iso, error = validate_date(value)
            if error:
                raise ValueError
            return date.fromisoformat(iso)
        value = kind.fromisoformat(value)
    if type(value) is not kind:
        raise ValueError
    if kind is time and value.tzinfo is not None:
        raise ValueError
    if kind is datetime and value.utcoffset() is None:
        raise ValueError
    return value


def normalize_program(record: Mapping, *, program_id: int | None = None) -> NormalizedProgram:
    """Normalize a crawler result, optionally supplying an existing database ID."""
    raw = source_snapshot(record)
    issues = []
    values = {name: nonblank(record.get(name)) for name in TEXT_FIELDS}
    for name in ("notice_id", "link"):
        if values[name] is not None:
            values[name] = record[name]
    for name in ("poster_url", "application_url"):
        if isinstance(values[name], str):
            values[name] = values[name].replace(" ", "%20")

    raw_id = nonblank(record.get("id"))
    values["id"] = raw_id if program_id is None else program_id
    if program_id is not None and raw_id is not None and raw_id != program_id:
        issues.append(ValidationIssue("format", "id", "CONFLICTING_ID"))

    existing_evidence = record.get("evidence")
    if existing_evidence is not None and not isinstance(existing_evidence, dict):
        issues.append(ValidationIssue("format", "evidence", "INVALID_EVIDENCE"))
    evidence = source_snapshot(existing_evidence) if isinstance(existing_evidence, dict) else {}
    evidence["source_record"] = raw
    for name in ("status", "schedule_note", "schedule_evidence", "schedule_errors"):
        if name in raw:
            evidence[name] = raw[name]

    schedule = record.get("schedule_evidence")
    if schedule is not None and not isinstance(schedule, dict):
        issues.append(ValidationIssue("format", "schedule_evidence", "INVALID_SCHEDULE_EVIDENCE"))
    if isinstance(schedule, dict):
        for kind in ("apply", "program"):
            name = f"{kind}_period_raw"
            period = schedule.get(kind)
            if nonblank(period) is not None and not isinstance(period, str):
                issues.append(ValidationIssue("format", name, "INVALID_TEXT"))
            elif values[name] is None and nonblank(period) is not None:
                values[name] = period

    invalid_dates = {}
    for names, kind, code in (
        (DATE_FIELDS, date, "INVALID_DATE"),
        (TIME_FIELDS, time, "INVALID_TIME"),
        (TIMESTAMP_FIELDS, datetime, "INVALID_TIMESTAMP"),
    ):
        for name in names:
            key = "created_at" if name == "created_date" and name not in record else name
            value = nonblank(record.get(key))
            if value is None:
                continue
            try:
                values[name] = parse_temporal(value, kind)
            except ValueError:
                invalid_dates[name] = raw[key]
                issues.append(ValidationIssue("date", name, code))

    for name in LIST_FIELDS:
        value = nonblank(record.get(name))
        if value is None:
            continue
        if isinstance(value, str):
            value = [value]
        if isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value):
            values[name] = [item.strip() for item in value if item.strip()]
        else:
            issues.append(ValidationIssue("format", name, "INVALID_TEXT_LIST"))
    for name in JSON_FIELDS:
        value = nonblank(record.get(name))
        if is_json(value):
            values[name] = source_snapshot(value)
        else:
            issues.append(ValidationIssue("format", name, "INVALID_JSON"))

    for name, allowed in STATUS_VALUES.items():
        value = nonblank(record.get(name))
        if value is None:
            continue
        if isinstance(value, str) and value in allowed:
            values[name] = value
        else:
            issues.append(ValidationIssue("format", name, "INVALID_STATUS"))

    program = Program(**values, evidence=evidence)
    for kind, reason in reversed_periods(program):
        for name in (f"{kind}_start", f"{kind}_end"):
            invalid_dates[name] = raw[name]
            setattr(program, name, None)
        issues.append(ValidationIssue("date", kind, reason))
    if invalid_dates:
        evidence["invalid_dates"] = invalid_dates

    upstream_errors = record.get("schedule_errors")
    if isinstance(upstream_errors, dict):
        for name, reason in upstream_errors.items():
            if isinstance(name, str) and isinstance(reason, str) and reason.strip():
                issues.append(ValidationIssue("date", name, reason))
            else:
                issues.append(ValidationIssue("format", "schedule_errors", "INVALID_SCHEDULE_ERRORS"))
    elif upstream_errors is not None:
        issues.append(ValidationIssue("format", "schedule_errors", "INVALID_SCHEDULE_ERRORS"))

    for reason in dict.fromkeys(issue.code for issue in issues if issue.category == "date"):
        if reason not in program.review_reasons:
            program.review_reasons.append(reason)
    issues.extend(validate_program(program, source=record))
    return NormalizedProgram(program, tuple(dict.fromkeys(issues)))


def check_legacy_snapshot(records):
    """Validate the common representation while keeping the published legacy format."""
    for record in records:
        result = normalize_program(record)
        blocking = [issue for issue in result.issues if issue.category != "date"]
        if blocking:
            details = ", ".join(f"{issue.field}/{issue.code}" for issue in blocking)
            raise RuntimeError(f"Invalid crawler record {result.program.notice_id!r}: {details}")
