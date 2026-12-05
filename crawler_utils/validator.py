"""Validation for typed program records, independent of collection and storage."""

from dataclasses import fields
from datetime import date, datetime, time
import math
from collections.abc import Mapping
from urllib.parse import urlsplit

from .config import (
    DATE_FIELDS, JSON_FIELDS, LIST_FIELDS, MAX_ID, REQUIRED_FIELDS, STATUS_VALUES,
    TIMESTAMP_FIELDS, TIME_FIELDS, URL_FIELDS,
)
from .models import Program, ValidationIssue


FIELD_NAMES = tuple(column.name for column in fields(Program))
TEXT_FIELDS = tuple(
    name for name in FIELD_NAMES if name not in {
        *DATE_FIELDS, *TIME_FIELDS, *TIMESTAMP_FIELDS, *LIST_FIELDS, *JSON_FIELDS,
        *STATUS_VALUES, "id", "evidence",
    }
)


def validate_date(value):
    """Legacy crawler date helper, also used when normalizing ISO date strings."""
    if not value:
        return "", ""
    try:
        return date.fromisoformat(value).isoformat(), ""
    except ValueError:
        return "", "INVALID_DATE"


def source_snapshot(value):
    """Copy source data and represent typed temporal values as ISO JSON strings."""
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {key: source_snapshot(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [source_snapshot(item) for item in value]
    return value


def is_json(value):
    if value is None or isinstance(value, (str, bool, int)):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, list):
        return all(is_json(item) for item in value)
    if isinstance(value, dict):
        return all(isinstance(key, str) and is_json(item) for key, item in value.items())
    return False


def valid_url(value):
    if not isinstance(value, str) or any(ord(char) < 33 or ord(char) == 127 for char in value):
        return False
    try:
        url = urlsplit(value)
        return (
            url.scheme in ("https", "http") and bool(url.hostname)
            and url.username is None and url.password is None
            and (url.port is None or url.port > 0)
        )
    except ValueError:
        return False


def reversed_periods(program):
    for kind in ("apply", "program"):
        start, end = getattr(program, f"{kind}_start"), getattr(program, f"{kind}_end")
        if type(start) is date and type(end) is date and start > end:
            yield kind, f"INVALID_{kind.upper()}_DATE_RANGE"


def validate_program(program, source=None):
    issues = []
    for name in TEXT_FIELDS:
        value = getattr(program, name)
        if value is None or isinstance(value, str) and not value.strip():
            if name in REQUIRED_FIELDS:
                issues.append(ValidationIssue("missing", name, "REQUIRED_FIELD"))
        elif not isinstance(value, str) or "\x00" in value:
            issues.append(ValidationIssue("format", name, "INVALID_TEXT"))
        elif name == "notice_id" and any(char.isspace() or not char.isprintable() for char in value):
            issues.append(ValidationIssue("format", name, "INVALID_NOTICE_ID"))
        elif name in URL_FIELDS and not valid_url(value):
            issues.append(ValidationIssue("format", name, "INVALID_URL"))

    if program.id is not None and (type(program.id) is not int or not 0 < program.id <= MAX_ID):
        issues.append(ValidationIssue("format", "id", "INVALID_ID"))
    for name in DATE_FIELDS:
        value = getattr(program, name)
        if value is not None and type(value) is not date:
            issues.append(ValidationIssue("date", name, "INVALID_DATE"))
    for name in TIME_FIELDS:
        value = getattr(program, name)
        if value is not None and (not isinstance(value, time) or value.tzinfo is not None):
            issues.append(ValidationIssue("date", name, "INVALID_TIME"))
    for name in TIMESTAMP_FIELDS:
        value = getattr(program, name)
        if value is not None and (not isinstance(value, datetime) or value.utcoffset() is None):
            issues.append(ValidationIssue("date", name, "INVALID_TIMESTAMP"))
    for kind, reason in reversed_periods(program):
        issues.append(ValidationIssue("date", kind, reason))

    for name in LIST_FIELDS:
        value = getattr(program, name)
        if value is not None and (
            not isinstance(value, list)
            or any(not isinstance(item, str) or not item.strip() or "\x00" in item for item in value)
        ):
            issues.append(ValidationIssue("format", name, "INVALID_TEXT_LIST"))
    for name in JSON_FIELDS:
        if not is_json(getattr(program, name)):
            issues.append(ValidationIssue("format", name, "INVALID_JSON"))
    for name, allowed in STATUS_VALUES.items():
        value = getattr(program, name)
        if not isinstance(value, str) or value not in allowed:
            issues.append(ValidationIssue("format", name, "INVALID_STATUS"))

    if not isinstance(program.evidence, dict) or not is_json(program.evidence):
        issues.append(ValidationIssue("format", "evidence", "INVALID_EVIDENCE"))
    elif source is not None:
        raw = source_snapshot(source)
        if program.evidence.get("source_record") != raw:
            issues.append(ValidationIssue("format", "evidence", "SOURCE_RECORD_NOT_PRESERVED"))
        for name in ("schedule_evidence", "schedule_errors"):
            if name in raw and program.evidence.get(name) != raw[name]:
                issues.append(ValidationIssue("format", name, "SOURCE_EVIDENCE_NOT_PRESERVED"))
    return tuple(issues)
