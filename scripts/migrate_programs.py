"""Import legacy crawler notices. The default is a read-only dry-run."""

import argparse
from collections import Counter
from datetime import date
import json
from pathlib import Path
import re

from dotenv import dotenv_values
from sqlalchemy import MetaData, Table, create_engine, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError


ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("career", "dsml", "suwon")  # data.js rawList order
REQUIRED = ("notice_id", "title", "site", "link")
OPTIONAL = ("summary", "department", "poster_url", "target", "location", "capacity")
DATES = {
    "created_at": "created_date",
    "apply_start": "apply_start",
    "apply_end": "apply_end",
    "program_start": "program_start",
    "program_end": "program_end",
}
MAX_ID = 2**31 - 1


def hash_id(value):
    units = value.encode("utf-16-le", errors="surrogatepass")
    result = 0
    for offset in range(0, len(units), 2):
        unit = int.from_bytes(units[offset:offset + 2], "little")
        result = (31 * result + unit) & 0xFFFFFFFF
    if result >= 2**31:
        result -= 2**32
    return abs(result) + 1000


def nullable(value):
    return None if isinstance(value, str) and not value.strip() else value


def prepare_rows(records):
    rows, errors = [], []
    missing, duplicates, reviews = Counter(), [], []
    by_notice, by_id = {}, {}
    for source, index, item in records:
        if not isinstance(item, dict):
            errors.append(f"{source}[{index}]: JSON object required")
            continue
        notice = item.get("notice_id")
        label = f"{source}[{index}] ({notice})"
        evidence = item.get("schedule_evidence") or {}
        fields = {key: item.get(key) for key in OPTIONAL}
        fields.update({key: item.get(key) for key in DATES})
        fields.update(
            apply_period_raw=evidence.get("apply") if isinstance(evidence, dict) else None,
            program_period_raw=evidence.get("program") if isinstance(evidence, dict) else None,
        )
        missing.update(key for key, value in fields.items() if nullable(value) is None)

        try:
            row = {key: nullable(item.get(key)) for key in REQUIRED + OPTIONAL}
            for key, value in row.items():
                if (value is None and key in REQUIRED) or (
                    value is not None and not isinstance(value, str)
                ):
                    raise ValueError(f"{key}: expected text")
            row["id"] = hash_id(notice)
            if row["id"] > MAX_ID:
                raise ValueError("legacy ID exceeds PostgreSQL integer range")
            for key, column in DATES.items():
                value = nullable(item.get(key))
                if value is not None:
                    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                        raise ValueError(f"{key}: expected YYYY-MM-DD")
                    try:
                        value = date.fromisoformat(value)
                    except ValueError:
                        raise ValueError(f"{key}: invalid calendar date") from None
                row[column] = value
            if not isinstance(evidence, dict):
                raise ValueError("schedule_evidence: expected object")
            for kind, column in (("apply", "apply_period_raw"), ("program", "program_period_raw")):
                value = nullable(evidence.get(kind))
                if value is not None and not isinstance(value, str):
                    raise ValueError(f"schedule_evidence.{kind}: expected text")
                row[column] = value

            row.update(
                recruitment_status="UNKNOWN",
                activity_status="UNKNOWN",
                verification_status="PENDING",
                evidence={
                    key: item[key]
                    for key in ("status", "schedule_note", "schedule_evidence")
                    if nullable(item.get(key)) is not None
                },
                review_reasons=[],
            )
            invalid_dates, row_reviews = {}, []
            for prefix in ("apply", "program"):
                start_key, end_key = f"{prefix}_start", f"{prefix}_end"
                start, end = row[start_key], row[end_key]
                if start and end and start > end:
                    reason = f"INVALID_{prefix.upper()}_DATE_RANGE"
                    row["review_reasons"].append(reason)
                    invalid_dates.update({key: item[key] for key in (start_key, end_key)})
                    row[start_key] = row[end_key] = None
                    row_reviews.append(f"{label}: {reason} ({start} > {end}); both dates will be NULL")
            if invalid_dates:
                row["evidence"]["invalid_dates"] = invalid_dates
        except ValueError as error:
            errors.append(f"{label}: {error}")
            continue
        if notice in by_notice:
            duplicates.append(label)
            if row != by_notice[notice]:
                errors.append(f"{label}: conflicting records share this notice_id")
            continue
        if row["id"] in by_id:
            errors.append(f"{label}: legacy ID collision with {by_id[row['id']]}")
            continue
        by_notice[notice] = row
        by_id[row["id"]] = notice
        rows.append(row)
        reviews.extend(row_reviews)
    return rows, missing, duplicates, errors, reviews


def load_records():
    for source in SOURCES:
        path = ROOT / "crawler_data" / f"notices_{source}.json"
        with path.open(encoding="utf-8-sig") as file:
            items = json.load(file)
        if not isinstance(items, list):
            raise ValueError(f"{path.name}: expected JSON array")
        for index, item in enumerate(items, start=1):
            yield path.name, index, item


def compare_existing(rows, existing):
    by_notice = {notice: id_ for id_, notice in existing}
    by_id = dict(existing)
    candidates, duplicates, conflicts = [], [], []
    for row in rows:
        notice, id_ = row["notice_id"], row["id"]
        if by_notice.get(notice) == id_:
            duplicates.append(notice)
        elif notice in by_notice:
            conflicts.append(f"{notice}: DB has ID {by_notice[notice]}, expected {id_}")
        elif id_ in by_id:
            conflicts.append(f"{notice}: ID {id_} already belongs to {by_id[id_]}")
        else:
            candidates.append(row)
    return candidates, duplicates, conflicts


