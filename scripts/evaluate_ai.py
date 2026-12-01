"""Inventory stored notices offline, with a bounded, explicitly opt-in API trial."""

import argparse
from collections import Counter
from datetime import date
import json
from pathlib import Path

from crawler_utils.ai_parser import (
    TRIAL_OUTPUT_TOKENS, completion_payload, configured_enricher,
    plan_analysis, request_bytes, trial_digest, wire,
)
from crawler_utils.info_extractor import labelled_facts
from scripts.evaluate_information import evaluate


def assess(as_of):
    for _, raw, record, _, decision in evaluate(as_of):
        lines = (raw.get("summary") or "").splitlines()
        if lines and lines[-1].endswith(("…", "...")):
            lines.pop()
        body = "\n".join(lines)
        plan, outcome = plan_analysis(record, decision, body=body, facts=labelled_facts(body, "stored_excerpt"))
        yield record, plan, outcome


def summarize(entries):
    plans = [plan for _, plan, _ in entries if plan]
    sizes = [len(wire(plan.payload()).encode()) for plan in plans]
    outcomes = Counter(outcome for _, _, outcome in entries)
    return {
        "total": len(entries), "eligible": len(plans),
        "not_needed": outcomes["NOT_NEEDED"] + outcomes["EXCLUDED"],
        "insufficient": len(entries) - len(plans) - outcomes["NOT_NEEDED"] - outcomes["EXCLUDED"],
        "outcomes": dict(outcomes),
        "fields": dict(Counter(field for plan in plans for field in plan.fields)),
        "reasons": dict(Counter(reason for plan in plans for reason in plan.reasons)),
        "input_bytes": {"total": sum(sizes), "maximum": max(sizes, default=0)},
        "estimated_credits": None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", required=True, type=date.fromisoformat)
    parser.add_argument("--details", action="store_true")
    parser.add_argument("--live-test", action="store_true")
    parser.add_argument("--notice-id")
    parser.add_argument("--approve-input", help="SHA-256 of the notice ID and full trial request")
    parser.add_argument("--pricing-profile", type=Path, help="Reviewed account-specific pricing JSON")
    args = parser.parse_args()
    if args.live_test and not (args.notice_id and args.approve_input and args.pricing_profile):
        parser.error("--live-test requires --notice-id, --approve-input and --pricing-profile")
    entries = list(assess(args.as_of))
    print(json.dumps(summarize(entries), ensure_ascii=False))
    candidates = [(record, plan) for record, plan, _ in entries if plan]
    if args.details:
        for record, plan in candidates:
            print(json.dumps({"notice_id": record["notice_id"], "fields": list(plan.fields),
                              "input_bytes": len(wire(plan.payload()).encode()),
                              "request_bytes": len(request_bytes(completion_payload(plan, trial=True))),
                              "max_tokens": TRIAL_OUTPUT_TOKENS,
                              "approval_digest": trial_digest(record["notice_id"], plan)}))
    if args.live_test:
        selected = [(record, plan) for record, plan in candidates if record["notice_id"] == args.notice_id]
        if len(selected) != 1 or trial_digest(args.notice_id, selected[0][1]) != args.approve_input:
            parser.error("The notice and approval hash must match exactly one offline candidate")
        try:
            with args.pricing_profile.open(encoding="utf-8") as handle:
                profile = json.load(handle)
            if not isinstance(profile, dict):
                raise ValueError
        except (OSError, ValueError):
            parser.error("Could not read the reviewed pricing profile")
        enricher = configured_enricher(enabled=True, trial=(args.approve_input, profile))
        record, plan = selected[0]
        previous = set(record.get("review_reasons") or ())
        enricher.execute(record, plan)
        print(json.dumps({"notice_id": record["notice_id"],
                          "review_added": sorted(set(record["review_reasons"]) - previous)}))


if __name__ == "__main__":
    main()
