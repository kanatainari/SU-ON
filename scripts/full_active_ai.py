"""Bounded manual analysis. Uses local captures and a separate credit ledger."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
import json
import re
import sqlite3
import time

import requests

from crawler_utils.ai_parser import AIError, AI_MODEL, configured_enricher, digest, strict_json, equivalent, source_value
from crawler_utils.catalog_sources import CANVAS_SITE, CAREER_SITE, NOTICE_SITE
from crawler_utils.source_ai_validation import FIELDS, judge_facts, missing_reason
from scripts.compare_source_ai import PRICE_DIGEST, PROMPT, case, evidence_for, image_payload, safe
from scripts.full_active_collect import OUT, baseline, read, write
from scripts.local_source_storage import PREVIEW
from crawler_utils.source_guidance import SOURCE_GUIDANCE

MAX_CREDITS=Decimal("1000")
RESERVE=Decimal("20")
CONCURRENCY=4
QUALITY_PROMPT=PROMPT+"""
For this batch give at most five facts, prioritizing concrete student decisions. For a fact use as its
value an exact contiguous excerpt of the quote, permitting only whitespace changes. Include the label
in the quote, and preserve whole conditions, exceptions, dates, and units. For application and location
facts use the exact source wording. Never propose keyword fields. A course scope must be named
'course-1', 'course-2', etc. following the source key. Do not include a fact if its supporting text is unavailable.
An explicitly scoped policy must stay in that scope. Keep JSON compact, summary at most 250 characters.
"""


def nonvolatile(packet, extraction):
    native=dict(packet.get("structured") or {})
    for k in ("enrollment_count","application_count"):
        native.pop(k,None)
    rec=native.get("recruitment")
    if isinstance(rec,dict):
        native["recruitment"]={k:v for k,v in rec.items() if k!="recruit_status"}
    files=[(a.get("sha256"),a.get("filename")) for a in extraction.get("attachments") or []]
    images=sorted({i.get("hash") for i in (extraction.get("ocr") or {}).get("images",[]) if i.get("hash")})
    return digest([re.sub(r"\s+","",packet.get("body_html") or ""),packet.get("program_fields_html"),
                   packet.get("courses_html"),native,files,images])


def report(path,data):
    write(OUT/path,data)


def context(record,part):
    with closing(sqlite3.connect(PREVIEW)) as db:
        db.row_factory=sqlite3.Row
        p,packet,extraction,fields,native,existing=case(db,record["id"])
        if part:
            numbers=range(1,4) if part=="course-a" else range(4,7)
            sources=evidence_for(p,packet,extraction)
            sources={k:v for k,v in sources.items() if any(k==f"course-{n}" for n in numbers)}
            fields=["courses"]
            existing={}
        else:
            sources=evidence_for(p,packet,extraction)
        media=(extraction.get("ocr") or {}).get("images",[])
    text={"title":p["title"],"guidance":SOURCE_GUIDANCE[p["site"]],"request_fields":fields,
          "published_structured":native,"current":{k:safe(v) for k,v in existing.items() if v is not None},
          "sources":sources}
    # Never silently truncate the body. Redundant OCR groups may be omitted if a notice is very large.
    compact=json.dumps(text,ensure_ascii=False)
    if len(compact.encode("utf-8"))>95000:
        sources={k:v for k,v in sources.items() if not k.startswith("ocr-")}
        text["sources"]=sources
        compact=json.dumps(text,ensure_ascii=False)
    if len(compact.encode("utf-8"))>95000:
        raise ValueError("INPUT_LIMIT")
    return p,packet,extraction,sources,compact,media


def decision_facts(p,extraction,data,sources):
    strict,deferred,conflict=judge_facts(data,sources)
    # Exact quotations are reviews of a source, not automatically decisions about conflicts.
    suitable=[f for f in strict if not (f["field"] in {"benefits","target","requirements","application_method"}
              and (extraction.get("information") or {}).get("conflicts",{}).get(f["field"]))]
    return suitable,deferred,conflict


def publish(record,parts):
    with closing(sqlite3.connect(PREVIEW,timeout=25)) as db, db:
        db.row_factory=sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        p,packet,extraction,_,_,_=case(db,record["id"])
        note=json.loads(p["evidence"] or "{}") or {}
        observations=[]; deferred=[]; conflicts=[]
        for name,data in parts:
            _,_,_,sources,_,_=context(record,name)
            accepted,blocked,rivals=decision_facts(p,extraction,data,sources)
            observations.extend(accepted)
            deferred.extend(blocked)
            conflicts.extend(rivals)
        states={}
        for key in sorted(FIELDS):
            state,proof=missing_reason(key,p,extraction,observations,deferred)
            if key=="courses" and any(f["field"]=="courses" for f in observations):
                state,proof="CONFIRMED",[f for f in observations if f["field"]=="courses"]
            states[key]={"status":state,"proof":proof}
            db.execute("""INSERT INTO program_evidence(program_id,field,status,source_ref,explanation)
                         VALUES(?,?,?,?,?) ON CONFLICT(program_id,field) DO UPDATE SET
                         status=excluded.status,source_ref=excluded.source_ref,explanation=excluded.explanation""",
                       (record["id"],"luna_full."+key,state,"programs.evidence.luna_full.states."+key,
                        str(proof)[:240] if proof else None))
        edits={}
        for key in ("organizer","location","application_method","target"):
            if p.get(key) or states[key]["status"]!="CONFIRMED":
                continue
            qualifying=[f for f in observations if f["field"]==key and f["scope"]=="program"
                        and f["source"]=="html" and len(f["value"])<420]
            if not qualifying:continue
            # The existing extractor must independently return the same field value.
            ground=source_value(p,key,qualifying[0]["quote"])
            if ground and equivalent(ground,qualifying[0]["value"]):
                edits[key]=ground
        content=[f for f in observations if f["field"]=="activities" and f["scope"]=="program"
                 and f["source"]=="html" and 18<=len(f["value"])<=220]
        # Preserve a reviewed summary or a richer prior summary. Promote only exact, distinct source excerpts.
        if content and not note.get("luna_v2") and (not p["summary"] or len(p["summary"])<40):
            tail=next((f["value"] for f in observations if f["field"]=="application_method"
                       and f["scope"]=="program" and f["source"]=="html" and len(f["value"])<140),None)
            edits["summary"]=" ".join(dict.fromkeys([content[0]["value"],*([tail] if tail else [])]))
        note["luna_full"]={"facts":observations,"states":states,"conflict_candidates":conflicts,
                           "deferred":deferred,"previous":{k:p[k] for k in edits}}
        edits["evidence"]=json.dumps(note,ensure_ascii=False)
        db.execute("UPDATE programs SET "+",".join(f"{k}=?" for k in edits)+" WHERE id=?",
                   (*edits.values(),record["id"]))
    return {"verified":len(observations),"deferred":len(deferred),"changes":[k for k in edits if k!="evidence"]}


def run():
    rows=baseline()
    client=configured_enricher(enabled=True,trial=("source-full",{})).client
    def balance():
        return client.monthly_balance(client.call("credits",throttle=lambda:None))
    model=next((m for m in client.call("models",throttle=lambda:None)["data"] if m.get("id")==AI_MODEL),{})
    if digest(model.get("pricing"))!=PRICE_DIGEST:
        raise AIError("PRICE_CHANGED")
    opening_file=OUT/"luna-opening.json"
    opening=read(opening_file) if opening_file.exists() else balance()
    if not opening_file.exists():write(opening_file,opening)
    def spent(current):
        if current.get("renewal_date")!=opening.get("renewal_date"):
            raise AIError("CREDIT_CYCLE_CHANGED")
        return max(Decimal(0),Decimal(str(current["used"]))-Decimal(str(opening["used"])))
    print("OPEN",opening,flush=True)

    def work(task):
        rec,part=task
        id=rec["id"]; tag=str(id)+("-"+part if part else "")
        receipt=OUT/f"{tag}-luna.json"
        lock=OUT/f"{tag}.attempt"
        if receipt.exists() or lock.exists():
            return
        row,packet,extraction,_,text,media=context(rec,part)
        contents=[{"type":"text","text":text}]
        image=image_payload(media) if row["site"]==NOTICE_SITE and part is None else None
        if image:
            contents.append({"type":"image_url","image_url":{"url":image,"detail":"low"}})
        payload={"model":AI_MODEL,"max_tokens":2750 if part is None else 1750,"stream":False,
                 "messages":[{"role":"system","content":QUALITY_PROMPT},{"role":"user","content":contents}]}
        http={}
        def request(method,url,**kwargs):
            result=requests.request(method,url,**kwargs)
            http["code"]=result.status_code
            return result
        instance=type(client)(client.api_key,request=request,retries=False)
        with lock.open("x",encoding="ascii") as handle:
            handle.write(digest([QUALITY_PROMPT,text,bool(image)]))
        event={"status":"FAILED","id":id,"part":part,"site":row["site"],"image":bool(image)}
        try:
            response=instance.call("chat/completions",payload=payload,throttle=lambda:None)
            write(OUT/f"{tag}-reply.json",response)
            choice=response["choices"][0]
            if choice.get("finish_reason")!="stop":
                raise AIError("FINISH_"+str(choice.get("finish_reason")))
            decoded=strict_json(choice["message"]["content"])
            if not isinstance(decoded.get("facts"),list) or not isinstance(decoded.get("conflicts"),list):
                raise AIError("SCHEMA")
            event["status"]="SUCCESS"
            event["usage"]=response.get("usage")
        except (AIError,KeyError,IndexError,TypeError) as error:
            event.update(reason=str(error),http=http.get("code"))
        write(receipt,event)
        print(id,part,event["status"],event.get("reason",""),flush=True)

    seen={}
    batches=[]
    batch_file=OUT/"luna-batches.json"
    if batch_file.exists():batches=read(batch_file)
    while len(seen)<len(rows):
        pending=[]
        for rec in rows:
            id=rec["id"]
            if id in seen:continue
            published=OUT/f"{id}-luna-published.json"
            if published.exists():
                seen[id]=read(published);continue
            receipt=OUT/f"{id}-collection.json"
            if not receipt.exists():continue
            collection=read(receipt)
            with closing(sqlite3.connect(PREVIEW)) as db:
                db.row_factory=sqlite3.Row
                try:
                    p,packet,extraction,*_=case(db,id)
                except TypeError:
                    seen[id]={"status":"SOURCE_UNAVAILABLE","source":collection["status"]};continue
            old_evidence=rec["evidence"]
            if old_evidence.get("luna_v2"):
                with closing(sqlite3.connect(OUT/"baseline.db")) as before:
                    before.row_factory=sqlite3.Row
                    old=case(before,id)
                if nonvolatile(old[1],old[2])==nonvolatile(packet,extraction):
                    seen[id]={"status":"REUSED"};continue
            names=(None,"course-a","course-b") if id==2039465454 else (None,)
            remaining=[]
            completed=[]
            failed=0
            for name in names:
                tag=str(id)+("-"+name if name else "")
                path=OUT/f"{tag}-luna.json"
                if path.exists():
                    found=read(path)
                    if found["status"]=="SUCCESS":
                        full=read(OUT/f"{tag}-reply.json")
                        completed.append((name,strict_json(full["choices"][0]["message"]["content"])))
                    else:failed+=1
                elif (OUT/f"{tag}.attempt").exists():failed+=1
                else:remaining.append((rec,name))
            if remaining:
                pending.extend(remaining);continue
            if completed:
                outcome={"status":"PARTIAL" if failed else "SUCCESS",**publish(rec,completed)}
            else:
                outcome={"status":"FAILED","failed_parts":failed}
            write(published,outcome)
            seen[id]=outcome
        if not pending:
            if len(seen)==len(rows):break
            time.sleep(5);continue
        now=balance()
        room=min(MAX_CREDITS-spent(now),Decimal(str(now["remaining"])))
        limit=min(CONCURRENCY,int(room//RESERVE))
        if limit<1:
            print("BUDGET STOP",spent(now),flush=True)
            break
        queued=pending[:limit]
        started=time.monotonic()
        with ThreadPoolExecutor(max_workers=limit) as pool:
            futures=[pool.submit(work,task) for task in queued]
            for (rec,part),future in zip(queued,futures):
                try:future.result()
                except (ValueError,TypeError,KeyError,sqlite3.Error,OSError) as error:
                    tag=str(rec["id"])+("-"+part if part else "")
                    if not (OUT/f"{tag}-luna.json").exists():
                        write(OUT/f"{tag}-luna.json",{"status":"FAILED","reason":str(error)[:220]})
        after=balance()
        batches.append({"programs":[[r["id"],r["site"],name] for r,name in queued],
                        "credits":str(spent(after)-spent(now)),"remaining":after.get("remaining")})
        write(batch_file,batches)
        time.sleep(max(0,10-(time.monotonic()-started)))
    closing_balance=balance()
    write(OUT/"luna-run.json",{"outcomes":seen,"closing":closing_balance,"used":str(spent(closing_balance))})
    print("CLOSED",spent(closing_balance),closing_balance["remaining"],flush=True)


if __name__=="__main__":
    run()
