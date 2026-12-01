from collections import Counter
from datetime import date, datetime, time, timezone
import json
import unittest
from unittest.mock import MagicMock, patch

from bs4 import BeautifulSoup

import crawler_career
from crawler_utils.classifier import classify_notice
from crawler_utils.date_parser import (
    SEOUL, Period, ScheduleText, activity_state, build_schedule, extract_schedule_text,
    html_publication, html_schedule_text, parse_period, recruitment_state,
)
from crawler_utils.normalizer import normalize_program
from scripts.evaluate_dates import review
from scripts import test_crawlers as fixtures


NOW = datetime(2026, 11, 29, 12, tzinfo=SEOUL)
PUBLISHED = date(2026, 11, 20)


class DateParserTests(unittest.TestCase):
    def test_calendar_notations_and_weekdays(self):
        for raw in ("2026-11-29", "2026.11.29.", "2026/11/29", "2026년 11월 29일", "2026. 11. 29.( 일 )"):
            with self.subTest(raw=raw):
                self.assertEqual(parse_period("행사 일시: " + raw).start, date(2026, 11, 29))
        self.assertIn("WEEKDAY_MISMATCH", parse_period("2026-11-29 (월)").reasons)

    def test_short_year_and_missing_year_need_an_anchor(self):
        self.assertIn("UNRESOLVED_SHORT_YEAR", parse_period("26.11.29.").reasons)
        self.assertIn("UNKNOWN_YEAR", parse_period("11월 29일").reasons)
        self.assertEqual(parse_period("26.11.29.", published=PUBLISHED).start, date(2026, 11, 29))
        self.assertIn("SHORT_YEAR_PUBLICATION", parse_period("26.11.29.", published=PUBLISHED).year_basis)
        self.assertEqual(parse_period("2026년 기준 11월 29일").start, date(2026, 11, 29))
        self.assertEqual(parse_period("2026.11.20. ~ 11.29.").end, date(2026, 11, 29))

    def test_ranges_missing_month_and_clock_inheritance(self):
        same_month = parse_period("신청기간: 2026년 11월 20일부터 29일까지", "apply")
        self.assertEqual((same_month.start, same_month.end), (PUBLISHED, NOW.date()))
        compact = parse_period("2026-11-20 오전 9시 ~ 29일 오후 5시", "apply")
        self.assertEqual((compact.start_time, compact.end_time), (time(9), time(17)))
        hyphen = parse_period("2026/11/20 - 2026/11/29", "apply")
        self.assertEqual((hyphen.start, hyphen.end), (PUBLISHED, NOW.date()))
        afternoon = parse_period("활동 일시: 2026-11-29 오후 2시 ~ 4시")
        self.assertEqual((afternoon.start_time, afternoon.end_time), (time(14), time(16)))

    def test_new_year_requires_explicit_context(self):
        without = parse_period("2026-12-20 ~ 1월 3일")
        self.assertIn("INVALID_PROGRAM_DATE_RANGE", without.reasons)
        with_context = parse_period("2026-12-20 ~ 다음 해 1월 3일")
        self.assertEqual(with_context.end, date(2027, 1, 3))
        explicit = parse_period("2026/12/20 ~ 2027/01/03")
        self.assertEqual(explicit.end, date(2027, 1, 3))
        anchored = parse_period("1월 3일", published=date(2026, 12, 30))
        self.assertIn("AMBIGUOUS_YEAR_BOUNDARY", anchored.reasons)

    def test_relative_days_use_only_verified_anchors(self):
        result = parse_period("신청 마감: 내일까지 오후 5시", "apply_end", PUBLISHED)
        self.assertEqual((result.end, result.end_time), (date(2026, 11, 21), time(17)))
        offset = parse_period("면접: 게시일로부터 3일 후", "interview", PUBLISHED)
        self.assertEqual(offset.start, date(2026, 11, 23))
        self.assertIn("MISSING_RELATIVE_DATE_ANCHOR", parse_period("내일").reasons)
        self.assertIn("AMBIGUOUS_RELATIVE_DATE_ANCHOR", parse_period("행사 당일").reasons)
        self.assertEqual(parse_period("2026-11-20 당일 17시까지", "apply_end").end_time, time(17))

    def test_invalid_calendar_range_and_clock_values(self):
        self.assertEqual(parse_period("2028-02-29").start, date(2028, 2, 29))
        self.assertIn("INVALID_DATE", parse_period("2026-02-29").reasons)
        reversed_ = parse_period("2026-11-29 ~ 2026-11-20", "apply")
        self.assertIsNone(reversed_.start)
        self.assertIsNone(reversed_.end)
        self.assertIn("INVALID_APPLY_DATE_RANGE", reversed_.reasons)
        reversed_clock = parse_period("2026-11-29 오후 5시 ~ 오후 4시", "apply")
        self.assertIn("INVALID_APPLY_DATE_RANGE", reversed_clock.reasons)
        self.assertIn("INVALID_TIME", parse_period("2026-11-29 19:99까지", "apply_end").reasons)

    def test_clocks_only_from_text_and_midnight_boundary(self):
        by_noon = parse_period("2026-11-29 정오까지", "apply_end")
        self.assertEqual(by_noon.end_time, time(12))
        self.assertIsNone(parse_period("2026-11-29까지", "apply_end").end_time)
        ambiguous = parse_period("2026-11-29 자정까지", "apply_end")
        self.assertEqual(ambiguous.end, NOW.date())
        self.assertIsNone(ambiguous.end_time)
        self.assertIn("AMBIGUOUS_MIDNIGHT", ambiguous.reasons)
        exact = parse_period("2026-11-29 00:00까지", "apply_end")
        self.assertEqual(exact.end_time, time(0))
        next_day = parse_period("2026-11-29 다음 날 자정까지", "apply_end")
        self.assertEqual((next_day.end, next_day.end_time), (date(2026, 11, 30), time(0)))
        fields = ["신청 마감일: 2026-11-29", "신청 마감시간: 오후 5시"]
        result = build_schedule(extract_schedule_text(fields), now=NOW)
        self.assertEqual(result["apply_end_time"], "17:00:00")
        unanchored = build_schedule(extract_schedule_text(fields[1:]), now=NOW)
        self.assertIsNone(unanchored["apply_end_time"])
        self.assertIn("UNANCHORED_APPLICATION_TIME", unanchored["review_reasons"])

    def test_publication_metadata_not_application_or_modified_timestamp(self):
        soup = BeautifulSoup(
            '<meta property="article:modified_time" content="2026-11-30T10:20:00+09:00">'
            '<meta property="article:published_time" content="2026-11-19T17:00:00Z">'
            '<table><tr><th>신청기간</th><td>2026-11-25 ~ 2026-12-10</td></tr></table>',
            "html.parser",
        )
        fields = list(html_publication(soup, "detail"))
        self.assertEqual(len(fields), 1)
        self.assertEqual(build_schedule(fields, now=NOW)["created_at"], "2026-11-20")
        absent = build_schedule([ScheduleText("apply", "2026-11-25 ~ 2026-12-10", "list")], now=NOW)
        self.assertEqual(absent["created_at"], "")
        self.assertIn("UNKNOWN_PUBLICATION_DATE", absent["review_reasons"])
        bad = build_schedule([ScheduleText("created_at", "2026-11-20 ~ 2026-11-29", "list")], now=NOW)
        self.assertEqual(bad["created_at"], "")
        self.assertIn("AMBIGUOUS_PUBLICATION_DATE", bad["review_reasons"])

    def test_html_table_dates_and_secondary_schedule_semantics(self):
        soup = BeautifulSoup(
            "<table><tr><th>모집기간</th><th>활동기간</th></tr>"
            "<tr><td>2026-11-20 ~ 2026-12-01</td><td>2026-12-02 ~ 2026-12-10</td></tr></table>"
            "<p>서류 제출 마감: 2026-12-01 18:00 면접일: 2026-12-03</p>"
            "<p>합격자 발표: 2026-12-04 오리엔테이션: 2026-12-05</p>"
            "<p>교육 일정: 2026-12-06 결과물 제출: 2026-12-10</p>",
            "html.parser",
        )
        table, body = html_schedule_text(soup)
        result = build_schedule([*extract_schedule_text(table, "detail_table"), *extract_schedule_text(body)], now=NOW)
        self.assertEqual(result["apply_end"], "2026-12-01")
        self.assertIsNone(result["apply_end_time"])
        self.assertEqual(result["program_start"], "2026-12-02")
        actual = {record["kind"]: record for record in result["schedule_details"]}
        self.assertEqual(set(actual), {"document", "interview", "result", "orientation", "education", "deliverable"})
        self.assertEqual(actual["document"]["end_time"], "18:00:00")
        self.assertEqual(result["evidence"]["schedule"]["candidates"]["apply"][0]["source"], "detail_table")

    def test_numbered_activities_are_not_collapsed(self):
        fields = extract_schedule_text(["활동 일정: 1회차 2026-12-01 / 2회차 2026-12-04"])
        result = build_schedule(fields, now=NOW)
        self.assertEqual((result["program_start"], result["program_end"]), ("", ""))
        self.assertEqual([item["start"] for item in result["schedule_details"]], ["2026-12-01", "2026-12-04"])
        self.assertEqual([item["session"] for item in result["schedule_details"]], ["1회차", "2회차"])
        round_ = build_schedule(extract_schedule_text(["대회 일정 • 본선: 2026-12-04"]), now=NOW)
        self.assertEqual(round_["program_start"], "")
        self.assertEqual(round_["schedule_details"][0]["kind"], "round")

    def test_conflicts_preserve_sources_and_refuse_to_choose(self):
        fields = [
            ScheduleText("created_at", "2026-11-20", "list"),
            ScheduleText("created_at", "2026-11-21", "detail"),
            ScheduleText("apply", "2026-11-20 ~ 2026-12-01 17:00", "list"),
            ScheduleText("apply", "2026-11-20 ~ 2026-12-03 19:00", "detail"),
        ]
        result = build_schedule(fields, now=NOW)
        self.assertEqual(result["created_at"], "")
        self.assertEqual(result["apply_start"], "2026-11-20")
        self.assertEqual(result["apply_end"], "")
        self.assertIsNone(result["apply_end_time"])
        self.assertEqual(result["recruitment_status"], "UNKNOWN")
        evidence = result["evidence"]["schedule"]
        self.assertEqual({item["source"] for item in evidence["conflicts"]["apply"]["end"]}, {"list", "detail"})
        self.assertEqual(len(evidence["conflicts"]["created_at"]), 2)

    def test_career_html_uses_live_explicit_times_and_body_without_inventing_post_date(self):
        raw_list = fixtures.listing(crawler_career, [(42, "직무교육 모집")]).replace(
            "2026-02-30 ~ 2026-03-05", "2026-11-20 ~ 2026-12-09",
        ).replace("2026-03-03 ~ 2026-03-02", "2026-12-15 ~ 2026-12-22")
        card = BeautifulSoup(raw_list, "html.parser").select_one("li")
        session = MagicMock()
        session.get.return_value = fixtures.response(
            '<span id="rsDate">2026-11-20 00:00 ~ 2026-12-09 23:55</span>'
            '<span id="Info"><p>신청 기간: 11월 20일 ~ 12월 9일. 선착순 모집</p></span>'
            '<div class="i-inner2"><p class="i-text">[교육기간] 2026-12-15 ~ 2026-12-16</p></div>'
            '<div class="i-inner2"><p class="i-text">[교육기간] 2026-12-21 ~ 2026-12-22</p></div>'
        )
        with (
            patch("crawler_utils.date_parser.seoul_now", side_effect=lambda now=None: now or NOW),
            patch.object(crawler_career.time, "sleep"),
        ):
            result = crawler_career.parse_program(session, card)
        self.assertEqual(result["created_at"], "")
        self.assertEqual(result["apply_end_time"], "23:55:00")
        self.assertEqual(result["recruitment_status"], "FIRST_COME")
        self.assertEqual(result["program_end"], "2026-12-22")
        self.assertEqual([row["session"] for row in result["schedule_details"]], [1, 2])
        candidates = result["evidence"]["schedule"]["candidates"]["apply"]
        body = next(row for row in candidates if row["source"] == "detail_body")
        self.assertIn("MATCHED_STRUCTURED_PERIOD", body["year_basis"])
        self.assertEqual(result["review_reasons"], ["UNKNOWN_PUBLICATION_DATE"])

    def test_explicit_extension_supersedes_end_and_keeps_old_evidence(self):
        fields = [
            ScheduleText("apply", "2026-11-20 ~ 2026-11-28 17:00", "list"),
            *extract_schedule_text(["모집기간: 변경 전 2026-11-20 ~ 2026-11-28 / 변경 후 2026-11-20 ~ 2026-12-02"]),
        ]
        result = build_schedule(fields, title="모집기간 연장", now=NOW)
        self.assertEqual(result["apply_end"], "2026-12-02")
        self.assertIsNone(result["apply_end_time"])
        self.assertEqual(result["recruitment_status"], "OPEN")
        evidence = result["evidence"]["schedule"]
        self.assertEqual(len(evidence["candidates"]["apply"]), 3)
        self.assertEqual(evidence["revisions"]["apply"][0]["end"], "2026-12-02")
        self.assertEqual(evidence["conflicts"], {})

    def test_seoul_now_start_deadline_and_activity_status(self):
        period = Period(NOW.date(), NOW.date(), time(13), time(17))
        self.assertEqual(recruitment_state(period, now=NOW)[0], "UPCOMING")
        utc = datetime(2026, 11, 29, 7, tzinfo=timezone.utc)
        self.assertEqual(recruitment_state(period, now=utc)[0], "OPEN")
        utc = datetime(2026, 11, 29, 8, tzinfo=timezone.utc)
        self.assertEqual(recruitment_state(period, now=utc)[0], "CLOSED")
        ambiguous = recruitment_state(Period(PUBLISHED, NOW.date()), now=NOW)
        self.assertEqual(ambiguous[0], "UNKNOWN")
        self.assertIn("MISSING_DEADLINE_TIME", ambiguous[2])
        self.assertEqual(activity_state(Period(PUBLISHED, date(2026, 11, 25)), now=NOW)[0], "COMPLETED")
        empty_apply = build_schedule([ScheduleText("program", "2026-11-20 ~ 2026-11-25", "detail")], now=NOW)
        self.assertEqual((empty_apply["recruitment_status"], empty_apply["apply_end"]), ("UNKNOWN", ""))

    def test_open_policies_and_closure_from_explicit_wording(self):
        active = Period(PUBLISHED, date(2026, 12, 10))
        self.assertEqual(recruitment_state(active, title="모집이 취소되었습니다", now=NOW)[0], "CANCELLED")
        self.assertEqual(recruitment_state(active, title="모집 조기 마감", now=NOW)[0], "CLOSED")
        self.assertEqual(recruitment_state(active, text="모집 조기 마감될 수 있음", now=NOW)[0], "OPEN")
        self.assertEqual(recruitment_state(Period(), title="상시 모집", published=PUBLISHED, now=NOW)[0], "UNKNOWN")
        self.assertEqual(recruitment_state(Period(), title="상시 모집", published=NOW.date(), now=NOW)[0], "ALWAYS_OPEN")
        self.assertEqual(recruitment_state(Period(), title="선착순 모집", now=NOW)[0], "UNKNOWN")
        first = recruitment_state(active, title="선착순 모집", now=NOW)
        self.assertEqual(first[0], "FIRST_COME")
        self.assertIsNone(first[1]["remaining_capacity"])

    def test_classifier_does_not_override_missing_deadline_time(self):
        schedule = build_schedule([
            ScheduleText("apply", "2026-11-20 ~ 2026-11-29", "detail"),
        ], now=NOW)
        record = {
            "notice_id": "career_42", "title": "해커톤 참가자 모집", "target": "재학생",
            "site": "취창업지원처", "link": "https://career.suwon.ac.kr/", **schedule,
        }
        self.assertEqual(classify_notice(record, as_of=NOW.date()).decision, "REVIEW")
        self.assertEqual(normalize_program(record).program.apply_end, NOW.date())
        json.dumps(record, ensure_ascii=False)

    def test_stored_67_compatibility_and_no_synthetic_publication_dates(self):
        rows = list(review(NOW.date()))
        self.assertEqual(len(rows), 67)
        self.assertEqual(len({old["notice_id"] for _, old, *_ in rows}), 67)
        self.assertTrue(all(after["created_at"] == "" for site, _, after, *_ in rows if site == "career"))
        statuses = Counter(after["recruitment_status"] for _, _, after, *_ in rows)
        self.assertEqual(sum(statuses.values()), 67)
        self.assertGreater(statuses["UNKNOWN"], 0)
        self.assertTrue(all(normalize_program({**old, **after}).program.notice_id == old["notice_id"]
                            for _, old, after, *_ in rows))


if __name__ == "__main__":
    unittest.main()
