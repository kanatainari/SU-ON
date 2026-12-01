"""In-memory records aligned with public.programs column names and types."""

from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Literal, Union


JsonValue = Union[str, int, float, bool, None, list["JsonValue"], dict[str, "JsonValue"]]


@dataclass
class Program:
    notice_id: str | None = None
    title: str | None = None
    site: str | None = None
    link: str | None = None
    id: int | None = None
    category: str | None = None
    categories: list[str] | None = None
    summary: str | None = None
    department: str | None = None
    organizer: str | None = None
    poster_url: str | None = None
    created_date: date | None = None
    apply_start: date | None = None
    apply_end: date | None = None
    apply_start_time: time | None = None
    apply_end_time: time | None = None
    apply_period_raw: str | None = None
    recruitment_type: str | None = None
    program_start: date | None = None
    program_end: date | None = None
    program_period_raw: str | None = None
    schedule_details: JsonValue = None
    target: str | None = None
    grade_requirement: str | None = None
    department_requirement: str | None = None
    requirements: JsonValue = None
    preferred_qualifications: JsonValue = None
    team_requirement: str | None = None
    capacity: str | None = None
    application_method: str | None = None
    application_url: str | None = None
    location: str | None = None
    cost: str | None = None
    benefits: JsonValue = None
    contact: str | None = None
    attachments: JsonValue = None
    recruitment_status: str = "UNKNOWN"
    activity_status: str = "UNKNOWN"
    verification_status: str = "PENDING"
    extraction_method: list[str] | None = None
    evidence: dict[str, JsonValue] = field(default_factory=dict)
    review_reasons: list[str] = field(default_factory=list)
    content_hash: str | None = None
    first_crawled_at: datetime | None = None
    last_crawled_at: datetime | None = None
    verified_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class ValidationIssue:
    category: Literal["missing", "date", "format"]
    field: str
    code: str


@dataclass(frozen=True)
class NormalizedProgram:
    program: Program
    issues: tuple[ValidationIssue, ...]
