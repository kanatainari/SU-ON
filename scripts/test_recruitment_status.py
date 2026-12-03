from datetime import date, datetime, time, timedelta, timezone
import unittest

from crawler_utils.date_parser import Period, SEOUL, recruitment_state
from crawler_utils.recruitment import current_recruitment, next_recruitment_transition, recruitment_priority, trusted_context


NOON = datetime(2026, 11, 30, 12, tzinfo=SEOUL)


class RecruitmentTests(unittest.TestCase):
    def activity_record(self, start=None, end=None):
        candidates = [{"source": "detail", "start": start.isoformat()}] if start else []
        return {"title": "특강", "recruitment_status": "UNKNOWN", "program_start": start,
                "program_end": end, "apply_start": None, "apply_end": None,
                "evidence": {"schedule": {"candidates": {"program": candidates}}}}

    def test_activity_start_is_used_regardless_of_end(self):
        for offset, expected in (
            (1, ("OPEN", None)),
            (0, ("OPEN", "DEADLINE_TODAY_TIME_UNKNOWN")),
            (-1, ("CLOSED", None)),
        ):
            with self.subTest(offset=offset):
                start = NOON.date() + timedelta(days=offset)
                row = self.activity_record(start, NOON.date() + timedelta(days=5))
                self.assertEqual(trusted_context(row)["program_start"], start)
                self.assertEqual(current_recruitment(row, NOON), expected)
                self.assertIsNone(row["apply_start"])
                self.assertIsNone(row["apply_end"])

    def test_activity_start_transitions_at_seoul_midnight(self):
        row = self.activity_record(NOON.date())
        context = trusted_context(row)
        start = datetime(2026, 11, 29, 15, tzinfo=timezone.utc)
        end = start + timedelta(days=1)
        before = timedelta(seconds=1)
        self.assertEqual(next_recruitment_transition(context, start - before), start)
        self.assertEqual(current_recruitment(row, start - before), ("OPEN", None))
        self.assertEqual(current_recruitment(row, start), ("OPEN", "DEADLINE_TODAY_TIME_UNKNOWN"))
        self.assertEqual(next_recruitment_transition(context, start), end)
        self.assertEqual(current_recruitment(row, end - before), ("OPEN", "DEADLINE_TODAY_TIME_UNKNOWN"))
        self.assertEqual(current_recruitment(row, end), ("CLOSED", None))
        self.assertIsNone(next_recruitment_transition(context, end))

    def test_activity_fallback_requires_missing_application_dates_and_trusted_start(self):
        today = NOON.date()
        activity = self.activity_record(today)
        row = self.record(today - timedelta(days=3), today - timedelta(days=1))
        row["program_start"] = today
        row["evidence"]["schedule"]["candidates"].update(activity["evidence"]["schedule"]["candidates"])
        self.assertEqual(current_recruitment(row, NOON), ("CLOSED", None))
        for group in ("apply", "program"):
            with self.subTest(group=group):
                row = self.activity_record(today)
                row["evidence"]["schedule"]["conflicts"] = {group: {"start": ["different"]}}
                self.assertEqual(current_recruitment(row, NOON), ("UNKNOWN", None))
        for source in ("ocr:poster", ""):
            row = self.activity_record(today)
            row["evidence"]["schedule"]["candidates"]["program"][0]["source"] = source
            self.assertEqual(current_recruitment(row, NOON), ("UNKNOWN", None))
        self.assertEqual(current_recruitment(self.activity_record(), NOON), ("UNKNOWN", None))
        self.assertEqual(current_recruitment(self.activity_record(end=today), NOON), ("UNKNOWN", None))

    def test_explicit_recruitment_states_have_priority_over_activity(self):
        for value in ("CANCELLED", "CLOSED"):
            row = self.activity_record(NOON.date())
            row["evidence"]["schedule"]["recruitment_status"] = {"source": "notice_text", "value": value}
            self.assertEqual(current_recruitment(row, NOON), (value, None))
        row = self.activity_record(NOON.date())
        row["evidence"]["schedule"]["activity_status"] = {"source": "notice_text", "value": "CANCELLED"}
        self.assertEqual(current_recruitment(row, NOON), ("CANCELLED", None))
        for title, status in (("특강 선착순 모집 중", "FIRST_COME"), ("특강 상시 모집", "ALWAYS_OPEN")):
            row = self.activity_record(NOON.date())
            row.update(title=title, created_date=NOON.date())
            self.assertEqual(current_recruitment(row, NOON), (status, None))

    def test_legacy_poster_corroborates_only_a_stored_activity_day(self):
        row = self.activity_record(NOON.date())
        poster = {"field": "event_schedule", "scope": "program", "source": "poster",
                  "reason": "IMAGE_REVIEW", "quote": "2026. 11. 30. (월) 17:00~"}
        row["evidence"] = {"luna_full": {"deferred": [poster]}}
        self.assertEqual(current_recruitment(row, NOON - timedelta(days=1)), ("OPEN", None))
        self.assertEqual(current_recruitment(row, NOON), ("OPEN", "DEADLINE_TODAY_TIME_UNKNOWN"))
        self.assertEqual(current_recruitment(row, NOON + timedelta(days=1)), ("CLOSED", None))
        self.assertEqual(current_recruitment({**row, "program_start": None}, NOON), ("UNKNOWN", None))
        poster["quote"] += "\n2차 | 2026. 12. 01. (화) 17:00~"
        self.assertEqual(current_recruitment(row, NOON), ("UNKNOWN", None))

    def test_confirmed_activity_scopes_exclude_metadata_and_results(self):
        for field, quote, expected in (
            ("event_schedule", "일시: 2026년 11월 30일(월) 14:00", "OPEN"),
            ("location", "일자 및 장소 : 2026 년 11 월 30 일 ( 월 ) 16:30~ 인문 512 호", "OPEN"),
            ("location", "장소: 2026년 11월 30일", "UNKNOWN"),
            ("event_schedule", "수정 일시: 2026년 11월 30일(월) 14:00", "UNKNOWN"),
            ("event_schedule", "결과 발표 : 2026년 11월 30일(월)", "UNKNOWN"),
            ("event_schedule", "일시: 2026. 11. 29. ~ 2026. 11. 30.", "UNKNOWN"),
        ):
            with self.subTest(quote=quote):
                row = self.activity_record()
                row["evidence"] = {"luna_full": {"facts": [
                    {"field": field, "scope": "program", "source": "html", "status": "CONFIRMED", "quote": quote},
                ]}}
                self.assertEqual(current_recruitment(row, NOON)[0], expected)

    def test_schedule_details_use_only_program_dates_and_respect_application_evidence(self):
        row = self.activity_record()
        row["evidence"] = {}
        row["schedule_details"] = [{"kind": "program_session", "source": "detail_body", "start": "2026-11-30"}]
        self.assertEqual(current_recruitment(row, NOON), ("OPEN", "DEADLINE_TODAY_TIME_UNKNOWN"))
        row["schedule_details"].append({"kind": "apply_session", "source": "detail_body", "start": "2026-11-29"})
        self.assertEqual(current_recruitment(row, NOON), ("UNKNOWN", None))
        row["schedule_details"] = [{"kind": "document", "source": "detail_body", "start": "2026-11-30"}]
        self.assertEqual(current_recruitment(row, NOON), ("UNKNOWN", None))

    def record(self, start, end, end_time=None):
        return {"title": "프로그램", "recruitment_status": "UNKNOWN", "apply_start": start, "apply_end": end,
                "apply_end_time": end_time, "verification_status": "PENDING", "activity_status": "COMPLETED",
                "evidence": {"schedule": {"candidates": {"apply": [{"source": "detail",
                    "start": start.isoformat() if start else None, "end": end.isoformat(),
                    "end_time": end_time.isoformat() if end_time else None}]}}}}

    def test_clock_transitions_are_independent_of_review_and_activity(self):
        record = self.record(date(2026, 11, 29), NOON.date(), time(17))
        self.assertEqual(current_recruitment(record, NOON), ("OPEN", "DEADLINE_TODAY"))
        self.assertEqual(next_recruitment_transition(trusted_context(record), NOON), NOON + timedelta(hours=5))
        self.assertEqual(current_recruitment(record, NOON + timedelta(hours=5)), ("CLOSED", None))
        self.assertEqual(record["activity_status"], "COMPLETED")
        self.assertEqual(record["verification_status"], "PENDING")

    def test_date_only_and_unanchored_future_deadline(self):
        same_day = self.record(date(2026, 11, 29), NOON.date())
        self.assertEqual(current_recruitment(same_day, NOON), ("UNKNOWN", "DEADLINE_TODAY_TIME_UNKNOWN"))
        self.assertEqual(recruitment_priority(*current_recruitment(same_day, NOON)), 2)
        self.assertEqual(current_recruitment(same_day, NOON + timedelta(days=1)), ("CLOSED", None))
        prospective = self.record(None, date(2026, 12, 2))
        self.assertEqual(current_recruitment(prospective, NOON), ("UNKNOWN", None))
        self.assertEqual(recruitment_state(Period(end=NOON.date()), live_status="접수중", now=NOON)[0], "OPEN")

    def test_scholarship_limit_is_not_recruitment_method(self):
        status, _, _ = recruitment_state(Period(date(2026, 11, 30), date(2026, 12, 3)),
                                         text="기숙사 장학금 선착순 20명", now=NOON)
        self.assertEqual(status, "OPEN")

    def test_conflicts_stay_unknown_but_actual_closed_notice_wins(self):
        row = self.record(date(2026, 11, 29), date(2026, 12, 1))
        schedule = row["evidence"]["schedule"]
        schedule["conflicts"] = {"apply": ["different"]}
        self.assertEqual(current_recruitment(row, NOON)[0], "UNKNOWN")
        schedule["recruitment_status"] = {"source": "notice_text", "value": "CANCELLED"}
        self.assertEqual(current_recruitment(row, NOON)[0], "CANCELLED")
