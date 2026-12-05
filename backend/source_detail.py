"""Detail-only projection of source-specific data and student-facing evidence."""
import json
import re

from bs4 import BeautifulSoup
from sqlalchemy import inspect, text

from crawler_utils.catalog_sources import CANVAS_SITE, CAREER_SITE, NOTICE_SITE
from crawler_utils.date_parser import parse_period
from crawler_utils.info_extractor import public_excerpt


SOURCE_COLUMNS = {
    CANVAS_SITE: ("canvas_programs", "provider,course_type,certificate,enrolled_count,application_counts,enrollment_limit,unlimited,description_html"),
    CAREER_SITE: ("career_programs", "primary_competency,secondary_competency,selection_method,completion_requirements,cautions"),
    NOTICE_SITE: ("notice_programs", "program_type,excluded_audience,selection_method,delivery_mode,materials,cautions"),
}
KEYS = {"target":"target", "application_method":"application_method", "application_period":"apply_end",
        "learning_period":"program_end", "benefits":"benefits", "requirements":"requirements",
        "location":"location", "capacity":"capacity"}
STATE_VALUES = {"CONFIRMED","SOURCE_ABSENT","NOT_APPLICABLE","REDUNDANT","COLLECTION_FAILURE",
                "ANALYSIS_FAILURE","VALIDATION_FAILURE","CONFLICT","UNDETERMINED"}


def clean(value, limit):
    if not isinstance(value,str):
        return None
    return public_excerpt(value.replace("\ufeff","").strip())[:limit] or None


def categories(value):
    try:
        result=json.loads(value)
    except (TypeError, ValueError):
        result=value
    if isinstance(result,list):
        result=" · ".join(item for item in result if isinstance(item,str))
    return clean(result,180)


def claims(value):
    if isinstance(value,dict):
        return [claim for parts in value.values() for claim in claims(parts)]
    if not isinstance(value,list):
        return []
    rows=[]
    for item in value:
        if not isinstance(item,dict):
            continue
        source=item.get("source","")
        raw=clean(item.get("raw") or item.get("quote"),300)
        if not raw or not isinstance(source,str):
            continue
        label=("포스터 OCR" if source.startswith("ocr") else "첨부파일" if source.startswith(("attachment","document"))
               else "포털 정형 정보" if source.startswith(("detail_application","canvas","header")) else "공개 상세 본문")
        if {"label":label,"text":raw} not in rows:
            rows.append({"label":label,"text":raw})
    return rows[:4]


