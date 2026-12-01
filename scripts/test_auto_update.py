"""Offline incremental update and budget checks."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from crawler_utils.ai_parser import AIError, units
from crawler_utils.auto_update import AutoUpdate, revision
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

    def __init__(self):
        self.calls = 0
        self.fail = False

    def monthly_balance(self, response):
        return response

    def call(self, name, *, payload=None, throttle):
        if name=="credits":
            return {"used":0,"remaining":100}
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
        self.auto=AutoUpdate(self.gateway,self.folder/"billing.db",{"mock":True})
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
