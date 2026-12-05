"""Recover completed provider responses with a known extra closing suffix, without calling Luna."""
import json

from crawler_utils.ai_parser import strict_json
from scripts.full_active_ai import publish
from scripts.full_active_collect import OUT, baseline, read, write


def main():
    ledger=OUT/"luna-run.json"
    run=read(ledger)
    for row in baseline():
        id=row["id"]
        key=str(id)
        checkpoint=OUT/f"{id}-local-recovery.json"
        if checkpoint.exists():
            run["outcomes"][key]=read(checkpoint)
            continue
        if run["outcomes"].get(key,{}).get("status")!="FAILED":
            continue
        receipt=OUT/f"{id}-luna.json"
        if not receipt.is_file():
            continue
        result=read(receipt)
        if (result.get("http"),result.get("reason"))!=(200,"JSON"):
            continue
        choice=read(OUT/f"{id}-reply.json")["choices"][0]
        if choice.get("finish_reason")!="stop":
            continue
        content=choice["message"]["content"].strip()
        try:
            _,end=json.JSONDecoder().raw_decode(content)
        except json.JSONDecodeError:
            continue
        if content[end:]!='"}':
            continue
        parsed=strict_json(content[:end])
        if set(parsed)!={"facts","summary","conflicts"} or not isinstance(parsed["facts"],list) or not isinstance(parsed["conflicts"],list) or not isinstance(parsed["summary"],str):
            continue
        recovered={"status":"SUCCESS","source":"SAVED_HTTP_200_RESPONSE",**publish(row,[(None,parsed)])}
        write(checkpoint,recovered)
        run["outcomes"][key]=recovered
        print(id,recovered)
    write(ledger,run)


if __name__=="__main__":
    main()
