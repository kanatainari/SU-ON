"""Incremental, budgeted Luna enrichment for the integrated crawler."""

from copy import deepcopy
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
import logging
import os
from pathlib import Path
import re
import sqlite3
import time
import unicodedata

from .ai_parser import (AIError, AI_MODEL, BazeClient, ENV_FILE, apply_result, completion_payload, digest, plan_analysis,
                        strict_json, trial_estimate, units, validate_response, wire)
from .ai_holds import BILLING_REVIEW_HOLD, held_program_id
from .date_parser import SEOUL
from .catalog_sources import DSML_SITE
from .info_extractor import Fact


@dataclass(frozen=True)
class BazeAccount:
    client: BazeClient
    identity: str
    profile: dict
    daily_limit: int


def configured_auto_update(profile, *, daily_limit):
    from dotenv import dotenv_values

    settings = {**dotenv_values(ENV_FILE, interpolate=False), **os.environ}
    limit = units(daily_limit)
    path = (Path(settings["SUON_AI_LEDGER"]) if settings.get("SUON_AI_LEDGER")
            else Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".cache") / "suon" / "baze.sqlite3")
    accounts, seen, account_ids = [], set(), set()
    numbered = sorted((name for name in settings if re.fullmatch(r"BAZE_API_KEY_[1-9]\d*", name)),
                      key=lambda name: int(name.rsplit("_", 1)[1]))
    # A legacy key remains usable after the numbered keys, with duplicates removed.
    for name in [*numbered, "BAZE_API_KEY"]:
        key = (settings.get(name) or "").strip()
        if not key or key in seen or (settings.get("BAZE_MODEL") or AI_MODEL) != AI_MODEL:
            continue
        seen.add(key)
        suffix = name.removeprefix("BAZE_API_KEY")
        label = (settings.get(f"BAZE_ACCOUNT_ID{suffix}") or "").strip()
        identity = digest(["baze-account-label", label] if label else ["baze-api-key", key])
        if identity in account_ids:
            continue
        account_ids.add(identity)
        pricing = (profile.get("accounts") or {}).get(label, {}) if label else {}
        account_limit = pricing.get("daily_credits", settings.get(f"BAZE_ACCOUNT_DAILY_CREDITS{suffix}"))
        accounts.append(BazeAccount(BazeClient(key, retries=False), identity,
                                    pricing.get("pricing", profile),
                                    limit if account_limit in (None, "") else units(account_limit)))
    hosted = settings.get("GITHUB_ACTIONS") == "true"
    postgres = None
    if settings.get("SUON_AI_DATABASE_URL"):
        from .ai_ledger import PostgresLedger

        postgres = PostgresLedger(settings["SUON_AI_DATABASE_URL"], settings.get("SUON_AI_LEDGER_ID") or "")
    if hosted and postgres is None:
        raise AIError("PERSISTENT_LEDGER_REQUIRED")
    return AutoUpdate(None, path, profile, accounts=accounts, daily_limit=daily_limit, postgres=postgres)


def revision(record, body):
    evidence = record.get("evidence") or {}
    images = (evidence.get("ocr") or {}).get("images") or []
    posters = [x for x in images if not x.get("attachment") and
               (x.get("url") or x.get("inline") or x.get("reason"))]
    if any(not x.get("hash") for x in posters):
        return None
    text = re.sub(r"</?(?:p|div|span|br|strong|b|em|a|ul|ol|li|table|tr|td|th)\b[^>]*>", "",
                  unicodedata.normalize("NFKC", body), flags=re.I)
    text = re.sub(r"https?://[^\s<>]+", "", text)
    text = "".join(text.split())
    hashes = sorted({x["hash"] for x in posters})
    return {"body":digest(text),"posters":digest(hashes)}


