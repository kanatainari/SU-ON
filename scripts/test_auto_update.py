"""Offline incremental update and budget checks."""

import json
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from crawler_utils.ai_parser import AIError, enrich_notice, units
from crawler_utils.ai_holds import BILLING_REVIEW_HOLD, HELD_NOTICES
from crawler_utils.auto_update import AutoUpdate, BazeAccount, configured_auto_update, revision
from crawler_utils.date_parser import SEOUL
from crawler_utils.ocr_parser import OCRReader
from crawler_support import run_storage
from scripts.test_ocr_parser import basic_image, mock_engine, recognized


BODY = "모집 인원: 10명"


def record(notice="suwon_1", *, status="OPEN", url="https://example.org/old.png", image="image-a"):
    return {"notice_id":notice,"title":"학교 프로그램","site":"통합공지","link":"https://www.suwon.ac.kr/view",
            "recruitment_status":status,"evidence":{"classification":{"decision":"INCLUDE"},
                "ocr":{"images":[{"url":url,"hash":image,"status":"PARSED"}]}}}


class Gateway:
    api_key = "offline"

    def __init__(self, remaining=100):
        self.calls = 0
        self.fail = False
        self.remaining = remaining
        self.error = {}
        self.routes = []

    def monthly_balance(self, response):
        return response

    def call(self, name, *, payload=None, throttle):
        self.routes.append(name)
        if name in self.error:
            raise AIError(self.error[name])
        if name=="credits":
            return {"used":0,"remaining":self.remaining}
        if name=="models":
            return {"data":[]}
        self.calls += 1
        if self.fail:
            raise AIError("READ_TIMEOUT")
        fields=json.loads(payload["messages"][1]["content"])["fields"]
        result={field:{"value":None,"quote":None,"source":None,"confirmed":False,
                       "conflicts":[],"reason":"INSUFFICIENT"} for field in fields}
        if "capacity" in result:
            result["capacity"]={"value":"10명","quote":BODY,"source":fields["capacity"][0],
                                "confirmed":True,"conflicts":[],"reason":None}
        return {"billing":{"deducted_credit":4},
                "choices":[{"finish_reason":"stop","message":{"content":json.dumps(result)}}]}


