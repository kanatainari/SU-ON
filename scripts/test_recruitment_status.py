from datetime import date, datetime, time, timedelta
import unittest

from crawler_utils.date_parser import Period, SEOUL, recruitment_state
from crawler_utils.recruitment import current_recruitment, next_recruitment_transition, recruitment_priority, trusted_context


NOON = datetime(2026, 11, 30, 12, tzinfo=SEOUL)


class RecruitmentTests(unittest.TestCase):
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