class AutoUpdate:
    def __init__(self, client, ledger, profile, *, accounts=None, daily_limit=50, clock=time.time,
                 require_existing_ledger=False, postgres=None):
        self.ledger = Path(ledger)
        self.postgres = postgres
        self.limit, self.clock = units(daily_limit), clock
        self.accounts = list(accounts) if accounts is not None else (
            [BazeAccount(client, digest(["baze-api-key", client.api_key]), profile, self.limit)]
            if client and client.api_key else []
        )
        self.require_existing_ledger = require_existing_ledger
        self.blocked = None

    def enrich(self, record, previous, body):
        evidence = record["evidence"]
        prior = (previous or {}).get("evidence") or {}
        old = prior.get("auto_update") or {}
        if program_id := held_program_id(record, previous):
            prior_status = old.get("prior_status") if old.get("status") == "HELD" else old.get("status")
            evidence["auto_update"] = {**old, "status": "HELD", "reason": BILLING_REVIEW_HOLD,
                                       "hold_program_id": program_id, "prior_status": prior_status,
                                       "prior_reason": old.get("prior_reason") if old.get("status") == "HELD"
                                       else old.get("reason")}
            return
        if old.get("status") == "HELD" and old.get("reason") == BILLING_REVIEW_HOLD:
            old = {**old, "status": old.get("prior_status"), "reason": old.get("prior_reason"),
                   "hold_program_id": None, "prior_status": None, "prior_reason": None}
            evidence["auto_update"] = old
        if record.get("site") == DSML_SITE:
            return
        source = revision(record, body)
        if source is None:
            return
        if previous and not old.get("source"):
            evidence["auto_update"] = {"source":source,"status":"BASELINE"}
            return
        if old.get("source") == source and old.get("status") != "PENDING":
            return
        identity = digest([record["notice_id"], source])
        # Plan against established values so the result only fills missing information.
        working = {**record, **{k:v for k,v in (previous or {}).items()
                               if k not in {"evidence","review_reasons"} and v}}
        working["evidence"] = deepcopy(evidence)
        observations = (evidence.get("information") or {}).get("fields") or {}
        facts = [Fact(field, x.get("label",""), x["raw"], x["source"], x.get("method",""))
                 for field, rows in observations.items() for x in rows if x.get("raw") and x.get("source")]
        decision = (evidence.get("classification") or {}).get("decision")
        plan, reason = plan_analysis(working, decision, body=body, facts=facts)
        trigger = "NEW" if not previous else "CONTENT_CHANGED"
        state = {"source":source,"status":"PENDING","reason":reason}
        evidence["auto_update"] = state
        if not plan:
            return
        try:
            result, charged, cached = self.submit(plan, identity, trigger)
            apply_result(working, plan, result, cached=cached)
            ai = evidence.get("ai") or {}
            for field, item in working["evidence"]["ai"].items():
                if item.get("accepted") and not record.get(field) and not (previous or {}).get(field) and field in working:
                    record[field] = working[field]
            preserved = {key:item for key,item in (prior.get("ai") or {}).items() if item.get("accepted")}
            evidence["ai"] = {**(prior.get("ai") or {}), **ai, **working["evidence"]["ai"], **preserved}
            state.update(status="CACHED" if cached else "ANALYZED", reason=trigger)
            logging.info("incremental_ai notice=%s reason=%s calls=%s credits=%.4f",
                         record["notice_id"],trigger,0 if cached else 1,charged/10000)
        except (AIError, sqlite3.Error, OSError, KeyError, ValueError, TypeError, IndexError, AttributeError) as error:
            state["reason"] = str(error) if isinstance(error,AIError) else type(error).__name__
            if state["reason"] in {"AUTH", "PERMISSION", "RATE"}:
                self.blocked = state["reason"]
            billed = self.attempted(identity)
            state["status"] = "FAILED" if billed else "PENDING"
            logging.warning("incremental_ai notice=%s reason=%s trigger=%s status=%s attempts=%s credits=%s",
                            record["notice_id"],state["reason"],trigger,state["status"],int(bool(billed)),
                            billed[0]/10000 if billed and billed[0] is not None else "unconfirmed" if billed else 0)

    def attempted(self, identity):
        if not self.postgres and not self.ledger.is_file():
            return False
        try:
            with self._connection() as db:
                return db.execute("SELECT actual FROM auto_billing WHERE revision=?",(identity,)).fetchone()
        except (AIError, sqlite3.Error, OSError):
            return False

    def _connection(self):
        return self.postgres.connect() if self.postgres else closing(sqlite3.connect(self.ledger, timeout=5))

    @contextmanager
    def _transaction(self, db, *, reserve=False):
        if self.postgres:
            with db.transaction(reserve=reserve):
                yield
            return
        with db:
            if reserve:
                db.execute("BEGIN IMMEDIATE")
                columns = {row[1] for row in db.execute("PRAGMA table_info(auto_billing)")}
                if "account_id" not in columns:
                    db.execute("ALTER TABLE auto_billing ADD COLUMN account_id TEXT")
                if "plan_key" not in columns:
                    db.execute("ALTER TABLE auto_billing ADD COLUMN plan_key TEXT")
            yield

    def _select_account(self, db, day, used, payload):
        if not self.accounts:
            raise AIError("ACCOUNT_PRICING_UNAVAILABLE")
        exhausted = "ACCOUNT_DAILY_LIMIT"
        noop = lambda: None
        for account in self.accounts:
            if not account.profile:
                raise AIError("ACCOUNT_PRICING_UNAVAILABLE")
            account_used = db.execute(
                "SELECT coalesce(sum(actual),0) FROM auto_billing WHERE day=? AND (account_id=? OR account_id IS NULL)",
                (day, account.identity),
            ).fetchone()[0]
            if account_used >= account.daily_limit:
                continue
            models = account.client.call("models", throttle=noop)
            model = next((m for m in models.get("data", []) if m.get("id") == AI_MODEL), {})
            estimate, _ = trial_estimate(payload, models, model, account.profile)
            if not estimate or used + estimate > self.limit:
                raise AIError("DAILY_LIMIT")
            if account_used + estimate > account.daily_limit:
                continue
            balance = account.client.monthly_balance(account.client.call("credits", throttle=noop))
            provider_used = units(balance.get("used"), code="UNCONFIRMED_USAGE")
            remaining = units(balance.get("remaining"), code="CREDIT_BALANCE")
            db.execute("""INSERT INTO auto_account_balance VALUES (?,?,?,?)
                       ON CONFLICT(account_id) DO UPDATE SET provider_used=excluded.provider_used,
                       remaining=excluded.remaining, checked_at=excluded.checked_at""",
                       (account.identity, provider_used, remaining, self.clock()))
            if remaining >= estimate:
                return account, estimate, None
            exhausted = "CREDIT_INSUFFICIENT"
        return None, None, exhausted

    def submit(self, plan, identity, reason):
        if not self.postgres:
            if self.require_existing_ledger and (not self.ledger.is_file() or not self.ledger.stat().st_size):
                raise AIError("PERSISTENT_LEDGER_REQUIRED")
            self.ledger.parent.mkdir(parents=True,exist_ok=True)
        with self._connection() as db:
            if not self.postgres:
                if self.require_existing_ledger and not db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='auto_billing'"
                ).fetchone():
                    raise AIError("PERSISTENT_LEDGER_REQUIRED")
                db.executescript("""
                CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, result TEXT, saved REAL);
                CREATE TABLE IF NOT EXISTS auto_billing (
                    revision TEXT PRIMARY KEY, day TEXT, reason TEXT, reserve INTEGER, actual INTEGER, status TEXT
                );
                CREATE TABLE IF NOT EXISTS auto_account_balance (
                    account_id TEXT PRIMARY KEY, provider_used INTEGER NOT NULL,
                    remaining INTEGER NOT NULL, checked_at REAL NOT NULL
                );
            """)
            cached=db.execute("SELECT result FROM cache WHERE key=?",(plan.key,)).fetchone()
            if cached:
                return validate_response(plan,strict_json(cached[0])),0,True
            if db.execute("SELECT 1 FROM auto_billing WHERE revision=?",(identity,)).fetchone():
                raise AIError("ALREADY_ATTEMPTED")
            if self.blocked:
                raise AIError(self.blocked)
            now=datetime.fromtimestamp(self.clock(),SEOUL)
            if now.hour==23 and now.minute>=58:
                raise AIError("DAILY_WINDOW_CLOSING")
            day=now.date().isoformat()
            payload=completion_payload(plan)
            noop=lambda:None
            with self._transaction(db, reserve=True):
                cached = db.execute("SELECT result FROM cache WHERE key=?", (plan.key,)).fetchone()
                if cached:
                    return validate_response(plan, strict_json(cached[0])), 0, True
                if db.execute("SELECT 1 FROM auto_billing WHERE revision=? OR plan_key=?",
                              (identity, plan.key)).fetchone():
                    raise AIError("ALREADY_ATTEMPTED")
                if db.execute("SELECT 1 FROM auto_billing WHERE actual IS NULL OR status='BOUND_EXCEEDED' LIMIT 1").fetchone():
                    raise AIError("UNCONFIRMED_USAGE")
                used=db.execute("SELECT coalesce(sum(actual),0) FROM auto_billing WHERE day=?",(day,)).fetchone()[0]
                if used>=self.limit:
                    raise AIError("DAILY_LIMIT")
                account, estimate, unavailable = self._select_account(db, day, used, payload)
                if account:
                    reserved_at = datetime.fromtimestamp(self.clock(), SEOUL)
                    if reserved_at.date() != now.date() or (reserved_at.hour == 23 and reserved_at.minute >= 58):
                        raise AIError("DAILY_WINDOW_CLOSING")
                    db.execute("""INSERT INTO auto_billing
                               (revision,day,reason,reserve,actual,status,account_id,plan_key)
                               VALUES (?,?,?,?,NULL,'SUBMITTED',?,?)""",
                               (identity,day,reason,estimate,account.identity,plan.key))
            if unavailable:
                raise AIError(unavailable)
            try:
                response = account.client.call("chat/completions", payload=payload, throttle=noop)
            except AIError as error:
                with self._transaction(db):
                    db.execute("UPDATE auto_billing SET status=? WHERE revision=?", (str(error), identity))
                raise
            billed=response.get("billing") or {}
            actual=units(billed.get("deducted_credit"),code="UNCONFIRMED_USAGE")
            with self._transaction(db):
                db.execute("UPDATE auto_billing SET actual=?,status=? WHERE revision=?",
                           (actual,"BOUND_EXCEEDED" if actual>estimate else "RECEIVED",identity))
            if actual>estimate:
                raise AIError("BOUND_EXCEEDED")
            choice=response["choices"][0]
            if choice.get("finish_reason")!="stop":
                raise AIError("MODEL_OUTPUT")
            result=validate_response(plan,strict_json(choice["message"]["content"]))
            with self._transaction(db):
                db.execute("""INSERT INTO cache VALUES (?,?,?)
                           ON CONFLICT(key) DO UPDATE SET result=excluded.result, saved=excluded.saved""",
                           (plan.key,wire(result),self.clock()))
                db.execute("UPDATE auto_billing SET status='VALIDATED' WHERE revision=?",(identity,))
            return result,actual,False
