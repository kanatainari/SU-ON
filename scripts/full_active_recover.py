"""One deliberately smaller follow-up for output truncation, never for HTTP failures."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
import time

from crawler_utils.ai_parser import AIError, AI_MODEL, configured_enricher, digest, strict_json
from scripts.full_active_ai import MAX_CREDITS, PRICE_DIGEST, RESERVE, QUALITY_PROMPT, context, publish
from scripts.full_active_collect import OUT, baseline, read, write

CONCURRENCY=4


def main():
    primary_file=OUT/"luna-run.json"
    if not primary_file.is_file():
        raise SystemExit("Wait for the primary run to close its ledger")
    primary=read(primary_file)
    opening=read(OUT/"luna-opening.json")
    rows={r["id"]:r for r in baseline()}
    client=configured_enricher(enabled=True,trial=("source-full-length",{})).client
    def balance():
        return client.monthly_balance(client.call("credits",throttle=lambda:None))
    def usage(current):
        if current["renewal_date"]!=opening["renewal_date"]:raise AIError("CREDIT_CYCLE_CHANGED")
        return Decimal(str(current["used"]))-Decimal(str(opening["used"]))
    model=next((m for m in client.call("models",throttle=lambda:None)["data"] if m.get("id")==AI_MODEL),{})
    if digest(model.get("pricing"))!=PRICE_DIGEST:raise AIError("PRICE_CHANGED")
    pending=sorted((int(f.name.split("-")[0]) for f in OUT.glob("*-luna.json")
                    if f.name.split("-")[0].isdigit() and f.name.count("-")==1
                    and read(f).get("reason")=="FINISH_length"),
                   key=lambda id:(id!=2039465454,id))
    batches=[]
    batch_file=OUT/"luna-recovery-batches.json"
    if batch_file.exists():batches=read(batch_file)
    def work(id):
        path=OUT/f"{id}-length-receipt.json"
        lock=OUT/f"{id}-length.attempt"
        if path.exists() or lock.exists():return
        p,_,_,sources,text,_=context(rows[id],None)
        text=json.loads(text)
        # Prior run already evaluated images. The follow-up targets a short, verifiable answer from text.
        text["sources"]={k:v for k,v in sources.items() if k in {"html","header-2"} or k.startswith("document-")}
        text["current"]={}
        text["request_fields"]=["activities","application_method","target","benefits","location"]
        if len(json.dumps(text["sources"],ensure_ascii=False).encode("utf-8"))>62000:
            text["sources"]={"html":sources.get("html","")}
        req={"model":AI_MODEL,"stream":False,"max_tokens":4600,"reasoning_effort":"low",
             "messages":[{"role":"system","content":QUALITY_PROMPT+" Return no more than three facts. Review program-level facts only."},
                         {"role":"user","content":json.dumps(text,ensure_ascii=False)}]}
        with lock.open("x",encoding="ascii") as f:f.write(digest(req))
        try:
            response=client.call("chat/completions",payload=req,throttle=lambda:None)
            write(OUT/f"{id}-length-reply.json",response)
            choice=response["choices"][0]
            if choice.get("finish_reason")!="stop":raise AIError("FINISH_"+str(choice.get("finish_reason")))
            decoded=strict_json(choice["message"]["content"])
            if not isinstance(decoded.get("facts"),list) or not isinstance(decoded.get("conflicts"),list):
                raise AIError("SCHEMA")
            parts=[(None,decoded)]
            for role in ("course-a","course-b") if id==2039465454 else ():
                receipt=OUT/f"{id}-{role}-luna.json"
                if receipt.exists() and read(receipt).get("status")=="SUCCESS":
                    original=read(OUT/f"{id}-{role}-reply.json")
                    parts.append((role,strict_json(original["choices"][0]["message"]["content"])))
            event={"status":"SUCCESS" if id!=2039465454 or len(parts)==3 else "PARTIAL",**publish(rows[id],parts)}
        except (AIError,KeyError,IndexError,TypeError,ValueError) as error:
            event={"status":"FAILED","reason":str(error)}
        write(path,event)
        print(id,event,flush=True)
    while pending:
        now=balance()
        room=min(MAX_CREDITS-usage(now),Decimal(str(now["remaining"])))
        n=min(CONCURRENCY,int(room//RESERVE))
        if n<1:break
        queue,pending=pending[:n],pending[n:]
        begun=time.monotonic()
        with ThreadPoolExecutor(max_workers=n) as pool:
            list(pool.map(work,queue))
        closed=balance()
        batches.append({"programs":queue,"credits":str(usage(closed)-usage(now))})
        write(batch_file,batches)
        time.sleep(max(0,10-(time.monotonic()-begun)))
    for id in rows:
        path=OUT/f"{id}-length-receipt.json"
        if path.exists() and read(path).get("status") in {"SUCCESS","PARTIAL"}:
            primary["outcomes"][str(id)]=read(path)
    closing=balance()
    primary.update(closing=closing,used=str(usage(closing)),recovery_batches=len(batches))
    write(primary_file,primary)
    print("CLOSED",usage(closing),closing["remaining"],flush=True)


if __name__=="__main__":
    main()
