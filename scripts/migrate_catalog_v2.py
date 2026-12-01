"""Back up and extend only the SU-ON local preview SQLite catalog."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

from crawler_utils.catalog_sources import CANVAS_SITE, CAREER_SITE, DSML_SITE, NOTICE_SITE

ROOT = Path(__file__).resolve().parents[1]
PREVIEW = ROOT / "artifacts/career-poster/local-refresh/preview-programs.db"
CAPTURES = ROOT / "artifacts/canvas"
SCHEMA = Path(__file__).with_name("catalog_v2.sql")
COMMON = ("title", "link", "summary", "department", "organizer", "apply_start", "apply_end",
          "apply_start_time", "apply_end_time", "program_start", "program_end", "target",
          "grade_requirement", "requirements", "capacity", "benefits", "application_method",
          "application_url", "location", "contact", "created_date", "schedule_details")
CAREER_LABELS = {
    "primary_competency": ("주역량",), "secondary_competency": ("부역량",),
    "career_certification_field": ("경력인증분야",), "basic_job_competency": ("직업기초역량",),
    "selection_method": ("선발 방식", "선발 방법"), "completion_requirements": ("수료 조건", "수료 기준"),
    "cautions": ("주의사항", "유의사항"),
}
NOTICE_LABELS = {
    "program_type": ("프로그램 유형", "행사 유형"), "excluded_audience": ("제외 대상",),
    "selection_method": ("선발 방식", "선발 방법", "심사 방식"),
    "delivery_mode": ("운영 방식", "운영 방법"), "materials": ("준비물",), "cautions": ("주의사항", "유의사항"),
}
REASONS = {"source_absent": "SOURCE_ABSENT", "not_applicable": "NOT_APPLICABLE", "redundant": "REDUNDANT",
           "collection_failure": "COLLECTION_FAILURE", "analysis_failure": "ANALYSIS_FAILURE",
           "validation_failure": "VALIDATION_FAILURE", "conflict": "CONFLICT", "undetermined": "UNDETERMINED"}


def read(path, fallback):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else fallback


def wire(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")) if value is not None else None


def dataset(db):
    return {row["id"]: tuple(row) for row in db.execute("SELECT * FROM programs")}


def store(db, table, values, keys=("program_id",)):
    cols = ", ".join(values)
    db.execute(
        f"INSERT INTO {table} ({cols}) VALUES ({', '.join('?' for _ in values)})"
        f" ON CONFLICT ({', '.join(keys)}) DO NOTHING", tuple(values.values())
    )


def labelled(evidence, labels, soup=None):
    def canonical(label):
        return re.sub(r"[\s:：]+", "", label)

    table_values = {}
    if soup:
        for label in soup.select("th, dt, .i-label, .label"):
            key = canonical(label.get_text(" ", strip=True))
            cell = label.find_next_sibling(["td", "dd", "span", "div"])
            if cell:
                table_values.setdefault(key, set()).add(cell.get_text(" ", strip=True))
        for item in soup.select("p, li, td, div, strong, span"):
            if item.find(["p", "li", "td", "div"]):
                continue
            label, separator, value = item.get_text(" ", strip=True).replace("：", ":").partition(":")
            if separator and label and value.strip():
                table_values.setdefault(canonical(label), set()).add(value.strip())
    observations = (evidence.get("information") or {}).get("fields") or {}
    result = {}
    for field, aliases in labels.items():
        keys = {canonical(label) for label in aliases}
        values = set().union(*(table_values.get(k, set()) for k in keys))
        for candidates in observations.values():
            for fact in candidates:
                if canonical(str(fact.get("label") or "")) in keys and isinstance(fact.get("raw"), str):
                    values.add(fact["raw"])
        values = {v.strip() for v in values if v.strip() and v.strip() not in {"-", "미정", "해당없음"}}
        result[field] = next(iter(values)) if len(values) == 1 else None
    return result


def category(raw, key):
    labels = [item["title"] for item in raw.get(key) or [] if isinstance(item.get("title"), str)]
    return wire(labels) if labels else None


def canvas_details(record, evidence, captures):
    course_id = (evidence.get("canvas") or {}).get("course_id") or urlsplit(record["link"]).path.rsplit("/", 1)[-1]
    raw = captures.get(course_id, {})
    enrollment = raw.get("recruitment") or {}
    limited = enrollment.get("recruit_limit")
    return {"course_id": course_id, "provider": category(raw, "category_organizations"),
            "topic_classification": category(raw, "category_subjects"),
            "course_type": category(raw, "category_courses") or raw.get("type"),
            "course_classification": category(raw, "category_course_classifications"),
            "language": raw.get("language"), "certificate": raw.get("issue_certificate"),
            "enrolled_count": raw.get("enrollment_count"), "application_counts": wire(raw.get("application_count")),
            "enrollment_limit": enrollment.get("recruit_limit_numbers") if limited is True else None,
            "unlimited": not limited if isinstance(limited, bool) else None,
            "description_html": raw.get("description") or None}


def course_date_pair(text):
    if not text:
        return None, None
    hits = re.findall(r"\b\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2}(?::\d{2})?)?\b", text)
    try:
        return tuple(datetime.fromisoformat(value).isoformat(sep=" ") if " " in value
                     else datetime.fromisoformat(value).date().isoformat() for value in hits) if len(hits) == 2 else (None, None)
    except ValueError:
        return None, None


def career_courses(soup):
    for ordinal, node in enumerate(soup.select(".i-inner2"), 1):
        def text(selector):
            label = node.select_one(selector)
            return label.get_text(" ", strip=True) if label else None

        title = text(".i-text1")
        counters = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", text(".i-text2") or "")
        state = text(".i-text3")
        lines = [x.get_text(" ", strip=True) for x in node.select("p.i-text")]
        groups = dict(re.findall(r"^\[(.*?)\]\s*(.+)", line)[0] for line in lines
                      if re.match(r"^\[.*?\]\s*.+", line))
        a, b = course_date_pair(groups.get("신청기간"))
        c, d = course_date_pair(groups.get("교육기간"))
        area = [line for line in lines if not line.startswith("[") and line not in {".", "-", "", "미정"}]
        hours = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*시간", groups.get("총 교육시간", ""))
        if title:
            yield {"ordinal": ordinal, "title": title, "application_start": a, "application_end": b,
                   "education_start": c, "education_end": d, "education_time": groups.get("교육시간"),
                   "total_education_hours": float(hours[1]) if hours else None,
                   "applied_count": int(counters[1]) if counters else None,
                   "capacity": int(counters[2]) if counters else None,
                   "application_available": {"신청가능": True, "신청마감": False}.get(state),
                   "location": area[0] if len(area) == 1 else groups.get("교육장소"),
                   "delivery_mode": groups.get("운영방식"), "content": groups.get("교육내용"),
                   "source_excerpt": node.get_text(" ", strip=True)}


def field_evidence(db, record, evidence, fields, audit):
    info = (evidence.get("information") or {}).get("conflicts") or {}
    schedule = (evidence.get("schedule") or {}).get("conflicts") or {}
    observations = (evidence.get("information") or {}).get("fields") or {}
    ai = evidence.get("ai") or {}
    for key, value in fields.items():
        group = key.split("_")[0]
        table = {CANVAS_SITE: "canvas_programs", CAREER_SITE: "career_programs",
                 NOTICE_SITE: "notice_programs"}.get(record["site"])
        if key.startswith("career_courses."):
            ref = key.rsplit('.', 1)[0] + '.source_excerpt'
        elif key.startswith("canvas_source_"):
            section = "application_range" if "application" in key else "learning_range"
            ref = f"programs.evidence.canvas.{section}"
        elif key in {"submission_deadline", "announcement_date"}:
            ref = "programs.schedule_details"
        else:
            ref = f"programs.{key}" if key in COMMON else f"{table}.{key}"
        status, reason = "UNDETERMINED", None
        item = audit.get((record["id"], key))
        schedule_key = {"submission_deadline": "document", "announcement_date": "result"}.get(key, group)
        if key in info or schedule_key in schedule:
            status = "CONFLICT"
            ref = ("programs.evidence.information.conflicts." + key if key in info
                   else "programs.evidence.schedule.conflicts." + schedule_key)
        elif value not in (None, "", [], {}):
            status = "CONFIRMED"
            if (ai.get(key) or {}).get("accepted"):
                ref = "programs.evidence.ai." + key
            elif key in observations:
                ref = "programs.evidence.information.fields." + key
        elif item:
            status, reason = REASONS.get(item["cause"], "UNDETERMINED"), item.get("evidence") or None
            if status != "UNDETERMINED":
                ref = f"artifacts/canvas/reasons.json:{record['id']}:{key}"
        store(db, "program_evidence", dict(program_id=record["id"], field=key, status=status,
                                           source_ref=ref if status != "UNDETERMINED" else None,
                                           explanation=reason), ("program_id", "field"))


def migrate():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--career-html", type=Path, default=Path(os.environ.get("TEMP", ".")) / "suon-career-pages")
    args = parser.parse_args()
    if not PREVIEW.is_file():
        raise SystemExit("Local preview database is missing")
    captures = {item["course_id"]: item for item in read(CAPTURES / "public.json", [])}
    audit = {(item["id"], item["field"]): item for item in read(CAPTURES / "reasons.json", {}).get("items", [])
             if item["field"] != "search_keywords"}
    discovery = {item["url"]: item["index"] for item in read(PREVIEW.parent.parent / "discovery.json", [])
                 if item.get("url") and item.get("index") is not None}
    backup_dir = PREVIEW.parent / "backups"
    backup_dir.mkdir(exist_ok=True)
    backup = backup_dir / f"catalog-before-v2-{datetime.now():%Y%m%d-%H%M%S-%f}.db"
    with closing(sqlite3.connect(PREVIEW)) as db, closing(sqlite3.connect(backup)) as saved:
        db.row_factory = sqlite3.Row
        saved.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.backup(saved)
        original = dataset(saved)
        if saved.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("Backup integrity check failed")
        try:
            db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA.read_text(encoding="utf-8-sig"))
            if original != dataset(db) or len(original) != 123:
                raise RuntimeError("Catalog changed after the snapshot or does not contain the expected 123 IDs")
            for row in db.execute("SELECT * FROM programs"):
                p = dict(row)
                evidence = json.loads(p["evidence"] or "{}") or {}
                details = {}
                extra_evidence = {}
                table = None
                if p["site"] == CANVAS_SITE:
                    details, table = canvas_details(p, evidence, captures), "canvas_programs"
                    canvas = evidence.get("canvas") or {}
                    for section, name in (("application_range", "application"), ("learning_range", "learning")):
                        for bound in ("start", "end"):
                            key = f"recruit_{bound}_date" if name == "application" else f"{bound}_at"
                            extra_evidence[f"canvas_source_{name}_{bound}"] = (canvas.get(section) or {}).get(key)
                elif p["site"] == CAREER_SITE:
                    index = discovery.get(p["link"])
                    path = args.career_html / f"{index}.html"
                    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser") if path.is_file() else None
                    details, table = labelled(evidence, CAREER_LABELS, soup), "career_programs"
                    store(db, table, {"program_id": p["id"], **details})
                    for course in career_courses(soup) if soup else ():
                        store(db, "career_courses", {"program_id": p["id"], **course}, ("program_id", "ordinal"))
                        extra_evidence.update({f"career_courses.{course['ordinal']}.{key}": value
                                               for key, value in course.items() if key not in {"ordinal", "source_excerpt"}})
                elif p["site"] == NOTICE_SITE:
                    args_by_key = parse_qs(urlsplit(p["link"]).query)
                    identity = args_by_key.get("bbsno", [p["link"]])[0]
                    details, table = {"notice_id": identity, **labelled(evidence, NOTICE_LABELS)}, "notice_programs"
                    for field, kind, column in (("submission_deadline", "document", "ends_on"),
                                                ("announcement_date", "result", "starts_on")):
                        values = db.execute(f"SELECT DISTINCT {column} FROM program_schedules "
                                            f"WHERE program_id=? AND kind=? AND {column} IS NOT NULL", (p["id"], kind)).fetchall()
                        extra_evidence[field] = values[0][0] if len(values) == 1 else None
                if table:
                    store(db, table, {"program_id": p["id"], **details})
                common = {key: (json.loads(p[key]) if key in {"requirements", "benefits", "schedule_details"}
                                and p[key] else p[key]) for key in COMMON}
                field_evidence(db, p, evidence, {**common, **details, **extra_evidence}, audit)
            db.execute("""UPDATE program_evidence SET source_ref =
                          CASE (SELECT site FROM programs WHERE id=program_id)
                            WHEN ? THEN 'canvas_programs.' WHEN ? THEN 'career_programs.'
                            WHEN ? THEN 'notice_programs.' END || field
                          WHERE source_ref LIKE 'source_details.%'""", (CANVAS_SITE, CAREER_SITE, NOTICE_SITE))
            if original != dataset(db) or db.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("Program preservation or references check failed")
            db.commit()
        except BaseException:
            db.rollback()
            raise
        tables = ("programs","canvas_programs","career_programs","career_courses","notice_programs",
                  "program_schedules","program_benefits","program_assets","program_evidence","keywords","program_keywords")
        for name in tables:
            print(name, db.execute(f"SELECT count(*) FROM {name}").fetchone()[0])
        print("active", db.execute("SELECT sum(is_active) FROM program_source_state").fetchone()[0])
        print("backup", backup)
        with backup.open("rb") as source:
            print("backup_sha256", hashlib.file_digest(source, "sha256").hexdigest())


if __name__ == "__main__":
    migrate()
