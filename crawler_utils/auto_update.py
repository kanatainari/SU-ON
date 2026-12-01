"""Incremental, budgeted Luna enrichment for the integrated crawler."""

from copy import deepcopy
from contextlib import closing
from datetime import datetime
import logging
from pathlib import Path
import re
import sqlite3
import time
import unicodedata

from .ai_parser import (AIError, AI_MODEL, apply_result, completion_payload, digest, plan_analysis,
                        strict_json, trial_estimate, units, validate_response, wire)
from .date_parser import SEOUL
from .catalog_sources import DSML_SITE
from .info_extractor import Fact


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
    def __init__(self, client, ledger, profile, *, daily_limit=50, clock=time.time):
        self.client, self.ledger, self.profile = client, Path(ledger), profile
        self.limit, self.clock = units(daily_limit), clock

    def enrich(self, record, previous, body):
        if record.get("site") == DSML_SITE:
            return
        evidence = record["evidence"]
        source = revision(record, body)
        if source is None:
            return
        prior = (previous or {}).get("evidence") or {}
        old = prior.get("auto_update") or {}
        if previous and not old.get("source"):
            evidence["auto_update"] = {"source":source,"status":"BASELINE"}
            return
        if old.get("source") == source:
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
            billed = self.attempted(identity)
            state["status"] = "FAILED" if billed else "PENDING"
            logging.warning("incremental_ai notice=%s reason=%s trigger=%s status=%s attempts=%s credits=%s",
                            record["notice_id"],state["reason"],trigger,state["status"],int(bool(billed)),
                            billed[0]/10000 if billed and billed[0] is not None else "unconfirmed" if billed else 0)

    def attempted(self, identity):
        try:
            with closing(sqlite3.connect(self.ledger)) as db:
                return db.execute("SELECT actual FROM auto_billing WHERE revision=?",(identity,)).fetchone()
        except sqlite3.Error:
            return False

    def submit(self, plan, identity, reason):
        self.ledger.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.ledger,timeout=5)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, result TEXT, saved REAL);
                CREATE TABLE IF NOT EXISTS auto_billing (
                    revision TEXT PRIMARY KEY, day TEXT, reason TEXT, reserve INTEGER, actual INTEGER, status TEXT
                );
            """)
            cached=db.execute("SELECT result FROM cache WHERE key=?",(plan.key,)).fetchone()
            if cached:
                return validate_response(plan,strict_json(cached[0])),0,True
            if db.execute("SELECT 1 FROM auto_billing WHERE revision=?",(identity,)).fetchone():
                raise AIError("ALREADY_ATTEMPTED")
            if not self.client.api_key or not self.profile:
                raise AIError("ACCOUNT_PRICING_UNAVAILABLE")
            now=datetime.fromtimestamp(self.clock(),SEOUL)
            if now.hour==23 and now.minute>=58:
                raise AIError("DAILY_WINDOW_CLOSING")
            day=now.date().isoformat()
            payload=completion_payload(plan)
            noop=lambda:None
            with db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM auto_billing WHERE actual IS NULL OR status='BOUND_EXCEEDED' LIMIT 1").fetchone():
                    raise AIError("UNCONFIRMED_USAGE")
                used=db.execute("SELECT coalesce(sum(actual),0) FROM auto_billing WHERE day=?",(day,)).fetchone()[0]
                if used>=self.limit:
                    raise AIError("DAILY_LIMIT")
                models=self.client.call("models",throttle=noop)
                model=next((m for m in models.get("data",[]) if m.get("id")==AI_MODEL),{})
                estimate,_=trial_estimate(payload,models,model,self.profile)
                balance=self.client.monthly_balance(self.client.call("credits",throttle=noop))
                units(balance.get("used"),code="UNCONFIRMED_USAGE")
                if not estimate or used+estimate>self.limit or units(balance.get("remaining"))<estimate:
                    raise AIError("DAILY_LIMIT")
                if db.execute("SELECT 1 FROM auto_billing WHERE revision=?",(identity,)).fetchone():
                    raise AIError("ALREADY_ATTEMPTED")
                db.execute("INSERT INTO auto_billing VALUES (?,?,?,?,NULL,'SUBMITTED')",(identity,day,reason,estimate))
            response=self.client.call("chat/completions",payload=payload,throttle=noop)
            billed=response.get("billing") or {}
            actual=units(billed.get("deducted_credit"),code="UNCONFIRMED_USAGE")
            with db:
                db.execute("UPDATE auto_billing SET actual=?,status=? WHERE revision=?",
                           (actual,"BOUND_EXCEEDED" if actual>estimate else "RECEIVED",identity))
            if actual>estimate:
                raise AIError("BOUND_EXCEEDED")
            choice=response["choices"][0]
            if choice.get("finish_reason")!="stop":
                raise AIError("MODEL_OUTPUT")
            result=validate_response(plan,strict_json(choice["message"]["content"]))
            with db:
                db.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?)",(plan.key,wire(result),self.clock()))
                db.execute("UPDATE auto_billing SET status='VALIDATED' WHERE revision=?",(identity,))
            return result,actual,False
