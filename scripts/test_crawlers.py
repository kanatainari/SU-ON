"""Exercise crawler entry points with mock HTTP and disposable output files."""

from contextlib import ExitStack
from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

import requests
from bs4 import BeautifulSoup

import crawler
import crawler_career
import crawler_dsml
from crawler_support import publish_snapshot
from crawler_utils.classifier import skip_detail_for_title


BOARDS = (crawler, crawler_dsml)
CRAWLERS = (*BOARDS, crawler_career)
NAMES = {crawler: "suwon", crawler_dsml: "dsml", crawler_career: "career"}


def response(html, status=200):
    result = requests.Response()
    result.status_code = status
    result._content = html.encode("utf-8")
    result.url = "https://example.invalid/"
    return result


def listing(module, entries):
    if module is crawler_career:
        return "".join(
            f"""<li onclick="goView('{id_}')"><div class="prod1">{title}</div>
              <span id="test_eduArea">2026-03-03 ~ 2026-03-02</span>
              <span id="test_DateTime_txt">2026-02-30 ~ 2026-03-05</span>
            </li>"""
            for id_, title in entries
        )
    links = [
        f"""<a onclick="submitForm(this,'view',{id_})">{title}</a> 2026-02-30"""
        for id_, title in entries
    ]
    if module is crawler:
        rows = "".join(f'<li><div class="subject">{link}</div></li>' for link in links)
        body = f'<ul class="board_basic_list">{rows}</ul>'
    else:
        rows = "".join(f'<tr><td class="subject">{link}</td></tr>' for link in links)
        body = f'<div class="table_wrap list"><table><tbody>{rows}</tbody></table></div>'
    return f'<form id="frontBoardVo"><input name="boardno" value="123">{body}</form>'


def detail(module):
    if module is crawler:
        return '<div id="frontBoardVo"><div class="board_viewcont">행사 일시: 2026-03-03 ~ 2026-03-02</div></div>'
    if module is crawler_dsml:
        return (
            '<div id="frontBoardVo"><div class="table_wrap view"><table><tr>'
            '<td class="content">행사 일시: 2026-03-03 ~ 2026-03-02</td>'
            '</tr></table></div></div>'
        )
    return (
        '<div class="program_view">상세 안내</div><table>'
        '<tr><th>장소</th><td>학생회관</td></tr>'
        '<tr><th>모집 대상</th><td>재학생</td></tr></table>'
    )


