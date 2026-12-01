"""Persist source-specific observations in the common program transaction."""
from datetime import date, datetime, timezone
import json

from sqlalchemy import JSON, MetaData, Table, null, select
from sqlalchemy.dialects.postgresql import insert

from .catalog_sources import CANVAS_SITE, CAREER_SITE
from .validator import source_snapshot


SOURCE_TABLES = ("canvas_programs","career_programs","career_courses","notice_programs",
                 "program_source_captures","program_evidence")


def reflect_details(connection):
    from .storage import StorageError

    metadata = MetaData()
    tables = {name: Table(name, metadata, schema="public", autoload_with=connection) for name in SOURCE_TABLES}
    if "date_conflicts" not in tables["career_courses"].c:
        raise StorageError("SOURCE_DETAILS_SCHEMA_MISMATCH")
    return tables


def upsert(connection, table, values, keys, refresh=()):
    from sqlalchemy import func

    stmt = insert(table).values(**{key:null() if value is None and isinstance(table.c[key].type,JSON) else value
                                  for key,value in values.items()})
    refresh = set(refresh)
    updates = {key:stmt.excluded[key] if key in refresh else func.coalesce(table.c[key],stmt.excluded[key])
               for key in values if key not in keys}
    connection.execute(stmt.on_conflict_do_update(index_elements=[table.c[k] for k in keys],set_=updates))


def store_details(connection, tables, program_id, record):
    from scripts.local_source_storage import SOURCE_TABLES as by_site, source_values, update_capture_states

    packet = record.get("source_capture")
    site = record["site"]
    if not packet or site not in by_site:
        return
    details, courses = source_values(record,packet)
    for key in ("provider","topic_classification","course_classification","application_counts","additional_details"):
        if isinstance(details.get(key),str):
            details[key]=json.loads(details[key])
    for key in ("certificate","unlimited"):
        if isinstance(details.get(key),bool):
            details[key]=int(details[key])
    refresh = ("enrolled_count","application_counts") if site==CANVAS_SITE else ()
    upsert(connection,tables[by_site[site]],{"program_id":program_id,**details},("program_id",),
           tuple(k for k in refresh if details[k] is not None))
    ct=tables["career_courses"]
    if site==CAREER_SITE:
        known=list(connection.execute(select(ct).where(ct.c.program_id==program_id)).mappings())
        for course in courses:
            course=dict(course)
            original_dates={}
            for name in ("application","education"):
                keys=(name+"_start",name+"_end")
                a,b=(date.fromisoformat(course[k]) if course[k] else None for k in keys)
                if a and b and a>b:
                    original_dates[name]={k:course[k] for k in keys}
                    a=b=None
                course.update(dict(zip(keys,(a,b))))
            matches=[x for x in known if x["title"]==course["title"] and all(
                not x[k] or not course[k] or x[k]==course[k] for k in ("education_start","education_end"))]
            exact=next((x for x in matches if x["ordinal"]==course["ordinal"]),None)
            if exact is None and len(matches)>1:
                continue
            ordinal=exact["ordinal"] if exact else matches[0]["ordinal"] if matches else max((x["ordinal"] for x in known),default=0)+1
            course.update(program_id=program_id,ordinal=ordinal)
            if original_dates:
                course["date_conflicts"]=original_dates
            upsert(connection,ct,course,("program_id","ordinal"),tuple(k for k in ("applied_count","application_available") if course[k] is not None))
            if not matches:
                known.append(course)
    evidence=record["evidence"]
    extraction={k:evidence[k] for k in ("schedule","information","ocr","classification","canvas","poster_collection","auto_update","ai") if k in evidence}
    extraction["attachments"]=record.get("attachments") or []
    extraction["courses"]=courses
    existing_table=tables["program_source_captures"]
    existing=connection.scalar(select(existing_table.c.extraction_evidence).where(existing_table.c.program_id==program_id))
    images=(extraction.get("ocr") or {}).get("images") or []
    if existing and any(item.get("status") in {"FAILED","DISABLED"} for item in images):
        last=existing.get("last_successful_ocr") or existing.get("ocr")
        if last:
            extraction["last_successful_ocr"]=last
    upsert(connection,tables["program_source_captures"],{
        "program_id":program_id,"captured_at":datetime.now(timezone.utc),
        "publisher_values":source_snapshot({"source_url":record["link"],**packet}),
        "extraction_evidence":source_snapshot(extraction),
    },("program_id",),("captured_at","publisher_values","extraction_evidence"))
    def store_state(values):
        upsert(connection,tables["program_evidence"],values,("program_id","field"),("status","source_ref","explanation"))
    update_capture_states(None,program_id,{**details,**{k:record.get(k) for k in (
        "target","requirements","application_method","location","benefits","apply_start","apply_end","program_start","program_end")},
        **{f"course.{c['ordinal']}.{key}":value for c in courses for key,value in c.items()
           if key not in {"ordinal","source_excerpt"}}},extraction,{},set(),store_state=store_state)
