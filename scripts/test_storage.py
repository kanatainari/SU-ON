"""Storage planning, PostgreSQL SQL generation and isolated transaction tests."""

from contextlib import contextmanager
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from tempfile import TemporaryDirectory
from pathlib import Path
from io import StringIO
import json
import unittest
from unittest.mock import MagicMock, Mock, patch

from sqlalchemy import Column, Identity, Integer, MetaData, Table, Text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

from crawler_utils.deduplicator import duplicate_candidates, update_candidate
from crawler_utils.config import DATE_FIELDS, JSON_FIELDS, LIST_FIELDS, TIME_FIELDS, TIMESTAMP_FIELDS
from crawler_utils.storage import COLUMNS, StorageError, capture, decide, engine_from_env, hash_content, persist, save_one
from crawler_support import run_storage
from scripts.migrate_programs import hash_id, load_records, prepare_rows


STAMP = datetime(2026, 11, 29, tzinfo=timezone.utc)
RAW = {"notice_id": "suwon_1", "title": "스터디", "site": "수원대", "link": "https://example.org/1",
       "location": "학교", "organizer": "학생처"}


def stored(raw=RAW):
    result = decide(capture(raw, now=STAMP), None, [])
    assert result["action"] == "INSERT", result
    return {**result["values"], "id": 777}


def observation(previous, changes=None, seconds=1):
    return decide(capture({**RAW, **(changes or {})}, now=STAMP + timedelta(seconds=seconds)), previous, [])


