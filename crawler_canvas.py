"""Collect public Canvas extracurricular courses without authenticating."""
from datetime import datetime
from urllib.parse import urlencode, urlsplit

from bs4 import BeautifulSoup
import requests

from crawler_utils.classifier import annotate_notice
from crawler_utils.attachment_parser import (Attachment, AttachmentReader, discover_attachments, enrich_attachments,
    filename_format, merge_attachment_packet, open_public, safe_filename)
from crawler_utils.date_parser import SEOUL, ScheduleText, build_schedule, extract_schedule_text, html_schedule_text
from crawler_utils.info_extractor import Fact, annotate_information, html_facts, public_excerpt
from crawler_utils.ocr_parser import OCRBatch, discover_posters
from crawler_utils.source_capture import application_links, structured_html

ROOT = "https://canvas.suwon.ac.kr"
LIST = ROOT + "/extracurriculuam"
SITE = "Canvas 비교과 과정"
CATEGORIES = ("699d91c91d45a729a508b089", "699d91c91d45a729a508b08b",
              "699d91c91d45a729a508b08c", "699e5760bc1fe83a7201b59e", "699d91c91d45a729a508b079")


def anonymous_headers(session):
    entry = session.get(LIST, timeout=(5, 15))
    entry.raise_for_status()
    meta = BeautifulSoup(entry.text, "html.parser").select_one('meta[name="csrf-token"]')
    if not meta or not meta.get("content"):
        raise RuntimeError("Canvas public session unavailable")
    return {"Accept":"application/json", "Referer":LIST, "X-CSRF-TOKEN":meta["content"]}


def media_headers(session, headers):
    def for_url(url):
        target = urlsplit(url)
        if (target.scheme, target.netloc) != ("https", "canvas.suwon.ac.kr") or not target.path.startswith("/api/v1/files/"):
            return {}
        prepared = session.prepare_request(requests.Request("GET", url))
        return {"Cookie": prepared.headers.get("Cookie", ""), "Referer": LIST,
                "X-CSRF-TOKEN": headers["X-CSRF-TOKEN"]}

    return for_url


def public_pages(session, pages, size=24, *, headers=None):
    headers = headers or anonymous_headers(session)
    for page in range(1, pages+1):
        query = urlencode([("page_index",page),("page_size",size),("published","true"),
                           *[("category_courses[]",key) for key in CATEGORIES],
                           ("category_organizations[]","699d91c91d45a729a508b087"),
                           ("catalog[catalog_id]","699e585d0f0f9f0bbe0d3f00"),("orderby","created_at desc")], safe="[]")
        response = session.get(ROOT+"/api/v1/courses?"+query, headers=headers, timeout=(5, 20))
        response.raise_for_status()
        data = response.json()
        if not isinstance(data,list):
            raise RuntimeError("Canvas public response was not a course list")
        yield data
        if len(data)<size:
            break


def local_clock(value):
    if not value:
        return ""
    parsed=datetime.fromisoformat(value)
    return parsed.astimezone(SEOUL).isoformat(sep=" ",timespec="seconds").split("+")[0] if parsed.tzinfo else ""