def source_detail(db, item):
    row=dict(item)
    evidence=row.get("evidence") or {}
    site=row["site"]
    conn=db.connection()
    schema=inspect(conn)
    id_args={"id":row["id"]}
    payload={}
    spec=SOURCE_COLUMNS.get(site)
    if spec and schema.has_table(spec[0],schema="public"):
        table, cols=spec
        found=db.execute(text(f"SELECT {cols} FROM public.{table} WHERE program_id=:id"),id_args).mappings().first()
        payload=dict(found or {})
    if site==CANVAS_SITE:
        canvas=evidence.get("canvas") or {}
        apply=canvas.get("application_range") or {}
        learning=canvas.get("learning_range") or {}
        payload.update(application_start=apply.get("recruit_start_date"),application_end=apply.get("recruit_end_date"),
                       learning_start=learning.get("start_at"),learning_end=learning.get("end_at"))
        intro=payload.pop("description_html",None)
        if intro:
            soup=BeautifulSoup(intro,"html.parser")
            for node in soup.select("script, style, iframe"):
                node.decompose()
            payload["introduction"]=clean(soup.get_text("\n",strip=True),1400)
        for key in ("provider","course_type"):
            payload[key]=categories(payload.get(key))
        counters=payload.pop("application_counts",None)
        if isinstance(counters,str):
            try:
                counters=json.loads(counters)
            except ValueError:
                counters=None
        if isinstance(counters,dict):
            payload["pending_count"]=counters.get("pending")
    if site==NOTICE_SITE and not payload.get("program_type"):
        match=re.search(r"공모전|경진대회|특강|캠프|교육|학술제",row["title"])
        if match:
            payload["program_type"]=match[0]
    courses=[]
    if site==CAREER_SITE and schema.has_table("career_courses",schema="public"):
        courses=[dict(course) for course in db.execute(text("""SELECT ordinal,title,application_start,application_end,
            education_start,education_end,education_time,total_education_hours,applied_count,capacity,
            application_available,location,delivery_mode,content FROM public.career_courses
            WHERE program_id=:id ORDER BY ordinal"""),id_args).mappings()]
    states={}
    if schema.has_table("program_evidence",schema="public"):
        stored=dict(db.execute(text("SELECT field,status FROM public.program_evidence WHERE program_id=:id"),
                               id_args).all())
        for key, legacy in KEYS.items():
            state=(stored.get("offline_review."+legacy) or stored.get("offline_review."+key)
                   or stored.get("manual_full."+legacy) or stored.get("luna_v2."+key) or stored.get("luna_full."+key)
                   or stored.get("capture."+legacy) or stored.get(legacy))
            if state in STATE_VALUES:
                states[key]={"status":state}
    schedules=(evidence.get("schedule") or {}).get("conflicts") or {}
    info=(evidence.get("information") or {}).get("conflicts") or {}
    review=evidence.get("luna_v2") or evidence.get("luna_full") or {}
    review_claims={entry["field"]:entry.get("claims") for entry in review.get("conflict_candidates") or []}
    for key, legacy in KEYS.items():
        raw=schedules.get("apply" if key=="application_period" else "program" if key=="learning_period" else "")
        if not raw:
            raw=info.get(legacy)
        if raw and (key not in states or states[key]["status"] in {"UNDETERMINED","CONFLICT"}):
            states[key]={"status":"CONFLICT"}
        if states.get(key,{}).get("status")=="CONFLICT":
            states[key]["claims"]=claims(raw) or claims(review_claims.get(key))
    reviewed_schedules=[]
    for fact in review.get("facts") or []:
        key=fact.get("field")
        if (key in {"target","location","application_method"} and not row.get(key)
                and states.get(key,{}).get("status")=="CONFIRMED" and fact.get("scope")=="program"
                and fact.get("status")=="CONFIRMED" and not payload.get(key)):
            payload[key]=clean(fact.get("value"),550)
        if key=="courses" and fact.get("status")=="CONFIRMED" and courses:
            scope=re.fullmatch(r"course ordinal (\d+)",str(fact.get("scope","")))
            quote=fact.get("quote") or ""
            times=re.search(r"\b\d{2}:\d{2}\s*[~–-]\s*\d{2}:\d{2}\b",quote)
            title=quote.partition(":")[0].lstrip("- ").replace(" ","")
            if scope and times:
                for course in courses:
                    if course["ordinal"]==int(scope[1]) and str(course["title"]).replace(" ","")==title and not course["education_time"]:
                        course["education_time"]=times[0]
        if (key=="event_schedule" and fact.get("status")=="CONFIRMED" and fact.get("scope")=="program"):
            quote=fact.get("quote") or ""
            label=re.search(r"결과\s*발표|일시\s*[:：]|날짜\s*[:：]",quote)
            if label:
                kind="result" if "발표" in label[0] else "event"
                if any(entry.get("kind")==kind for entry in row.get("schedule_details") or []):
                    continue
                parsed=parse_period(quote,kind,published=row.get("created_date"))
                if parsed.start and not parsed.reasons:
                    reviewed_schedules.append({"kind":kind,"start":parsed.start,"end":parsed.end,
                                               "start_time":parsed.start_time,"end_time":parsed.end_time})
    structured_benefits=[]
    for entry in row.get("benefits") or []:
        if not isinstance(entry,dict):
            continue
        value,condition=clean(entry.get("text"),550),clean(entry.get("condition") or entry.get("eligibility"),240)
        if value:
            structured_benefits.append({"text":value,"condition":condition})
    return {"source_fields":payload,"courses":courses,"field_states":states,"benefit_details":structured_benefits,
            "reviewed_schedules":reviewed_schedules}
