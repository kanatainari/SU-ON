"""Compare the 67 original programs with Supabase in a read-only transaction."""

import argparse
from collections import Counter
import json

from sqlalchemy.exc import SQLAlchemyError

from crawler_utils.storage import StorageError, engine_from_env, persist
from crawler_utils.validator import source_snapshot
from scripts.migrate_programs import load_records, prepare_rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--details", action="store_true")
    args = parser.parse_args()
    originals = list(load_records())
    rows, _, _, errors, date_reviews = prepare_rows(originals)
    try:
        engine = engine_from_env()
        try:
            existing, reports = persist(engine, rows, legacy=True)
        finally:
            engine.dispose()
    except StorageError as error:
        print(str(error))
        return 1
    except (SQLAlchemyError, OSError, ValueError, ImportError) as error:
        print(f"STORAGE_CHECK_FAILED:{type(error).__name__}")
        return 1
    counts = Counter(report["action"] for report in reports)
    mismatches = [row["notice_id"] for row in rows if row["notice_id"] in existing
                  and existing[row["notice_id"]]["id"] != row["id"]]
    print(json.dumps({
        "total": len(originals), "db_existing": len(existing),
        "insert": counts["INSERT"], "update": counts["UPDATE"], "unchanged": counts["UNCHANGED"],
        "duplicate_candidates": sum(bool(report.get("duplicates")) for report in reports),
        "conflicts": sum(bool(report.get("conflicts")) for report in reports),
        "invalid": counts["INVALID"] + len(errors), "legacy_date_reviews": len(date_reviews),
        "state_changes": sum(bool(report.get("state_changed")) for report in reports),
        "id_mismatches": len(mismatches),
        "conflict_fields": dict(Counter(key for report in reports for key in report.get("conflicts", {}))),
    }, ensure_ascii=False))
    shown = set()
    for report in reports:
        action = report["action"]
        if args.details:
            print(json.dumps(source_snapshot({key: value for key, value in report.items()
                                              if key != "values"}), ensure_ascii=False))
        elif action not in shown:
            shown.add(action)
            print(json.dumps({key: report[key] for key in ("notice_id", "action", "fields", "issues")
                              if key in report}, ensure_ascii=False))
    return int(bool(mismatches or errors or counts["INVALID"]))


if __name__ == "__main__":
    raise SystemExit(main())
