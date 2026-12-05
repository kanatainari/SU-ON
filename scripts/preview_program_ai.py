"""Plan a bounded Luna trial from existing OCR evidence and update only a local SQLite catalog."""

import argparse
from copy import deepcopy
from datetime import date, time
import json
from pathlib import Path
import re
import sqlite3

from sqlalchemy import create_engine, event, select

from backend.programs_api import DATES, DETAIL_TIMES, programs
from crawler_utils.ai_parser import (
    CLAUSE_FIELDS, TRIAL_CREDITS, TRIAL_OUTPUT_TOKENS, AIError, apply_result, canonical_text,
    completion_payload, configured_enricher, equivalent, plan_analysis, request_bytes, source_value,
    trial_digest, trial_estimate, validate_response,
)
from crawler_utils.info_extractor import Fact
from crawler_utils.recruitment import KEYS as RECRUITMENT_FIELDS, trusted_context

DEFAULT = Path("artifacts/career-poster/local-refresh")
FIELDS = ("target", "requirements", "apply_start", "apply_end", "capacity", "program_start",
          "program_end", "summary", "benefits", "application_method", "location", "contact")
EMPTY = {"confirmed": False, "value": None, "quote": None, "source": None, "reason": "INSUFFICIENT", "conflicts": []}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def local_catalog(path):
    if not path.is_file():
        raise ValueError(f"Local SQLite catalog not found: {path}")
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def attach(db, _):
        db.execute("ATTACH DATABASE ? AS public", (str(path.resolve()),))

    return engine


def candidates(root, engine):
    captured = {record["notice_id"]: record for record in read(root / "fresh.json")}
    captured.update((entry["raw"]["notice_id"], entry["raw"]) for path in (root / "remaining").glob("*.json")
                    if (entry := read(path)).get("raw"))
    ids = {row["notice_id"]: row["id"] for row in read(root / "baseline.json")}
    with engine.connect() as db:
        stored = {row["id"]: dict(row) for row in db.execute(select(programs)).mappings()}
    for key, raw in captured.items():
        if key not in ids or ids[key] not in stored:
            continue  # Unknown notices remain HOLD.
        current = {**raw, **stored[ids[key]]}
        fields = (raw.get("evidence", {}).get("information") or {}).get("fields") or {}
        facts = [Fact(field, row.get("label") or "", row["raw"], row["source"], row["method"])
                 for field, observations in fields.items() for row in observations
                 if row.get("raw") and row.get("source") and row.get("method")]
        decision = (raw.get("evidence", {}).get("classification") or {}).get("decision")
        plan, outcome = plan_analysis(current, decision, facts=facts)
        if plan:
            yield current, plan


def fixture_response(record, plan):
    """Exercise the provider contract with deterministic, exact source observations."""
    response = {}
    for field, keys in plan.fields.items():
        response[field] = EMPTY.copy()
        for key in keys:
            quote = plan.excerpts[key]
            value = source_value(record, field, quote)
            if field == "contact" and value:
                value = quote.partition(": ")[2]
            elif field == "search_keywords" and record.get("summary"):
                content = quote.partition(": ")[2].strip()
                sections = re.split(r"\s+-\s+|\n", content)
                for section in [*sections[1:], sections[0]]:
                    phrase = " ".join(section.split()[:4]).rstrip(".,")
                    if phrase and canonical_text(phrase) in canonical_text(record["summary"]):
                        value = [phrase]
                        break
            elif field in CLAUSE_FIELDS and isinstance(value, list):
                value = [item["text"] for item in value if isinstance(item, dict)]
            if not value:
                continue
            item = {"confirmed": True, "value": value, "quote": quote, "source": key,
                    "reason": None, "conflicts": []}
            trial = {**{name: EMPTY.copy() for name in plan.fields}, field: item}
            try:
                validate_response(plan, trial)
            except AIError:
                continue
            response[field] = item
            break
    return validate_response(plan, response)


def missing(record):
    conflict = (trusted_context(record) or {}).get("conflicted")
    return {field for field in FIELDS if (
        (conflict and field in RECRUITMENT_FIELDS)
        or not record.get(field)
    )}


