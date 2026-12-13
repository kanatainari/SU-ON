"""Public, read-only projection of the programs catalog."""

from datetime import date, datetime, time
import re
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import JSON, Column, Date, Integer, MetaData, Table, Text, Time, case, func, or_, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.exc import SQLAlchemyError

from crawler_utils.config import CATEGORY_LABELS, STATUS_VALUES
from crawler_utils.classifier import is_explorable
from crawler_utils.catalog_sources import DSML_SITE
from crawler_utils.date_parser import seoul_now
from crawler_utils.recruitment import (ACTIVE, KEYS as RECRUITMENT_BOUNDS, current_recruitment,
                                       next_recruitment_transition, recruitment_priority, trusted_context)
from crawler_utils.validator import valid_url
from backend.source_detail import source_detail


class PublicProgram(BaseModel):
    id: int
    title: str
    site: str
    link: str
    category: str | None
    categories: list[str] | None
    summary: str | None
    department: str | None
    organizer: str | None
    poster_url: str | None
    created_date: date | None
    apply_start: date | None
    apply_end: date | None
    program_start: date | None
    program_end: date | None
    target: str | None
    application_url: str | None
    location: str | None
    capacity: str | None
    recruitment_status: str
    recruitment_display: str | None = None
    recruitment_refresh_at: datetime | None = None
    activity_status: str
    verification_status: str | None = None
    notice_kind: str
    explorable: bool = True
    search_text: str = ""
    recruitment_period_conflict: bool = False


class ProgramPage(BaseModel):
    items: list[PublicProgram]
    page: int
    page_size: int
    total: int


class PublicSchedule(BaseModel):
    kind: str
    start: date | None = None
    end: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    session: str | int | None = None


class PublicAttachment(BaseModel):
    filename: str
    url: str | None = None


class ProgramDetail(PublicProgram):
    apply_start_time: time | None
    apply_end_time: time | None
    grade_requirement: str | None
    department_requirement: str | None
    team_requirement: str | None
    cost: str | None
    contact: str | None
    application_method: str | None
    requirements: list[str]
    preferred_qualifications: list[str]
    benefits: list[str]
    schedule_details: list[PublicSchedule]
    attachments: list[PublicAttachment]
    detail_posters: list[str] = []
    poster_collection_status: str | None = None
    source_details: dict[str, list[str]] = {}
    ai_keywords: list[str] = []
    source_fields: dict = {}
    courses: list[dict] = []
    field_states: dict = {}
    benefit_details: list[dict] = []


DETAIL_JSON = ("requirements", "preferred_qualifications", "benefits", "schedule_details", "attachments")
DETAIL_TIMES = ("apply_start_time", "apply_end_time")
DETAIL_FIELDS = tuple(name for name in ProgramDetail.model_fields if name not in PublicProgram.model_fields
                      and name not in {"detail_posters", "poster_collection_status", "source_details", "ai_keywords",
                                       "source_fields", "courses", "field_states", "benefit_details"})
SEARCH_LIST_FIELDS = ("requirements", "preferred_qualifications", "benefits")
SEARCH_DETAIL_FIELDS = ("grade_requirement", "department_requirement", "team_requirement",
                        "application_method", "contact", "cost", *SEARCH_LIST_FIELDS)
SEARCH_FIELDS = ("title", "summary", "site", "department", "organizer", "target", "location",
                 "capacity", *SEARCH_DETAIL_FIELDS)


def fact_text(values):
    return [item["text"].strip() for item in values if isinstance(item, dict)
            and isinstance(item.get("text"), str) and item["text"].strip()] if isinstance(values, list) else []


def search_text(program, evidence):
    parts = []
    information = evidence.get("information") or {}
    for field in SEARCH_FIELDS:
        value = program.get(field)
        accepted = fact_text(value) if field in SEARCH_LIST_FIELDS else [value] if value else []
        parts.extend(accepted)
        if not accepted or field in (information.get("conflicts") or {}):
            continue
        compact = {"".join(text.split()).casefold() for text in accepted}
        for fact in (information.get("fields") or {}).get(field) or []:
            if not isinstance(fact, dict) or not str(fact.get("source", "")).startswith("ocr:"):
                continue
            text = fact.get("value")
            if isinstance(text, dict):
                text = text.get("text")
            if isinstance(text, str) and "".join(text.split()).casefold() in compact:
                parts.append(text)
    parts.extend(public_ai_keywords(evidence))
    return " ".join(dict.fromkeys(parts))