class CrawlerTests(unittest.TestCase):
    def test_career_editor_and_application_conflict_keep_both_sources(self):
        card = BeautifulSoup('<li onclick="goView(\'42\')"><span class="prod1">프로그램</span></li>',
                             "html.parser").li
        session = MagicMock()
        session.get.return_value = response(
            '<span id="rsDate">2026-12-01 ~ 2026-12-31</span><div id="Info">'
            '<p>■ 활동 내용:</p><p>1. 안내</p><p>2. 실습</p><p>■ 신청 기간: 상시</p>'
            '<p>■ 문의: 031-229-8814</p><img src="/poster.png"></div>')
        with patch.object(crawler_career.time, "sleep"):
            record = crawler_career.parse_program(session, card, ocr_enabled=False)
        self.assertEqual(record["summary"], "1. 안내 2. 실습")
        self.assertEqual(record["contact"], "031-229-8814")
        self.assertIsNone(record["apply_end"])
        self.assertEqual(record["recruitment_status"], "UNKNOWN")
        conflict = record["evidence"]["schedule"]["conflicts"]["apply"]["standing"]
        self.assertEqual([item["source"] for item in conflict], ["detail_body", "detail_application_field"])

    def test_routine_notices_observed_on_live_listing(self):
        for title in ("본교 수변전실 전기공사로 인한 전체 정전 공지",
                      "2026학년도 겨울 계절학기 이러닝 시험 일정 안내",
                      "2026 교직과정 이수신청서 및 교원자격 무시험검정원서 제출 안내",
                      "2026학년도 겨울 계절학기 경인지역 학점교류 안내",
                      "외국어 졸업 인증신청서 제출 안내",
                      "교내 신규 무선인터넷(USW_SECURE) 이용안내",
                      "2027학년도 대학수학능력시험 관련 수업시간 공지",
                      "[2026학년도 2학기 학생 통학버스 운행] 안내"):
            self.assertTrue(skip_detail_for_title(title), title)
        self.assertFalse(skip_detail_for_title("계절학기 학점교류 비교과 프로그램 참가자 모집 안내"))

    def test_career_storage_page_limit_does_not_request_second_page(self):
        module = crawler_career
        with ExitStack() as stack:
            xml = listing(module, [(42, "프로그램 안내")]) + '<a class="page-link" href="?rp=2">2</a>'
            _, _, session = self.setup_crawl(stack, module, [response(xml), response(detail(module))])
            receive = MagicMock()
            module.crawl(collected=receive, max_pages=1)
            receive.assert_called_once()
            self.assertEqual(session.get.call_count, 2)

    def setup_crawl(self, stack, module, responses):
        output = Path(stack.enter_context(TemporaryDirectory()))
        name = NAMES[module]
        json_path, js_path = output / f"notices_{name}.json", output / f"notices_{name}.js"
        json_path.write_bytes(b"old json")
        js_path.write_bytes(b"old js")
        stack.enter_context(patch.object(module, "DATA_DIR", output))
        if module is crawler_career:
            stack.enter_context(patch.object(module, "OUTPUT_FILE", json_path))
            stack.enter_context(patch.object(module, "JS_OUTPUT_FILE", js_path))
        stack.enter_context(patch.object(module.time, "sleep"))
        session = MagicMock()
        session.get.side_effect = responses
        factory = stack.enter_context(patch.object(module, "create_session"))
        factory.return_value.__enter__.return_value = session
        return json_path, js_path, session

    def test_success_preserves_ids_and_output_format(self):
        for module in CRAWLERS:
            with self.subTest(source=NAMES[module]), ExitStack() as stack:
                json_path, js_path, session = self.setup_crawl(stack, module, [
                    response(listing(module, [(42, "프로그램 안내")])), response(detail(module)),
                ])
                module.crawl()
                rows = json.loads(json_path.read_text(encoding="utf-8"))
                row, = rows
                expected = "career_42" if module is crawler_career else f"{NAMES[module]}_123_42"
                self.assertEqual(row["notice_id"], expected)
                self.assertEqual(row["created_at"], "")
                self.assertEqual(row["status"], "확인필요")
                self.assertEqual((row["program_start"], row["program_end"]), ("", ""))
                self.assertEqual(row["schedule_errors"]["program"], "INVALID_PROGRAM_DATE_RANGE")
                self.assertIn("2026-03-03", row["schedule_evidence"]["program"])
                if module is crawler_career:
                    self.assertEqual(row["schedule_errors"]["apply"], "INVALID_DATE")
                    self.assertEqual(row["location"], "학생회관")
                    self.assertEqual(row["capacity"], "")
                else:
                    self.assertEqual(row["schedule_errors"]["created_at"], "INVALID_DATE")
                    self.assertEqual(row["schedule_evidence"]["created_at"], "2026-02-30")
                js = js_path.read_text(encoding="utf-8")
                prefix = f"window.NOTICES_{NAMES[module].upper()} = "
                self.assertTrue(js.startswith(prefix))
                self.assertEqual(json.loads(js[len(prefix):].rstrip().removesuffix(";")), rows)
                self.assertTrue(all(call.kwargs["timeout"][0] > 0 for call in session.get.call_args_list))

    def test_storage_collection_keeps_feeds_and_skips_luna(self):
        for module in CRAWLERS:
            with self.subTest(source=NAMES[module]), ExitStack() as stack:
                json_path, js_path, _ = self.setup_crawl(stack, module, [
                    response(listing(module, [(42, "프로그램 안내")])), response(detail(module)),
                ])
                ai = stack.enter_context(patch.object(module, "enrich_notice"))
                receive = MagicMock()
                module.crawl(collected=receive)
                receive.assert_called_once()
                self.assertIsNotNone(receive.call_args.args[0]["last_crawled_at"].utcoffset())
                ai.assert_not_called()
                self.assertEqual(json_path.read_bytes(), b"old json")
                self.assertEqual(js_path.read_bytes(), b"old js")

    def test_network_http_and_unrecognized_empty_list_preserve_files(self):
        for module in CRAWLERS:
            for failure in (requests.Timeout(), response(""), response("오류", 503)):
                with self.subTest(source=NAMES[module], failure=failure), ExitStack() as stack:
                    json_path, js_path, _ = self.setup_crawl(stack, module, [failure])
                    with self.assertRaises((requests.RequestException, RuntimeError)):
                        module.crawl()
                    self.assertEqual(json_path.read_bytes(), b"old json")
                    self.assertEqual(js_path.read_bytes(), b"old js")

    def test_individual_failure_does_not_stop_later_details_or_publish_partial_results(self):
        for module in CRAWLERS:
            for failure in (response("<html><body></body></html>"), requests.Timeout()):
                with self.subTest(source=NAMES[module], failure=failure), ExitStack() as stack:
                    json_path, js_path, session = self.setup_crawl(stack, module, [
                        response(listing(module, [(42, "프로그램 A"), (43, "프로그램 B")])),
                        failure, response(detail(module)),
                    ])
                    with self.assertRaisesRegex(RuntimeError, "수집 성공 1건"):
                        module.crawl()
                    self.assertEqual(session.get.call_count, 3)
                    self.assertEqual(json_path.read_bytes(), b"old json")
                    self.assertEqual(js_path.read_bytes(), b"old js")

    def test_explicit_empty_list_is_successful(self):
        for module in CRAWLERS:
            with self.subTest(source=NAMES[module]), ExitStack() as stack:
                if module is crawler_career:
                    html = '<p>등록된 프로그램이 없습니다.</p>'
                else:
                    html = listing(module, []).replace("</form>", "<p>등록된 게시물이 없습니다.</p></form>")
                json_path, js_path, session = self.setup_crawl(stack, module, [response(html)])
                module.crawl()
                self.assertEqual(json.loads(json_path.read_text(encoding="utf-8")), [])
                self.assertIn(" = [];", js_path.read_text(encoding="utf-8"))
                self.assertEqual(session.get.call_count, 1)

    def test_later_list_failure_preserves_existing_files(self):
        next_links = {
            crawler: """<a onclick="submitForm(this,'list',2)">2</a>""",
            crawler_dsml: "",
            crawler_career: '<a class="page-link" href="?rp=2">2</a>',
        }
        for module in CRAWLERS:
            with self.subTest(source=NAMES[module]), ExitStack() as stack:
                first_page = listing(module, [(42, "프로그램 A")])
                if module is crawler:
                    first_page = first_page.replace("</form>", next_links[module] + "</form>")
                else:
                    first_page += next_links[module]
                json_path, js_path, session = self.setup_crawl(stack, module, [
                    response(first_page), response(detail(module)), requests.Timeout(),
                ])
                with self.assertRaises(requests.Timeout):
                    module.crawl() if module is crawler_career else module.crawl(2)
                self.assertEqual(session.get.call_count, 3)
                self.assertEqual(json_path.read_bytes(), b"old json")
                self.assertEqual(js_path.read_bytes(), b"old js")

    def test_board_schedule_separates_labels_and_does_not_invent_years_or_rollover(self):
        for module in BOARDS:
            with self.subTest(source=NAMES[module]):
                result = module.extract_schedule_info([
                    "행사 일시: 2026년 12월 2일 접수기간: 2026년 11월 3일 ~ 11월 30일",
                ])
                self.assertEqual((result["apply_start"], result["apply_end"]), ("2026-11-03", "2026-11-30"))
                self.assertEqual((result["program_start"], result["program_end"]), ("2026-12-02", "2026-12-02"))
                result = module.extract_schedule_info(["접수 마감: 11월 30일", "활동 기간: 2026-12-20 ~ 1월 3일"])
                self.assertEqual(result["schedule_errors"], {
                    "apply": "UNKNOWN_YEAR", "program": "INVALID_PROGRAM_DATE_RANGE",
                })
                self.assertEqual(result["apply_end"], "")
                self.assertEqual(result["program_start"], "")
                self.assertIn("11월 30일", result["schedule_evidence"]["apply"])
                result = module.extract_schedule_info(["활동 기간: 2026-12-20 ~ 2027-01-03"])
                self.assertEqual(result["program_end"], "2027-01-03")
                result = module.extract_schedule_info(["접수기간: 2026-11 미정"])
                self.assertEqual(result["schedule_errors"]["apply"], "UNPARSED_DATE")
                self.assertEqual(result["schedule_evidence"]["apply"], "접수기간: 2026-11 미정")

    def test_status_uses_only_recruitment_evidence(self):
        today = date.today()
        for module in BOARDS:
            with self.subTest(source=NAMES[module]):
                past = (today - timedelta(days=1)).isoformat()
                future = (today + timedelta(days=1)).isoformat()
                self.assertEqual(module.determine_status("1학기 행사 종료", "", ""), "확인필요")
                self.assertEqual(module.determine_status("모집 마감일 안내", "", future), "확인필요")
                self.assertEqual(module.determine_status("모집 (마감)", "", ""), "마감")
                self.assertEqual(module.determine_status("프로그램", "", past), "마감")
                self.assertEqual(module.determine_status("프로그램", past, future), "진행중")

    def test_second_output_failure_restores_first_output(self):
        with TemporaryDirectory() as directory:
            json_path, js_path = Path(directory) / "feed.json", Path(directory) / "feed.js"
            json_path.write_bytes(b"old json")
            js_path.write_bytes(b"old js")
            replace = Path.replace

            def fail_js(source, target):
                if target == js_path:
                    raise OSError("mock replacement failure")
                return replace(source, target)

            with patch.object(Path, "replace", fail_js), self.assertRaises(OSError):
                publish_snapshot(json_path, js_path, "window.NOTICES_TEST", [])
            self.assertEqual(json_path.read_bytes(), b"old json")
            self.assertEqual(js_path.read_bytes(), b"old js")
            self.assertEqual(set(Path(directory).iterdir()), {json_path, js_path})


if __name__ == "__main__":
    unittest.main()