def plan_identity(connection, max_id):
    sequence = connection.execute(text("""
        SELECT n.nspname, c.relname, s.seqincrement, s.seqmax, s.seqcache, s.seqcycle,
               pg_has_role(c.relowner, 'USAGE') AS can_restart
        FROM pg_sequence AS s
        JOIN pg_class AS c ON c.oid = s.seqrelid
        JOIN pg_namespace AS n ON n.oid = c.relnamespace
        WHERE s.seqrelid = pg_get_serial_sequence('public.programs', 'id')::regclass
    """)).one()
    schema, name, increment, maximum, cache, cycle, can_restart = sequence
    if increment != 1 or cache != 1 or cycle:
        raise ValueError("Unexpected programs identity sequence settings")
    quote = connection.dialect.identifier_preparer.quote_identifier
    qualified = f"{quote(schema)}.{quote(name)}"
    last_value, is_called = connection.exec_driver_sql(
        f"SELECT last_value, is_called FROM {qualified}"
    ).one()
    current_next = last_value + int(is_called)
    next_id = max(max_id + 1, current_next)
    maximum = min(maximum, MAX_ID)
    if next_id > maximum:
        raise ValueError("No next ID is available in the programs identity sequence")
    restart_sql = None
    if next_id > current_next:
        if not can_restart:
            raise ValueError("Current role cannot restart the programs identity sequence")
        restart_sql = f"ALTER SEQUENCE {qualified} RESTART WITH {next_id}"
    return current_next, next_id, maximum - next_id + 1, restart_sql


def run(execute):
    records = list(load_records())
    rows, missing, duplicates, errors, reviews = prepare_rows(records)
    print(f"Source records: {len(records)}")
    print(f"Locally valid unique records: {len(rows)}")
    legacy_ids = [row["id"] for row in rows]
    if legacy_ids:
        print(f"Legacy ID range: {min(legacy_ids)} to {max(legacy_ids)}")
    print(f"Source duplicates: {len(duplicates)}")
    for duplicate in duplicates:
        print(f"  {duplicate}")
    print(f"Source validation errors: {len(errors)}")
    for error in errors:
        print(f"  {error}")
    print(f"Date ranges flagged for review: {len(reviews)}")
    for review in reviews:
        print(f"  {review}")
    print("Missing source values across all records:")
    for key, count in sorted(missing.items()):
        if count:
            print(f"  {key}: {count}")

    url = make_url(dotenv_values(ROOT / "backend" / ".env")["DATABASE_URL"])
    if url.drivername == "postgres":
        url = url.set(drivername="postgresql")
    if url.get_backend_name() != "postgresql":
        raise ValueError("DATABASE_URL must point to PostgreSQL")
    engine = create_engine(url, hide_parameters=True, connect_args={"connect_timeout": 10})
    try:
        with engine.begin() as connection:
            if execute:
                connection.exec_driver_sql("LOCK TABLE public.programs IN SHARE ROW EXCLUSIVE MODE")
            else:
                connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            programs = Table("programs", MetaData(), schema="public", autoload_with=connection)
            if connection.scalar(text("SELECT row_security_active('public.programs'::regclass)")):
                print("Migration stopped: row-level security can hide existing program IDs.")
                return 1
            existing = connection.execute(select(programs.c.id, programs.c.notice_id)).all()
            candidates, skipped, conflicts = compare_existing(rows, existing)
            print(f"Already in DB: {len(skipped)}")
            for notice in skipped:
                print(f"  {notice}")
            print(f"DB identity conflicts: {len(conflicts)}")
            for conflict in conflicts:
                print(f"  {conflict}")
            print(f"Ready to insert: {len(candidates)}")
            if conflicts or (execute and any(
                "legacy ID collision" in error or "conflicting records" in error for error in errors
            )):
                return 1
            max_id = max([*legacy_ids, *(id_ for id_, _ in existing)], default=None)
            restart_sql = None
            if max_id is not None:
                try:
                    current_next, next_id, remaining, restart_sql = plan_identity(connection, max_id)
                except ValueError as error:
                    print(f"Identity preflight failed: {error}")
                    return 1
                print(f"Identity next ID: {current_next} now, {next_id} after migration")
                print(f"Automatic IDs available from planned next ID: {remaining}")
                if restart_sql:
                    print(f"Identity SQL for execute mode: {restart_sql}")
            if execute:
                if candidates:
                    statement = insert(programs).on_conflict_do_nothing(index_elements=["notice_id"])
                    connection.execute(statement, candidates)
                if restart_sql:
                    # RESTART rolls back with the insert. The table lock covers concurrent inserts.
                    connection.exec_driver_sql(restart_sql)
        print(f"Committed {len(candidates)} records." if execute else "Dry-run complete. No writes.")
        return 0
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="commit validated records")
    args = parser.parse_args()
    try:
        return run(args.execute)
    except (SQLAlchemyError, OSError, ValueError, KeyError, ImportError) as error:
        # Driver and URL exceptions can include connection credentials or parameters.
        print(f"Migration stopped ({type(error).__name__}). Check database access, schema and input.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
