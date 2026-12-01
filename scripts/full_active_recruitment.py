"""Reconcile unknown recruiting periods from freshly captured, scope-matched source values."""
from contextlib import closing
from collections import Counter
import json
import sqlite3
from bs4 import BeautifulSoup

from crawler_utils.catalog_sources import CANVAS_SITE, CAREER_SITE
from crawler_utils.recruitment import KEYS, current_recruitment
from scripts.full_active_collect import OUT, api_state, baseline, read, write
from scripts.local_source_storage import PREVIEW


def main():
    base=baseline()
    results={}
    with closing(sqlite3.connect(PREVIEW,timeout=20)) as db, db:
        db.row_factory=sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        for original in base:
            id=original["id"]
            if api_state(original)!="UNKNOWN":
                continue
            f=OUT/f"{id}-collection.json"
            item=db.execute("SELECT * FROM programs WHERE id=?",(id,)).fetchone()
            current=dict(item)
            current["evidence"]=json.loads(current["evidence"] or "{}")
            if current["evidence"].get("manual_full_recruitment"):
                results[id]=current["evidence"]["manual_full_recruitment"]
                continue
            if not f.exists() or read(f).get("status")!="UPDATED":
                continue
            cap=db.execute("SELECT extraction_evidence FROM program_source_captures WHERE program_id=?",(id,)).fetchone()
            if not cap:
                continue
            source=json.loads(cap[0]).get("schedule") or {}
            note=current["evidence"]
            packet_file=OUT/f"{id}-capture.json"
            if current["site"]==CAREER_SITE and packet_file.exists():
                packet=read(packet_file).get("source_capture") or {}
                html=BeautifulSoup("".join(packet.get("program_fields_html") or []),"html.parser")
                badge=html.select_one("#dDay")
                if badge and badge.get_text(" ",strip=True)=="마감":
                    prior=note.get("schedule") or {}
                    history={"before":{k:current[k] for k in KEYS},"after":{k:current[k] for k in KEYS},
                             "status":"CLOSED","source":{"url":current["link"],"element":"#dDay","text":"마감",
                                                           "as_of":source.get("status_as_of")},
                             "previous_status":current["recruitment_status"],
                             "previous_schedule":prior,"previous_audit":note.get("recruitment_audit")}
                    note["schedule"]={**prior,"recruitment_status":{"value":"CLOSED","source":"notice_text",
                                                                    "raw":"마감","location":"career_portal_header"}}
                    note.pop("recruitment_audit",None)
                    note["manual_full_recruitment"]=history
                    db.execute("UPDATE programs SET recruitment_status='CLOSED',evidence=? WHERE id=?",
                               (json.dumps(note,ensure_ascii=False),id))
                    results[id]=history
                    continue
            if (source.get("conflicts") or {}).get("apply") or (note.get("luna_v2") or {}).get("scope_correction"):
                continue
            expected={"canvas_structured"} if current["site"]==CANVAS_SITE else {"detail_application_field"} if current["site"]==CAREER_SITE else {"detail_body","detail_table"}
            candidates=[c for c in (source.get("candidates") or {}).get("apply",[]) if c.get("source") in expected
                        and (c.get("end") or c.get("start")) and not c.get("review_reasons")
                        and not any(s in (c.get("raw") or "") for s in ("제출", "시상"))]
            consistent={tuple(c.get(key.removeprefix("apply_")) for key in KEYS) for c in candidates}
            # Avoid replacing previous, explicit conflicting data or an established different date.
            if len(consistent)!=1 or any((note.get("storage") or {}).get("conflicts",{}).get(k) for k in KEYS):
                continue
            bounds=dict(zip(KEYS,next(iter(consistent))))
            if any(current[k] and current[k]!=bounds[k] for k in KEYS):
                continue
            prior=(note.get("schedule") or {})
            if (prior.get("conflicts") or {}).get("apply"):
                continue
            refreshed={**note,"schedule":{**prior,"candidates":{**(prior.get("candidates") or {}),"apply":candidates},
                                            "recruitment_status":source.get("recruitment_status") or {},
                                            "status_as_of":source.get("status_as_of")}}
            trial={**current,**bounds,"evidence":refreshed}
            if note.get("recruitment_audit"):
                refreshed={**refreshed,"recruitment_audit":None}
                trial["evidence"]=refreshed
            after=current_recruitment(trial)[0]
            if after=="UNKNOWN":
                continue
            history={"before":{k:current[k] for k in KEYS},"after":bounds,"status":after,
                     "source":candidates,"previous_schedule":prior,"previous_audit":note.get("recruitment_audit")}
            refreshed["manual_full_recruitment"]=history
            db.execute("UPDATE programs SET apply_start=?,apply_end=?,apply_start_time=?,apply_end_time=?,recruitment_status=?,evidence=? WHERE id=?",
                       (*bounds.values(),after,json.dumps(refreshed,ensure_ascii=False),id))
            results[id]=history
        now=[]
        for row in db.execute("SELECT * FROM programs"):
            if row["id"] not in {q["id"] for q in base}: continue
            p=dict(row)
            p["evidence"]=json.loads(p["evidence"] or "{}")
            now.append(api_state(p))
    result={"before":Counter(api_state(p) for p in base),"after":Counter(now),"changes":results}
    write(OUT/"recruitment-review.json",result)
    print(result["before"],result["after"],len(results))


if __name__=="__main__":
    main()
