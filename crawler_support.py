"""Small validation and output helpers for the legacy crawlers."""

import json
import logging
from collections import Counter
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

EMPTY_MESSAGE = re.compile(
    r"^(?:(?:등록된|조회된|검색된)\s*)?"
    r"(?:게시물|게시글|공지사항|프로그램|데이터|검색 결과)(?:이|가|는)?\s*없습니다\.?$"
)


def explicitly_empty(container):
    return any(EMPTY_MESSAGE.fullmatch(value.strip()) for value in container.stripped_strings)


def publish_snapshot(json_path, js_path, js_name, records, indent=2):
    """Stage both files before replacing either one."""
    encoded = json.dumps(records, ensure_ascii=False, indent=indent).encode("utf-8")
    js_encoded = js_name.encode("ascii") + b" = " + encoded + b";\n"
    json_path.parent.mkdir(parents=True, exist_ok=True)
    previous_json = json_path.read_bytes() if json_path.exists() else None
    staged = []
    try:
        for path, payload in ((json_path, encoded), (js_path, js_encoded)):
            with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
                staged.append(Path(temp.name))
                temp.write(payload)
        staged[0].replace(json_path)
        try:
            staged[1].replace(js_path)
        except OSError:
            if previous_json is None:
                json_path.unlink()
            else:
                with NamedTemporaryFile(dir=json_path.parent, delete=False) as temp:
                    restore = Path(temp.name)
                    staged.append(restore)
                    temp.write(previous_json)
                restore.replace(json_path)
            raise
    finally:
        for path in staged:
            path.unlink(missing_ok=True)


def storage_options(parser):
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--storage-dry-run", action="store_true", help="read-only Supabase comparison")
    modes.add_argument("--execute-storage", action="store_true", help="commit validated notices to Supabase")
    parser.add_argument("--storage-details", action="store_true", help="show proposed field values")


def run_storage(crawl, execute=False, *, details=False, automation=None, source_details=False):
    from sqlalchemy.exc import SQLAlchemyError
    from crawler_utils.storage import StorageError, capture, engine_from_env, hash_content, persist
    from crawler_utils.validator import source_snapshot

    engine = None
    try:
        engine = engine_from_env()
        records = []
        bodies = {}
        failed = False
        storage_scope = {"source_details": True} if source_details else {}
        if automation or source_details:
            from crawler_utils.ocr_parser import DEFAULT_READER

            previous, _ = persist(engine, [], **storage_scope)
            DEFAULT_READER.seed_from_evidence(previous.values())

        def collect(record, body, links):
            captured = capture(record, body, original_links=links)
            if source_details and record.get("source_capture"):
                evidence = captured["evidence"]
                images = (evidence.get("ocr") or {}).get("images") or []
                evidence["scheduled_capture_hash"] = hash_content({
                    "publisher": record["source_capture"], "body": body, "links": links,
                    "media": [(x.get("url"),x.get("hash"),x.get("status")) for x in images],
                    "attachments": [(x.get("filename"),x.get("sha256"),x.get("status"))
                                    for x in record.get("attachments") or []],
                })
            records.append(captured)
            if automation:
                bodies[record["notice_id"]] = body

        try:
            crawl(collect)
        except (RuntimeError, ValueError, OSError) as error:
            failed = True
            logging.warning("Collection incomplete (%s), collected=%s", type(error).__name__, len(records))
        if failed and source_details:
            logging.warning("Source batch withheld because collection was incomplete")
            return 1
        decisions = Counter((row["evidence"].get("classification") or {}).get("decision") for row in records)
        accepted = [row for row in records if (row["evidence"].get("classification") or {}).get("decision") != "EXCLUDE"]
        if automation and execute:
            previous, plans = persist(engine, accepted, **storage_scope)
            by_notice = {row["notice_id"]: row for row in accepted}
            for plan in plans:
                if plan["action"] in {"INSERT", "UPDATE", "UNCHANGED"}:
                    notice = plan["notice_id"]
                    automation.enrich(by_notice[notice], previous.get(notice), bodies[notice])
        existing, reports = persist(engine, accepted, execute=execute, **storage_scope)
        logging.info("catalog collected=%d actions=%s",len(records),dict(Counter(row["action"] for row in reports)))
        states = Counter(row.get("recruitment_status") for row in accepted)
        documents = Counter(item.get("status") for row in records for item in row.get("attachments") or [])
        images = Counter(item.get("status") for row in records
                         for item in (row["evidence"].get("ocr") or {}).get("images", []))
        print(json.dumps({"collected": len(records), "decisions": dict(decisions), "states": dict(states),
                          "extracted": {key: sum(bool(row.get(key)) for row in records) for key in (
                              "created_at", "apply_end", "program_end", "target", "requirements", "category")},
                          "attachments": dict(documents), "ocr": dict(images), "incomplete": failed,
                          "actions": dict(Counter(row["action"] for row in reports)),
                          "duplicates": sum(bool(row.get("duplicates")) for row in reports),
                          "conflicts": sum(bool(row.get("conflicts")) for row in reports)}, ensure_ascii=False))
        for report in reports:
            output = {key: report[key] for key in ("notice_id", "action", "fields", "issues") if key in report}
            if details:
                previous = existing.get(report["notice_id"], {})
                output["changes"] = {
                    key: {"before": previous.get(key), "after": report["values"][key]} for key in report.get("fields", ())
                    if key in {"title", "category", "apply_start", "apply_end", "program_start", "program_end",
                               "recruitment_status", "activity_status", "target", "capacity", "location"}
                }
                output["conflict_fields"] = sorted(report.get("conflicts", {}))
                output["duplicates"] = report.get("duplicates", [])
            print(json.dumps(source_snapshot(output), ensure_ascii=False))
        return int(failed or any(report["action"] in {"FAILED", "INVALID"} for report in reports))
    except StorageError as error:
        logging.error("Storage stopped: %s", error)
        return 1
    except (SQLAlchemyError, OSError, ValueError, ImportError) as error:
        logging.error("Storage stopped (%s)", type(error).__name__)
        return 1
    finally:
        if engine is not None:
            engine.dispose()
