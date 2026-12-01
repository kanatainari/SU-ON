"""Compare all saved recruitment observations and generate a combined audit plan."""

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime, time
from hashlib import sha256
from pathlib import Path

from crawler_utils.date_parser import SEOUL, ScheduleText, build_schedule, seoul_now
from crawler_utils.normalizer import normalize_program
from crawler_utils.recruitment import ACTIVE, KEYS, current_recruitment, trusted_context
from crawler_utils.storage import capture, decide
from scripts.audit_catalog_quality import baseline, plan_sql, read, write


def analyze(checkpoint, quality, now):
    rows = baseline(checkpoint)
    by_id = {row["id"]: row for row in quality["notices"]}
    if {row["id"] for row in rows} != set(by_id):
        raise ValueError("Quality plan and checkpoint IDs differ")
    results, contexts = [], {}
    for row in rows:
        identifier = row["id"]
        prior = by_id[identifier]
        notice = row["notice_id"]
        site = notice.split("_", 1)[0]
        raw = read(checkpoint / (sha256(notice.encode()).hexdigest() + ".json"))
        source = build_schedule([ScheduleText(**item) for item in raw.get("dates", [])],
                                title=row["title"], text=raw.get("body", ""), now=now)
        source["title"] = row["title"]
        source["created_date"] = source["created_at"]
        old = asdict(normalize_program(row).program)
        old["evidence"] = row["evidence"]
        live = {**source, **{key: row[key] for key in ("notice_id", "site", "link")}}
        preview = decide(capture(live, raw.get("body", ""), now=now), old, [])
        storage = preview.get("values", {}).get("recruitment_status", row["recruitment_status"])
        context = trusted_context(source)
        original, display = current_recruitment(source, now)
        bounds = {key: prior["after"].get(key, row[key]) for key in KEYS}
        exact = all(bounds[key] and context["bounds"][key] == bounds[key] for key in KEYS[:2])
        career_match = all(row[key] and context["bounds"][key] == row[key] for key in KEYS[:2])
        audited = {**context, "stored_bounds": bounds}
        reason = None
        if raw.get("error"):
            reason = "SOURCE_UNAVAILABLE"
        elif site == "career" and not career_match:
            reason = "CAREER_IDENTITY_NOT_CORROBORATED"
        elif original == "UNKNOWN" and display is None:
            reason = ("APPLICATION_RANGE_CONFLICT" if context["conflicted"] else
                      source["evidence"]["schedule"]["recruitment_status"]["source"])
        elif not exact and (not context["bounds"]["apply_end"] or context["bounds"]["apply_end"] != bounds["apply_end"]):
            basis = context["basis"]
            matching_start = original == "UPCOMING" and context["bounds"]["apply_start"] == bounds["apply_start"] and bounds["apply_start"]
            if not matching_start and basis.get("source") not in {"notice_text", "live_source_status", "published_today"}:
                reason = "SOURCE_BOUND_NOT_CORROBORATED"
        if not reason:
            contexts[identifier] = {"value": original, "context": audited}
        api, api_badge = current_recruitment(row, now)
        final, badge = current_recruitment(
            {**row, **bounds, "evidence": {**row["evidence"], "recruitment_audit": audited}}, now
        ) if not reason else (api, api_badge)
        results.append({"id": identifier, "notice_id": notice, "site": site, "title": row["title"],
                        "stored": row["recruitment_status"], "original": source["recruitment_status"],
                        "trusted_source": original, "storage_preview": storage,
                        "api_before_plan": api, "after_plan": final,
                        "display": badge, "period": bounds, "hold_reason": reason,
                        "source_candidates": source["evidence"]["schedule"]["candidates"].get("apply", [])})
    return rows, results, contexts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--as-of", type=date.fromisoformat, help="Seoul date at noon; defaults to the current time")
    parser.add_argument("--quality", type=Path, default=Path("artifacts/catalog-quality/quality-88.json"))
    parser.add_argument("--output", type=Path, default=Path("artifacts/catalog-quality/recruitment-88.json"))
    parser.add_argument("--sql-plan", type=Path, default=Path("artifacts/catalog-quality/quality-88-combined-plan.sql"))
    args = parser.parse_args()
    now = datetime.combine(args.as_of, time(12), SEOUL) if args.as_of else seoul_now()
    quality = read(args.quality)
    rows, results, contexts = analyze(args.checkpoint, quality, now)
    summary = {key: dict(Counter(row[key] for row in results)) for key in
               ("stored", "original", "trusted_source", "storage_preview", "api_before_plan", "after_plan")}
    summary["active_by_site"] = dict(Counter(row["site"] for row in results if row["after_plan"] in ACTIVE))
    summary["unknown_reasons"] = dict(Counter(row["hold_reason"] or row["display"] or "UNVERIFIED"
                                              for row in results if row["after_plan"] == "UNKNOWN"))
    summary["status_contexts"] = len(contexts)
    write(args.output, {"as_of": now.isoformat(), "summary": summary, "notices": results})
    args.sql_plan.write_text(plan_sql(rows, quality["notices"], contexts), encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    main()
