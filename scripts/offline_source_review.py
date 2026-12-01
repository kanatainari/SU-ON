"""Reconcile saved evidence with the local catalog. This module performs no network requests."""
from collections import Counter
from contextlib import closing
from datetime import date, datetime
import json
import re
import sqlite3

from crawler_utils.source_ai_validation import judge_facts, compact
from crawler_utils.date_parser import parse_period
from scripts.compare_source_ai import case, evidence_for
from scripts.full_active_collect import OUT, read, write
from scripts.full_active_report import SEMANTIC
from scripts.local_source_storage import PREVIEW

GRADE=re.compile(r"(?P<lo>[1-4])\s*[~–-]\s*(?P<hi>[1-4])\s*학년")
TUTOR=re.compile(r"튜터는\s*([1-4])\s*학년\s*이상")
MIXED=re.compile(r"대면\s*\(([^()]*(?:강의동|상담실)[^()]*)\)\s*또는\s*비대면\s*\(\s*zoom\s*\)",re.I)
CLASS=re.compile(r"([A-Z])\s*클래스\s*[:：]?\s*(\d+)\s*명",re.I)
ROLE=re.compile(r"튜터는|멘토.*(?:자격|대상)|수강생.*(?:조건|자격)")
TYPES=("실제 원문 충돌","서로 다른 회차","전체 프로그램과 개별 과정의 차이",
       "LMS 학습기간과 실제 행사기간의 차이","지원 대상과 역할별 지원조건의 차이",
       "운영 장소와 운영 방식의 차이","잘못 추출한 정보")
OUTPUT=OUT/"offline-review.json"


def flatten(raw):
    if isinstance(raw,dict):
        return [v for x in raw.values() for v in flatten(x)]
    return [x for x in raw if isinstance(x,dict)] if isinstance(raw,list) else []


def classify(field, ext, old):
    group="apply" if field.startswith("apply_") else "program" if field.startswith("program_") else None
    records=flatten((ext.get("schedule") or {}).get("conflicts",{}).get(group)) if group else []
    records=records or flatten((ext.get("information") or {}).get("conflicts",{}).get(field))
    records=records or (flatten((old.get("schedule") or {}).get("conflicts",{}).get(group)) if group else
                        flatten((old.get("information") or {}).get("conflicts",{}).get(field)))
    raws=[x.get("raw") or "" for x in records]
    text="\n".join(raws)
    if group=="program" and any(x.get("source")=="canvas_structured" for x in records) and re.search(r"일시|특강|행사|최종 평가 완료|일정\s*:",text):
        return TYPES[3],records
    if field=="location" and any(x.get("method")=="delivery_mode" for x in records) and any("장소" in str(x.get("label")) for x in records):
        return TYPES[5],records
    if field in ("target","requirements") and ROLE.search(text):
        return TYPES[4],records
    if field=="target" and any(compact(x) in {"대상","최우수상","우수상"} for x in raws):
        return TYPES[6],records
    if records and all(x.get("session") is not None for x in records) and len({x["session"] for x in records})>1:
        return TYPES[1],records
    if any(x.get("session") is not None for x in records) and any(x.get("session") is None for x in records):
        return TYPES[2],records
    if len(raws)>1 and len({compact(x) for x in raws if x})==1:
        return TYPES[6],records
    if group=="apply" and records and any(x.get("source") in {"detail_application_field","canvas_structured"} for x in records) and any(x.get("source")=="detail_body" for x in records):
        return TYPES[0],records
    return "판정 보류",records


