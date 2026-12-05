"""Read-only planning and explicitly opted-in PostgreSQL program persistence."""

from collections import Counter
from dataclasses import asdict, fields
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values
from sqlalchemy import MetaData, Table, create_engine, inspect, null, select, text, update
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError

from .config import CATEGORY_LABELS, DATE_FIELDS, JSON_FIELDS, LIST_FIELDS, REQUIRED_FIELDS, TIME_FIELDS, TIMESTAMP_FIELDS, URL_FIELDS
from .catalog_sources import DSML_SITE
from .deduplicator import canonical_link, duplicate_candidates, update_candidate
from .models import Program
from .recruitment import KEYS as RECRUITMENT_BOUNDS, current_recruitment, trusted_context
from .info_extractor import BENEFIT_CONTEXT
from .normalizer import normalize_program
from .validator import source_snapshot, valid_url, validate_program


ENV = Path(__file__).resolve().parents[1] / "backend" / ".env"
COLUMNS = tuple(field.name for field in fields(Program))
STATE = ("recruitment_status", "activity_status")
MANAGED = {"id", "notice_id", "site", "link", "evidence", "review_reasons", "content_hash",
           "verification_status", *STATE, *TIMESTAMP_FIELDS}
VOLATILE = {"status_as_of", "as_of", "cutoff", "seconds", "cache_hit", "cached",
            *TIMESTAMP_FIELDS, "storage", "source_record"}
DERIVED = {*STATE, "status", "current_recruitment", "classification", "schedule_note"}
RULE_VERSION = 1


class StorageError(Exception):
    """A safe storage failure code."""


def supabase_url(value):
    if not value:
        raise StorageError("DATABASE_URL_MISSING")
    try:
        url = make_url(value)
    except (ArgumentError, ValueError):
        raise StorageError("UNEXPECTED_DATABASE_TARGET") from None
    if url.drivername == "postgres":
        url = url.set(drivername="postgresql")
    host = (url.host or "").lower()
    if (url.get_backend_name() != "postgresql" or url.database != "postgres"
            or not host.endswith((".supabase.co", ".pooler.supabase.com"))
            or "host" in url.query or "hostaddr" in url.query or "service" in url.query):
        raise StorageError("UNEXPECTED_DATABASE_TARGET")
    return url


def engine_from_env(path=ENV):
    value = os.environ.get("DATABASE_URL")
    if value is None:
        value = dotenv_values(path, interpolate=False).get("DATABASE_URL")
    return create_engine(supabase_url(value), hide_parameters=True, pool_pre_ping=True,
                         connect_args={"connect_timeout": 10})


def reflect_programs(connection):
    programs = Table("programs", MetaData(), schema="public", autoload_with=connection)
    if set(programs.c.keys()) != set(COLUMNS):
        raise StorageError("PROGRAM_COLUMNS_MISMATCH")
    for column in programs.c:
        name, kind = column.name, column.type
        expected = (pg.INTEGER if name == "id" else pg.DATE if name in DATE_FIELDS
                    else pg.TIME if name in TIME_FIELDS else pg.TIMESTAMP if name in TIMESTAMP_FIELDS
                    else pg.ARRAY if name in LIST_FIELDS else pg.JSONB if name in (*JSON_FIELDS, "evidence")
                    else pg.TEXT)
        if (not isinstance(kind, expected)
                or name in LIST_FIELDS and not isinstance(kind.item_type, pg.TEXT)
                or name in TIME_FIELDS and kind.timezone
                or name in TIMESTAMP_FIELDS and not kind.timezone):
            raise StorageError("PROGRAM_TYPES_MISMATCH")
    metadata = inspect(connection)
    uniques = metadata.get_unique_constraints("programs", schema="public")
    if not any(item["column_names"] == ["notice_id"] and not item.get("deferrable") for item in uniques):
        raise StorageError("NOTICE_UNIQUE_REQUIRED")
    if (not programs.c.id.primary_key or programs.c.id.identity is None
            or any(programs.c[name].nullable for name in REQUIRED_FIELDS)):
        raise StorageError("PROGRAM_CONSTRAINTS_MISMATCH")
    enabled, active = connection.execute(text("""
        SELECT relrowsecurity, row_security_active(oid)
        FROM pg_class WHERE oid = 'public.programs'::regclass
    """)).one()
    if not enabled or active:
        raise StorageError("PROGRAM_VISIBILITY_UNVERIFIED")
    return programs


def stable(value):
    if isinstance(value, dict):
        return {key: stable(item) for key, item in value.items() if key not in VOLATILE}
    if isinstance(value, list):
        return [stable(item) for item in value]
    if isinstance(value, str):
        return value.replace("\r\n", "\n")
    return source_snapshot(value)


