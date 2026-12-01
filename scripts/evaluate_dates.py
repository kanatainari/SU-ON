"""Re-evaluate stored notices without crawling or writing files."""

import argparse
from collections import Counter
from datetime import date, datetime, time
import json
from pathlib import Path

from crawler_utils.classifier import classify_notice
from crawler_utils.config import STATUS_VALUES
from crawler_utils.date_parser import SEOUL, ScheduleText, build_schedule, extract_schedule_text
from crawler_utils.normalizer import normalize_program


ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("career", "dsml", "suwon")
DATE_FIELDS = ("created_at", "apply_start", "apply_end", "program_start", "program_end", "apply_end_time")


def stored_rows():
    for source in SOURCES:
        path = ROOT / "crawler_data" / f"notices_{source}.json"
        for record in json.loads(path.read_text(encoding="utf-8-sig")):
            yield source, record


def stored_fields(source, record):
    if source != "career" and record.get("created_at"):
        yield ScheduleText("created_at", record["created_at"], "stored_board_publication")
    if source == "career":
        for kind in ("apply", "program"):
            start, end = record.get(f"{kind}_start"), record.get(f"{kind}_end")
            if start and end:
                yield ScheduleText(kind, f"{start} ~ {end}", "stored_career_list_dates")
            elif start or end:
                label = "부터" if start else "까지"
                yield ScheduleText(kind, f"{start or end} {label}", "stored_career_list_dates")
    else:
        for kind, raw in (record.get("schedule_evidence") or {}).items():
            if kind in {"apply", "program"} and raw:
                yield from extract_schedule_text([raw], "stored_schedule_excerpt")

    # An excerpt ending mid-line can omit a second boundary or a qualifier.
    summary = record.get("summary") or ""
    lines = summary.splitlines()
    if lines and summary.endswith(("…", "...")):
        lines.pop()
    yield from extract_schedule_text(lines, "stored_summary_excerpt")


def review(as_of, rows=None):
    now = datetime.combine(as_of, time(12), SEOUL)
    for source, row in stored_rows() if rows is None else rows:
        result = build_schedule(stored_fields(source, row), title=row["title"], text=row.get("summary") or "", now=now)
        before = classify_notice(row, as_of=as_of, publication_date_reliable=source != "career")
        after = classify_notice({**row, **result}, as_of=as_of)
        yield source, row, result, before.decision, after.decision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", required=True, type=date.fromisoformat)
    parser.add_argument("--details", action="store_true")
    args = parser.parse_args()
    entries = list(review(args.as_of))
    if args.details:
        for source, before, after, old_decision, decision in entries:
            print(json.dumps({"site": source, "notice_id": before["notice_id"], "before": old_decision,
                              "after": decision, "schedule": after}, ensure_ascii=False))
        return

    print(f"기준 {args.as_of} 12:00 Asia/Seoul / 총 {len(entries)}건")
    previous = [(source, normalize_program(before)) for source, before, *_ in entries]
    for key in DATE_FIELDS:
        raw_count = sum(bool(before.get(key)) for _, before, *_ in entries)
        baseline = (
            sum(bool(result.program.created_date) and source != "career" for source, result in previous)
            if key == "created_at" else sum(bool(getattr(result.program, key)) for _, result in previous)
        )
        new = sum(bool(after.get(key)) for _, _, after, *_ in entries)
        print(f"{key}: 기존 확인 기준 {baseline} / 재평가 {new} (기존 필드 값 {raw_count})")
    old_ranges = sum(
        any(issue.code.endswith("_DATE_RANGE") for issue in result.issues)
        for _, result in previous
    )
    new_ranges = sum(
        any(reason in {"INVALID_APPLY_DATE_RANGE", "INVALID_PROGRAM_DATE_RANGE"}
            for reason in after["review_reasons"])
        for _, _, after, *_ in entries
    )
    conflicts = sum(bool(after["evidence"]["schedule"]["conflicts"]) for _, _, after, *_ in entries)
    print(f"날짜 범위 역전 기록: {old_ranges} → {new_ranges}")
    print(f"확인된 날짜 충돌: {conflicts} (기존에는 충돌 근거 미수집)")
    print("수집 확인 필요:", sum(old == "REVIEW" for *_, old, _new in entries), "→",
          sum(new == "REVIEW" for *_, new in entries))
    print("일정 검토 사유가 있는 공지:", sum(bool(after["review_reasons"]) for _, _, after, *_ in entries))
    old_status = Counter(result.program.recruitment_status for _, result in previous)
    new_status = Counter(after["recruitment_status"] for _, _, after, *_ in entries)
    print("모집 상태 (기존 공통 모델 → 재평가)")
    for status in sorted(STATUS_VALUES["recruitment_status"]):
        print(f"  {status}: {old_status[status]} → {new_status[status]}")
    print("검토 사유:", dict(Counter(reason for _, _, after, *_ in entries
                                    for reason in after["review_reasons"]).most_common()))


if __name__ == "__main__":
    main()
