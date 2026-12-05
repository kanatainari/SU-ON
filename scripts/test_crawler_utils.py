"""Common-model tests using legacy fixtures and in-memory records."""

from dataclasses import fields
from datetime import date, datetime, time, timezone
import unittest

from crawler_utils import Program, normalize_program, validate_program
from crawler_utils.normalizer import check_legacy_snapshot
from scripts.migrate_programs import hash_id, load_records, prepare_rows


BASE = {
    "notice_id": "suwon_667_42",
    "site": "수원대 통합공지",
    "title": "프로그램 안내",
    "link": "https://www.suwon.ac.kr/index.html?act=view&bbsno=42",
}


class CrawlerUtilsTests(unittest.TestCase):
    def test_common_model_does_not_assign_new_id_or_crawl_times(self):
        result = normalize_program(BASE)
        model = result.program
        self.assertIsInstance(model, Program)
        self.assertIsNone(model.id)
        self.assertIsNone(model.first_crawled_at)
        self.assertIsNone(model.last_crawled_at)
        self.assertEqual(model.verification_status, "PENDING")
        self.assertEqual((model.recruitment_status, model.activity_status), ("UNKNOWN", "UNKNOWN"))
        self.assertEqual(result.issues, ())
        self.assertEqual(validate_program(model, source=BASE), ())
        self.assertEqual(normalize_program(BASE, program_id=42).program.id, 42)

    def test_blank_and_list_normalization_without_fabricated_values(self):
        model = normalize_program(dict(
            BASE, title="  프로그램 안내 \n", location="  ", capacity="", target="\t",
            categories=["  기술 ", " ", "연구"], extraction_method=" HTML ",
            application_url=" ", category=" ",
        )).program
        self.assertEqual(model.title, BASE["title"])
        self.assertEqual(model.notice_id, BASE["notice_id"])
        self.assertEqual(model.link, BASE["link"])
        for name in ("location", "capacity", "target", "application_url", "category"):
            self.assertIsNone(getattr(model, name))
        self.assertEqual(model.categories, ["기술", "연구"])
        self.assertEqual(model.extraction_method, ["HTML"])
        self.assertEqual(model.evidence["source_record"]["categories"][0], "  기술 ")

    def test_dates_times_and_timestamps(self):
        source = dict(
            BASE, created_at=" 2026-11-29 ", apply_start=date(2026, 12, 1),
            apply_start_time="09:30", apply_end_time=time(17, 30),
            first_crawled_at="2026-11-29T10:15:00+09:00",
            updated_at=datetime(2026, 11, 29, tzinfo=timezone.utc),
        )
        result = normalize_program(source)
        model = result.program
        self.assertEqual(result.issues, ())
        self.assertEqual(model.created_date, date(2026, 11, 29))
        self.assertEqual(model.apply_start, date(2026, 12, 1))
        self.assertEqual(model.apply_start_time, time(9, 30))
        self.assertEqual(model.apply_end_time, time(17, 30))
        self.assertEqual(model.first_crawled_at.isoformat(), "2026-11-29T10:15:00+09:00")
        self.assertEqual(model.updated_at, source["updated_at"])
        self.assertEqual(model.evidence["source_record"]["apply_start"], "2026-12-01")

    def test_invalid_and_reversed_dates_keep_program_and_source_values(self):
        source = dict(
            BASE, created_at="2026-02-30", apply_start="2026-05-02", apply_end="2026-05-01",
            program_start="2026-06-02", program_end="2026-06-01",
            apply_start_time="09:00+09:00", updated_at="2026-11-29T09:00:00",
        )
        result = normalize_program(source, program_id=42)
        model = result.program
        self.assertEqual(model.id, 42)
        self.assertEqual(model.verification_status, "PENDING")
        self.assertEqual({issue.category for issue in result.issues}, {"date"})
        self.assertEqual(set(model.review_reasons), {
            "INVALID_DATE", "INVALID_TIME", "INVALID_TIMESTAMP",
            "INVALID_APPLY_DATE_RANGE", "INVALID_PROGRAM_DATE_RANGE",
        })
        for name in ("created_date", "apply_start", "apply_end", "program_start", "program_end",
                     "apply_start_time", "updated_at"):
            self.assertIsNone(getattr(model, name))
            self.assertEqual(model.evidence["invalid_dates"][name], source.get(name, source["created_at"]))
        check_legacy_snapshot([source])

    def test_required_fields_ids_links_status_and_types(self):
        result = normalize_program({
            "notice_id": "suwon_ 42", "title": " ", "link": "javascript:void(0)",
            "capacity": 10, "categories": ["기술", 3], "attachments": {"bad": {1}},
            "recruitment_status": "invalid", "activity_status": "invalid",
            "verification_status": "VERIFIED", "id": True,
        })
        issues = {(issue.category, issue.field, issue.code) for issue in result.issues}
        self.assertIn(("missing", "title", "REQUIRED_FIELD"), issues)
        self.assertIn(("missing", "site", "REQUIRED_FIELD"), issues)
        self.assertIn(("format", "notice_id", "INVALID_NOTICE_ID"), issues)
        self.assertIn(("format", "link", "INVALID_URL"), issues)
        self.assertIn(("format", "capacity", "INVALID_TEXT"), issues)
        self.assertIn(("format", "categories", "INVALID_TEXT_LIST"), issues)
        self.assertIn(("format", "attachments", "INVALID_JSON"), issues)
        self.assertIn(("format", "id", "INVALID_ID"), issues)
        for name in ("recruitment_status", "activity_status", "verification_status"):
            self.assertIn(("format", name, "INVALID_STATUS"), issues)
        self.assertEqual(result.program.verification_status, "PENDING")
        self.assertEqual(normalize_program(dict(BASE, recruitment_status="OPEN")).program.recruitment_status, "OPEN")
        self.assertIn("CONFLICTING_ID", {
            issue.code for issue in normalize_program(dict(BASE, id=1), program_id=2).issues
        })
        with self.assertRaisesRegex(RuntimeError, "title/REQUIRED_FIELD"):
            check_legacy_snapshot([dict(BASE, title="")])

    def test_legacy_schedule_evidence_errors_and_unknown_keys(self):
        source = dict(
            BASE, status="진행중", schedule_note="원문 참고",
            schedule_evidence={"apply": " 접수 원문 ", "program": "활동 원문"},
            schedule_errors={"apply": "UNKNOWN_YEAR"},
            evidence={"extractor": ["html"]}, extra_field={"items": [42]},
        )
        result = normalize_program(source)
        model = result.program
        self.assertEqual(model.apply_period_raw, " 접수 원문 ")
        self.assertEqual(model.program_period_raw, "활동 원문")
        self.assertEqual(model.evidence["schedule_evidence"], source["schedule_evidence"])
        self.assertEqual(model.evidence["schedule_errors"], source["schedule_errors"])
        self.assertEqual(model.evidence["schedule_note"], "원문 참고")
        self.assertEqual(model.evidence["status"], "진행중")
        self.assertEqual(model.evidence["extractor"], ["html"])
        self.assertEqual(model.review_reasons, ["UNKNOWN_YEAR"])
        self.assertEqual(model.recruitment_status, "UNKNOWN")
        self.assertEqual(result.issues[0].category, "date")
        self.assertEqual(model.evidence["source_record"], source)
        model.evidence["source_record"]["extra_field"]["items"].append(43)
        self.assertEqual(source["extra_field"]["items"], [42])
        self.assertIn("SOURCE_RECORD_NOT_PRESERVED", {
            issue.code for issue in validate_program(model, source=source)
        })

    def test_mapping_for_each_legacy_site(self):
        for filename, _, source in load_records():
            if source["notice_id"] not in {
                "suwon_667_88542", "dsml_852_46",
                "career_Dd3mKysRpkVAQgRoZo2HfKZFk7PeiMSr5p04F3edOkp",
            }:
                continue
            with self.subTest(file=filename):
                model = normalize_program(source).program
                self.assertEqual(model.site, source["site"])
                self.assertEqual(model.notice_id, source["notice_id"])
                self.assertEqual(model.link, source["link"])
                self.assertEqual(model.created_date, date.fromisoformat(source["created_at"]))
                if "career" in filename:
                    self.assertEqual(model.target, source["target"])
                    self.assertIsNone(model.location)
                    self.assertIsNone(model.capacity)
                else:
                    self.assertEqual(model.program_period_raw, source["schedule_evidence"]["program"])

    def test_all_67_match_existing_notice_ids_and_migration_dates(self):
        records = list(load_records())
        previous_rows, _, _, errors, _ = prepare_rows(records)
        self.assertEqual(errors, [])
        by_notice = {row["notice_id"]: row for row in previous_rows}
        reports = [
            normalize_program(source, program_id=hash_id(source["notice_id"]))
            for _, _, source in records
        ]
        self.assertEqual(len(reports), 67)
        self.assertEqual(len({report.program.id for report in reports}), 67)
        self.assertEqual(
            [(issue.category, issue.code) for report in reports for issue in report.issues],
            [("date", "INVALID_PROGRAM_DATE_RANGE")],
        )
        date_fields = ("created_date", "apply_start", "apply_end", "program_start", "program_end")
        model_fields = {field.name for field in fields(Program)}
        for report, (_, _, source) in zip(reports, records, strict=True):
            model = report.program
            previous = by_notice[source["notice_id"]]
            self.assertLessEqual(previous.keys(), model_fields)
            for name in ("notice_id", "id", "link", "verification_status", *date_fields):
                self.assertEqual(getattr(model, name), previous[name])
            self.assertEqual(model.evidence["source_record"], source)


if __name__ == "__main__":
    unittest.main()
