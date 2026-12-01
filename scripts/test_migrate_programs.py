"""Tests for the legacy importer. No database writes are performed."""

from datetime import date
import json
import shutil
import subprocess
import unittest
from unittest.mock import MagicMock

from scripts.migrate_programs import (
    MAX_ID, ROOT, SOURCES, compare_existing, hash_id, load_records, plan_identity, prepare_rows,
)


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.records = list(load_records())
        self.rows, self.missing, self.duplicates, self.errors, self.reviews = prepare_rows(self.records)

    @unittest.skipUnless(shutil.which("node"), "Node.js is required for JavaScript parity")
    def test_id_parity_with_existing_frontend(self):
        # Freeze the original browser hash as a migration reference. Check the
        # current adapter retains those integers when returned by the API.
        result = subprocess.run(
            ["node", "-e", """
                const fs = require('node:fs');
                const vm = require('node:vm');
                const context = vm.createContext({window: {}, URL});
                for (const file of JSON.parse(process.argv[1])) {
                  vm.runInContext(fs.readFileSync(file, 'utf8'), context);
                }
                function legacyHash(text) {
                  let value = 0;
                  for (let i = 0; i < text.length; i++) value = ((value << 5) - value + text.charCodeAt(i)) | 0;
                  return Math.abs(value) + 1000;
                }
                vm.runInContext(fs.readFileSync('data.js', 'utf8'), context);
                const feed = context.window;
                const rows = [...feed.NOTICES_CAREER, ...feed.NOTICES_DSML, ...feed.NOTICES_SUWON];
                const probes = ['', '한글', '🎓', 'Aa', 'BB', 'polygenelubricants'];
                console.log(JSON.stringify({
                  ids: rows.map((row, index) => feed.SuonData.mapProgram({
                    id: legacyHash(row.notice_id), title: row.title, site: row.site,
                  }, index).id),
                  probes: probes.map(legacyHash),
                }));
            """, json.dumps([f"crawler_data/notices_{source}.js" for source in SOURCES])],
            cwd=ROOT, check=True, capture_output=True, encoding="utf-8",
        )
        actual = json.loads(result.stdout)
        expected = [hash_id(item["notice_id"]) for _, _, item in self.records]
        self.assertEqual(actual["ids"][:len(expected)], expected)
        self.assertEqual(len(set(expected)), 67)
        self.assertEqual(
            actual["probes"],
            [hash_id(value) for value in ("", "한글", "🎓", "Aa", "BB", "polygenelubricants")],
        )

    def test_source_validation(self):
        self.assertEqual(len(self.records), 67)
        self.assertEqual(len(self.rows), 67)
        self.assertEqual(self.duplicates, [])
        self.assertEqual(self.errors, [])
        self.assertEqual(len(self.reviews), 1)
        self.assertIn("INVALID_PROGRAM_DATE_RANGE", self.reviews[0])
        self.assertEqual(self.missing["location"], 67)
        self.assertEqual(self.missing["apply_end"], 17)
        self.assertTrue(all(row["verification_status"] == "PENDING" for row in self.rows))
        self.assertTrue(all(row["recruitment_status"] == "UNKNOWN" for row in self.rows))
        dsml = next(row for row in self.rows if row["notice_id"] == "dsml_852_46")
        self.assertIsNone(dsml["apply_end"])
        self.assertEqual(dsml["program_start"], date(2026, 11, 25))
        self.assertEqual(dsml["evidence"]["status"], "진행중")

    def test_reversed_ranges_preserve_original_dates_and_id(self):
        source, index, original = self.records[4]
        item = dict(original, apply_start="2026-04-02", apply_end="2026-04-01")
        rows, _, _, errors, reviews = prepare_rows([(source, index, item)])
        self.assertEqual(errors, [])
        self.assertEqual(len(reviews), 2)
        row, = rows
        self.assertEqual(row["id"], hash_id(original["notice_id"]))
        self.assertEqual(row["verification_status"], "PENDING")
        self.assertEqual(row["review_reasons"], [
            "INVALID_APPLY_DATE_RANGE", "INVALID_PROGRAM_DATE_RANGE",
        ])
        date_keys = ("apply_start", "apply_end", "program_start", "program_end")
        self.assertTrue(all(row[key] is None for key in date_keys))
        self.assertEqual(row["evidence"]["invalid_dates"], {key: item[key] for key in date_keys})

    def test_optional_location_and_capacity_are_preserved(self):
        source, index, original = self.records[0]
        item = dict(original, location="학생회관", capacity="20명")
        rows, *_ = prepare_rows([(source, index, item)])
        self.assertEqual(rows[0]["location"], item["location"])
        self.assertEqual(rows[0]["capacity"], item["capacity"])

    def test_duplicates_and_identity_conflicts(self):
        _, _, original = self.records[0]
        records = [("test", 1, original), ("test", 2, original)]
        rows, _, duplicates, errors, _ = prepare_rows(records)
        self.assertEqual((len(rows), len(duplicates), errors), (1, 1, []))
        row = rows[0]
        id_, notice = row["id"], row["notice_id"]
        self.assertEqual(compare_existing(rows, [(id_, notice)]), ([], [notice], []))
        for existing in ([(id_ + 1, notice)], [(id_, "other")]):
            candidates, duplicates, conflicts = compare_existing(rows, existing)
            self.assertEqual((candidates, duplicates, len(conflicts)), ([], [], 1))
        collision_records = [
            ("test", 1, dict(original, notice_id="Aa")),
            ("test", 2, dict(original, notice_id="BB")),
        ]
        self.assertIn("legacy ID collision", prepare_rows(collision_records)[3][0])

    def test_invalid_calendar_date_and_missing_notice(self):
        _, _, original = self.records[0]
        records = [
            ("test", 1, dict(original, apply_end="2026-02-30")),
            ("test", 2, dict(original, notice_id="")),
        ]
        rows, _, _, errors, _ = prepare_rows(records)
        self.assertEqual(rows, [])
        self.assertIn("invalid calendar date", errors[0])
        self.assertIn("notice_id: expected text", errors[1])

    def test_identity_plan_only_moves_forward(self):
        for last, called, max_id, expected, restart in [
            (1, False, 42, 43, True), (42, True, 42, 43, False), (99, False, 42, 99, False),
            (1, False, MAX_ID - 1, MAX_ID, True),
        ]:
            with self.subTest(last=last, called=called, max_id=max_id):
                connection = self.sequence_connection(last, called)
                current, next_id, remaining, sql = plan_identity(connection, max_id)
                self.assertEqual((current, next_id, remaining), (last + int(called), expected, MAX_ID - expected + 1))
                expected_sql = f'ALTER SEQUENCE "public"."programs_id_seq" RESTART WITH {expected}'
                self.assertEqual(sql, expected_sql if restart else None)
                connection.exec_driver_sql.assert_called_once_with(
                    'SELECT last_value, is_called FROM "public"."programs_id_seq"'
                )

    def test_identity_preflight_rejects_exhaustion_and_missing_ownership(self):
        with self.assertRaisesRegex(ValueError, "No next ID"):
            plan_identity(self.sequence_connection(1, False, maximum=2**63 - 1), MAX_ID)
        with self.assertRaisesRegex(ValueError, "No next ID"):
            plan_identity(self.sequence_connection(MAX_ID, True), 42)
        with self.assertRaisesRegex(ValueError, "cannot restart"):
            plan_identity(self.sequence_connection(1, False, can_restart=False), 42)

    @staticmethod
    def sequence_connection(last, called, maximum=MAX_ID, can_restart=True):
        connection = MagicMock()
        connection.execute.return_value.one.return_value = (
            "public", "programs_id_seq", 1, maximum, 1, False, can_restart,
        )
        connection.dialect.identifier_preparer.quote_identifier.side_effect = lambda name: f'"{name}"'
        connection.exec_driver_sql.return_value.one.return_value = (last, called)
        return connection


if __name__ == "__main__":
    unittest.main()
