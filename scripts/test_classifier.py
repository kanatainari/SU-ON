from contextlib import ExitStack
from datetime import date
import json
import unittest

from crawler_utils.classifier import annotate_notice, classify_notice, skip_detail_for_title
from crawler_utils.config import CATEGORY_LABELS
from crawler_utils.normalizer import normalize_program
from scripts import test_crawlers as fixtures
from scripts.evaluate_classification import evaluate


AS_OF = date(2026, 11, 29)
NOTICE = {
    "notice_id": "suwon_1_42",
    "site": "수원대 통합공지",
    "link": "https://www.suwon.ac.kr/",
    "created_at": "2026-11-01",
    "target": "전국 대학생",
}


def classify(title, **fields):
    return classify_notice(dict(NOTICE, title=title, **fields), as_of=AS_OF)


class ClassifierTests(unittest.TestCase):
    def test_all_13_categories(self):
        examples = {
            "COMPETITION": "대학생 글쓰기 공모전 참가자 모집",
            "HACKATHON": "데이터 해커톤 참가자 모집",
            "TRAINING": "국내외 연수 참가자 모집",
            "GLOBAL_EXCHANGE": "교환학생 참가자 모집",
            "CAREER_EDUCATION": "전산회계 실무교육 신청 안내",
            "CERTIFICATION": "컴퓨터 자격증 취득 과정 신청 안내",
            "INTERNSHIP": "인턴십 참가자 모집",
            "MENTORING": "현직자 멘토링 참여자 모집",
            "STUDENT_ACTIVITY": "학생 서포터즈 모집",
            "VOLUNTEERING": "지역사회 봉사활동 참가자 모집",
            "STARTUP": "창업 지원 프로그램 참여자 모집",
            "SEMINAR": "취업 특강 신청 안내",
            "SCHOLARSHIP": "생활비 장학금 신청 안내",
        }
        self.assertEqual(set(examples), set(CATEGORY_LABELS))
        for code, title in examples.items():
            with self.subTest(code=code):
                result = classify(title)
                self.assertEqual(result.decision, "INCLUDE")
                self.assertEqual(result.categories, (code,))
                self.assertEqual(result.category, code)
                self.assertIn(code, result.evidence["categories"])

    def test_multi_category_uses_purpose_and_avoids_topic_tags(self):
        both = classify(
            "직무교육 및 현직자 멘토링 참가자 모집",
            program_type="직무교육",
            activity_content="실무 훈련 과정 및 소그룹 멘토링",
        )
        self.assertEqual(both.category, "CAREER_EDUCATION")
        self.assertEqual(set(both.categories), {"CAREER_EDUCATION", "MENTORING"})
        self.assertEqual(classify("사회봉사활동 수기 공모전 참가자 모집").categories, ("COMPETITION",))
        self.assertEqual(classify("해커톤 경진대회 참가자 모집").categories, ("HACKATHON",))
        self.assertEqual(classify("ICT동아리 연합 취업 특강 신청 안내").categories, ("SEMINAR",))

    def test_results_and_review_not_mistaken_for_future_result_schedule(self):
        for title in ("해커톤 수상자 발표", "교환학생 선발 결과 안내", "인턴십 합격자 발표", "해커톤 성료"):
            with self.subTest(title=title):
                result = classify(title)
                self.assertEqual(result.decision, "EXCLUDE")
                self.assertIn("RESULT_OR_RECAP", result.reasons)
        recruitment = classify("자격증 과정 신청 안내", summary="합격자 발표 예정일은 12월 3일입니다.")
        self.assertEqual(recruitment.decision, "INCLUDE")
        mixed = classify("1차 수상자 발표", summary="2차 해커톤 참가자 모집 및 신청 방법")
        self.assertEqual(mixed.decision, "REVIEW")

    def test_audience_only_staff_mixed_and_unknown(self):
        excluded = classify("교직원 전용 직무교육 신청 안내", target="교직원")
        self.assertEqual(excluded.reasons, ("STAFF_ONLY",))
        both = classify("취업 특강 신청 안내", target="교직원, 본교 재학생")
        self.assertEqual(both.decision, "INCLUDE")
        heading = classify("교직원·학생 대상 취업 특강 신청 안내", target="")
        self.assertEqual(heading.decision, "INCLUDE")
        unknown = classify("봉사활동 참가자 모집", target="", summary="교직원이 봉사 장소를 안내합니다.")
        self.assertEqual(unknown.decision, "REVIEW")
        self.assertIn("UNKNOWN_STUDENT_ELIGIBILITY", unknown.reasons)
        requirements = classify("직무교육 모집", target="", requirements={"필수": ["본교 재학생"]})
        self.assertEqual(requirements.decision, "INCLUDE")

    def test_ambiguous_title_uses_body_and_structured_fields(self):
        title = "새로운 도전을 함께할 여러분을 기다립니다"
        self.assertFalse(skip_detail_for_title(title))
        body = classify_notice(
            dict(NOTICE, title=title, target=""), as_of=AS_OF,
            detail_text="대상: 전국 대학생\n활동 내용: 지역사회 봉사활동\n온라인 신청 방법: 신청 폼",
        )
        self.assertEqual((body.decision, body.category), ("INCLUDE", "VOLUNTEERING"))
        self.assertEqual(body.evidence["categories"]["VOLUNTEERING"]["field"], "body")
        structured = classify(title, program_type="현장실습", application_method="학교 포털 접수")
        self.assertEqual((structured.decision, structured.category), ("INCLUDE", "INTERNSHIP"))
        public = classify_notice(
            dict(NOTICE, title="공개 세미나", target="", link="https://example.org/event"), as_of=AS_OF,
            detail_text="사전 신청 없이 참석할 수 있으며 누구나 참석 가능",
        )
        self.assertEqual(public.decision, "INCLUDE")

    def test_change_notices_remain_distinct_and_unresolved(self):
        for text, reason in {
            "추가 모집": "ADDITIONAL_RECRUITMENT",
            "모집기간 연장": "RECRUITMENT_EXTENSION",
            "일정 변경 안내": "SCHEDULE_CHANGE",
            "모집 취소": "CANCELLATION",
        }.items():
            with self.subTest(reason=reason):
                result = classify(f"해커톤 {text}")
                self.assertEqual(result.decision, "UPDATE")
                self.assertIn(reason, result.reasons)
                self.assertEqual(result.evidence["update_relation"], "UNRESOLVED")
                self.assertIn("UNRESOLVED_UPDATE_RELATION", result.review_reasons)
        updated = classify("직무교육 안내", summary="신청 일정을 확인하세요. 모집기간 연장되었습니다.")
        self.assertEqual(updated.decision, "UPDATE")
        conditional = classify("취업 특강 참가자 모집", summary="정원이 차면 모집 조기 종료될 수 있습니다.")
        self.assertEqual(conditional.decision, "INCLUDE")

    def test_always_first_come_and_one_year_scope(self):
        old = "2024-12-01"
        standing = classify("멘토링 상시 모집", created_at=old)
        self.assertEqual(standing.reasons, ("OUTSIDE_ONE_YEAR_WINDOW",))
        first_come = classify("대학생 해커톤 선착순 접수", created_at="2026-09-01")
        self.assertEqual(first_come.decision, "INCLUDE")
        self.assertIn("FIRST_COME", first_come.evidence["signals"])
        self.assertEqual(
            classify("직무교육 참가자 모집", created_at="2025-11-29").decision, "INCLUDE"
        )
        self.assertEqual(
            classify("직무교육 참가자 모집", created_at="2025-11-28").reasons,
            ("OUTSIDE_ONE_YEAR_WINDOW",),
        )
        active = classify("직무교육 참가자 모집", created_at=old,
                          apply_start="2026-11-01", apply_end="2026-12-30")
        self.assertEqual(active.reasons, ("CURRENTLY_RECRUITING",))
        closed = classify("직무교육 참가자 모집", created_at=old,
                          apply_start="2026-11-01", apply_end="2026-12-30", status="마감")
        self.assertEqual(closed.decision, "EXCLUDE")
        unknown = classify("직무교육 참가자 모집", created_at="")
        self.assertEqual(unknown.decision, "REVIEW")
        self.assertIsNone(unknown.evidence["publication_date"])

    def test_category_unknown_admin_promotion_and_model_annotation(self):
        unknown = classify("참여자 모집 안내", application_method="이메일")
        self.assertIn("UNCLASSIFIED_CATEGORY", unknown.reasons)
        self.assertIsNone(unknown.category)
        self.assertEqual(unknown.categories, ())
        self.assertTrue(skip_detail_for_title("2026학년도 등록금 납부 안내"))
        self.assertFalse(skip_detail_for_title("직무교육 프로그램 수강 신청 안내"))
        self.assertEqual(classify("2026학년도 등록금 납부 안내").reasons, ("ADMINISTRATIVE",))
        self.assertEqual(classify("대학 기관 소개 홍보 영상").reasons, ("PROMOTION_ONLY",))
        record = dict(NOTICE, title="인턴십 참여자 모집", evidence={"raw": "값"}, review_reasons=["ORIGINAL"])
        annotate_notice(record, as_of=AS_OF)
        model = normalize_program(record).program
        self.assertEqual(model.verification_status, "PENDING")
        self.assertEqual(model.category, "INTERNSHIP")
        self.assertEqual(model.evidence["raw"], "값")
        self.assertEqual(model.evidence["classification"]["decision"], "INCLUDE")
        self.assertEqual(model.review_reasons, ["ORIGINAL"])

    def test_snapshot_evaluation_is_read_only_and_covers_67_unique_notices(self):
        entries = evaluate(AS_OF)
        self.assertEqual(len(entries), 67)
        self.assertEqual(len({entry["notice_id"] for entry in entries}), 67)
        self.assertTrue(all(entry["previous_category"] is None for entry in entries))
        self.assertEqual({entry["decision"] for entry in entries}, {"INCLUDE", "EXCLUDE", "REVIEW", "UPDATE"})
        self.assertTrue(all(entry["category"] is None or entry["category"] in CATEGORY_LABELS for entry in entries))
        self.assertTrue(all(entry["evidence"]["publication_date"] is None for entry in entries
                            if entry["source"] == "career"))

    def test_crawlers_use_full_detail_and_preserve_legacy_output(self):
        body = "<p>" + ("안내 " * 190) + "</p>"
        from datetime import timedelta
        from crawler_utils.date_parser import seoul_now

        today = seoul_now().date()
        start, end = today - timedelta(days=1), today + timedelta(days=1)
        body += ("<p>활동 내용: 지역사회 봉사활동</p><p>대상: 전국 대학생</p>"
                 f"<p>신청기간: {start} ~ {end}</p>")
        title = "새로운 도전을 기다립니다"
        for module in fixtures.CRAWLERS:
            with self.subTest(site=fixtures.NAMES[module]), ExitStack() as stack:
                template = fixtures.detail(module)
                original = "상세 안내" if module is fixtures.crawler_career else "행사 일시: 2026-03-03 ~ 2026-03-02"
                html = template.replace(original, body)
                if module is fixtures.crawler_career:
                    html = html.replace("<td>재학생</td>", "<td>전국 대학생</td>")
                listing = fixtures.listing(module, [(42, title)])
                if module is fixtures.crawler_career:
                    listing = listing.replace("2026-02-30 ~ 2026-03-05", f"{start} ~ {end}")
                json_path, js_path, session = fixtures.CrawlerTests.setup_crawl(self, stack, module, [
                    fixtures.response(listing),
                    fixtures.response(html),
                ])
                module.crawl()
                row, = json.loads(json_path.read_text(encoding="utf-8"))
                self.assertEqual(session.get.call_count, 2)
                self.assertEqual(row["title"], title)
                self.assertEqual(row["category"], "VOLUNTEERING")
                self.assertEqual(row["evidence"]["classification"]["decision"], "INCLUDE")
                self.assertNotIn("_classification_text", row)
                self.assertEqual(row["summary"], "지역사회 봉사활동")
                prefix, payload = js_path.read_text(encoding="utf-8").split(" = ", maxsplit=1)
                self.assertEqual(prefix, f"window.NOTICES_{fixtures.NAMES[module].upper()}")
                self.assertEqual(json.loads(payload.rstrip().removesuffix(";")), [row])

    def test_crawlers_filter_results_but_keep_update_as_separate_notice(self):
        for module in fixtures.CRAWLERS:
            with self.subTest(site=fixtures.NAMES[module]), ExitStack() as stack:
                json_path, _, _ = fixtures.CrawlerTests.setup_crawl(self, stack, module, [
                    fixtures.response(fixtures.listing(module, [
                        (42, "해커톤 수상자 발표"), (43, "해커톤 추가 모집"),
                    ])),
                    fixtures.response(fixtures.detail(module)),
                    fixtures.response(fixtures.detail(module)),
                ])
                module.crawl()
                row, = json.loads(json_path.read_text(encoding="utf-8"))
                self.assertTrue(row["notice_id"].endswith("_43"))
                self.assertEqual(row["evidence"]["classification"]["decision"], "UPDATE")
                self.assertIn("UNRESOLVED_UPDATE_RELATION", row["review_reasons"])


if __name__ == "__main__":
    unittest.main()
