-- Review and apply separately. Provision the dedicated LOGIN role
-- suon_ai_runner before applying. Insert the ledger marker only after review.
BEGIN;

CREATE SCHEMA suon_ai;
REVOKE ALL ON SCHEMA suon_ai FROM PUBLIC;

CREATE TABLE suon_ai.ledger_state (
    singleton boolean PRIMARY KEY CHECK (singleton),
    identity uuid NOT NULL UNIQUE,
    version integer NOT NULL CHECK (version = 1)
);

CREATE TABLE suon_ai.auto_billing (
    revision text PRIMARY KEY,
    day text NOT NULL,
    reason text NOT NULL,
    reserve bigint NOT NULL CHECK (reserve >= 0),
    actual bigint CHECK (actual >= 0),
    status text NOT NULL,
    account_id text,
    plan_key text UNIQUE
);
CREATE INDEX auto_billing_day_account ON suon_ai.auto_billing (day, account_id);
CREATE INDEX auto_billing_unconfirmed ON suon_ai.auto_billing (revision)
    WHERE actual IS NULL OR status = 'BOUND_EXCEEDED';

CREATE TABLE suon_ai.auto_account_balance (
    account_id text PRIMARY KEY,
    provider_used bigint NOT NULL CHECK (provider_used >= 0),
    remaining bigint NOT NULL CHECK (remaining >= 0),
    checked_at double precision NOT NULL
);

CREATE TABLE suon_ai.cache (
    key text PRIMARY KEY,
    result text NOT NULL,
    saved double precision NOT NULL
);

GRANT USAGE ON SCHEMA suon_ai TO suon_ai_runner;
GRANT SELECT ON ALL TABLES IN SCHEMA suon_ai TO suon_ai_runner;
GRANT INSERT, UPDATE ON suon_ai.auto_account_balance, suon_ai.cache TO suon_ai_runner;
GRANT INSERT ON suon_ai.auto_billing TO suon_ai_runner;
GRANT UPDATE (actual, status) ON suon_ai.auto_billing TO suon_ai_runner;

COMMIT;
