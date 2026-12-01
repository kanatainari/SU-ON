import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup

from backend.programs_api import public_detail
from crawler_utils.classifier import classify_notice
from crawler_utils.date_parser import build_schedule, extract_schedule_text
from crawler_utils.info_extractor import Fact, annotate_information, extract_information, html_facts
from crawler_utils.ocr_parser import OCRError
from crawler_utils.storage import capture, decide
from run_crawlers import run_once


LINK = "https://www.suwon.ac.kr/view"


class ProgramQualityTests(unittest.TestCase):
    def test_spaced_price_and_cohort_capacity_are_kept_in_context(self):
        from crawler_utils.info_extractor import labelled_facts

        notice = "l 수 강 료 : 600,000원\n■ 모집인원 :\n- A클래스 10명\n- B클래스 12명\n최우수상 총 3팀"
        result = extract_information(labelled_facts(notice, "detail"), page_url=LINK)
        self.assertEqual(result["cost"], "600,000원")
        self.assertEqual(result["capacity"], "- A클래스 10명\n- B클래스 12명")

    def test_explicit_expansion_replaces_previous_capacity_in_same_scope(self):
        observation = Fact("capacity", "모집인원", "차시별 20명 차시별 30명 확대!", "detail", "labelled_text")
        record = extract_information([observation], page_url=LINK)
        self.assertEqual(record["capacity"], "차시별 30명")
        self.assertTrue(record["evidence"]["information"]["fields"]["capacity"][0]["revised"])

    def test_sql_plan_only_updates_approved_fields_and_checks_staleness(self):
        from scripts.audit_catalog_quality import FIELDS, plan_sql

        before = dict.fromkeys(FIELDS)
        row = {**before, "id": 42, "notice_id": "suwon_1",
               "updated_at": "2026-11-30T01:00:00+09:00", "last_crawled_at": None}
        result = {"id": 42, "plan": "UPDATE", "before": before,
                  "after": {**before, "target": "A'B", "apply_start": "2026-11-30", "title": "ignored"}}
        sql = plan_sql([row], [result])
        self.assertIn("id = 42 AND notice_id =", sql)
        self.assertIn("target IS NOT DISTINCT FROM NULL", sql)
        self.assertIn("updated_at IS NOT DISTINCT FROM TIMESTAMPTZ", sql)
        self.assertIn("apply_start = DATE '2026-11-30'", sql)
        self.assertIn("decode('412742', 'hex')", sql)
        self.assertNotIn("title =", sql)
        self.assertIn("IF NOT FOUND THEN RAISE EXCEPTION", sql)
        self.assertEqual(sql.count("UPDATE public.programs"), 1)

    def test_explicit_audience_keeps_preference_separate(self):
        facts = [Fact("target", "대상", "재학생, 졸업생", "detail_application", "labelled_text"),
                 Fact("target", "모집 대상", "본교 재학생 (참여자 우선 선발)", "detail", "labelled_text")]
        result = extract_information(facts, page_url=LINK)
        self.assertEqual(result["target"], "본교 재학생")
        self.assertEqual(result["preferred_qualifications"][0]["text"], "참여자 우선 선발")

    def test_title_year_keeps_same_year_recruitment_and_explicit_cross_year(self):
        title = "2026학년도 겨울 비교과 교육"
        text = ["신청기간 : 10/26(월) ~ 11/13(금)", "수업기간 : 12/28(월) ~ 27/01/15(금)"]
        schedule = build_schedule(extract_schedule_text(text), title=title)
        self.assertEqual(schedule["apply_start"], "2026-10-26")
        self.assertEqual(schedule["program_end"], "2027-01-15")

    def test_large_jpeg_decoder_reduces_before_processing(self):
        import io
        from PIL import Image
        from crawler_utils.ocr_parser import prepare_image

        data = io.BytesIO()
        Image.new("RGB", (1500, 15000), "white").save(data, format="JPEG")
        image, steps = prepare_image(data.getvalue())
        self.assertEqual(max(image.size), 5000)
        self.assertIn("jpeg_decoder_reduce", steps)

    def test_title_activity_is_not_recruitment_and_can_complement_real_range(self):
        title = "2026 겨울 과정 12월 28일(월) 개강"
        title_only = build_schedule([], title=title)
        self.assertEqual(title_only["program_start"], "2026-12-28")
        self.assertFalse(title_only["program_end"])
        self.assertFalse(title_only["apply_start"])
        text = ["수업일정 : 26년 12월 28일(월) ~ 27년 01월 14일(목)"]
        schedule = build_schedule(extract_schedule_text(text), title=title)
        self.assertEqual(schedule["program_end"], "2027-01-14")
        self.assertEqual(build_schedule([], title="과정 12월 28일 개강")["program_start"], "")

    def test_fee_benefit_provenance_and_preservation_of_explicit_total(self):
        facts = [
            Fact("cost", "수강료", "48만원 (장학금 지원 대상은 환급)", "detail", "labelled_text"),
            Fact("capacity", "", "기숙사비 지원 [선착순 20명]", "detail", "explicit_capacity_wording"),
            Fact("capacity", "모집 인원", "총 40명, 기숙사비 지원 20명", "detail", "labelled_text"),
        ]
        record = extract_information(facts, page_url=LINK)
        self.assertEqual(record["cost"], "48만원")
        self.assertEqual(record["benefits"][0]["text"], "장학금 지원 대상은 환급")
        self.assertEqual(record["capacity"], "총 40명")
        self.assertEqual(record["evidence"]["information"]["rejected_benefit_context"]["capacity"],
                         ["기숙사비 지원 [선착순 20명]"])

    def test_public_link_and_single_embedded_recruitment_image(self):
        root = BeautifulSoup('''<div>□ 신청방법 : <a href="www.example.org/courses">www.example.org/courses</a>
           <img src="/usr/upload/dext5editor/poster.jpeg"></div>''', "html.parser")
        record = extract_information(html_facts(root), page_url=LINK)
        self.assertEqual(record["application_url"], "https://www.example.org/courses")
        self.assertEqual(record["poster_url"], "https://www.suwon.ac.kr/usr/upload/dext5editor/poster.jpeg")

    def test_exact_bad_capacity_can_be_removed_but_older_total_is_preserved(self):
        raw = {"notice_id": "suwon_1", "title": "특강", "site": "통합공지", "link": LINK}
        prior = decide({**raw, "capacity": "기숙사비 지원 [선착순 20명]"}, None, [])["values"] | {"id": 42}
        annotate_information(raw, [Fact("capacity", "", prior["capacity"], "detail", "explicit_capacity_wording")])
        self.assertIsNone(decide(capture(raw), prior, [])["values"]["capacity"])
        self.assertEqual(decide(capture(raw), {**prior, "capacity": "총 40명"}, [])["values"]["capacity"], "총 40명")

    def test_repair_legacy_link_only_with_matching_original_anchor(self):
        bad = "https://www.suwon.ac.kr/www.example.org/courses"
        raw = {"notice_id": "suwon_1", "title": "특강", "site": "통합공지", "link": LINK, "application_url": bad}
        prior = decide(raw, None, [])["values"] | {"id": 42}
        annotate_information(raw, [Fact("application_url", "", "www.example.org/courses", "detail", "labelled_href")])
        values = decide(capture(raw), prior, [])["values"]
        self.assertEqual(values["application_url"], "https://www.example.org/courses")
        other = {**prior, "application_url": "https://third.example/real-entry"}
        self.assertEqual(decide(capture(raw), other, [])["values"]["application_url"], other["application_url"])

    def test_archive_notices_and_public_detail_projection(self):
        for title in ("동아리 활동보고서 작성 및 제출 안내", "공모전 수상작 안내"):
            self.assertEqual(classify_notice({"title": title, "link": LINK}).decision, "EXCLUDE")
        detail = public_detail({
            "requirements": [{"text": "재학생", "source": "secret log"}],
            "schedule_details": [{"kind": "education", "start": "2026-12-28", "raw": "internal"}],
            "attachments": [{"filename": "guide.pdf", "file_id": "private", "download_method": "POST", "url": LINK}],
        })
        self.assertEqual(detail["requirements"], ["재학생"])
        self.assertNotIn("raw", detail["schedule_details"][0].model_dump())
        self.assertEqual(detail["attachments"][0].model_dump(), {"filename": "guide.pdf", "url": None})

    def test_explicit_ocr_reaches_all_adapters(self):
        def collect(crawl, *_args, **_kwargs):
            crawl(None)
            return 0

        with (patch("run_crawlers.OCRBatch"),
              patch("run_crawlers.run_storage", side_effect=collect),
              patch("run_crawlers.crawler.crawl") as suwon,
              patch("crawler_dsml.crawl") as dsml,
              patch("run_crawlers.crawler_career.crawl") as career,
              patch("crawler_canvas.crawl") as canvas):
            self.assertEqual(run_once(1, ocr=True, canvas=True), 0)
            for adapter in (suwon, career, canvas):
                self.assertIs(adapter.call_args.kwargs["ocr_enabled"], True)
            dsml.assert_not_called()

    def test_selected_source_limits_crawling_and_status_refresh(self):
        def collect(crawl, *_args, **_kwargs):
            crawl(None)
            return 0

        with (patch("run_crawlers.OCRBatch"),
              patch("run_crawlers.run_storage", side_effect=collect),
              patch("run_crawlers.crawler.crawl") as suwon,
              patch("run_crawlers.crawler_career.crawl") as career,
              patch("crawler_canvas.crawl") as canvas,
              patch("crawler_utils.storage.engine_from_env") as engine,
              patch("crawler_utils.storage.reconcile_recruitment_states", return_value=0) as refresh):
            self.assertEqual(run_once(1, execute=True, sources=("career",)), 0)
            career.assert_called_once()
            suwon.assert_not_called()
            canvas.assert_not_called()
            refresh.assert_called_once_with(engine.return_value, sites=("취창업지원처",))

    def test_storage_does_not_start_when_requested_ocr_is_unavailable(self):
        with (patch("run_crawlers.OCRBatch") as batch,
              patch("run_crawlers.run_storage") as storage,
              self.assertLogs(level="ERROR")):
            batch.return_value.available.side_effect = OCRError("TESSERACT_UNAVAILABLE")
            self.assertEqual(run_once(1, execute=True, ocr=True), 1)
        storage.assert_not_called()
