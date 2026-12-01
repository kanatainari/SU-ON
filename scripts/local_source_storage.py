"""Write source-specific captures to the local catalog without invoking AI."""
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timezone
import json
import sqlite3

from bs4 import BeautifulSoup

from crawler_utils.catalog_sources import CANVAS_SITE, CAREER_SITE, NOTICE_SITE
from crawler_utils.attachment_parser import AttachmentError, normalize_url, safe_filename
from crawler_utils.normalizer import normalize_program
from crawler_utils.source_capture import career_publisher_fields
from crawler_utils.validator import source_snapshot, validate_program
from scripts.migrate_catalog_v2 import (
    PREVIEW, CAREER_LABELS, NOTICE_LABELS, canvas_details, career_courses, labelled, wire,
)
from scripts.migrate_programs import hash_id

SOURCE_TABLES = {CANVAS_SITE: "canvas_programs", CAREER_SITE: "career_programs", NOTICE_SITE: "notice_programs"}
BACKFILL = ("created_date", "department", "organizer", "target", "grade_requirement", "requirements",
            "application_method", "application_url", "contact", "location", "capacity", "summary",
            "poster_url", "benefits", "schedule_details", "attachments")
JSON_COLUMNS = {"evidence", "review_reasons", "categories", "requirements", "preferred_qualifications",
                "benefits", "schedule_details", "attachments"}
STATE_SQL = """
CREATE TABLE IF NOT EXISTS program_source_captures (
    program_id INTEGER PRIMARY KEY REFERENCES programs(id), captured_at TEXT NOT NULL,
    publisher_values TEXT NOT NULL CHECK(json_valid(publisher_values)),
    extraction_evidence TEXT NOT NULL CHECK(json_valid(extraction_evidence))
)
"""


def sql_value(key, value):
    return wire(value) if key in JSON_COLUMNS else value


def write_values(db, table, values, keys, *, refresh=()):
    names = list(values)
    assignments = [f"{key}=excluded.{key}" if key in refresh else f"{key}=coalesce({table}.{key}, excluded.{key})"
                   for key in names if key not in keys]
    db.execute(f"INSERT INTO {table} ({','.join(names)}) VALUES ({','.join('?' for _ in names)}) "
               f"ON CONFLICT ({','.join(keys)}) DO UPDATE SET {','.join(assignments)}", tuple(values.values()))


def source_values(record, packet):
    site = record["site"]
    evidence = record["evidence"]
    if site == CANVAS_SITE:
        key = packet["native_id"]
        raw = {**packet["structured"], "description": packet["body_html"]}
        return canvas_details(record, evidence, {key: raw}), []
    if site == CAREER_SITE:
        detail = BeautifulSoup("".join([*(packet.get("program_fields_html") or []), packet.get("body_html") or ""]),
                               "html.parser")
        course_html = BeautifulSoup("".join(packet.get("courses_html") or []), "html.parser")
        fields = labelled(evidence, CAREER_LABELS, detail)
        for key, value in {**career_publisher_fields(detail), **(packet.get("structured") or {})}.items():
            if key in fields and value and value not in {"-", "미정"}:
                fields[key] = value
        return fields, list(career_courses(course_html))
    detail = BeautifulSoup(packet.get("body_html") or "", "html.parser")
    values = labelled(evidence, NOTICE_LABELS, detail)
    return {"notice_id": packet["native_id"], **values}, []


def supplementary_rows(field, before, observed, schedule_conflicts):
    """Append independent rows and keep competing values in extraction evidence."""
    rows = list(before or [])
    for item in observed or []:
        if field == "schedule_details":
            kind, session = item.get("kind"), item.get("session")
            if kind in schedule_conflicts or any(
                row.get("kind") == kind and row.get("session") == session for row in before or ()
            ) or item in rows:
                continue
        elif field == "attachments":
            alias = item.get("publisher_object_name")
            if alias and alias != item.get("filename"):
                rows = [row for row in rows if not (row.get("status") == "METADATA_ONLY"
                                                     and row.get("filename") == alias)]
            if item.get("status") in {"PARSED", "OCR_REQUIRED", "NO_TEXT"}:
                rows = [row for row in rows if not (row.get("status") in {"FAILED", "METADATA_ONLY"}
                                                     and row.get("filename") == item.get("filename"))]
            if any(row.get("filename") == item.get("filename")
                   or item.get("sha256") and row.get("sha256") == item["sha256"] for row in rows):
                continue
        elif any(row.get("text") == item.get("text") for row in rows):
            continue
        rows.append(item)
    return rows