def public_ai_keywords(evidence):
    item = (evidence.get("ai") or {}).get("search_keywords") or {}
    values = item.get("value")
    return [value for value in values if isinstance(value, str)] if item.get("accepted") and isinstance(values, list) else []


def public_detail(row):
    result = dict(row)
    for key in SEARCH_LIST_FIELDS:
        result[key] = fact_text(result.get(key))
    schedule = []
    for item in result.get("schedule_details") or []:
        if isinstance(item, dict) and "kind" in item:
            try:
                schedule.append(PublicSchedule(**item))
            except ValueError:
                continue
    result["schedule_details"] = schedule
    attachments = []
    for item in result.get("attachments") or []:
        if isinstance(item, dict) and isinstance(item.get("filename"), str) and item["filename"].strip():
            url = item.get("url")
            direct = item.get("download_method") == "GET"
            attachments.append(PublicAttachment(filename=item["filename"], url=url if direct and valid_url(url) else None))
    result["attachments"] = attachments
    return result


DATES = {"created_date", "apply_start", "apply_end", "program_start", "program_end"}
PUBLIC_FIELDS = tuple(name for name in PublicProgram.model_fields
                      if name not in {"notice_kind", "recruitment_display", "explorable", "search_text",
                                      "recruitment_period_conflict", "recruitment_refresh_at"})
programs = Table(
    "programs", MetaData(),
    *(Column(name, Integer if name == "id" else Date if name in DATES
             else JSON().with_variant(ARRAY(Text), "postgresql") if name == "categories" else Text)
      for name in PUBLIC_FIELDS),
    *(Column(name, JSON().with_variant(JSONB, "postgresql") if name in DETAIL_JSON
             else Time if name in DETAIL_TIMES else Text) for name in DETAIL_FIELDS),
    Column("evidence", JSON().with_variant(JSONB, "postgresql")),
    Column("review_reasons", JSON().with_variant(ARRAY(Text), "postgresql")),
    schema="public",
)