def run():
    if OUTPUT.exists():
        raise SystemExit("Existing offline review checkpoint retained")
    inventory=read(OUT/"final-report.json")["programs"]
    snapshot=OUT/f'offline-before-{datetime.now():%Y%m%d-%H%M%S-%f}.db'
    with closing(sqlite3.connect(PREVIEW)) as live, closing(sqlite3.connect(snapshot)) as backup:
        live.backup(backup)
        assert backup.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    changes={}; reviews={}; types=Counter(); fixed=Counter(); posters=Counter()
    with closing(sqlite3.connect(PREVIEW,timeout=30)) as db, db:
        db.row_factory=sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        for sid,entry in inventory.items():
            id=int(sid)
            row=db.execute("select * from programs where id=?",(id,)).fetchone()
            prior=json.loads(row["evidence"] or "{}")
            capture=db.execute("select 1 from program_source_captures where program_id=?",(id,)).fetchone()
            if not capture:continue
            p,packet,ext,*_=case(db,id)
            sources=evidence_for(p,packet,ext)
            audit=prior.get("luna_v2") or prior.get("luna_full") or {}
            accepted,_,_=judge_facts({"facts":audit.get("deferred",[]),"conflicts":[]},sources)
            edits={}; outcomes={}; proof={}; decisions={}
            def resolve(field,status,reason,source):
                outcomes[field]=status; proof[field]={"reason":reason,"source":source}
                if entry["after"].get(field) in {"CONFLICT","VALIDATION_FAILURE"}:fixed[entry["after"][field]]+=1
            for field,state in entry["after"].items():
                if state=="CONFLICT":
                    kind,observations=classify(field,ext,prior)
                    types[kind]+=1
                    decisions[field]={"classification":kind,"evidence":observations}
                elif state=="VALIDATION_FAILURE":
                    decisions[field]={"classification":"유지","rejections":[x for x in audit.get("deferred",[])
                                      if x.get("field")==SEMANTIC.get(field,field)],
                                      "manual":(prior.get("manual_full_cleanup") or {}).get(field)}
            for fact in accepted:
                field=fact["field"]; quote=fact["quote"]; val=fact["value"]
                if field=="target" and fact["source"]=="html" and entry["after"]["target"]=="VALIDATION_FAILURE":
                    if grade:=GRADE.search(quote):
                        a,b=grade["lo"],grade["hi"]
                        if int(a)>int(b):continue
                        edits["target"]=f"{a}~{b}학년"
                        if role:=TUTOR.search(quote):
                            existing=json.loads(p["requirements"] or "null") or []
                            req={"text":f"튜터는 {role[1]}학년 이상","label":"튜터 지원조건"}
                            if all(compact(x["text"])!=compact(req["text"]) for x in existing):
                                edits["requirements"]=json.dumps([*existing,req],ensure_ascii=False)
                    elif re.search(r"학생과\s*교직원|미취업\s*청년",val):
                        edits["target"]=val
                    if "target" in edits:resolve("target","CONFIRMED","원문 대상 또는 학년 범위",fact)
                if field=="location" and fact["source"]=="html" and entry["after"]["location"]=="VALIDATION_FAILURE":
                    if mode:=MIXED.search(quote):
                        edits["location"]=f"{mode[1]} 대면 또는 Zoom 비대면"
                        resolve("location","CONFIRMED","물리 장소와 비대면 운영 방식을 함께 보존",fact)
                if field=="capacity" and fact["source"].startswith("course-") and entry["after"]["capacity"]=="VALIDATION_FAILURE":
                    ordinal=int(fact["source"].split("-")[1])
                    counts=re.search(r"(\d+)\s*/\s*(\d+)",quote)
                    course=db.execute("select applied_count,capacity from career_courses where program_id=? and ordinal=?",(id,ordinal)).fetchone()
                    if counts and course and tuple(course)==tuple(map(int,counts.groups())):
                        resolve("capacity","UNDETERMINED","개별 과정 수치를 기존 과정 행에서 검증. 전체 정원은 미확인",fact)
            # Keep named course quotas scoped to the matching course and preserve portal disagreements.
            if p["site"]=="취창업지원처":
                for line in sources.get("html","").splitlines():
                    m=CLASS.search(line)
                    if not m:continue
                    courses=db.execute("select ordinal,title,capacity from career_courses where program_id=?",(id,)).fetchall()
                    found=[c for c in courses if compact(c["title"])==compact(m[1]+"클래스")]
                    if len(found)!=1:continue
                    c=found[0]; cap=int(m[2])
                    key=f"course.{c['ordinal']}.capacity"
                    if c["capacity"] in (None,0):
                        db.execute("update career_courses set capacity=? where program_id=? and ordinal=?",(cap,id,c["ordinal"]))
                        changes[f"{id}:{key}"]={"before":c["capacity"],"after":cap}
                    proof[key]={"reason":"동일 명칭의 회차 정원만 비교", "source":line}
                    outcomes[key]="CONFIRMED" if c["capacity"] in (None,0,cap) else "CONFLICT"
            # A CMS window is separate from a clearly labelled event/evaluation deadline.
            for f in ("program_start","program_end"):
                if decisions.get(f,{}).get("classification")!=TYPES[3] or not p.get(f):continue
                rows=decisions[f]["evidence"]
                native=[x for x in rows if x.get("source")=="canvas_structured" and x.get("value")==p[f]]
                if native:
                    resolve(f,"CONFIRMED","정형 LMS 기간 유지. 행사·평가 일정은 별도 근거",rows)
                    details=json.loads(edits.get("schedule_details",p["schedule_details"]) or "null") or []
                    for candidate in rows:
                        raw=candidate.get("raw","")
                        if candidate.get("source")=="canvas_structured" or not re.search(r"일시\s*:|일정\s*:",raw):continue
                        parsed=parse_period(raw,"event",published=date.fromisoformat(p["created_date"]) if p["created_date"] else None)
                        marker={"kind":"event","start":parsed.start.isoformat() if parsed.start else None,
                                "end":parsed.end.isoformat() if parsed.end else None,
                                "start_time":parsed.start_time.isoformat() if parsed.start_time else None,
                                "end_time":parsed.end_time.isoformat() if parsed.end_time else None,"raw":raw,"source":candidate.get("source")}
                        if parsed.start and not parsed.reasons and not any(x["kind"]==marker["kind"] and x["start"]==marker["start"] for x in details):
                            details.append(marker)
                            edits["schedule_details"]=json.dumps(details,ensure_ascii=False)
            # Corroborate clean poster clauses against the independent captured body.
            ocr=(ext.get("ocr") or {})
            images=ocr.get("images") or []
            asset_ids={i for i,x in enumerate(images,1) if x.get("reason")=="career_detail_poster"}
            for group in (ocr.get("sources") or {}).values():
                if group.get("image") not in asset_ids:continue
                for excerpt in group.get("excerpts") or []:
                    quote=excerpt.get("text") or ""
                    body=sources.get("html","")
                    for line in body.splitlines():
                        line=line.strip()
                        if not 14<=len(line)<=180 or compact(line) not in compact(quote):continue
                        if re.search(r"정식 멘토 등재|수료증\s*발급|활동시간\s*인정|마일리지\s*부여",line) and re.search(r"시|수료|조건",line):
                            current=json.loads(edits.get("benefits",p["benefits"]) or "null") or []
                            if not any(compact(line) in compact(x.get("text","")) or compact(x.get("text","")) in compact(line) for x in current):
                                current.append({"text":line,"label":"본문·포스터 공통 확인"})
                                edits["benefits"]=json.dumps(current,ensure_ascii=False)
                                posters["benefits"]+=1
                                proof["poster.benefits"]={"reason":"본문과 동일 문구", "source":line}
            if decisions:reviews[id]=decisions
            if not edits and not outcomes:continue
            for key,val in edits.items():
                if val!=p[key]:changes[f"{id}:{key}"]={"before":p[key],"after":val}
            for field,status in outcomes.items():
                db.execute("""insert into program_evidence(program_id,field,status,source_ref,explanation)
                    values(?,?,?,?,?) on conflict(program_id,field) do update set status=excluded.status,
                    source_ref=excluded.source_ref,explanation=excluded.explanation""",
                    (id,"offline_review."+field,status,"programs.evidence.offline_review",proof[field]["reason"]))
            prior["offline_review"]={"outcomes":outcomes,"proof":proof,"before":{k:p[k] for k in edits}}
            edits["evidence"]=json.dumps(prior,ensure_ascii=False)
            db.execute("UPDATE programs SET "+",".join(f"{k}=?" for k in edits)+" WHERE id=?",(*edits.values(),id))
        assert db.execute("PRAGMA foreign_key_check").fetchone() is None
    report={"backup":str(snapshot),"classifications":types,"resolved":fixed,"changes":changes,"reviews":reviews,"poster":posters}
    write(OUTPUT,report)
    print(types,fixed,len(changes),posters)


if __name__=="__main__":
    run()