class StorageTests(unittest.TestCase):
    def test_crawled_activity_date_updates_only_recruitment_status(self):
        raw = {**RAW, "program_start": "2026-11-30", "program_end": "2026-12-03",
               "evidence": {"schedule": {"candidates": {"program": [
                   {"source": "detail", "start": "2026-11-30", "end": "2026-12-03"},
               ]}}}}
        initial = stored(raw)
        self.assertEqual(initial["recruitment_status"], "OPEN")
        self.assertIsNone(initial["apply_start"])
        self.assertIsNone(initial["apply_end"])
        report = decide(capture(raw, now=datetime(2026, 11, 30, 15, tzinfo=timezone.utc)), initial, [])
        self.assertEqual(report["values"]["recruitment_status"], "CLOSED")
        self.assertEqual(report["values"]["program_start"], date(2026, 11, 30))
        self.assertEqual(report["values"]["program_end"], date(2026, 12, 3))
        self.assertIsNone(report["values"]["apply_start"])
        self.assertIsNone(report["values"]["apply_end"])

    def test_insert_identity_and_repeat(self):
        initial = decide(capture(RAW, now=STAMP), None, [])
        self.assertNotIn("id", initial["values"])
        self.assertEqual(initial["values"]["verification_status"], "PENDING")
        self.assertEqual(observation(stored())["action"], "UNCHANGED")
        self.assertEqual(observation(stored(), seconds=0)["action"], "STALE")
        self.assertEqual(set(observation(stored())["values"]), {"last_crawled_at"})

    def test_value_fill_and_failure_preserve_existing(self):
        report = observation(stored(), {"location": None, "capacity": "20명"})
        self.assertEqual(report["values"]["location"], "학교")
        self.assertEqual(report["values"]["capacity"], "20명")
        self.assertNotIn("id", report["values"])

    def test_invalid_stored_url_can_be_corrected(self):
        initial = {**stored(), "poster_url": "https://example.org/old poster.png"}
        report = observation(initial, {"poster_url": "https://example.org/old%20poster.png"})
        self.assertEqual(report["values"]["poster_url"], "https://example.org/old%20poster.png")
        self.assertEqual(report["values"]["evidence"]["storage"]["field_updates"]["poster_url"]["reason"],
                         "INVALID_URL_REPLACED")

    def test_explicit_correction_and_conflicting_dates(self):
        initial = stored({**RAW, "apply_start": "2026-11-01", "apply_end": "2026-11-29"})
        changes = {"apply_start": "2026-11-01", "apply_end": "2026-12-01"}
        report = observation(initial, changes)
        self.assertEqual(report["values"]["apply_end"], date(2026, 11, 29))
        self.assertIn("apply_end", report["conflicts"])
        changes["evidence"] = {"schedule": {"revisions": {"apply": [
            {"source": "detail", "end": "2026-12-01", "raw": "모집기간 연장"}
        ]}}}
        corrected = observation(initial, changes)
        self.assertEqual(corrected["values"]["apply_end"], date(2026, 12, 1))
        self.assertEqual(corrected["values"]["evidence"]["storage"]["field_updates"]["apply_end"]["before"], "2026-11-29")

    def test_field_with_ocr_only_support_never_overwrites(self):
        report = observation(stored(), {"location": "강당", "evidence": {"information": {
            "fields": {"location": [{"value": "강당", "source": "ocr:1"}]}
        }}})
        self.assertEqual(report["values"]["location"], "학교")
        self.assertEqual(report["conflicts"]["location"]["reason"], "OCR_REVIEW")

    def test_state_only_change_keeps_content_hash(self):
        def state(code):
            return {**RAW, "recruitment_status": code, "evidence": {
                "schedule": {"recruitment_status": {"value": code}, "status_as_of": code}
            }}
        previous = stored(state("OPEN"))
        report = observation(previous, state("CLOSED"))
        self.assertTrue(report["state_changed"])
        self.assertEqual(report["values"]["content_hash"], previous["content_hash"])
        self.assertEqual(report["values"]["first_crawled_at"], STAMP)
        self.assertGreater(report["values"]["updated_at"], STAMP)

    def test_hash_input_and_observation_normalization(self):
        self.assertEqual(hash_content({"a": 1, "b": 2, "seconds": 3}),
                         hash_content({"b": 2, "a": 1, "seconds": 4}))
        previous = decide(capture(RAW, "본문 A", now=STAMP), None, [])["values"] | {"id": 777}
        report = decide(capture(RAW, "본문 B", now=STAMP + timedelta(seconds=1)), previous, [])
        self.assertNotEqual(previous["content_hash"], report["values"]["content_hash"])

    def test_duplicate_requires_matching_occurrence(self):
        row = {**RAW, "apply_start": date(2026, 11, 1), "apply_end": date(2026, 11, 29)}
        other = {**row, "notice_id": "career_a", "site": "career"}
        self.assertEqual(duplicate_candidates(row, [other])[0]["notice_id"], "career_a")
        self.assertEqual(duplicate_candidates(row, [{**other, "apply_end": date(2027, 11, 29)}]), [])
        self.assertEqual(duplicate_candidates(RAW, [{**RAW, "notice_id": "other"}]), [])

    def test_extension_and_additional_recruitment_require_explicit_link(self):
        original = stored()
        for label in ("모집기간 연장", "추가 모집"):
            change = {**RAW, "notice_id": "suwon_2", "title": f"스터디 ({label})",
                      "evidence": {"classification": {"decision": "UPDATE"}}}
            self.assertEqual(update_candidate(change, [original])["status"], "UNRESOLVED")
            change["evidence"]["original_notice_links"] = [original["link"]]
            candidate = update_candidate(change, [original])
            self.assertEqual(candidate["target_id"], 777)
            self.assertEqual(candidate["status"], "REVIEW")

    def test_missing_connection_and_legacy_id(self):
        with TemporaryDirectory() as tmp, self.assertRaisesRegex(StorageError, "DATABASE_URL_MISSING"):
            engine_from_env(Path(tmp) / ".env")
        rows, _, _, errors, _ = prepare_rows(list(load_records()))
        self.assertEqual((len(rows), errors), (67, []))
        self.assertTrue(all(hash_id(row["notice_id"]) == row["id"] for row in rows))

    def test_dry_run_and_batch_duplicates(self):
        engine = MagicMock()
        connection = engine.begin.return_value.__enter__.return_value
        connection.execute.return_value.mappings.return_value = []
        with patch("crawler_utils.storage.reflect_programs", return_value=Table(
                "programs", MetaData(), Column("id", Integer))):
            _, reports = persist(engine, [RAW, RAW])
        self.assertEqual([entry["action"] for entry in reports], ["INSERT"])
        connection.exec_driver_sql.assert_called_once_with("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        self.assertTrue(connection.execute.call_args.args[0].is_select)

    def test_sql_write_race_reloads_and_preserves_id(self):
        initial = stored()
        table = Table("programs", MetaData(), schema="public", *[
            Column(key, Integer if key == "id" else Text) for key in initial])
        connection = Mock()
        connection.execute.return_value.mappings.return_value.one_or_none.return_value = None
        connection.execute.return_value.mappings.return_value.one.return_value = initial
        connection.scalar.return_value = None
        report = save_one(connection, table, capture({**RAW, "capacity": "20명"},
                                                     now=STAMP + timedelta(seconds=1)), [])
        statement = connection.scalar.call_args.args[0]
        sql = str(statement.compile(dialect=postgresql.dialect()))
        self.assertIn("ON CONFLICT (notice_id) DO NOTHING", sql)
        self.assertIn("RETURNING public.programs.id", sql)
        self.assertIn("FOR UPDATE", str(connection.execute.call_args_list[0].args[0]))
        self.assertNotIn("id", report["values"])
        self.assertEqual(report["values"]["capacity"], "20명")

    def test_postgres_native_bind_types_and_identity_insert(self):
        pg = postgresql
        table = Table("programs", MetaData(), Column("id", pg.INTEGER, Identity(), primary_key=True), *[
            Column(name, pg.DATE if name in DATE_FIELDS else pg.TIME if name in TIME_FIELDS
                   else pg.TIMESTAMP(timezone=True) if name in TIMESTAMP_FIELDS
                   else pg.ARRAY(pg.TEXT) if name in LIST_FIELDS else pg.JSONB if name in (*JSON_FIELDS, "evidence")
                   else pg.TEXT) for name in COLUMNS if name != "id"], schema="public")
        connection = Mock()
        connection.execute.return_value.mappings.return_value.one_or_none.return_value = None
        connection.scalar.return_value = 900
        save_one(connection, table, capture({**RAW, "apply_start": "2026-11-29",
                                             "apply_start_time": "09:00", "categories": ["SEMINAR"]}, now=STAMP), [])
        compiled = connection.scalar.call_args.args[0].compile(dialect=pg.dialect())
        self.assertNotIn("id", compiled.params)
        self.assertIsInstance(compiled.binds["evidence"].type, pg.JSONB)
        self.assertIsInstance(compiled.binds["categories"].type, pg.ARRAY)
        self.assertIsInstance(compiled.binds["apply_start"].type, pg.DATE)
        self.assertIsInstance(compiled.binds["apply_start_time"].type, pg.TIME)
        self.assertTrue(compiled.binds["last_crawled_at"].type.timezone)

    def test_failed_transaction_rolls_back_and_next_notice_continues(self):
        read = Mock()
        read.execute.return_value.mappings.return_value = []
        engine = Mock()
        outcomes = []

        @contextmanager
        def transaction():
            try:
                yield read
            except IntegrityError:
                outcomes.append("rollback")
                raise
            else:
                outcomes.append("commit")

        engine.begin.side_effect = transaction
        with (patch("crawler_utils.storage.reflect_programs", return_value=Table(
                 "programs", MetaData(), Column("id", Integer))),
              patch("crawler_utils.storage.save_one", side_effect=[IntegrityError(None, None, None), {"action": "INSERT"}])):
            _, reports = persist(engine, [RAW, {**RAW, "notice_id": "suwon_2"}], execute=True)
        self.assertEqual([entry["action"] for entry in reports], ["FAILED", "INSERT"])
        self.assertEqual(outcomes, ["commit", "rollback", "commit"])

    def test_partial_crawl_flushes_only_successes(self):
        def crawl(collect):
            collect(RAW, "본문", ())
            raise RuntimeError("later page failed")

        with (patch("crawler_utils.storage.engine_from_env"),
              patch("crawler_utils.storage.persist", return_value=({}, [])) as save):
            self.assertEqual(run_storage(crawl), 1)
        records = save.call_args.args[1]
        self.assertEqual([row["notice_id"] for row in records], [RAW["notice_id"]])
        self.assertFalse(save.call_args.kwargs["execute"])

    def test_live_summary_reports_exclusion_and_redacts_unselected_detail_fields(self):
        def crawl(collect):
            collect(RAW, "본문", ())
            collect({**RAW, "notice_id": "excluded", "evidence": {
                "classification": {"decision": "EXCLUDE"}}}, "본문", ())

        report = {"notice_id": RAW["notice_id"], "action": "UPDATE", "fields": ["capacity", "contact"],
                  "values": {"capacity": "30명", "contact": "internal"}, "conflicts": {}}
        output = StringIO()
        with (patch("crawler_utils.storage.engine_from_env"),
              patch("crawler_utils.storage.persist", return_value=({RAW["notice_id"]: {"capacity": "20명"}}, [report])) as save,
              redirect_stdout(output)):
            self.assertEqual(run_storage(crawl, details=True), 0)
        summary, row = map(json.loads, output.getvalue().splitlines())
        self.assertEqual(summary["decisions"]["EXCLUDE"], 1)
        self.assertEqual(len(save.call_args.args[1]), 1)
        self.assertEqual(row["changes"], {"capacity": {"before": "20명", "after": "30명"}})


if __name__ == "__main__":
    unittest.main()
