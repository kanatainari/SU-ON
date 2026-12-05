from contextlib import ExitStack
from datetime import date
import json
import unittest

from bs4 import BeautifulSoup

from crawler_utils.classifier import classify_notice
from crawler_utils.info_extractor import Fact, annotate_information, extract_information, html_facts, labelled_facts
from crawler_utils.normalizer import normalize_program
from scripts import test_crawlers as fixtures
from scripts.evaluate_information import evaluate


URL = "https://www.suwon.ac.kr/notices/42"
BASE = {"link": URL, "title": "해커톤 참가자 모집", "notice_id": "suwon_42", "site": "수원대학교",
        "created_at": "2026-11-01"}


def extract(text):
    return extract_information(labelled_facts(text), page_url=URL)


class InformationTests(unittest.TestCase):
    def test_audiences_positive_exclusions_and_multiple_types(self):
        result = extract("모집 대상: 수원대학교 재학생 및 휴학생 (졸업생 신청 불가)")
        audience = result["evidence"]["information"]["audience"]
        self.assertIn("SUWON_UNDERGRAD", audience["eligible"])
        self.assertIn("LEAVE_OF_ABSENCE", audience["eligible"])
        self.assertEqual(audience["excluded"], ["ALUMNI"])
        other = extract("모집 대상: 타 대학 대학생, 졸업예정자, 대학원생, 교직원, 일반인")
        self.assertTrue({"OTHER_UNIVERSITIES", "GRADUATING", "GRADUATE_STUDENT", "STAFF", "PUBLIC"}
                        <= set(other["evidence"]["information"]["audience"]["eligible"]))
        negative = extract("모집 대상: 재학생 (휴학생 신청 불가)")
        self.assertEqual(negative["evidence"]["information"]["audience"]["excluded"], ["LEAVE_OF_ABSENCE"])

    def test_excluded_students_are_not_positive_classifier_evidence(self):
        record = dict(BASE)
        annotate_information(record, labelled_facts("대상: 교직원\n제외 대상: 재학생 신청 불가"))
        result = classify_notice(record, as_of=date(2026, 11, 29), detail_text="대상: 재학생 신청 불가")
        self.assertEqual(result.reasons, ("STAFF_ONLY",))

    def test_grade_department_restrictions_and_preference(self):
        for grade in ("1~2학년", "2학년 이상", "3, 4학년", "전 학년"):
            self.assertEqual(extract("모집 대상: 수원대학교 재학생 " + grade)["grade_requirement"], grade)
        result = extract("대상 학과: 컴퓨터학과 재학생 (복수전공자 포함)\n우대: 관련 전공자 우대")
        self.assertIn("복수전공자 포함", result["department_requirement"])
        self.assertEqual(result["preferred_qualifications"][0]["text"], "관련 전공자 우대")
        self.assertNotIn("department_requirement", extract("대상: 수원대학교 재학생"))

    def test_conditions_preserve_and_or_exclusion_and_unresolved(self):
        result = extract(
            "지원 자격: 자격증 및 외국어 성적 필수\n신청 조건: 장비 소지자 또는 실습 이수자\n"
            "제외 대상: 휴학생 신청 불가\n필수조건: A 및 B 또는 C 반드시 충족\n우대: 전공자 가산점"
        )
        values = result["requirements"]
        self.assertEqual([entry["operator"] for entry in values], ["AND", "OR", "UNSPECIFIED", "UNRESOLVED"])
        self.assertEqual(values[2]["polarity"], "EXCLUDE")
        self.assertEqual(result["preferred_qualifications"][0]["text"], "전공자 가산점")
        self.assertIn("AMBIGUOUS_CONDITION_RELATION", result["review_reasons"])

    def test_team_capacity_and_scope(self):
        for mode in ("개인 신청", "팀 신청", "개인 및 팀 신청 가능", "3~4인 팀", "팀당 최대 5명"):
            self.assertEqual(extract("팀 구성: " + mode)["team_requirement"], mode)
        result = extract("팀 구성: 팀당 최대 5명\n모집 정원: 10팀 모집")
        self.assertEqual((result["team_requirement"], result["capacity"]), ("팀당 최대 5명", "10팀 모집"))
        self.assertEqual(extract("정원: 선착순 20명")["capacity"], "선착순 20명")
        self.assertEqual(extract("정원: 제한 없음")["capacity"], "제한 없음")
        self.assertIsNone(extract("정원: 미정")["capacity"])
        self.assertIsNone(extract("정원: 팀당 최대 5명")["capacity"])
        self.assertEqual(extract("정원: 학과별 5명")["capacity"], "학과별 5명")
        complementary = extract("팀 구성: 팀당 3~6명, 팀에 1학년 포함 필수\n"
                                "· 팀 신청: 팀원 전원 신청\n· 개인 신청: 센터가 매칭")
        self.assertIn("팀당 3~6명", complementary["team_requirement"])
        self.assertIn("개인 신청", complementary["team_requirement"])
        self.assertNotIn("grade_requirement", complementary)

    def test_links_relative_safe_explicit_and_distinct(self):
        root = BeautifulSoup('<p>신청 방법: 온라인 신청서 <a href="/apply/42">신청하기</a></p>'
                             '<a href="/notice/3">공지 보기</a>', "html.parser")
        result = extract_information(html_facts(root), page_url=URL)
        self.assertEqual(result["application_url"], "https://www.suwon.ac.kr/apply/42")
        self.assertIn("온라인 신청서", result["application_method"])
        for unsafe in ("javascript:alert(1)", "#section", URL):
            result = extract_information([Fact("application_url", "신청하기", unsafe, "detail", "labelled_href")], page_url=URL)
            self.assertIsNone(result["application_url"])
            self.assertIn("UNVERIFIED_APPLICATION_URL", result["review_reasons"])

    def test_location_cost_benefits_organizer_and_contacts(self):
        result = extract(
            "주최: 수원대학교\n주관: 컴퓨터학부\n담당 부서: 비교과센터\n장소: 미래혁신관 520호\n"
            "참가비: 무료\n교통비: 왕복 지원\n장학금: 수료 시 20만원 지급\n"
            "문의처: 운영 사무국 office@suwon.ac.kr / 010-2222-3333"
        )
        self.assertEqual(result["location"], "미래혁신관 520호")
        self.assertEqual(result["cost"], "무료")
        self.assertEqual(len(result["benefits"]), 2)
        self.assertEqual(result["organizer"], "주최: 수원대학교 / 주관: 컴퓨터학부")
        self.assertEqual(result["department"], "비교과센터")
        self.assertEqual(result["contact"], "office@suwon.ac.kr")
        self.assertNotIn("010-2222-3333", json.dumps(result, ensure_ascii=False))
        self.assertIsNone(extract("장소: 홈페이지 확인")["location"])
        self.assertNotIn("location", extract("회차별 장소: 1회차 온라인"))
        self.assertNotIn("target", extract("대상: 40만원 × 1팀"))
        aid = extract("대상: 재학생\n재학생 지원사업 예산 소진 시 수당 지급 불가")
        self.assertNotIn("excluded", aid["evidence"]["information"]["audience"])
        self.assertIn("지급 불가", aid["benefits"][0]["text"])

    def test_html_table_dl_headings_and_poster_context(self):
        root = BeautifulSoup(
            '<header><p>정원: 10명</p></header><table><tr><th>모집 대상</th><th>정원</th></tr>'
            '<tr><td>재학생</td><td>총 30명</td></tr></table>'
            '<dl><dt>장소</dt><dd>교내 학생회관</dd></dl>'
            '<h3>필수조건</h3><ul><li>자격증 소지자</li></ul><h3>우대</h3><p>관련 전공자</p>'
            '<img src="/logo.png"><img src="/program.jpg" alt="모집 포스터">', "html.parser",
        )
        result = extract_information(html_facts(root), page_url=URL)
        self.assertEqual((result["target"], result["capacity"], result["location"]),
                         ("재학생", "총 30명", "교내 학생회관"))
        self.assertEqual(result["poster_url"], "https://www.suwon.ac.kr/program.jpg")
        self.assertEqual(result["requirements"][0]["text"], "자격증 소지자")
        self.assertEqual(result["preferred_qualifications"][0]["text"], "관련 전공자")

    def test_conflict_and_revision_keep_evidence_and_prior_annotations(self):
        existing = {"evidence": {"schedule": {"fixture": True}, "classification": {"fixture": True}},
                    "review_reasons": ["MISSING_DEADLINE_TIME"]}
        facts = [Fact("capacity", "정원", "총 10명", "list", "site_field"),
                 Fact("capacity", "정원", "총 20명", "detail", "html_structure")]
        conflict = extract_information(facts, page_url=URL, existing=existing)
        self.assertIsNone(conflict["capacity"])
        self.assertEqual(len(conflict["evidence"]["information"]["conflicts"]["capacity"]), 2)
        resolved = extract_information([*facts, *labelled_facts("정원: 변경 후: 총 30명")],
                                       page_url=URL, existing=existing)
        self.assertEqual(resolved["capacity"], "총 30명")
        self.assertEqual(len(resolved["evidence"]["information"]["fields"]["capacity"]), 3)
        self.assertEqual(resolved["evidence"]["schedule"], existing["evidence"]["schedule"])
        self.assertEqual(resolved["evidence"]["classification"], existing["evidence"]["classification"])
        self.assertIn("MISSING_DEADLINE_TIME", resolved["review_reasons"])

    def test_legacy_67_are_normalizable_without_replacing_ids(self):
        entries = list(evaluate(date(2026, 11, 29)))
        self.assertEqual(len(entries), 67)
        self.assertEqual(len({record["notice_id"] for _, record, *_ in entries}), 67)
        for _, old, enriched, *_ in entries:
            self.assertEqual(old["notice_id"], normalize_program(enriched).program.notice_id)
            self.assertEqual(normalize_program(enriched).program.verification_status, "PENDING")

    def test_all_crawlers_publish_same_json_and_js_with_new_facts(self):
        for module in fixtures.CRAWLERS:
            with self.subTest(source=fixtures.NAMES[module]), ExitStack() as stack:
                detail = fixtures.detail(module)
                if module is fixtures.crawler_career:
                    detail = detail.replace("상세 안내", "<p>정원: 총 30명</p>")
                else:
                    detail = detail.replace("행사 일시:", "<p>정원: 총 30명</p>행사 일시:")
                json_path, js_path, _ = fixtures.CrawlerTests.setup_crawl(self, stack, module, [
                    fixtures.response(fixtures.listing(module, [(42, "프로그램 안내")])),
                    fixtures.response(detail),
                ])
                module.crawl()
                rows = json.loads(json_path.read_text(encoding="utf-8"))
                self.assertEqual(rows[0]["capacity"], "총 30명")
                self.assertIn("schedule", rows[0]["evidence"])
                self.assertIn("classification", rows[0]["evidence"])
                payload = js_path.read_text(encoding="utf-8").split(" = ", 1)[1].rstrip().removesuffix(";")
                self.assertEqual(json.loads(payload), rows)


if __name__ == "__main__":
    unittest.main()
