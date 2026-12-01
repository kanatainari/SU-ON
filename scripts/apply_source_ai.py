"""Publish independently reviewed Luna summaries and scoped facts to the local catalog."""
from collections import Counter
from contextlib import closing
from datetime import datetime
from hashlib import sha256
import json
import sqlite3
from datetime import time

from crawler_utils.ai_parser import AI_MODEL, strict_json
from crawler_utils.source_ai_validation import FIELDS, OUTCOMES, compact, has_quote, judge_facts, missing_reason
from scripts.compare_source_ai import IDS, OUTPUT, PREVIEW, case, evidence_for, read, write


def apply():
    review = read(OUTPUT/"review.json")
    ledger = read(OUTPUT/"run.json")
    backup = PREVIEW.parent/"backups"/f"catalog-before-luna-v2-{datetime.now():%Y%m%d-%H%M%S}.db"
    backup.parent.mkdir(exist_ok=True)
    report, tally = [], Counter()
    with closing(sqlite3.connect(PREVIEW)) as db, closing(sqlite3.connect(backup)) as copied:
        db.row_factory=sqlite3.Row
        db.backup(copied)
        with db:
            db.execute("BEGIN IMMEDIATE")
            ids_before=db.execute("SELECT id,link FROM programs ORDER BY id").fetchall()
            for id in IDS:
                p,packet,extraction,*_=case(db,id)
                prior=json.loads(p["evidence"] or "{}")
                status=ledger["results"].get(str(id),{}).get("status")
                if status!="SUCCESS":
                    db.execute("""INSERT INTO program_evidence(program_id,field,status,source_ref,explanation)
                                  VALUES (?,?,?,?,?) ON CONFLICT(program_id,field) DO UPDATE SET
                                  status=excluded.status,source_ref=excluded.source_ref,explanation=excluded.explanation""",
                               (id,"luna_v2.analysis","ANALYSIS_FAILURE",f"luna-v2/{id}-receipt.json",status))
                    report.append(dict(id=id,site=p["site"],title=p["title"],status=status));continue
                proposal=strict_json(read(OUTPUT/f"{id}-response.json")["choices"][0]["message"]["content"])
                sources=evidence_for(p,packet,extraction)
                direct,deferred,conflicts=judge_facts(proposal,sources)
                selected=review.get(str(id),{})
                accepted=[]
                poster = selected.get("poster_review")
                if poster:
                    image = OUTPUT/f"{id}-review.jpg"
                    if sha256(image.read_bytes()).hexdigest()!=poster["sha256"]:
                        raise ValueError(f"Poster changed after review for {id}")
                    sources["poster"]=poster["transcription"]
                for index in selected.get("accept",[]):
                    original=proposal["facts"][index]
                    field,value,source,quote,scope=[original.get(k) for k in ("field","value","source","quote","scope")]
                    if field not in FIELDS or not has_quote(sources,source,quote):
                        raise ValueError(f"No independently verified quote for {id}:{index}")
                    accepted.append({**original,"status":"CONFIRMED","review":"SOURCE_COMPARISON"})
                for item in selected.get("poster_facts",[]):
                    if item["field"] not in FIELDS or not has_quote(sources,"poster",item["quote"]):
                        raise ValueError(f"Missing transcribed poster evidence for {id}")
                    accepted.append({**item,"source":"poster","scope":"program","status":"CONFIRMED",
                                     "review":"POSTER_TRANSCRIPTION"})
                outcomes={}
                for field in sorted(FIELDS):
                    result,proof=missing_reason(field,p,extraction,accepted,deferred)
                    if field in selected.get("states",{}):
                        override=selected["states"][field]
                        result,proof=override["status"],override["proof"]
                        if result not in OUTCOMES or not proof:
                            raise ValueError(f"Invalid state for {id}:{field}")
                    outcomes[field]={"status":result,"proof":proof}
                    tally[result]+=1
                summary=selected.get("summary")
                if summary and not accepted:
                    raise ValueError(f"Summary on {id} without accepted evidence")
                updates={}
                if summary and summary!=p["summary"]:
                    updates["summary"]=summary
                for field, corrected in selected.get("changes",{}).items():
                    if field not in {"application_method","location","organizer","target","capacity","benefits"}:
                        raise ValueError(f"Unexpected field {field}")
                    contributing=[item for item in accepted if item["field"]==field]
                    if not contributing or outcomes[field]["status"]=="CONFLICT":
                        raise ValueError(f"Unresolved change to {id}:{field}")
                    if not corrected.get("rationale"):
                        raise ValueError(f"Missing review rationale on {id}:{field}")
                    updates[field]=json.dumps(corrected["value"],ensure_ascii=False) if field=="benefits" else corrected["value"]
                scoped = selected.get("scope_correction")
                if scoped and p["apply_end"]:
                    source_facts = [fact for fact in accepted if fact["field"] in {"application_period", "submission_deadline"}]
                    section = scoped["source_section"]
                    if not has_quote(sources,"html",section) or scoped["marker"] not in section or not all(
                            any(compact(fact["quote"]) in compact(section) and fact["field"] == field for fact in source_facts)
                            for field in ("application_period", "submission_deadline")):
                        raise ValueError(f"No proof of distinct scope for {id}")
                    bound = time.fromisoformat(scoped["end_time"]).isoformat(timespec="minutes")
                    if not any(bound in fact["quote"] for fact in source_facts):
                        raise ValueError(f"No proof of submission time for {id}")
                    details = json.loads(p["schedule_details"] or "null") or []
                    details.append({"kind":"document", "session":scoped["marker"], "start":p["apply_start"],
                                    "end":p["apply_end"], "end_time":bound, "source":"reviewed_publisher"})
                    updates.update(apply_start=None, apply_end=None, apply_start_time=None, apply_end_time=None,
                                   recruitment_status="UNKNOWN", schedule_details=json.dumps(details,ensure_ascii=False))
                previous={**{key:p[key] for key in updates}, **(prior.get("luna_v2") or {}).get("previous",{})}
                audit={"model":AI_MODEL,"facts":accepted,"conflict_candidates":conflicts,"states":outcomes,
                       "deferred":deferred,"previous":previous,"corrections":selected.get("changes",{}),
                       "scope_correction":scoped,"poster_review":poster}
                for field, entry in outcomes.items():
                    db.execute("""INSERT INTO program_evidence(program_id,field,status,source_ref,explanation)
                                  VALUES (?,?,?,?,?) ON CONFLICT(program_id,field) DO UPDATE SET
                                  status=excluded.status,source_ref=excluded.source_ref,explanation=excluded.explanation""",
                               (id,"luna_v2."+field,entry["status"],"programs.evidence.luna_v2.states."+field,
                                str(entry["proof"])[:280] if entry["proof"] else None))
                db.execute("UPDATE programs SET "+",".join(f"{key}=?" for key in (*updates,"evidence"))+" WHERE id=?",
                           (*updates.values(),json.dumps({**prior,"luna_v2":audit},ensure_ascii=False),id))
                report.append(dict(id=id,site=p["site"],title=p["title"],status=status,
                                   confirmed_facts=len(accepted),strictly_matched=len(direct),
                                   deferred=len(deferred),previous_summary=previous.get("summary",p["summary"]),
                                   summary=summary,changes=list(previous)))
            if db.execute("SELECT id,link FROM programs ORDER BY id").fetchall()!=ids_before:
                raise RuntimeError("Original IDs or links changed")
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("Invalid evidence reference")
    write(OUTPUT/"review-result.json",{"rows":report,"outcomes":tally,"backup":str(backup)})
    print(dict(tally))
    for item in report:print(item["id"],item["status"],item.get("confirmed_facts"),item.get("changes"))


if __name__=="__main__":
    apply()
