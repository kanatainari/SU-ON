"""Apply and roll back the reviewed SQL only in a disposable loopback fixture."""

from datetime import date, datetime, timedelta, time
from pathlib import Path
import re
import sys

from sqlalchemy import Column, Identity, MetaData, Table, Text, UniqueConstraint, create_engine, select, text, update
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.exc import DBAPIError

from crawler_utils.config import DATE_FIELDS, JSON_FIELDS, LIST_FIELDS, REQUIRED_FIELDS, TIME_FIELDS, TIMESTAMP_FIELDS
from crawler_utils.date_parser import seoul_now
from crawler_utils.recruitment import current_recruitment
from crawler_utils.storage import COLUMNS, capture, decide, reconcile_recruitment_states
from scripts.audit_catalog_quality import read


def verify(engine, baseline, sql):
    table = Table("programs", MetaData(), Column("id", pg.INTEGER, Identity(), primary_key=True), *[
        Column(key, pg.DATE if key in DATE_FIELDS else pg.TIME if key in TIME_FIELDS
               else pg.TIMESTAMP(timezone=True) if key in TIMESTAMP_FIELDS
               else pg.ARRAY(pg.TEXT) if key in LIST_FIELDS else pg.JSONB if key in (*JSON_FIELDS, "evidence")
               else Text, nullable=key not in REQUIRED_FIELDS)
        for key in COLUMNS if key != "id"
    ], UniqueConstraint("notice_id"), schema="public")
    rows = []
    for row in baseline:
        rows.append({key: (date if key in DATE_FIELDS else time if key in TIME_FIELDS else datetime).fromisoformat(value)
                     if value is not None and key in (*DATE_FIELDS, *TIME_FIELDS, *TIMESTAMP_FIELDS)
                     else value for key, value in row.items()})
    ids = [int(value) for value in re.findall(r"WHERE id = (\d+)", sql)]
    assert len(ids) == len(set(ids)) == 60
    assert set(ids) <= {row["id"] for row in rows}
    with engine.begin() as conn:
        assert conn.scalar(text("SELECT current_database()")) == "suon_quality_test"
        assert conn.scalar(text("SELECT to_regclass('public.programs')")) is None
        table.create(conn)
        conn.exec_driver_sql("ALTER TABLE public.programs ENABLE ROW LEVEL SECURITY")
        conn.execute(table.insert(), rows)
        conn.exec_driver_sql("CREATE TABLE fixture_user_records(program_id integer PRIMARY KEY REFERENCES public.programs(id), note text)")
        conn.execute(text("INSERT INTO fixture_user_records VALUES (:id, 'existing')"), {"id": ids[0]})
        conn.execute(update(table).where(table.c.id == ids[-1]).values(updated_at=seoul_now()))

    def snapshot(conn):
        return [dict(row) for row in conn.execute(select(table).order_by(table.c.id)).mappings()]

    with engine.connect() as conn:
        before_stale = snapshot(conn)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(sql)
    except DBAPIError as error:
        assert f"stale for ID {ids[-1]}" in str(error.orig)
    else:
        raise AssertionError("Expected a rollback")
    with engine.begin() as conn:
        assert snapshot(conn) == before_stale
        original = next(row for row in rows if row["id"] == ids[-1])
        conn.execute(update(table).where(table.c.id == ids[-1]).values(updated_at=original["updated_at"]))
        conn.exec_driver_sql(sql)
        saved = snapshot(conn)
        assert [(r["id"], r["notice_id"]) for r in saved] == sorted((r["id"], r["notice_id"]) for r in rows)
        assert conn.execute(text("SELECT program_id,note FROM fixture_user_records")).one() == (ids[0], "existing")
    assert sum(bool(row["evidence"].get("quality_audit")) for row in saved) == 33
    for row in saved:
        checked = row["evidence"].get("quality_audit", {})
        if "capacity" in checked:
            raw = {"notice_id": row["notice_id"], "site": row["site"], "title": row["title"], "link": row["link"],
                   "capacity": "999명", "evidence": {"information": {"fields": {"capacity": [
                       {"value": "999명", "revised": True, "source": "detail"}]}}}}
            result = decide(capture(raw, now=seoul_now() + timedelta(seconds=1)), row, [])
            if result["action"] == "INVALID" and result.get("issues") == ["poster_url:INVALID_URL"]:
                assert "values" not in result
                result = decide(capture(raw, now=seoul_now() + timedelta(seconds=1)),
                                {**row, "poster_url": None}, [])
            assert result["action"] != "INVALID", result.get("issues")
            assert result.get("values", {}).get("capacity", row["capacity"]) == row["capacity"]
            assert result["conflicts"]["capacity"]["reason"] == "AUDITED_VALUE_RETAINED"
    now = seoul_now()
    reconcile_recruitment_states(engine, now=now)
    with engine.connect() as conn:
        final = snapshot(conn)
        assert all(current_recruitment(row, now)[0] == row["recruitment_status"] for row in final)
        assert conn.execute(text("SELECT program_id,note FROM fixture_user_records")).one() == (ids[0], "existing")
    print("PostgreSQL: 60 guarded updates, last-row failure rolled back earlier updates, IDs/user records retained, audited capacity and clock refresh verified")


if __name__ == "__main__":
    engine = create_engine("postgresql://postgres@127.0.0.1:55439/suon_quality_test", hide_parameters=True)
    try:
        verify(engine, read(Path(sys.argv[1])), Path(sys.argv[2]).read_text(encoding="utf-8"))
    finally:
        engine.dispose()
