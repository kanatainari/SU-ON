"""Regression checks for the scheduled catalog path, without network or paid AI."""
from dataclasses import asdict
import unittest
from unittest.mock import Mock, patch

from sqlalchemy import Column, Integer, MetaData, Table
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB

from crawler_support import run_storage
from crawler_utils.postgres_source_details import upsert
from crawler_utils.storage import capture, decide
from crawler_utils.normalizer import normalize_program


class ScheduledCatalogTests(unittest.TestCase):
    def test_incomplete_scheduled_source_withholds_partial_batch(self):
        def incomplete(collect):
            collect({"notice_id":"suwon_667_1"}, "", [])
            raise RuntimeError("collection incomplete")

        engine=Mock()
        with patch("crawler_utils.storage.engine_from_env",return_value=engine), patch(
            "crawler_utils.storage.persist",return_value=({},[]),
        ) as persist:
            self.assertEqual(run_storage(incomplete,execute=True,source_details=True),1)
        persist.assert_called_once_with(engine,[],source_details=True)

    def test_same_capture_is_unchanged_and_conflicting_career_url_holds(self):
        raw=capture({"notice_id":"career_current","title":"program","site":"취창업지원처",
                     "link":"https://career.suwon.ac.kr/community/Program/programView.aspx?pgdx=current",
                     "evidence":{"scheduled_capture_hash":"known"}})
        previous=asdict(normalize_program(raw).program)
        previous["last_crawled_at"]=None
        self.assertEqual(decide(raw,previous,[])["action"],"UNCHANGED")
        self.assertEqual(decide({**raw,"link":raw["link"].replace("current","unverified")},previous,[])["action"],"HOLD")

    def test_absent_canvas_counter_uses_sql_null_and_preserves_existing(self):
        table=Table("canvas_programs",MetaData(),Column("program_id",Integer,primary_key=True),
                    Column("application_counts",JSONB),schema="public")
        db=Mock()
        upsert(db,table,{"program_id":12,"application_counts":None},("program_id",))
        stmt=db.execute.call_args.args[0].compile(dialect=postgresql.dialect())
        self.assertIn("NULL",str(stmt))
        self.assertIn("coalesce",str(stmt))
        self.assertEqual(list(stmt.params.values()),[12])


if __name__=="__main__":
    unittest.main()