def hash_content(value):
    return sha256(json.dumps(stable(value), ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def capture(record, body="", *, original_links=(), now=None):
    now = now or record.get("last_crawled_at") or datetime.now(timezone.utc)
    evidence = dict(record.get("evidence") or {})
    if body:
        evidence["body_sha256"] = hash_content(body)
    if original_links:
        evidence["original_notice_links"] = list(original_links)
    return {**record, "evidence": evidence, "last_crawled_at": now}


def local_observation(incoming, field):
    info = (incoming["evidence"].get("information") or {}).get("fields", {})
    return any(item.get("value") and not str(item.get("source", "")).startswith("ocr:")
               for item in info.get(field, []))


def merge_mapping(previous, incoming):
    result = dict(previous)
    for key, value in incoming.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge_mapping(result[key], value)
        else:
            result[key] = value
    return result


def context_correction(field, old, new, previous, incoming):
    quality = incoming["evidence"].get("information") or {}
    reject = quality.get("rejected_benefit_context", {}).get(field, [])
    evidence = quality.get("fields", {}).get(field, [])
    if field == "capacity" and old and BENEFIT_CONTEXT.search(old):
        return (not new or local_observation(incoming, field)) and (
            old in reject or any(old in item for item in reject))
    if field == "requirements" and isinstance(old, list) and reject:
        return all(isinstance(item, dict) and (item.get("text") in reject or item in (new or [])) for item in old)
    if field == "benefits" and isinstance(old, list) and isinstance(new, list) and len(new) > len(old):
        current_source = {item["raw"] for item in evidence if item["source"] == "detail"}
        return (any(item["source"] == "detail" and item["method"] == "scoped_benefit" for item in evidence)
                and all(isinstance(item, dict) and item.get("text") in current_source for item in old))
    if field == "summary" and old and new and new.startswith(("대상 · ", "운영 · ", "수강료 · ")):
        old_info = previous["evidence"].get("information") or {}
        return any(item.get("method") == "body_excerpt" and item.get("value") == old
                   for item in old_info.get("fields", {}).get("summary", []))
    if field == "application_method" and old and new and old in new:
        return any(item.get("method") == "scoped_application" and item.get("source") == "detail" for item in evidence)
    if field == "target" and old and new:
        general = any(item["value"] == old and item["source"] in {"list", "detail_application"} for item in evidence)
        specific = any(item["value"] == new and item["source"] == "detail"
                       and re.search(r"(?:모집|지원|수강|참여)\s*대상", item["label"]) for item in evidence)
        return general and specific
    if field == "application_url" and old and new and valid_url(old):
        old_url = urlsplit(old)
        notice_url = urlsplit(previous["link"])
        if old_url.hostname == notice_url.hostname:
            return any(item["source"] == "detail" and item["method"] == "labelled_href"
                       and item["value"] == new and item["raw"].startswith("www.")
                       and old_url.path.rstrip("/").endswith("/" + item["raw"].partition("?")[0].rstrip("/"))
                       for item in evidence)
    return False


def decide(raw, previous, others, *, legacy=False):
    normalized = normalize_program(raw)
    incoming = asdict(normalized.program)
    notice = incoming["notice_id"]
    if any(issue.category != "date" for issue in normalized.issues):
        return {"notice_id": notice, "action": "INVALID",
                "issues": [f"{issue.field}:{issue.code}" for issue in normalized.issues]}
    evidence = incoming["evidence"]
    if any(key in evidence and not isinstance(evidence[key], dict)
           for key in ("schedule", "information", "classification", "invalid_dates")):
        return {"notice_id": notice, "action": "INVALID", "issues": ["INVALID_EXTRACTION_EVIDENCE"]}
    if incoming["category"] is not None or incoming["categories"]:
        if any(value not in CATEGORY_LABELS for value in [incoming["category"], *(incoming["categories"] or ())]
               if value is not None):
            return {"notice_id": notice, "action": "INVALID", "issues": ["INVALID_CATEGORY"]}
    stamp = incoming["last_crawled_at"]
    if previous and stamp and previous.get("last_crawled_at") and stamp <= previous["last_crawled_at"]:
        return {"notice_id": notice, "action": "STALE", "values": {}, "fields": []}
    if previous and previous["site"] != incoming["site"]:
        return {"notice_id": notice, "action": "INVALID", "issues": ["NOTICE_SITE_CONFLICT"]}
    if previous and notice.startswith("career_") and canonical_link(previous["link"]) != canonical_link(incoming["link"]):
        return {"notice_id": notice, "action": "HOLD", "issues": ["CAREER_SOURCE_URL_MISMATCH"]}
    signature = evidence.get("scheduled_capture_hash")
    if (previous and signature and signature == (previous.get("evidence") or {}).get("scheduled_capture_hash")
            and not evidence.get("auto_update")):
        return {"notice_id": notice, "action": "UNCHANGED", "values": {}, "fields": []}
    incoming["evidence"].pop("source_record", None)
    invalid_dates = incoming["evidence"].get("invalid_dates", {})
    observation = incoming["evidence"]
    current = dict(previous or incoming)
    current["evidence"] = merge_mapping(previous.get("evidence") or {}, observation) if previous else dict(observation)
    if previous and signature:
        old_ocr = (previous.get("evidence") or {}).get("ocr")
        images = (observation.get("ocr") or {}).get("images") or []
        if old_ocr and any(item.get("status") in {"FAILED", "DISABLED"} for item in images):
            current["evidence"]["ocr"] = old_ocr
            current["evidence"]["scheduled_ocr_attempt"] = [
                {"status":item.get("status"),"url":item.get("url"),"error":item.get("error")} for item in images
            ]
    conflicts = {}
    retained = []
    applied = {}
    schedule = observation.get("schedule") or {}
    has_application_evidence = any(item.get("source") and not item["source"].startswith("ocr:")
                                   for item in (schedule.get("candidates") or {}).get("apply", []))
    info_conflicts = (observation.get("information") or {}).get("conflicts", {})
    protected = ((previous or {}).get("evidence") or {}).get("quality_audit", {})
    for field in COLUMNS:
        if field in MANAGED or not previous:
            continue
        old, new = previous[field], incoming[field]
        group = field.split("_")[0]
        candidates = schedule.get("conflicts", {})
        errors = (observation.get("schedule_errors") or {})
        schedule_field = field in (*DATE_FIELDS, *TIME_FIELDS)
        if field in protected and protected[field] == source_snapshot(old) and old != new:
            if new is not None:
                conflicts[field] = {"before": source_snapshot(old), "observed": source_snapshot(new),
                                    "reason": "AUDITED_VALUE_RETAINED"}
            elif old is not None:
                retained.append(field)
        elif old != new and field not in info_conflicts and context_correction(field, old, new, previous, incoming):
            current[field] = new
            applied[field] = {"reason": "VERIFIED_CONTEXT_CORRECTION",
                              "before": source_snapshot(old), "after": source_snapshot(new)}
        elif (field in info_conflicts or field in invalid_dates or field in errors
                or schedule_field and (group in candidates or group in errors)):
            conflicts[field] = {"before": source_snapshot(old), "observed": source_snapshot(new),
                                "reason": "LOCAL_CONFLICT_OR_INVALID"}
        elif new is None or new == []:
            if old is not None and old != []:
                retained.append(field)
        elif new != old:
            revised = schedule_field and any(
                item.get(field.removeprefix(group + "_")) == source_snapshot(new)
                and not str(item.get("source", "")).startswith("ocr:")
                for item in schedule.get("revisions", {}).get(group, [])
            )
            facts = (observation.get("information") or {}).get("fields", {}).get(field, [])
            revised |= any(fact.get("revised") and fact.get("value") == new for fact in facts)
            date_facts = [item for item in schedule.get("candidates", {}).get(group, [])
                          if item.get(field.removeprefix(group + "_")) == source_snapshot(new)] if schedule_field else []
            low_confidence = (bool(facts) and not local_observation(incoming, field)
                              or bool(date_facts) and all(str(item.get("source", "")).startswith("ocr:")
                                                         for item in date_facts))
            replaces_invalid_url = field in URL_FIELDS and old is not None and not valid_url(old) and valid_url(new)
            if (old is None or revised or replaces_invalid_url) and not low_confidence:
                current[field] = new
                reason = ("INVALID_URL_REPLACED" if replaces_invalid_url else
                          "EXPLICIT_REVISION" if revised else "NEW_VALUE")
                applied[field] = {"reason": reason,
                                  "before": source_snapshot(old), "after": source_snapshot(new)}
            else:
                conflicts[field] = {"before": source_snapshot(old), "observed": source_snapshot(new),
                                    "reason": "OCR_REVIEW" if low_confidence else "DIFFERENT_VALUE"}
    if previous:
        for prefix in ("apply", "program"):
            keys = (f"{prefix}_start", f"{prefix}_end")
            start, end = (current[key] for key in keys)
            if start and end and start > end:
                for key in keys:
                    current[key] = previous[key]
                    applied.pop(key, None)
                    conflicts[key] = {"reason": "MERGED_DATE_RANGE_REVERSED",
                                      "before": source_snapshot(previous[key]), "observed": source_snapshot(incoming[key])}
        for state, group in zip(STATE, ("apply", "program")):
            basis = schedule.get(state) or {}
            dates_agree = all(current[key] == incoming[key] and key not in conflicts
                              for key in (*DATE_FIELDS, *TIME_FIELDS) if key.startswith(group + "_"))
            if (not legacy and basis.get("value") == incoming[state] and incoming[state] != "UNKNOWN"
                    and dates_agree and not schedule.get("conflicts", {}).get(group)):
                current[state] = incoming[state]
        recruitment_basis = schedule.get("recruitment_status") or {}
        if not legacy and recruitment_basis.get("source") == "notice_text" and incoming["recruitment_status"] in {"CLOSED", "CANCELLED"}:
            current["recruitment_status"] = incoming["recruitment_status"]
            current["evidence"].pop("recruitment_audit", None)
        elif not legacy and has_application_evidence:
            if all(current[key] == incoming[key] and key not in conflicts for key in RECRUITMENT_BOUNDS):
                current["evidence"].pop("recruitment_audit", None)
    duplicate = duplicate_candidates(current, others)
    change = update_candidate(incoming, others)
    prior_storage = (previous or {}).get("evidence", {}).get("storage") or {}
    prior_conflicts = prior_storage.get("conflicts", {})
    for key, value in prior_conflicts.items():
        if key not in conflicts and key not in applied and (incoming.get(key) is None or incoming.get(key) != current.get(key)):
            conflicts[key] = value
    reasons = set((previous or {}).get("review_reasons") or []) | set(incoming["review_reasons"])
    reasons.difference_update({"STORAGE_FIELD_CONFLICT", "STORAGE_DUPLICATE_CANDIDATE", "STORAGE_UPDATE_REVIEW"})
    reasons.update(code for present, code in ((conflicts, "STORAGE_FIELD_CONFLICT"),
                                               (duplicate, "STORAGE_DUPLICATE_CANDIDATE"),
                                               (change, "STORAGE_UPDATE_REVIEW")) if present)
    current["review_reasons"] = sorted(reasons)
    current["evidence"]["storage"] = {
        "rules": RULE_VERSION, "conflicts": conflicts, "duplicates": duplicate, "update_notice": change,
        "field_updates": {**prior_storage.get("field_updates", {}), **applied},
        "retained_without_observation": retained,
    }
    if not legacy:
        context = trusted_context(current)
        had_program_start = previous and (trusted_context(previous) or {}).get("program_start")
        if (context or {}).get("program_start") or had_program_start or (previous and has_application_evidence):
            current["recruitment_status"], _ = current_recruitment(current, stamp, context=context)
    semantic = {key: value for key, value in current.items() if key not in {"id", "content_hash", *STATE, *TIMESTAMP_FIELDS}}
    semantic_evidence = {key: value for key, value in current["evidence"].items() if key not in DERIVED | {"storage"}}
    semantic_evidence["schedule"] = {key: value for key, value in (current["evidence"].get("schedule") or {}).items()
                                     if key not in STATE}
    classification = current["evidence"].get("classification") or {}
    semantic_evidence["classification"] = {key: classification[key] for key in ("signals", "categories", "change_types")
                                           if key in classification}
    semantic["evidence"] = semantic_evidence
    current["content_hash"] = hash_content({"rules": RULE_VERSION, "data": semantic,
                                            "relationships": [conflicts, duplicate, change]})
    state_changed = bool(previous and any(current[key] != previous[key] for key in STATE))
    changed = not previous or previous["content_hash"] != current["content_hash"] or state_changed
    if stamp:
        current["last_crawled_at"] = stamp
        if not previous:
            current["first_crawled_at"] = stamp
        if changed:
            current["updated_at"] = stamp
    if not previous:
        current.pop("id", None)
        current["verification_status"] = "PENDING"
        current["verified_at"] = None
    else:
        current.pop("id")
        current.pop("notice_id")
        if not changed:
            current = {"last_crawled_at": stamp} if stamp else {}
    if changed:
        merged = {**(previous or {}), **current}
        invalid = validate_program(Program(**merged))
        if invalid:
            return {"notice_id": notice, "action": "INVALID",
                    "issues": [f"{issue.field}:{issue.code}" for issue in invalid], "conflicts": conflicts}
    if not previous and not legacy and notice.startswith("career_"):
        return {"notice_id": notice, "action": "HOLD", "fields": [], "duplicates": duplicate,
                "conflicts": conflicts, "issues": ["CAREER_SOURCE_ID_UNCONFIRMED"]}
    return {"notice_id": notice, "action": "INSERT" if not previous else "UPDATE" if changed else "UNCHANGED",
            "values": current, "fields": sorted(key for key, val in current.items()
                                                 if (val is not None if not previous else
                                                     stable(val) != stable(previous.get(key)))),
            "conflicts": conflicts, "duplicates": duplicate, "change": change, "retained": retained,
            "state_changed": state_changed,
            "issues": [f"{issue.field}:{issue.code}" for issue in normalized.issues]}


def persist(engine, records, *, execute=False, legacy=False, source_details=False):
    batch = list(records)
    if execute and legacy:
        raise StorageError("LEGACY_COMPARISON_ONLY")
    with engine.begin() as connection:
        connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        table = reflect_programs(connection)
        details = None
        if source_details:
            from .postgres_source_details import reflect_details, store_details

            details = reflect_details(connection)
        existing = {row["notice_id"]: dict(row) for row in connection.execute(select(table)).mappings()}
    counts = Counter(row.get("notice_id") for row in batch)
    current_batch = {}
    for raw in batch:
        normalized = normalize_program(raw)
        if counts[raw.get("notice_id")] == 1 and not any(issue.category != "date" for issue in normalized.issues):
            current_batch[normalized.program.notice_id] = asdict(normalized.program)
    reports = []
    seen = set()
    for raw in batch:
        notice = raw.get("notice_id")
        if notice in seen:
            continue
        seen.add(notice)
        if counts[notice] > 1 and any(hash_content(raw) != hash_content(other) for other in batch
                                      if other.get("notice_id") == notice):
            reports.append({"notice_id": notice, "action": "INVALID", "issues": ["BATCH_NOTICE_CONFLICT"]})
            continue
        others = list({**current_batch, **existing}.values())
        report = decide(raw, existing.get(notice), others, legacy=legacy)
        if execute and report["action"] not in {"INVALID", "STALE", "HOLD"}:
            try:
                with engine.begin() as connection:
                    connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                    report = save_one(connection, table, raw, others)
                    if details and report.get("fields") and report["action"] in {"INSERT", "UPDATE", "UNCHANGED"}:
                        id = connection.scalar(select(table.c.id).where(table.c.notice_id == notice))
                        store_details(connection, details, id, raw)
            except (SQLAlchemyError, ValueError, TypeError, KeyError) as error:
                report = {"notice_id": notice, "action": "FAILED", "issues": [type(error).__name__]}
        reports.append(report)
    return existing, reports


def reconcile_recruitment_states(engine, *, now=None, sites=None):
    """Refresh clock-dependent recruitment states during an approved scheduled run."""
    now = now or datetime.now(timezone.utc)
    count = 0
    with engine.begin() as connection:
        table = reflect_programs(connection)
        statement = select(table).where(table.c.evidence.is_not(None))
        if sites is not None:
            statement = statement.where(table.c.site.in_(sites))
        rows = connection.execute(statement).mappings().all()
        for previous in rows:
            if previous.get("site") == DSML_SITE:
                continue
            context = trusted_context(previous)
            if context is None:
                continue
            status, _ = current_recruitment(previous, now, context=context)
            if status == previous["recruitment_status"]:
                continue
            guarded = ("notice_id", "recruitment_status", "updated_at", "last_crawled_at",
                       *RECRUITMENT_BOUNDS, "program_start", "program_end")
            statement = update(table).where(
                table.c.id == previous["id"],
                *(table.c[key].is_not_distinct_from(previous[key]) for key in guarded),
            ).values(recruitment_status=status, updated_at=now)
            count += connection.execute(statement).rowcount
    return count


def save_one(connection, table, raw, others):
    notice = raw["notice_id"]
    locked = select(table).where(table.c.notice_id == notice).with_for_update()
    previous = connection.execute(locked).mappings().one_or_none()
    report = decide(raw, previous, others)
    if previous is None and report["action"] == "INSERT":
        inserted = connection.scalar(pg.insert(table).values(**sql_values(report))
                                     .on_conflict_do_nothing(index_elements=[table.c.notice_id])
                                     .returning(table.c.id))
        if inserted is not None:
            return report
        previous = connection.execute(locked).mappings().one()
        report = decide(raw, previous, others)
    if report.get("values") and report["action"] in {"UPDATE", "UNCHANGED"}:
        connection.execute(update(table).where(table.c.id == previous["id"]).values(**sql_values(report)))
    return report


def sql_values(report):
    return {key: null() if key in JSON_FIELDS and value is None else value
            for key, value in report["values"].items()}