def parse_course(row, *, ocr_enabled=None, request_headers=None):
    import re

    key, title = row.get("course_id"), row.get("title")
    if not isinstance(key,str) or not re.fullmatch(r"[0-9a-f]{24}",key) or not title:
        raise ValueError("Invalid public course")
    link = f"{ROOT}/courses/{key}"
    content=BeautifulSoup(row.get("description") or "", "html.parser")
    tables, lines=html_schedule_text(content)
    body="\n".join([*tables,*lines])
    facts=list(html_facts(content))
    ocr=OCRBatch(enabled=ocr_enabled,deduplicate=True,track_posters=True)
    ocr.urls(discover_posters(content,[],link,source="board"), request_headers=request_headers)
    listed_files = [{**{k: item.get(k) for k in ("name", "url", "file_ext", "file_size")},
                     "file_id": item.get("file_id") or item.get("_id"),
                     "filename": item.get("display_name") or item.get("filename")}
                    for item in row.get("attachments") or [] if isinstance(item, dict) and not item.get("deleted_at")]
    documents = discover_attachments(content, link)
    session_files = {}
    for item in listed_files:
        file_id = item["file_id"]
        name = safe_filename(item["filename"] or item["name"])
        if request_headers and isinstance(file_id, str) and re.fullmatch(r"[0-9a-f]{24}", file_id) and filename_format(name):
            url = f"{ROOT}/api/v1/files/{file_id}/download?inline=true"
            if url not in {x.url for x in documents}:
                documents.append(Attachment(url, name, notice_url=link))
            session_files[url] = (name, item.get("name"))

    def read_public(url, headers, remaining, **kwargs):
        extra = request_headers(url) if request_headers else {}
        return open_public(url, {**headers, **extra}, remaining, **kwargs)

    attachment_reader = AttachmentReader(opener=read_public) if request_headers else None
    attachments, attachment_dates, attachment_facts = enrich_attachments(documents, reader=attachment_reader, document_hook=ocr)
    for item in attachments["attachments"]:
        if item.get("url") in session_files:
            item["download_method"] = "PUBLIC_SESSION"
            item["filename"], item["publisher_object_name"] = session_files[item["url"]]
    enrollment=row.get("recruitment") or {}
    fields=[*extract_schedule_text(tables,"detail_table"),*extract_schedule_text(lines),*attachment_dates,*ocr.dates]
    if published := local_clock(row.get("created_at")):
        fields.append(ScheduleText("created_at", published, "canvas_structured"))
    for kind, source, start, end in (
        ("apply",enrollment,"recruit_start_date","recruit_end_date"),
        ("program",row,"start_at","end_at"),
    ):
        a,b=local_clock(source.get(start)),local_clock(source.get(end))
        if a and b:
            fields.append(ScheduleText(kind,f"{a} ~ {b}","canvas_structured"))
        elif kind=="apply" and a:
            fields.append(ScheduleText("apply_start",a,"canvas_structured"))
        elif kind=="apply" and b:
            fields.append(ScheduleText("apply_end",b,"canvas_structured"))
    schedule=build_schedule(fields,title=title,text=body,
                            live_status="접수마감" if enrollment.get("recruit_status")=="closed" else "")
    merge_attachment_packet(schedule, attachments)
    ocr.merge(schedule)
    if body and not any(f.field=="summary" for f in facts):
        excerpt=public_excerpt(body)
        facts.append(Fact("summary","",excerpt[:300]+("…" if len(excerpt)>300 else ""),"detail","body_excerpt"))
    record={"notice_id":"canvas_"+key,"site":SITE,"title":title,"link":link,**schedule}
    annotate_information(record,[*facts,*attachment_facts,*ocr.facts])
    if row.get("has_thumbnail"):
        record["poster_url"]=f"{ROOT}/storage/course/{key}/middle_thumbnail.jpg"
    record["evidence"]["canvas"]={"course_id":key,"source_url":link,
        "enrollment_permission":(enrollment.get("enroll_info") or {}).get("permission",{}).get("enroll"),
        "application_range":{field:enrollment.get(field) for field in ("recruit_start_date","recruit_end_date")},
        "learning_range":{field:row.get(field) for field in ("start_at","end_at")}}
    record["source_capture"] = {
        "native_id": key, "body_html": structured_html(content),
        "application_links": application_links(content, link),
        "structured": {**{field: row.get(field) for field in (
            "title", "created_at", "type", "language", "issue_certificate", "enrollment_count", "application_count",
            "category_organizations", "category_subjects", "category_courses", "category_course_classifications",
            "start_at", "end_at", "has_thumbnail", "external_course_link",
        )}, "recruitment": {field: enrollment.get(field) for field in (
            "recruit_start_date", "recruit_end_date", "recruit_limit", "recruit_limit_numbers", "recruit_status",
        )}, "public_attachments": listed_files},
    }
    annotate_notice(record,detail_text=body)
    return record, body


def crawl(max_pages, *, collected, ocr_enabled=None):
    seen=set()
    with requests.Session() as session:
        headers = anonymous_headers(session)
        for page in public_pages(session,max_pages,headers=headers):
            for row in page:
                if row.get("published") is not True or row.get("exposed") is False or row.get("course_id") in seen:
                    continue
                record,body=parse_course(row,ocr_enabled=ocr_enabled,request_headers=media_headers(session,headers))
                seen.add(row["course_id"])
                collected(record,body,[])