def update_capture_states(db, program_id, fields, evidence, saved, normalized_issues, *, store_state=None):
    conflicts = (evidence.get("information") or {}).get("conflicts") or {}
    schedule = (evidence.get("schedule") or {}).get("conflicts") or {}
    media = [item for item in (evidence.get("ocr") or {}).get("images") or []
             if item.get("reason") in {"board_detail_poster", "career_detail_poster"}]
    attachments = evidence.get("attachments") or []
    for key, value in fields.items():
        status = "UNDETERMINED"
        ref = "program_source_captures.publisher_values"
        reason = None
        if key in conflicts or key.split("_")[0] in schedule or key == "schedule_details" and schedule:
            status, ref = "CONFLICT", "program_source_captures.extraction_evidence"
        elif key == "attachments" and any(x.get("status") == "FAILED" and not x.get("downloaded") for x in attachments):
            status, ref = "COLLECTION_FAILURE", "program_source_captures.extraction_evidence.attachments"
        elif key == "attachments" and any(x.get("status") == "FAILED" and x.get("downloaded") for x in attachments):
            status, ref = "ANALYSIS_FAILURE", "program_source_captures.extraction_evidence.attachments"
        elif key == "detail_posters" and any(x.get("status") == "FAILED" and x.get("error") != "OCR_NO_TEXT" for x in media):
            status, ref = "COLLECTION_FAILURE", "program_source_captures.extraction_evidence.ocr"
        elif key in normalized_issues:
            status, ref = "VALIDATION_FAILURE", "program_source_captures.extraction_evidence.validation"
        elif value not in (None, "", [], {}):
            status = "CONFIRMED"
            if key in BACKFILL and saved.get(key) not in (None, "", [], {}) and source_snapshot(saved[key]) != value:
                reason = "New source observation retained separately from previously accepted value"
        elif key == "enrollment_limit" and fields.get("unlimited") is True:
            status, reason = "NOT_APPLICABLE", "Canvas explicitly marks enrollment as unlimited"
        elif key == "detail_posters" and (evidence.get("poster_collection") or {}).get("status") == "NO_POSTER":
            status, reason = "SOURCE_ABSENT", "No poster found within the captured HTML body"
        elif key in ((evidence.get("information") or {}).get("fields") or {}):
            status, ref = "ANALYSIS_FAILURE", "program_source_captures.extraction_evidence.information"
        entry = {
            "program_id": program_id, "field": f"capture.{key}", "status": status,
            "source_ref": ref if status != "UNDETERMINED" else None, "explanation": reason,
        }
        if store_state is None:
            write_values(db, "program_evidence", entry, ("program_id", "field"),
                         refresh=("status", "source_ref", "explanation"))
        else:
            store_state(entry)


