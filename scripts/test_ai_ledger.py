"""Offline checks for the hosted Luna ledger and its failure modes."""

from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
from uuid import UUID

import psycopg

from crawler_utils.ai_ledger import PostgresLedger
from crawler_utils.ai_parser import AIError, units
from crawler_utils.auto_update import AutoUpdate, BazeAccount, configured_auto_update
from crawler_utils.date_parser import SEOUL
from scripts.test_auto_update import BODY, Gateway, record


LEDGER_ID = UUID("afdc2e12-8fb7-410d-8ebd-78cc9aef67c4")
TEST_URL = "postgresql://test:mock-only@offline.pooler.supabase.com:5432/postgres"


class PostgresLedgerTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.ledger = PostgresLedger(TEST_URL, str(LEDGER_ID))
        self.db = MagicMock()
        self.db.__enter__.return_value = self.db
        self.marker = (LEDGER_ID, 1)
        self.locked = True
        self.rows = {}
        self.committed = set()
        self.established = datetime(2026, 12, 3, 12, tzinfo=SEOUL).timestamp()
        self.db.execute.side_effect = self.execute
        self.db.transaction.return_value.__exit__.side_effect = self.finish_transaction
        self.gateway = Gateway()
        self.account = BazeAccount(self.gateway, "mock-account", {"mock": True}, units(50))

    def execute(self, query, params=()):
        output = MagicMock()
        row = None
        if "FROM ledger_state" in query:
            row = self.marker
        elif "pg_try_advisory_xact_lock" in query:
            row = (self.locked,)
        elif "OR plan_key" in query:
            row = (None,) if params[0] in self.rows else None
        elif "WHERE revision=%s" in query and query.startswith("SELECT"):
            row = ((None,) if query.startswith("SELECT actual") else (1,)) if params[0] in self.rows else None
        elif "sum(actual)" in query:
            row = (0,)
        elif "actual IS NULL" in query:
            row = (1,) if self.rows else None
        elif "INSERT INTO auto_billing" in query:
            self.rows[params[0]] = params
        output.fetchone.return_value = row
        return output

    def finish_transaction(self, exc_type, *_):
        if exc_type is None:
            self.committed.update(self.rows)
        return False

    def updater(self):
        return AutoUpdate(None, Path(self.folder.name) / "unused.db", {}, accounts=[self.account],
                          postgres=self.ledger, clock=lambda: self.established)

    def test_postgresql_commits_before_dispatch_and_rejects_duplicate_after_restart(self):
        real_call = self.gateway.call

        def call(name, **kwargs):
            if name == "chat/completions":
                self.assertEqual(len(self.committed), 1)
                raise AIError("READ_TIMEOUT")
            return real_call(name, **kwargs)

        with patch("psycopg.connect", return_value=self.db) as connect, patch.object(
            self.gateway, "call", side_effect=call
        ) as remote, patch("crawler_utils.auto_update.trial_estimate", return_value=(units(4), {})):
            self.updater().enrich(record(), None, BODY)
            self.updater().enrich(record(), None, BODY)
            self.updater().enrich(record("suwon_2"), None, BODY)
            self.assertEqual([c.args[0] for c in remote.call_args_list], ["models", "credits", "chat/completions"])
            self.assertEqual(connect.call_args.kwargs["sslmode"], "verify-full")

    def test_missing_marker_or_database_error_blocks_all_baze_requests(self):
        self.marker = None
        missing, unavailable = record(), record()
        with patch("psycopg.connect", return_value=self.db):
            self.updater().enrich(missing, None, BODY)
        with patch("psycopg.connect", side_effect=psycopg.OperationalError("sensitive details")):
            self.updater().enrich(unavailable, None, BODY)
        self.assertEqual(missing["evidence"]["auto_update"]["reason"], "PERSISTENT_LEDGER_REQUIRED")
        self.assertEqual(unavailable["evidence"]["auto_update"]["reason"], "PERSISTENT_LEDGER_UNAVAILABLE")
        self.assertEqual(self.gateway.routes, [])

    def test_reservation_lock_contention_blocks_baze(self):
        self.locked = False
        row = record()
        with patch("psycopg.connect", return_value=self.db):
            self.updater().enrich(row, None, BODY)
        self.assertEqual(row["evidence"]["auto_update"]["reason"], "LEDGER_BUSY")
        self.assertEqual(self.gateway.routes, [])

    def test_hosted_runner_does_not_fall_back_to_sqlite(self):
        with patch.dict("os.environ", {"GITHUB_ACTIONS": "true", "SUON_AI_LEDGER": "temporary.db"}, clear=True), patch(
            "dotenv.dotenv_values", return_value={}
        ):
            with self.assertRaisesRegex(AIError, "PERSISTENT_LEDGER_REQUIRED"):
                configured_auto_update({}, daily_limit=8)

    def test_transaction_pooler_configuration_is_rejected(self):
        with self.assertRaisesRegex(AIError, "LEDGER_SESSION_CONNECTION_REQUIRED"):
            PostgresLedger(TEST_URL.replace(":5432", ":6543"), str(LEDGER_ID))


if __name__ == "__main__":
    unittest.main()