def persist(engine, before, after):
    changes = {key: after[key] for key in programs.c.keys()
               if key in after and not equivalent(after[key], before.get(key))}
    for key in changes.keys() & (DATES | set(DETAIL_TIMES)):
        if isinstance(changes[key], str):
            changes[key] = (date if key in DATES else time).fromisoformat(changes[key])
    if not changes:
        return
    with engine.begin() as db:
        current = db.execute(select(programs).where(programs.c.id == before["id"])).mappings().one()
        if any(current[key] != before.get(key) for key in changes):
            raise ValueError("Local catalog changed during analysis")
        for key in changes.keys() - {"evidence", "review_reasons", "recruitment_status"}:
            if current[key] and changes[key] != current[key]:
                raise ValueError("Existing value would be overwritten")
        db.execute(programs.update().where(programs.c.id == before["id"]).values(**changes))


def clone_catalog(source, destination):
    if destination.exists():
        raise ValueError("Fixture output already exists, choose a new SQLite path")
    with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as original:
        with sqlite3.connect(destination) as copy:
            original.backup(copy)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT)
    parser.add_argument("--mode", choices=("plan", "fixture", "quote", "live"), default="plan")
    parser.add_argument("--id", type=int, action="append")
    parser.add_argument("--fixture-db", type=Path)
    parser.add_argument("--approval")
    parser.add_argument("--pricing-profile", type=Path)
    args = parser.parse_args()
    if args.mode in {"quote", "live"} and (not args.id or len(args.id) != 1 or not args.pricing_profile):
        parser.error("Quote and live modes require one --id and a reviewed --pricing-profile")
    if args.mode == "live" and not args.approval:
        parser.error("Live mode requires the approved full request digest")
    if args.mode == "fixture" and not args.fixture_db:
        parser.error("Fixture mode requires a separate --fixture-db")
    source = args.root / "preview-programs.db"
    engine = local_catalog(source)
    selected = [(record, plan) for record, plan in candidates(args.root, engine)
                if not args.id or record["id"] in args.id]
    if args.id and len(selected) != len(set(args.id)):
        parser.error("One or more IDs have no eligible request")
    if args.mode == "fixture":
        clone_catalog(source, args.fixture_db)
        engine.dispose()
        engine = local_catalog(args.fixture_db)
    for record, plan in selected:
        payload = completion_payload(plan, trial=True)
        approval = trial_digest(record["notice_id"], plan)
        detail = {"id": record["id"], "title": record["title"], "fields": list(plan.fields),
                  "request_bytes": len(request_bytes(payload)), "max_output_tokens": TRIAL_OUTPUT_TOKENS,
                  "trial_credit_ceiling": TRIAL_CREDITS, "approval": approval}
        if args.mode in {"quote", "live"}:
            profile = read(args.pricing_profile)
            enricher = configured_enricher(enabled=True, trial=(approval, profile))
            if args.mode == "quote":
                models = enricher.client.call("models")
                model = next(item for item in models["data"] if item["id"] == payload["model"])
                estimate, _ = trial_estimate(payload, models, model, profile)
                detail["estimated_credits"] = str(estimate / 10_000)
            else:
                if args.approval != approval:
                    parser.error("The approved digest does not match the current request")
                analyzed = deepcopy(record)
                enricher.execute(analyzed, plan)
                if analyzed.get("evidence", {}).get("ai") == record.get("evidence", {}).get("ai"):
                    reasons = set(analyzed.get("review_reasons") or []) - set(record.get("review_reasons") or [])
                    parser.error("No validated model response was applied: " + ", ".join(sorted(reasons)))
        elif args.mode == "fixture":
            analyzed = deepcopy(record)
            apply_result(analyzed, plan, fixture_response(record, plan), cached=False)
            analyzed["evidence"]["ai_run"] = "fixture"
        if args.mode in {"fixture", "live"}:
            persist(engine, record, analyzed)
            detail.update(before=len(missing(record)), after=len(missing(analyzed)),
                          filled=sorted(missing(record) - missing(analyzed)),
                          conflicts=sorted(key for key, item in analyzed["evidence"]["ai"].items() if item["conflict"]))
        print(json.dumps(detail, ensure_ascii=False))
    engine.dispose()


if __name__ == "__main__":
    main()