class AutoUpdateTests(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder=Path(folder.name)
        self.gateway=Gateway()
        self.clock = lambda: datetime(2026, 12, 3, 12, tzinfo=SEOUL).timestamp()
        self.auto=AutoUpdate(self.gateway,self.folder/"billing.db",{"mock":True},clock=self.clock)
        estimate=patch("crawler_utils.auto_update.trial_estimate",return_value=(units(4),{}))
        estimate.start()
        self.addCleanup(estimate.stop)

    def previous(self):
        old=record()
        self.auto.enrich(old,dict(old),BODY)
        return old

    def test_unchanged_tags_whitespace_and_url_make_no_call(self):
        self.auto.enrich(record(url="https://example.org/new.png"),self.previous(),"<p>모집 인원: 10명</p>")
        self.assertEqual(self.gateway.calls,0)

    def test_new_notice_calls_once(self):
        new=record()
        self.auto.enrich(new,None,BODY)
        self.assertEqual(self.gateway.calls,1)
        self.assertEqual(new["evidence"]["auto_update"]["status"],"ANALYZED")
        self.assertEqual(new["capacity"],"10명")

    def test_billing_holds_survive_new_content_without_opening_the_ledger(self):
        with patch.dict("os.environ", {"SUON_AI_RELEASE_HOLDS": ""}):
            for program_id, notice_id in HELD_NOTICES.items():
                with self.subTest(program_id=program_id):
                    previous = record(notice_id)
                    previous["evidence"]["auto_update"] = {"status": "ANALYZED", "source": revision(previous, BODY)}
                    changed = record(notice_id, image="changed")
                    self.auto.enrich(changed, previous, "모집 인원: 20명")
                    self.assertEqual(changed["evidence"]["auto_update"]["status"], "HELD")
                    self.assertEqual(changed["evidence"]["auto_update"]["reason"], BILLING_REVIEW_HOLD)
                    again = record(notice_id, image="second-change")
                    self.auto.enrich(again, changed, "모집 인원: 30명")
                    self.assertEqual(again["evidence"]["auto_update"]["prior_status"], "ANALYZED")
                    self.assertEqual(again["evidence"]["auto_update"]["source"], revision(previous, BODY))
            self.assertEqual(self.gateway.routes, [])
            self.assertFalse((self.folder/"billing.db").exists())

    def test_release_is_individual_and_preserves_unchanged_analysis(self):
        released = record(HELD_NOTICES["1592539592"])
        previous = record(released["notice_id"])
        previous["evidence"]["auto_update"] = {"status": "ANALYZED", "source": revision(previous, BODY)}
        with patch.dict("os.environ", {"SUON_AI_RELEASE_HOLDS": ""}):
            self.auto.enrich(released, previous, BODY)
        with patch.dict("os.environ", {"SUON_AI_RELEASE_HOLDS": "1592539592,invalid"}):
            unchanged = record(released["notice_id"])
            self.auto.enrich(unchanged, released, BODY)
            self.assertEqual(unchanged["evidence"]["auto_update"]["status"], "ANALYZED")
            self.assertEqual(self.gateway.routes, [])
            changed = record(released["notice_id"], image="new-poster")
            self.auto.enrich(changed, released, BODY)
            held = record(HELD_NOTICES["2039465463"])
            self.auto.enrich(held, None, BODY)
            self.assertEqual(held["evidence"]["auto_update"]["status"], "HELD")
            self.assertEqual(self.gateway.calls, 1)

    def test_legacy_crawler_respects_hold_by_catalog_id(self):
        held = record()
        held["id"] = 562547434
        with patch.dict("os.environ", {"SUON_AI_RELEASE_HOLDS": ""}), patch(
            "crawler_utils.ai_parser.configured_enricher"
        ) as configure:
            enrich_notice(held, "INCLUDE", body=BODY)
        configure.assert_not_called()
        self.assertIn(f"AI_{BILLING_REVIEW_HOLD}", held["review_reasons"])

    def test_existing_notice_body_or_poster_change_calls_once(self):
        previous=self.previous()
        changed=record(image="image-b")
        self.auto.enrich(changed,previous,BODY)
        self.assertEqual(self.gateway.calls,1)
        self.assertNotEqual(revision(previous,BODY),revision(previous,"모집 인원: 11명"))

    def test_only_recruitment_status_changes_without_ai(self):
        self.auto.enrich(record(status="CLOSED"),self.previous(),BODY)
        self.assertEqual(self.gateway.calls,0)

    def test_repeated_observation_uses_cache_or_persisted_revision(self):
        new=record()
        self.auto.enrich(new,None,BODY)
        restarted=AutoUpdate(self.gateway,self.folder/"billing.db",{"mock":True})
        restarted.enrich(record(),new,BODY)
        restarted.enrich(record(),None,BODY)
        self.assertEqual(self.gateway.calls,1)

    def test_budget_exhaustion_leaves_new_notice_pending(self):
        self.auto.limit=units(4)
        self.auto.enrich(record(),None,BODY)
        pending=record("suwon_2")
        self.auto.enrich(pending,None,BODY)
        self.assertEqual(self.gateway.calls,1)
        self.assertEqual(pending["evidence"]["auto_update"]["status"],"PENDING")

    def pool(self, *clients, daily_limit=50, account_limits=None, require_existing=False):
        limits = account_limits or [50] * len(clients)
        accounts = [BazeAccount(client, f"account-{index}", {"mock": True}, units(limit))
                    for index, (client, limit) in enumerate(zip(clients, limits))]
        return AutoUpdate(None, self.folder/"billing.db", {}, accounts=accounts,
                          daily_limit=daily_limit, clock=self.clock, require_existing_ledger=require_existing)

    def test_primary_account_is_used_without_touching_next_key(self):
        first, second = Gateway(), Gateway()
        self.pool(first, second).enrich(record(), None, BODY)
        self.assertEqual(first.calls, 1)
        self.assertEqual(second.routes, [])

    def test_fallback_only_after_verified_low_balance(self):
        first, second = Gateway(remaining=3), Gateway()
        self.pool(first, second).enrich(record(), None, BODY)
        self.assertEqual(first.routes, ["models", "credits"])
        self.assertEqual(second.calls, 1)
        with closing(sqlite3.connect(self.folder/"billing.db")) as db:
            self.assertEqual(db.execute("SELECT account_id FROM auto_billing").fetchone(), ("account-1",))
            self.assertEqual(db.execute("SELECT remaining FROM auto_account_balance ORDER BY account_id").fetchall(),
                             [(units(3),), (units(100),)])

    def test_all_balances_exhausted_remain_pending_until_funded(self):
        first, second = Gateway(remaining=1), Gateway(remaining=2)
        auto = self.pool(first, second)
        previous = record()
        auto.enrich(previous, None, BODY)
        self.assertEqual(previous["evidence"]["auto_update"]["reason"], "CREDIT_INSUFFICIENT")
        self.assertEqual(previous["evidence"]["auto_update"]["status"], "PENDING")
        self.assertEqual(first.calls + second.calls, 0)
        second.remaining = 10
        current = record()
        auto.enrich(current, previous, BODY)
        self.assertEqual(current["evidence"]["auto_update"]["status"], "ANALYZED")
        self.assertEqual(second.calls, 1)

    def test_auth_permission_and_rate_errors_never_rotate_keys(self):
        for code in ("AUTH", "PERMISSION", "RATE"):
            with self.subTest(code=code):
                first, second = Gateway(), Gateway()
                first.error["credits"] = code
                auto = self.pool(first, second)
                row = record()
                auto.enrich(row, None, BODY)
                auto.enrich(record("suwon_2"), None, BODY)
                self.assertEqual(row["evidence"]["auto_update"]["reason"], code)
                self.assertEqual(first.routes, ["models", "credits"])
                self.assertEqual(second.routes, [])

    def test_uncertain_completion_blocks_fallback_and_restarts(self):
        first, second = Gateway(), Gateway()
        first.fail = True
        self.pool(first, second).enrich(record(), None, BODY)
        restarted = self.pool(second, first)
        restarted.enrich(record(), None, BODY)
        restarted.enrich(record("suwon_2"), None, BODY)
        self.assertEqual(first.calls, 1)
        self.assertEqual(second.routes, [])

    def test_account_limit_and_project_limit_are_independent(self):
        first, second = Gateway(), Gateway()
        auto = self.pool(first, second, daily_limit=8, account_limits=[4, 8])
        auto.enrich(record(), None, BODY)
        auto.enrich(record("suwon_2"), None, BODY)
        third = record("suwon_3")
        self.pool(first, second, daily_limit=8, account_limits=[4, 8]).enrich(third, None, BODY)
        self.assertEqual((first.calls, second.calls), (1, 1))
        self.assertEqual(third["evidence"]["auto_update"]["reason"], "DAILY_LIMIT")

    def test_runner_refuses_missing_history_and_reuses_restored_ledger(self):
        first = Gateway()
        row = record()
        self.pool(first, require_existing=True).enrich(row, None, BODY)
        self.assertEqual(row["evidence"]["auto_update"]["reason"], "PERSISTENT_LEDGER_REQUIRED")
        self.assertEqual(first.routes, [])
        self.pool(first).enrich(record(), None, BODY)
        self.pool(first, require_existing=True).enrich(record(), None, BODY)
        self.assertEqual(first.calls, 1)

    def test_existing_single_key_ledger_counts_towards_new_limits(self):
        with closing(sqlite3.connect(self.folder/"billing.db")) as db, db:
            db.execute("""CREATE TABLE auto_billing
                       (revision TEXT PRIMARY KEY, day TEXT, reason TEXT, reserve INTEGER, actual INTEGER, status TEXT)""")
            db.execute("INSERT INTO auto_billing VALUES (?,?,?,?,?,?)",
                       ("legacy", "2026-12-03", "NEW", units(4), units(4), "VALIDATED"))
        first, second = Gateway(), Gateway()
        row = record()
        self.pool(first, second, daily_limit=8, account_limits=[4, 4]).enrich(row, None, BODY)
        self.assertEqual(row["evidence"]["auto_update"]["reason"], "ACCOUNT_DAILY_LIMIT")
        self.assertEqual(first.routes + second.routes, [])

    def test_numbered_key_order_deduplication_and_legacy_configuration(self):
        values = {"BAZE_API_KEY_10": "test-ten", "BAZE_API_KEY_2": "test-two",
                  "BAZE_API_KEY_3": "test-two", "BAZE_API_KEY": "test-legacy",
                  "SUON_AI_LEDGER": str(self.folder/"billing.db"),
                  "BAZE_ACCOUNT_ID_2": "shared", "BAZE_ACCOUNT_DAILY_CREDITS_2": "7"}
        with patch.dict("os.environ", values, clear=True), patch("dotenv.dotenv_values", return_value={}):
            auto = configured_auto_update({"mock": True}, daily_limit=12)
        self.assertEqual([a.client.api_key for a in auto.accounts], ["test-two", "test-ten", "test-legacy"])
        self.assertEqual(auto.accounts[0].daily_limit, units(7))
        self.assertNotIn("test-two", auto.accounts[0].identity)
        with patch.dict("os.environ", {"BAZE_API_KEY": "test-legacy", "SUON_AI_LEDGER": values["SUON_AI_LEDGER"]},
                        clear=True), patch(
            "dotenv.dotenv_values", return_value={}
        ):
            legacy = configured_auto_update({"mock": True}, daily_limit=12)
        self.assertEqual([a.client.api_key for a in legacy.accounts], ["test-legacy"])

    def test_failed_attempt_is_not_retried_and_blocks_unknown_spend(self):
        self.gateway.fail=True
        self.auto.enrich(record(),None,BODY)
        self.auto.enrich(record(),None,BODY)
        self.auto.enrich(record("suwon_2"),None,BODY)
        self.assertEqual(self.gateway.calls,1)

    def test_unchanged_poster_does_not_run_ocr_after_restart(self):
        first=OCRReader(engine=mock_engine([recognized("모집 인원: 10명")]))
        first.disk_path=self.folder/"ocr.db"
        data=basic_image()
        first.read(data)
        second=OCRReader(engine=mock_engine([]))
        second.disk_path=first.disk_path
        self.assertTrue(second.read(data)["cache_hit"])
        second.engine.recognize.assert_not_called()

    def test_storage_pipeline_enriches_only_after_hold_check(self):
        held=record("career_unconfirmed")
        new=record()
        engine=Mock()
        plan=[{"notice_id":held["notice_id"],"action":"HOLD"},{"notice_id":new["notice_id"],"action":"INSERT"}]
        def crawl(collect):
            collect(held,BODY,[])
            collect(new,BODY,[])
        def persist(_engine, records, **kwargs):
            if kwargs.get("execute"):
                self.assertEqual(records[1]["capacity"],"10명")
                self.assertNotIn("auto_update",records[0]["evidence"])
            return {},plan if records else []
        with (patch("crawler_utils.storage.engine_from_env",return_value=engine),
              patch("crawler_utils.storage.persist",side_effect=persist)):
            self.assertEqual(run_storage(crawl,True,automation=self.auto),0)
        self.assertEqual(self.gateway.calls,1)

    def test_billing_hold_keeps_notice_in_normal_storage_pipeline(self):
        notice_id = HELD_NOTICES["2039465463"]
        row = record(notice_id)
        row["capacity"] = "10명"

        def crawl(collect):
            collect(row, BODY, [])

        def persist(_engine, records, **options):
            if not records:
                return {}, []
            self.assertEqual(len(records), 1)
            if options.get("execute"):
                self.assertEqual(records[0]["capacity"], "10명")
                self.assertEqual(records[0]["evidence"]["auto_update"]["status"], "HELD")
            return {}, [{"notice_id": notice_id, "action": "INSERT"}]

        with patch.dict("os.environ", {"SUON_AI_RELEASE_HOLDS": ""}), patch(
            "crawler_utils.storage.engine_from_env", return_value=Mock()
        ), patch("crawler_utils.storage.persist", side_effect=persist):
            self.assertEqual(run_storage(crawl, True, automation=self.auto), 0)
        self.assertEqual(self.gateway.routes, [])
