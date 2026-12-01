"""Summarize comparable missing fields and preserve independent batch/reconciliation counts."""
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from crawler_utils.catalog_sources import DSML_SITE
from crawler_utils.recruitment import current_recruitment
from scripts.full_active_collect import OUT, SNAP, api_state, read, write
from scripts.local_source_storage import PREVIEW

COMMON={"target","requirements","apply_start","apply_end","capacity","program_start","program_end",
        "summary","benefits","application_method","location","contact"}
SEMANTIC={"apply_start":"application_period","apply_end":"application_period",
          "program_start":"learning_period","program_end":"learning_period"}
CLASSES={"confirmed":"CONFIRMED","source_absent":"SOURCE_ABSENT","not_applicable":"NOT_APPLICABLE",
         "redundant":"REDUNDANT","collection_failure":"COLLECTION_FAILURE","analysis_failure":"ANALYSIS_FAILURE",
         "validation_failure":"VALIDATION_FAILURE","conflict":"CONFLICT","undetermined":"UNDETERMINED"}


def data(path):
    with closing(sqlite3.connect(path)) as conn:
        conn.row_factory=sqlite3.Row
        all_rows={r["id"]:dict(r) for r in conn.execute("SELECT * FROM programs")}
        active={}
        states=defaultdict(dict)
        for id,row in all_rows.items():
            row["evidence"]=json.loads(row["evidence"] or "{}") or {}
            if row["site"]!=DSML_SITE:
                active[id]=row
        for record in conn.execute("SELECT program_id,field,status FROM program_evidence"):
            if record["program_id"] in active:
                states[record["program_id"]][record["field"]]=record["status"]
        for row in active.values():
            for field in ("benefits","requirements"):
                row[field]=json.loads(row[field] or "null")
    return all_rows,active,states


def status_for(row, stored, field, old_cause):
    evidence=row["evidence"]
    key=SEMANTIC.get(field,field)
    manual=evidence.get("luna_v2") or {}
    latest=evidence.get("luna_full") or {}
    reviewed=stored.get("offline_review."+field)
    if reviewed:
        return reviewed
    status=(stored.get("manual_full."+field) or stored.get("luna_v2."+key)
            or stored.get("luna_full."+key) or stored.get("capture."+field))
    conflict_maps=(evidence.get("schedule") or {}).get("conflicts") or {}
    if field.startswith("apply_") and (conflict_maps.get("apply") or (evidence.get("recruitment_audit") or {}).get("conflicted")):
        return "CONFLICT"
    if status=="CONFLICT":
        return status
    if field.startswith(("apply_","program_")) and status=="CONFIRMED" and not row.get(field):
        status=None
    if row.get(field) not in (None,"",[],{}):
        return "CONFIRMED"
    if status=="CONFIRMED" and not any(
            f.get("field")==key and f.get("scope")=="program"
            for review in (manual,latest) for f in review.get("facts") or []):
        status=None
    return status or stored.get(field) or old_cause or "UNDETERMINED"


def main():
    prev_all,old,initial=data(SNAP)
    final_all,new,current=data(PREVIEW)
    assert set(prev_all)==set(final_all) and len(final_all)==123
    assert all(prev_all[id]["link"]==final_all[id]["link"] and prev_all[id]["evidence"].get("ai")==final_all[id]["evidence"].get("ai")
               for id in prev_all)
    assert all(prev_all[id]==final_all[id] for id in prev_all if id not in old)
    historical=read(Path("artifacts/canvas/reasons.json"))["items"]
    historic={ (x["id"],x["field"]):CLASSES[x["cause"]] for x in historical if x["field"] in COMMON and x["id"] in old }
    exclusions=Counter("DSML" if x["id"] not in old else "search_keywords" if x["field"]=="search_keywords" else "included"
                       for x in historical)
    before,after={},{}
    for row_map,stored,out in ((old,initial,before),(new,current,after)):
        for id,row in row_map.items():
            out[id]={f:status_for(row,stored[id],f,historic.get((id,f))) for f in sorted(COMMON)}
    outcomes={}
    collected=defaultdict(Counter)
    analyses=defaultdict(Counter)
    changed=defaultdict(list)
    final_ledger=OUT/"luna-run.json"
    summary=read(final_ledger) if final_ledger.exists() else {}
    for id,row in new.items():
        coll=OUT/f"{id}-collection.json"
        result=read(coll) if coll.exists() else {"status":"PENDING"}
        collected[row["site"]][result["status"]]+=1
        outcome=summary.get("outcomes",{}).get(str(id))
        if outcome is None:
            receipt=OUT/f"{id}-luna-published.json"
            outcome=read(receipt) if receipt.exists() else {"status":"PENDING"}
        analyses[row["site"]][outcome["status"]]+=1
        outcomes[id]={"collection":result,"analysis":outcome,"before":before[id],"after":after[id]}
        for f in COMMON|{"organizer","schedule_details","attachments"}:
            if new[id].get(f)!=old[id].get(f):
                changed[f].append(id)
    result={"collection":dict(collected),"luna":dict(analyses),"historical_total":len(historical),
            "historical_adjustment":dict(exclusions),
            "before":Counter(s for q in before.values() for s in q.values()),
            "after":Counter(s for q in after.values() for s in q.values()),
            "extended_quality_evidence":Counter(s for q in current.values() for k,s in q.items()
                                       if k.startswith("luna_full.")),
            "recruitment_before":Counter(api_state(p) for p in old.values()),
            "recruitment_after":Counter(api_state(p) for p in new.values()),
            "changed_fields":dict(changed),"ledger":{k:v for k,v in summary.items() if k!="outcomes"},"programs":outcomes}
    write(OUT/"final-report.json",result)
    for k,v in result.items():
        if k not in {"programs","changed_fields"}:print(k,v)
    print("changed", {k:len(v) for k,v in changed.items()})


if __name__=="__main__":
    main()
