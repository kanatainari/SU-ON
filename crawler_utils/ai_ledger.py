"""PostgreSQL persistence for the hosted crawler's incremental Luna ledger."""

from contextlib import contextmanager
from uuid import UUID

import psycopg

from .ai_parser import AIError
from .storage import supabase_url


class PostgresLedger:
    def __init__(self, database_url, ledger_id):
        self.url = supabase_url(database_url).set(drivername="postgresql")
        if self.url.port not in (None, 5432):
            raise AIError("LEDGER_SESSION_CONNECTION_REQUIRED")
        self.identity = UUID(ledger_id)

    @contextmanager
    def connect(self):
        try:
            with psycopg.connect(
                self.url.render_as_string(hide_password=False),
                autocommit=True, connect_timeout=10, sslmode="verify-full", sslrootcert="system",
            ) as connection:
                connection.execute("SET search_path TO suon_ai, pg_catalog")
                connection.execute("SET synchronous_commit TO on")
                connection.execute("SET statement_timeout TO '15s'")
                self.verify(connection)
                yield LedgerConnection(connection)
        except psycopg.Error:
            raise AIError("PERSISTENT_LEDGER_UNAVAILABLE") from None

    def verify(self, connection):
        marker = connection.execute("SELECT identity, version FROM ledger_state WHERE singleton").fetchone()
        if marker != (self.identity, 1):
            raise AIError("PERSISTENT_LEDGER_REQUIRED")
        # Validate all tables before any BAZE preflight.
        connection.execute("SELECT revision, day, reserve, actual, status, account_id, plan_key FROM auto_billing LIMIT 0")
        connection.execute("SELECT key, result, saved FROM cache LIMIT 0")
        connection.execute("SELECT account_id, provider_used, remaining, checked_at FROM auto_account_balance LIMIT 0")


class LedgerConnection:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, sql, params=()):
        return self.connection.execute(sql.replace("?", "%s"), params)

    @contextmanager
    def transaction(self, *, reserve=False):
        with self.connection.transaction():
            if reserve and not self.connection.execute(
                "SELECT pg_try_advisory_xact_lock(126973371, 1)"
            ).fetchone()[0]:
                raise AIError("LEDGER_BUSY")
            yield