def catalog_router(get_db, clock=seoul_now):
    router = APIRouter(prefix="/api/v1/programs")
    c = programs.c
    decision = c.evidence["classification"]["decision"].as_string()

    def projection(db, detail=False):
        postgres = db.get_bind().dialect.name == "postgresql"
        reasons = func.cardinality(c.review_reasons) if postgres else func.json_array_length(c.review_reasons)
        archive_notice = or_(c.title.contains("수상작 안내"), c.title.contains("활동보고서 작성 및 제출 안내"))
        kind = case((decision == "UPDATE", "UPDATE"),
                    (or_(decision.in_(("REVIEW", "EXCLUDE")), archive_notice, reasons > 0), "REVIEW"),
                    else_="GENERAL")
        fields = (*PUBLIC_FIELDS, *(DETAIL_FIELDS if detail else SEARCH_DETAIL_FIELDS))
        recruitment_fields = () if detail else (c.apply_start_time, c.apply_end_time, c.schedule_details)
        stmt = select(*(c[name] for name in fields), *recruitment_fields, c.evidence, kind.label("notice_kind"))
        return stmt.where(or_(c.site.is_(None), c.site != DSML_SITE)), kind, postgres

    def annotate(row, now):
        values = dict(row)
        context = trusted_context(values)
        values["recruitment_status"], values["recruitment_display"] = current_recruitment(values, now, context=context)
        values["explorable"] = is_explorable(values["title"], values["evidence"])
        evidence = values["evidence"] or {}
        values["search_text"] = search_text(values, evidence)
        conflicts = (evidence.get("schedule") or {}).get("conflicts") or {}
        values["recruitment_refresh_at"] = next_recruitment_transition(context, now)
        values["recruitment_period_conflict"] = (
            "apply" in conflicts and bool((context or {}).get("conflicted"))
        )
        if values["recruitment_period_conflict"]:
            for key in RECRUITMENT_BOUNDS:
                values[key] = None
        if "attachments" in values:
            values["ai_keywords"] = public_ai_keywords(evidence)
            images = (evidence.get("ocr") or {}).get("images") or []
            posters = []
            for image in images:
                if (not isinstance(image, dict) or image.get("reason") not in {
                    "career_detail_poster", "board_detail_poster", "board_representative_image",
                } or (image.get("status") not in {"PARSED", "QR_ONLY"} and image.get("error") != "OCR_NO_TEXT")):
                    continue
                url = image.get("url")
                inline = image.get("inline_poster")
                if isinstance(inline, str) and re.fullmatch(r"data:image/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/]+={0,2}", inline):
                    posters.append(inline)
                elif isinstance(url, str) and url != values["poster_url"] and valid_url(url) and urlsplit(url).hostname in {
                    "career.suwon.ac.kr", "www.suwon.ac.kr", "dsml.suwon.ac.kr", "canvas.suwon.ac.kr",
                }:
                    posters.append(url)
            values["detail_posters"] = list(dict.fromkeys(posters))
            values["poster_collection_status"] = (evidence.get("poster_collection") or {}).get("status")
            information = evidence.get("information") or {}
            source_details = {}
            for field in ("summary", "benefits", "application_method"):
                if values.get(field) or field not in (information.get("conflicts") or {}):
                    continue
                observations = (information.get("fields") or {}).get(field) or []
                texts = []
                for row in observations:
                    if (not isinstance(row, dict) or row.get("source") != "detail"
                            or row.get("method") != "career_editor_section"):
                        continue
                    value = row.get("value")
                    value = value.get("text") if isinstance(value, dict) else value
                    if isinstance(value, str) and value:
                        texts.append(value)
                if texts:
                    source_details[field] = list(dict.fromkeys(texts))
            values["source_details"] = source_details
        values.pop("evidence", None)
        return values

    @router.get("", response_model=ProgramPage)
    def list_programs(q: str = Query("", max_length=150), category: str | None = Query(None),
                      recruitment_status: str | None = Query(None), notice_kind: str | None = Query(None),
                      page: int = Query(1, ge=1, le=10000), page_size: int = Query(50, ge=1, le=100),
                      db=Depends(get_db)):
        stmt, kind, postgres = projection(db)
        needle = q.strip().casefold()
        labels = {code for code, label in CATEGORY_LABELS.items() if needle and needle in label.casefold()}
        if category:
            if category not in CATEGORY_LABELS:
                raise HTTPException(422, "Unsupported category")
            if postgres:
                from sqlalchemy import cast
                category_match = cast(c.categories, ARRAY(Text)).any(category)
            else:
                row = func.json_each(c.categories).table_valued("value")
                category_match = select(row.c.value).where(row.c.value == category).exists()
            stmt = stmt.where(or_(c.category == category, category_match))
        if recruitment_status:
            if recruitment_status not in STATUS_VALUES["recruitment_status"]:
                raise HTTPException(422, "Unsupported recruitment status")
        if notice_kind:
            if notice_kind not in {"GENERAL", "REVIEW", "UPDATE"}:
                raise HTTPException(422, "Unsupported notice kind")
            stmt = stmt.where(kind == notice_kind)
        try:
            stmt = stmt.order_by(c.created_date.desc().nulls_last(), c.id.desc())
            now = clock()
            wanted = ACTIVE if recruitment_status == "OPEN" else {recruitment_status}
            items = [item for row in db.execute(stmt).mappings()
                     if (item := annotate(row, now))
                     and (not needle or needle in item["search_text"].casefold() or item["category"] in labels)
                     and (not recruitment_status or item["recruitment_status"] in wanted)
                     and (notice_kind != "GENERAL" or item["explorable"])]
            items.sort(key=lambda item: recruitment_priority(item["recruitment_status"], item["recruitment_display"]))
            total = len(items)
            items = items[(page - 1) * page_size:page * page_size]
        except SQLAlchemyError:
            raise HTTPException(503, "Program catalog unavailable") from None
        return {"items": items, "total": total, "page": page, "page_size": page_size}

    @router.get("/{program_id}", response_model=ProgramDetail)
    def program_detail(program_id: int, db=Depends(get_db)):
        stmt, _, _ = projection(db, detail=True)
        try:
            item = db.execute(stmt.where(c.id == program_id)).mappings().one_or_none()
            if item is not None:
                extra = source_detail(db, item)
        except SQLAlchemyError:
            raise HTTPException(503, "Program catalog unavailable") from None
        if item is None:
            raise HTTPException(404, "Program not found")
        detail=annotate(item, clock())
        reviewed=extra.pop("reviewed_schedules")
        if reviewed:
            detail["schedule_details"]=[*(detail["schedule_details"] or []),*reviewed]
        return {**public_detail(detail), **extra}

    return router
