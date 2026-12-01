"""Exercise storage SQL against a disposable localhost PostgreSQL database."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier

from sqlalchemy import Column, Identity, MetaData, Table, UniqueConstraint, create_engine, event, select, text
from sqlalchemy.dialects import postgresql as pg

from crawler_utils.config import DATE_FIELDS, JSON_FIELDS, LIST_FIELDS, REQUIRED_FIELDS, TIME_FIELDS, TIMESTAMP_FIELDS
from crawler_utils.storage import COLUMNS, capture, persist, save_one


def main():
    engine = create_engine("postgresql://postgres@127.0.0.1:55439/suon_storage_test",
                           hide_parameters=True, connect_args={"connect_timeout": 5})
    try:
        verify(engine)
    finally:
        engine.dispose()


def verify(engine):
    first_id = 2_039_465_455
    table = Table("programs", MetaData(), Column("id", pg.INTEGER, Identity(start=first_id), primary_key=True),
                  *[
        Column(key, pg.DATE if key in DATE_FIELDS else pg.TIME if key in TIME_FIELDS
               else pg.TIMESTAMP(timezone=True) if key in TIMESTAMP_FIELDS
               else pg.ARRAY(pg.TEXT) if key in LIST_FIELDS
               else pg.JSONB if key in (*JSON_FIELDS, "evidence") else pg.TEXT,
               nullable=key not in REQUIRED_FIELDS)
        for key in COLUMNS if key != "id"
    ], UniqueConstraint("notice_id"), schema="public")
    with engine.begin() as connection:
        if connection.scalar(text("SELECT to_regclass('public.programs')")) is not None:
            raise RuntimeError("Expected an empty disposable database")
        table.create(connection)
        connection.exec_driver_sql("ALTER TABLE public.programs ENABLE ROW LEVEL SECURITY")

    now = datetime.now(timezone.utc)
    base = {"notice_id": "local_concurrent_1", "title": "Storage integration", "site": "fixture",
            "link": "https://example.org/test", "apply_start": "2026-11-29",
            "apply_start_time": "09:00", "categories": ["SEMINAR"], "attachments": []}
    gate = Barrier(2, timeout=10)

    def overlap(_connection, _cursor, statement, _parameters, _context, _executemany):
        if statement.startswith("INSERT INTO public.programs"):
            gate.wait()

    def store(offset):
        with engine.begin() as connection:
            return save_one(connection, table, capture(base, now=now + timedelta(seconds=offset)), [])

    event.listen(engine, "before_cursor_execute", overlap)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            reports = list(pool.map(store, (1, 2)))
    finally:
        event.remove(engine, "before_cursor_execute", overlap)
    assert sum(item["action"] == "INSERT" for item in reports) == 1, reports
    with engine.begin() as connection:
        initial = connection.execute(select(table)).mappings().one()
        assert initial["id"] >= first_id and initial["categories"] == ["SEMINAR"], initial["id"]
        assert initial["last_crawled_at"] == now + timedelta(seconds=2)
    assert store(1)["action"] == "STALE"
    with engine.connect() as connection, connection.begin() as transaction:
        report = save_one(connection, table, capture({**base, "notice_id": "rollback_1"}, now=now), [])
        assert report["action"] == "INSERT"
        transaction.rollback()
    existing, reports = persist(engine, [capture(base, now=now + timedelta(seconds=3))])
    assert list(existing) == [base["notice_id"]] and reports[0]["action"] == "UNCHANGED"
    _, reports = persist(engine, [capture({**base, "location": "Lab"}, now=now + timedelta(seconds=3))],
                         execute=True)
    assert reports[0]["action"] == "UPDATE"
    with engine.begin() as connection:
        current = connection.execute(select(table)).mappings().one()
        assert current["id"] == initial["id"] and current["location"] == "Lab"
    print("PostgreSQL 16: concurrent insert, identity, stale update, rollback, read-only plan, and update passed")


if __name__ == "__main__":
    main()
