from contextlib import redirect_stdout
from datetime import date, datetime, timezone
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import asyncio
import json
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from fastapi import FastAPI
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.programs_api import catalog_router, programs
from crawler_utils.storage import capture, decide
from run_crawlers import AlreadyRunning, execution_lock, next_slot, run_once
from scripts.migrate_programs import hash_id


async def call(app, url):
    request = urlsplit(url)
    events = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(event):
        events.append(event)

    await app({"type": "http", "method": "GET", "path": request.path,
               "root_path": "", "query_string": request.query.encode(), "headers": []}, receive, send)
    return events[0]["status"], json.loads(b"".join(event.get("body", b"") for event in events))


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        self.addCleanup(self.engine.dispose)
        legacy = hash_id("career_example")
        self.legacy = legacy
        with self.engine.begin() as db:
            db.exec_driver_sql("ATTACH DATABASE ':memory:' AS public")
            programs.create(db)
            for id_, title, status, category, categories, decision in (
                (legacy, "과학 멘토링", "OPEN", "MENTORING", ["SEMINAR"], "INCLUDE"),
                (2_039_465_455, "접수 일정 변경", "UNKNOWN", None, [], "UPDATE"),
            ):
                db.execute(programs.insert().values(id=id_, title=title, site="학교", link="https://example.org",
                           recruitment_status=status, activity_status="UNKNOWN", category=category,
                           categories=categories, evidence={"classification": {"decision": decision}, "internal": "marker"},
                           review_reasons=[], created_date=date(2026, 11, 30)))

        def session():
            with Session(self.engine) as db:
                yield db

        self.app = FastAPI()
        self.app.include_router(catalog_router(session))

    def get(self, suffix=""):
        return asyncio.run(call(self.app, "/api/v1/programs" + suffix))

    def test_list_detail_and_projection(self):
        status, page = self.get("?page=2&page_size=1")
        self.assertEqual((status, page["total"], len(page["items"])), (200, 2, 1))
        status, item = self.get(f"/{self.legacy}")
        self.assertEqual((status, item["id"], item["notice_kind"]), (200, self.legacy, "GENERAL"))
        self.assertIsNone(item["apply_end"])
        self.assertNotIn("evidence", item)
        self.assertNotIn("review_reasons", item)
        self.assertEqual(self.get("/999")[0], 404)

    def test_filters_paging_and_empty(self):
        for filters in ("?q=%EB%A9%98%ED%86%A0%EB%A7%81", "?category=SEMINAR", "?recruitment_status=OPEN"):
            self.assertEqual(self.get(filters)[1]["items"][0]["id"], self.legacy)
        self.assertEqual(self.get("?notice_kind=UPDATE")[1]["items"][0]["id"], 2_039_465_455)
        self.assertEqual(self.get("?q=%25")[1]["items"], [])
        self.assertEqual(self.get("?page=0")[0], 422)
        self.assertEqual(self.get("?category=BAD")[0], 422)

    def test_server_failure_is_not_empty_success(self):
        with self.engine.begin() as db:
            programs.drop(db)
        self.assertEqual(self.get()[0], 503)


class OperationTests(unittest.TestCase):
    def test_unknown_career_identity_held_even_with_duplicate_title(self):
        raw = {"notice_id": "career_old", "title": "공통 제목", "site": "학교", "link": "https://example.org"}
        before = decide(raw, None, [], legacy=True)["values"] | {"id": 777}
        changed = capture({**raw, "notice_id": "career_rotated"})
        self.assertEqual(decide(changed, None, [before])["action"], "HOLD")
        known = decide(capture(raw), before, [])
        self.assertIn(known["action"], {"UPDATE", "UNCHANGED"})
        self.assertNotIn("id", known["values"])

    def test_lock_and_seoul_clock(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "runner.lock"
            with execution_lock(path):
                with self.assertRaises(AlreadyRunning), execution_lock(path):
                    self.fail("A second runner took the lock")
            with execution_lock(path):
                pass
        now = datetime(2026, 11, 30, 14, 30, tzinfo=timezone.utc)
        self.assertEqual(next_slot(now).isoformat(), "2026-12-01T00:00:00+09:00")

    def test_sites_are_isolated_and_default_read_only(self):
        with patch("run_crawlers.run_storage", side_effect=[RuntimeError(), 0]) as storage, redirect_stdout(StringIO()):
            self.assertEqual(run_once(1), 1)
        self.assertEqual(storage.call_count, 2)
        self.assertTrue(all(call.args[1] is False for call in storage.call_args_list))