def update_catalog(db, record):
    site = record.get("site")
    packet = record.get("source_capture")
    if site not in SOURCE_TABLES or not packet:
        raise ValueError("No active source capture present")
    evidence = record.get("evidence") or {}
    decision = (evidence.get("classification") or {}).get("decision")
    previous = db.execute("SELECT * FROM programs WHERE site=? AND link=?", (site, record["link"])).fetchone()
    if previous is None and site == CAREER_SITE:
        return {"status": "HOLD", "title": record["title"]}
    if decision == "EXCLUDE":
        return {"status": "EXCLUDE", "title": record["title"]}
    identity = previous["id"] if previous else hash_id(record["notice_id"])
    attachments = list(record.get("attachments") or [])
    listed = (packet.get("structured") or {}).get("public_attachments", packet.get("public_attachments", []))
    for item in listed:
        name = item.get("filename") or item.get("name") if isinstance(item, dict) else item
        if not isinstance(name, str) or not name.strip():
            continue
        filename = safe_filename(name)
        if any(row.get("filename") == filename for row in attachments):
            continue
        raw_url = item.get("url") if isinstance(item, dict) else None
        try:
            url = normalize_url(raw_url, record["link"]) if isinstance(raw_url, str) else None
        except AttachmentError:
            url = None
        attachments.append({"filename": filename, "url": url, "status": "METADATA_ONLY",
                            "download_method": "GET" if url else None,
                            "publisher_object_name": item.get("name") if isinstance(item, dict) else None})
    record = {**record, "attachments": attachments}
    single_links = {item["url"] for item in packet.get("application_links", [])}
    if len(single_links) == 1 and not record.get("application_url"):
        record = {**record, "application_url": single_links.pop()}
    normalized = normalize_program(record, program_id=identity)
    issues = [*normalized.issues, *validate_program(normalized.program)]
    invalid = {item.field for item in issues}
    values = asdict(normalized.program)
    columns = {row[1] for row in db.execute("PRAGMA table_info(programs)")}
    changes = {}
    if previous:
        prior = json.loads(previous["evidence"] or "{}")
        previous_info = (prior.get("information") or {}).get("conflicts") or {}
        new_info = (evidence.get("information") or {}).get("conflicts") or {}
        previous_schedule = (prior.get("schedule") or {}).get("conflicts") or {}
        new_schedule = (evidence.get("schedule") or {}).get("conflicts") or {}
        for key in BACKFILL:
            old = previous[key]
            if key in JSON_COLUMNS and old:
                old = json.loads(old)
            if key in {"schedule_details", "benefits", "attachments"} and key not in (invalid | previous_info.keys() | new_info.keys()):
                merged = supplementary_rows(key, old, values.get(key), previous_schedule.keys() | new_schedule.keys())
                if merged != (old or []):
                    changes[key] = wire(merged)
                continue
            if (old in (None, "", [], {}) and values.get(key) and key not in invalid
                    and key not in previous_info and key not in new_info
            ):
                changes[key] = sql_value(key, values[key])
        # Newly discovered public posters can be appended without replacing OCR sources or AI evidence.
        images = (evidence.get("ocr") or {}).get("images") or []
        previous_ocr = prior.get("ocr") or {}
        old_images = previous_ocr.get("images") or []
        identities = {item.get("url") or item.get("hash") for item in old_images
                      if item.get("status") in {"PARSED", "QR_ONLY"}}
        extra = [item for item in images if item.get("status") in {"PARSED", "QR_ONLY"}
                 and (item.get("url") or item.get("hash")) not in identities]
        if extra:
            prior["ocr"] = {**previous_ocr, "images": [*old_images, *extra]}
            changes["evidence"] = wire(prior)
        if changes:
            db.execute(f"UPDATE programs SET {','.join(f'{k}=?' for k in changes)} WHERE id=?",
                       (*changes.values(), identity))
    else:
        if issues or decision != "INCLUDE":
            return {"status": "REVIEW", "title": record["title"]}
        selected = {k: sql_value(k, v) for k, v in values.items() if k in columns}
        db.execute(f"INSERT INTO programs ({','.join(selected)}) VALUES ({','.join('?' for _ in selected)})",
                   tuple(selected.values()))
    details, courses = source_values(record, packet)
    counter_fields = ("enrolled_count", "application_counts") if site == CANVAS_SITE else ()
    write_values(db, SOURCE_TABLES[site], {"program_id": identity, **details}, ("program_id",),
                 refresh=tuple(key for key in counter_fields if details.get(key) is not None))
    for course in courses:
        matches = db.execute("SELECT ordinal, education_start, education_end FROM career_courses "
                             "WHERE program_id=? AND title=? ORDER BY ordinal", (identity, course["title"])).fetchall()
        compatible = [row for row in matches if all(row[key] is None or course[key] is None or row[key] == course[key]
                                                  for key in ("education_start", "education_end"))]
        ordinal = next((row["ordinal"] for row in compatible if row["ordinal"] == course["ordinal"]), None)
        if ordinal is None and len(compatible) == 1:
            ordinal = compatible[0]["ordinal"]
        if ordinal is None and compatible:
            continue
        if ordinal is None:
            ordinal = db.execute("SELECT coalesce(max(ordinal),0)+1 FROM career_courses WHERE program_id=?",
                                 (identity,)).fetchone()[0]
        write_values(db, "career_courses", {"program_id": identity, **course, "ordinal": ordinal},
                     ("program_id", "ordinal"), refresh=tuple(key for key in ("applied_count", "application_available")
                                                               if course[key] is not None))
    extraction = {k: v for k, v in evidence.items() if k in {
        "information", "schedule", "ocr", "poster_collection", "attachments", "classification", "canvas",
    }}
    extraction["attachments"] = record.get("attachments") or []
    extraction["courses"] = courses
    extraction["validation"] = sorted(invalid)
    extraction["normalized"] = {k: source_snapshot(values.get(k)) for k in BACKFILL if values.get(k)}
    packet = {"source_url": record["link"], **packet}
    write_values(db, "program_source_captures", {
        "program_id": identity, "captured_at": datetime.now(timezone.utc).isoformat(),
        "publisher_values": wire(source_snapshot(packet)), "extraction_evidence": wire(source_snapshot(extraction)),
    }, ("program_id",), refresh=("captured_at", "publisher_values", "extraction_evidence"))
    update_capture_states(db, identity, {
        **{k: source_snapshot(values.get(k)) for k in BACKFILL}, **details,
        "detail_posters": next((True for i in (evidence.get("ocr") or {}).get("images", [])
                                if i.get("reason") in {"board_detail_poster", "career_detail_poster"}
                                and (i.get("status") in {"PARSED", "QR_ONLY"} or i.get("error") == "OCR_NO_TEXT")), None),
        **{f"course.{c['ordinal']}.{key}": val for c in courses for key, val in c.items()
           if key not in {"ordinal", "source_excerpt"}},
    }, extraction, {key: json.loads(previous[key]) if key in JSON_COLUMNS and previous[key] else previous[key]
                    for key in BACKFILL} if previous else {}, invalid)
    return {"status": "UPDATED" if previous else "INSERTED", "id": identity, "title": record["title"],
            "courses": len(courses), "common_backfill": sorted(changes)}


def save_records(records, path=PREVIEW):
    if not path.is_file():
        raise ValueError("Local preview database must exist")
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        db.execute(STATE_SQL)
        return [update_catalog(db, record) for record in records]
