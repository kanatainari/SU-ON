"""Read-only comparison of legacy information fields and recoverable HTML excerpts."""

import argparse
from collections import Counter
from datetime import date
import json

from crawler_utils.classifier import classify_notice
from crawler_utils.info_extractor import TEXT_FIELDS, extract_information, labelled_facts, stored_facts
from scripts.evaluate_dates import stored_rows


def evaluate(as_of):
    for source, record in stored_rows():
        before = classify_notice(record, as_of=as_of, publication_date_reliable=source != "career")
        summary = record.get("summary") or ""
        lines = summary.splitlines()
        if lines and summary.endswith(("…", "...")):
            lines.pop()
        input_fields = dict(record)
        if source != "career":
            # The legacy board adapters filled this field with the website's identity.
            input_fields.pop("department", None)
        information = extract_information(
            [*stored_facts(input_fields), *labelled_facts("\n".join(lines), "stored_excerpt")],
            page_url=record["link"], existing=record,
        )
        merged = {**record, **information}
        if "department" not in input_fields and "department" not in information:
            merged["department"] = None
        after = classify_notice(merged, as_of=as_of, publication_date_reliable=source != "career")
        yield source, record, merged, before.decision, after.decision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", required=True, type=date.fromisoformat)
    parser.add_argument("--details", action="store_true")
    args = parser.parse_args()
    entries = list(evaluate(args.as_of))
    if args.details:
        for source, old, new, previous, current in entries:
            print(json.dumps({"source": source, "notice_id": old["notice_id"], "before": previous, "after": current,
                              "information": new["evidence"]["information"], "review_reasons": new["review_reasons"]},
                             ensure_ascii=False))
        return
    print(f"기준일 {args.as_of} / {len(entries)}건 (기존 파일만 사용)")
    for field in TEXT_FIELDS:
        print(f"{field}: {sum(bool(old.get(field)) for _, old, *_ in entries)} → "
              f"{sum(bool(new.get(field)) for _, _, new, *_ in entries)}")
    before = Counter(previous for *_, previous, _current in entries)
    after = Counter(current for *_, current in entries)
    for decision in ("INCLUDE", "EXCLUDE", "REVIEW", "UPDATE"):
        print(f"{decision}: {before[decision]} → {after[decision]}")


if __name__ == "__main__":
    main()
