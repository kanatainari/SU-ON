"""Read-only 88-record source audit with per-notice checkpoints and replay."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import date, datetime, time
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import select

import crawler
import crawler_career
import crawler_dsml
from crawler_utils.ai_parser import plan_analysis
from crawler_utils.attachment_parser import AttachmentReader, enrich_attachments, merge_attachment_packet
from crawler_utils.classifier import classify_notice
from crawler_utils.date_parser import ScheduleText, build_schedule
from crawler_utils.info_extractor import CAPACITY_SCOPE, Fact, annotate_information, labelled_facts, public_excerpt
from crawler_utils.ocr_parser import OCRBatch, OCRReader
from crawler_utils.storage import capture, decide, engine_from_env, reflect_programs
from crawler_utils.validator import source_snapshot


FIELDS = ("capacity", "cost", "application_url", "target", "apply_start", "apply_end", "program_start", "program_end")
SOURCES = {"suwon": (crawler, "www.suwon.ac.kr"), "dsml": (crawler_dsml, "dsml.suwon.ac.kr"),
           "career": (crawler_career, "career.suwon.ac.kr")}


def write(path, payload):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(source_snapshot(payload), ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def collect(row, session, module, host, images, documents):
    notice = row["notice_id"]
    source = notice.split("_", 1)[0]
    if urlsplit(row["link"]).hostname != host:
        return {"error": "UNEXPECTED_SOURCE_HOST"}
    if source == "career":
        info = module.fetch_program_detail(session, row["link"])
    else:
        _, board, post = notice.split("_")
        info = module.detail_info(session, board, post)
    ocr = OCRBatch(enabled=True, reader=images)
    ocr.urls(info["_ocr_images"])
    packet, doc_dates, doc_facts = enrich_attachments(info["_attachments"], reader=documents, document_hook=ocr)
    return {"body": info["_classification_text"], "links": info["_original_links"],
            "dates": [asdict(item) for item in [*info["_schedule_fields"], *doc_dates, *ocr.dates]],
            "facts": [asdict(item) for item in [*info["_information_facts"], *doc_facts, *ocr.facts]],
            "packet": packet, "images": ocr.images, "ocr_sources": ocr.sources,
            "ocr_reasons": ocr.reasons}


def collect_group(group, root):
    source, rows = group
    module, host = SOURCES[source]
    images, documents = OCRReader(), AttachmentReader()
    with module.create_session() as session:
        for row in rows:
            key = row["notice_id"]
            checkpoint = root / (sha256(key.encode()).hexdigest() + ".json")
            if checkpoint.exists():
                continue
            try:
                observation = collect(row, session, module, host, images, documents)
            except Exception as error:
                observation = {"error": type(error).__name__}
            write(checkpoint, observation)
            print(f"{source} id={row['id']} {'UNAVAILABLE' if observation.get('error') else 'SOURCE_CHECKED'}", flush=True)


def date_groups(key):
    if key.startswith("apply"):
        return ("apply", "apply_session")
    return ("program", "education", "program_session", "program_start") if key.endswith("start") else (
        "program", "education", "program_session")


def inspect_record(old, raw):
    notice = old["notice_id"]
    base = {"id": old["id"], "notice_id": notice, "site": notice.split("_", 1)[0], "title": old["title"]}
    stored = {key: old.get(key) for key in FIELDS}
    if raw.get("error"):
        return {**base, "source_error": raw["error"], "before": stored, "after": stored, "extracted": {},
                "coverage": {key: "SOURCE_UNAVAILABLE" for key in FIELDS if not stored[key]}}
    facts = [Fact(**item) for item in raw["facts"]]
    observed = tuple(facts)
    facts.extend(item for item in labelled_facts(raw["body"], "detail") if
                 (item.field == "capacity" and item.method == "heading_block" and CAPACITY_SCOPE.fullmatch(item.raw))
                 or (item.field == "cost" and "".join(item.label.split()) == "수강료")
                 or (item.field == "target" and item.method == "labelled_text" and
                     any(old.field == "target" and old.source == "detail" and item.raw.startswith(old.raw + " ")
                         for old in observed)))
    facts = list(dict.fromkeys(facts))
    dates = [ScheduleText(**item) for item in raw["dates"]]
    schedule = build_schedule(dates, title=old["title"], text=raw["body"])
    merge_attachment_packet(schedule, raw["packet"])
    ocr = OCRBatch(enabled=False)
    ocr.images, ocr.sources, ocr.reasons = raw["images"], raw["ocr_sources"], raw["ocr_reasons"]
    ocr.dates = [date for date in dates if date.source.startswith("ocr:")]
    ocr.facts = [fact for fact in facts if fact.source.startswith("ocr:")]
    ocr.merge(schedule)
    fresh = {"notice_id": notice, "title": old["title"], "site": old["site"], "link": old["link"], **schedule}
    annotate_information(fresh, facts)
    ocr.check_qr(fresh)
    decision = classify_notice(fresh, detail_text=raw["body"])
    plan = decide(capture(fresh, raw["body"], original_links=raw["links"]), old, [])
    ai, ai_state = plan_analysis(fresh, decision.decision, body=raw["body"], facts=facts)
    fetched = [*raw["packet"]["attachments"], *raw["images"]]
    incomplete = any(item["status"] in {"FAILED", "OCR_REQUIRED", "SKIPPED", "NO_TEXT", "QR_ONLY"} for item in fetched)
    info = fresh["evidence"].get("information", {})
    extracted = {key: fresh.get(key) or None for key in FIELDS}
    projected = {**stored, **{key: value for key, value in plan.get("values", {}).items() if key in FIELDS}}
    coverage = {}
    for key in FIELDS:
        if stored[key]:
            continue
        if extracted[key]:
            coverage[key] = "EXTRACTED" if projected[key] else "EXTRACTED_NOT_PROJECTED"
            continue
        prefix = key.split("_")[0]
        old_bounds = fresh["evidence"]["schedule"].get("candidates", {})
        bound = key.rsplit("_", 1)[-1]
        related = (key in info.get("conflicts", {}) or any(item.get("value") for item in info.get("fields", {}).get(key, []))
                   or key.startswith(("apply_", "program_")) and
                   (prefix in fresh["evidence"]["schedule"]["conflicts"] or
                    any(item.get(bound) for group in date_groups(key) for item in old_bounds.get(group, []))
                    or prefix in fresh.get("schedule_errors", {})))
        coverage[key] = ("SOURCE_PRESENT_UNRESOLVED" if related else
                         "SOURCE_INCOMPLETE" if incomplete else "NOT_FOUND_IN_EXAMINED_SOURCE")
    corrections = (plan.get("values", {}).get("evidence") or {}).get("storage", {}).get("field_updates", {})
    evidence = {
        key: [{"source": item["source"], "quote": public_excerpt(item["raw"])[:220]}
              for item in info.get("fields", {}).get(key, []) if item.get("value")][:4]
        for key in ("capacity", "cost", "application_url", "target")
    }
    for key in FIELDS[4:]:
        bound = key.rsplit("_", 1)[-1]
        evidence[key] = [{"source": item["source"], "quote": public_excerpt(item["raw"])[:220]}
                         for group in date_groups(key)
                         for item in fresh["evidence"]["schedule"].get("candidates", {}).get(group, [])
                         if item.get(bound)][:4]
    return {**base, "before": stored, "after": projected, "extracted": extracted, "coverage": coverage,
            "plan": plan["action"], "evidence": evidence, "conflicts": sorted(plan.get("conflicts", {})),
            "priority_conflicts": {key: value for key, value in plan.get("conflicts", {}).items() if key in FIELDS},
            "corrections": {key: value for key, value in corrections.items()
                            if key in plan.get("fields", []) and value.get("reason") != "NEW_VALUE"},
            "attachment_status": dict(Counter(item["status"] for item in raw["packet"]["attachments"])),
            "attachment_errors": dict(Counter(item["error"] for item in raw["packet"]["attachments"] if item.get("error"))),
            "ocr_status": dict(Counter(item["status"] for item in raw["images"])),
            "ocr_errors": dict(Counter(item["error"] for item in raw["images"] if item.get("error"))),
            "ocr_decoder_reduced": sum("jpeg_decoder_reduce" in item.get("steps", []) for item in raw["images"]),
            "ai_candidate": bool(ai), "ai_fields": list(ai.fields) if ai else [], "ai_outcome": ai_state,
            "recruitment_decision": decision.decision}


def baseline(root):
    path = root / "baseline.json"
    if not path.exists():
        engine = engine_from_env()
        try:
            with engine.connect() as conn:
                conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                table = reflect_programs(conn)
                rows = [dict(row) for row in conn.execute(select(table).order_by(table.c.id)).mappings()]
            if len(rows) != 88:
                raise RuntimeError("EXPECTED_88_RECORDS")
            write(path, rows)
        finally:
            engine.dispose()
    return read(path)


def plan_sql(rows, results, recruitment=None):
    """Build a guarded, priority-field-only SQL artifact. Never execute it here."""
    def sql_value(field, value):
        if value is None:
            return "NULL"
        if field in FIELDS[4:]:
            return f"DATE '{date.fromisoformat(value).isoformat()}'"
        if field in {"apply_start_time", "apply_end_time"}:
            return f"TIME '{time.fromisoformat(value).isoformat()}'"
        if field in {"updated_at", "last_crawled_at"}:
            stamp = datetime.fromisoformat(value)
            if stamp.utcoffset() is None:
                raise ValueError("Audit guard requires a time zone")
            return f"TIMESTAMPTZ '{stamp.isoformat()}'"
        # Encode text rather than embedding source content in SQL syntax.
        return f"convert_from(decode('{value.encode('utf-8').hex()}', 'hex'), 'UTF8')"

    source = {row["id"]: row for row in rows}
    recruitment = recruitment or {}
    statements = []
    for result in results:
        row = source[result["id"]]
        status = recruitment.get(row["id"])
        if result.get("source_error") or (result.get("plan") != "UPDATE" and status is None):
            continue
        after = source_snapshot(result["after"])
        before = source_snapshot(result["before"])
        changed = [key for key in FIELDS if after[key] != before[key]] if result.get("plan") == "UPDATE" else []
        if not changed and status is None:
            continue
        identifier = int(row["id"])
        assigns = [f"{key} = {sql_value(key, after[key])}" for key in changed]
        evidence = "COALESCE(evidence, '{}'::jsonb)"
        if changed and recruitment:
            reviewed = sql_value("context", json.dumps({key: after[key] for key in changed}, ensure_ascii=False))
            evidence = f"jsonb_set({evidence}, '{{quality_audit}}', CAST({reviewed} AS jsonb), true)"
        guards = [f"id = {identifier}", f"notice_id = {sql_value('notice_id', row['notice_id'])}"]
        guards.extend(f"{key} IS NOT DISTINCT FROM {sql_value(key, row[key])}"
                      for key in (*changed, "updated_at", "last_crawled_at"))
        if status is not None:
            assigns.append(f"recruitment_status = {sql_value('status', status['value'])}")
            context = sql_value("context", json.dumps(status["context"], ensure_ascii=False))
            evidence = f"jsonb_set({evidence}, '{{recruitment_audit}}', CAST({context} AS jsonb), true)"
            guards.append("recruitment_status IS NOT DISTINCT FROM " + sql_value("status", row["recruitment_status"]))
            guards.extend(f"{key} IS NOT DISTINCT FROM {sql_value(key, row[key])}" for key in
                          ("apply_start", "apply_end", "apply_start_time", "apply_end_time") if key not in changed)
        if status is not None or changed and recruitment:
            assigns.append("evidence = " + evidence)
        statements.extend([
            "  UPDATE public.programs",
            "    SET " + ", ".join([*assigns, "updated_at = CURRENT_TIMESTAMP", "content_hash = NULL"]),
            "    WHERE " + " AND ".join(guards) + ";",
            f"  IF NOT FOUND THEN RAISE EXCEPTION 'Quality audit plan is stale for ID {identifier}'; END IF;",
        ])
    return "\n".join(["-- Reviewed priority-field updates. Execute only after explicit approval.",
                      "DO $quality_audit$", "BEGIN", *statements, "END;", "$quality_audit$;", ""])


def run(root, output, *, replay=False, sql_plan=None):
    from crawler_utils.normalizer import normalize_program

    root.mkdir(parents=True, exist_ok=True)
    rows = baseline(root)
    if not replay:
        groups = ((site, [row for row in rows if row["notice_id"].startswith(site + "_")]) for site in SOURCES)
        with ThreadPoolExecutor(max_workers=3) as threads:
            list(threads.map(lambda group: collect_group(group, root), groups))
    results = []
    for raw in rows:
        row = asdict(normalize_program(raw).program)
        row["evidence"] = raw.get("evidence") or {}
        checkpoint = root / (sha256(row["notice_id"].encode()).hexdigest() + ".json")
        evidence = read(checkpoint) if checkpoint.exists() else {"error": "NOT_COLLECTED"}
        try:
            results.append(inspect_record(row, evidence))
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            results.append(inspect_record(row, {"error": type(error).__name__}))
    counts = {key: {stage: sum(bool(row[stage].get(key)) for row in results)
                    for stage in ("before", "extracted", "after")} for key in FIELDS}
    summary = {"total": len(rows), "source_checked": sum("source_error" not in item for item in results),
               "fields": counts, "coverage": dict(Counter(value for row in results for value in row["coverage"].values())),
               "ai_candidates": sum(bool(row.get("ai_candidate")) for row in results),
               "correction_programs": sum(bool(row.get("corrections")) for row in results),
               "priority_conflict_programs": sum(bool(row.get("priority_conflicts")) for row in results),
               "source_errors": dict(Counter(row["source_error"] for row in results if "source_error" in row)),
               "ocr_decoder_reduced": sum(row.get("ocr_decoder_reduced", 0) for row in results)}
    for key in ("attachment_status", "attachment_errors", "ocr_status", "ocr_errors", "ai_outcome"):
        counts = Counter()
        for row in results:
            value = row.get(key)
            if isinstance(value, dict):
                counts.update(value)
            elif value:
                counts[value] += 1
        summary[key] = dict(counts)
    output.parent.mkdir(parents=True, exist_ok=True)
    write(output, {"summary": summary, "notices": results})
    if sql_plan:
        if summary["source_checked"] != 88:
            raise RuntimeError("Incomplete audit; SQL plan was not generated")
        sql_plan.parent.mkdir(parents=True, exist_ok=True)
        sql_plan.write_text(plan_sql(rows, results), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True, help="local private audit cache")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--replay", action="store_true", help="reuse saved observations without fetching notices")
    parser.add_argument("--sql-plan", type=Path, help="generate a guarded SQL file without running it")
    args = parser.parse_args()
    run(args.checkpoint, args.output, replay=args.replay, sql_plan=args.sql_plan)


if __name__ == "__main__":
    main()
