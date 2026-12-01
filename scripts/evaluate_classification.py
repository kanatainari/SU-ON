"""Read-only report for the existing crawler snapshots.

Run from the project root with python -m scripts.evaluate_classification --as-of YYYY-MM-DD.
"""

import argparse
from collections import Counter
from datetime import date
import json
from pathlib import Path

from crawler_utils.classifier import classify_notice
from crawler_utils.config import CATEGORY_LABELS


ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("career", "dsml", "suwon")


def evaluate(as_of):
    entries = []
    for source in SOURCES:
        path = ROOT / "crawler_data" / f"notices_{source}.json"
        for row in json.loads(path.read_text(encoding="utf-8-sig")):
            result = classify_notice(row, as_of=as_of, publication_date_reliable=source != "career")
            entries.append({
                "notice_id": row["notice_id"],
                "source": source,
                "title": row["title"],
                "previous_category": row.get("category"),
                "category": result.category,
                "categories": result.categories,
                "decision": result.decision,
                "reasons": result.reasons,
                "review_reasons": result.review_reasons,
                "evidence": result.evidence,
            })
    return entries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", required=True, type=date.fromisoformat)
    parser.add_argument("--details", action="store_true", help="emit JSON Lines records instead of the summary")
    args = parser.parse_args()
    entries = evaluate(args.as_of)
    if args.details:
        for entry in entries:
            print(json.dumps(entry, ensure_ascii=False))
        return

    decisions = Counter(row["decision"] for row in entries)
    by_category = Counter(row["category"] for row in entries)
    print(f"기준일 {args.as_of} / 분석 {len(entries)}건")
    for decision in ("INCLUDE", "EXCLUDE", "REVIEW", "UPDATE"):
        print(f"{decision}: {decisions[decision]}")
    print("대표 카테고리 (모든 판정 포함)")
    for code, label in CATEGORY_LABELS.items():
        print(f"  {code} ({label}): {by_category[code]}")
    print(f"복수 카테고리: {sum(len(row['categories']) > 1 for row in entries)}")
    print(f"카테고리 미분류: {by_category[None]}")
    print(f"원본 category 필드 값 있음: {sum(bool(row['previous_category']) for row in entries)}")
    for decision in ("EXCLUDE", "REVIEW", "UPDATE"):
        counts = Counter(reason for row in entries if row["decision"] == decision for reason in row["reasons"])
        print(f"{decision} 사유: {dict(counts.most_common())}")


if __name__ == "__main__":
    main()
