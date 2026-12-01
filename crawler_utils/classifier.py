"""Classify a notice from evidence about its purpose, audience and application."""

from collections.abc import Mapping
from dataclasses import dataclass
import re
from typing import Literal

from .date_parser import seoul_now
from .normalizer import normalize_program


CATEGORY_PATTERNS = {
    "COMPETITION": r"공모전|경진\s*대회|(?:스피치|발표|콘텐츠\s*개발|아이디어)\s*대회|챌린지\s*대회",
    "HACKATHON": r"해커\s*톤|hackathon",
    "TRAINING": r"(?:국내외|국내|해외|어학|직무|단기|집중)\s*연수|연수\s*(?:과정|프로그램|참가|참여|생\s*모집)",
    "GLOBAL_EXCHANGE": r"교환\s*학생|방문\s*학생|해외\s*(?:탐방|교류|파견)|국제\s*교류\s*(?:프로그램|참가)",
    "CAREER_EDUCATION": (
        r"직무\s*(?:역량\s*강화|교육|캠프|훈련)|실무\s*(?:교육|과정|훈련)|부트\s*캠프|"
        r"공정\s*교육|실습\s*특강|(?:면접|서류)\s*대비반|모의\s*면접|역량\s*강화\s*교육"
    ),
    "CERTIFICATION": r"자격증|자격\s*(?:취득|과정)|기술\s*자격|\bcertificate\b|\bGTQ\b|컴퓨터\s*활용\s*능력",
    "INTERNSHIP": r"인턴\s*십|(?:산업|체험형|채용연계형)\s*인턴|인턴\s*(?:모집|프로그램)|현장\s*실습",
    "MENTORING": r"멘토링|(?:멘토|멘티)\s*(?:단|모집)",
    "STUDENT_ACTIVITY": r"동아리|서포터즈|학생\s*(?:기자단|홍보대사)",
    "VOLUNTEERING": r"(?:사회\s*)?봉사\s*(?:활동|단|자|프로그램)",
    "STARTUP": r"창업\s*(?:지원|보육|사업화|캠프|교육|멘토링)|예비\s*창업자\s*육성",
    "SEMINAR": r"특강|세미나|채용\s*설명회|취업\s*설명회",
    "SCHOLARSHIP": r"장학\s*(?:금|생)|활동비\s*(?:지원|신청)|학업\s*지원금",
}
# Specific program formats win ties with a broad session format.
CATEGORY_PRIORITY = (
    "HACKATHON", "COMPETITION", "CERTIFICATION", "GLOBAL_EXCHANGE", "INTERNSHIP",
    "SCHOLARSHIP", "TRAINING", "STARTUP", "MENTORING", "VOLUNTEERING",
    "STUDENT_ACTIVITY", "CAREER_EDUCATION", "SEMINAR",
)
STUDENTS = r"대학\s*생|대학\s*재학생|재학생|휴학생|학부생|대학원생|신입생|본교\s*학생|\b학생\b"
STAFF = r"교직원|교수진|교원|교수자|직원"
TARGET_LABEL = re.compile(
    r"(?:^|[■●▶○※·•\s])(?:(?:모집|신청|참여|참가|지원|교육|수강)\s*)?"
    r"(?:대상자?|지원\s*자격|신청\s*자격)\s*[:：]\s*([^\n]{1,150})"
)
INTAKE = re.compile(
    r"(?:참가자?|참여자?|수강생|신청자|모집|접수|지원|신청)\s*(?:신청\s*)?"
    r"(?:모집|대상|방법|기간|접수|양식|폼|안내|하기|중\b)|"
    r"(?:상시|선착순)\s*(?:모집|접수|신청)|"
    r"(?:참가자|참여자|수강생|신청자|연수생|멘토|멘티)(?:를|을)?\s*(?:추가\s*)?모집|"
    r"(?:신청|접수)(?:을|를)?\s*받습니다|(?:사전|별도)\s*신청\s*없이\s*(?:참가|참여|참석)|"
    r"(?:누구나|현장)\s*(?:참가|참여|참석)\s*가능|"
    r"(?:^|\s)(?:모집|접수|신청)\s*(?:공고|[:：])|(?:모집|접수)\s*(?:[)\]〉>]|$)"
)
CHANGES = {
    "ADDITIONAL_RECRUITMENT": r"추가\s*모집",
    "RECRUITMENT_EXTENSION": r"(?:모집|신청|접수)\s*(?:기간\s*)?연장|(?:모집|신청|접수)\s*마감\s*연장",
    "REANNOUNCEMENT": r"재\s*(?:공고|모집)",
    "SCHEDULE_CHANGE": r"(?:일정|일시|기간|장소)\s*변경(?:\s*(?:안내|공지|됨|되었습니다)|\s*[)\]]|\s*$)",
    "CANCELLATION": r"(?:모집|접수|행사|프로그램|운영|개최)\s*취소(?!\s*(?:방법|절차|신청|가능))",
    "EARLY_CLOSURE": r"(?:모집|신청|접수)\s*조기\s*(?:마감|종료)",
}
RESULT = re.compile(
    r"(?:수상자|당선자|합격자|선발자|선정자)\s*(?:명단|발표|안내)|"
    r"(?:수상|합격|선발|선정|행사|심사|개최)\s*결과\s*(?:발표|안내|공지|$)|"
    r"수상작\s*(?:발표|안내|공개)|활동\s*보고서\s*(?:작성\s*및\s*)?제출\s*안내|"
    r"(?:행사|프로그램|대회|특강|연수|해커톤)?\s*(?:성료|후기)\s*(?:안내|보고|[)\]]|$)"
)
RESULT_BODY = re.compile(
    r"(?:행사|프로그램|대회|특강|연수|해커톤).{0,25}(?:성료했|마쳤습니다|종료되었습니다)|"
    r"(?:수상자|합격자|선발자|선정자).{0,15}(?:발표합니다|공개합니다)"
)
ADMIN = re.compile(
    r"등록금\s*납부|수강\s*신청|성적\s*(?:열람|정정|확인)|휴\s*[·ㆍ/]?\s*복학|"
    r"수변전실.{0,24}정전|계절학기.{0,24}(?:시험\s*일정|학점교류)|"
    r"교직과정\s*이수신청서|교원자격\s*무시험검정원서|"
    r"교내.{0,8}무선인터넷.{0,24}이용\s*안내|외국어\s*졸업\s*인증신청서|"
    r"학생\s*통학버스.{0,24}(?:운행|탑승시스템)|대학수학능력시험.{0,24}수업시간|"
    r"학사\s*일정|증명서\s*발급|(?:시설|주차장|도서관|건물)\s*(?:이용\s*안내|운영\s*시간|점검|휴관)"
)
PROMOTION = re.compile(r"홍보\s*(?:영상|자료|브로슈어)|기관\s*소개|단순\s*홍보")
CLOSED = re.compile(r"(?:모집|신청|접수)\s*(?:조기\s*)?(?:마감|종료)(?:\s*[)\]]|\s*$)")
ALWAYS = re.compile(r"상시\s*(?:모집|접수|신청)")
FIRST = re.compile(r"선착순\s*(?:모집|접수|신청|\d+\s*명)")
EXPIRY_VAGUE = re.compile(r"예산\s*소진|정원\s*충원|마감\s*시까지")
SEGMENTS = re.compile(r"\s+(?:및|또는)\s+|\n|[。;]|(?<=[.!?])\s+")


@dataclass(frozen=True)
class Match:
    field: str
    text: str


@dataclass(frozen=True)
class Classification:
    decision: Literal["INCLUDE", "EXCLUDE", "REVIEW", "UPDATE"]
    category: str | None
    categories: tuple[str, ...]
    reasons: tuple[str, ...]
    review_reasons: tuple[str, ...]
    evidence: dict


def text_value(record, field):
    value = record.get(field)
    return value.strip() if isinstance(value, str) else ""


def requirement_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        value = value.values()
        return "\n".join(map(requirement_text, value))
    if isinstance(value, (list, tuple)):
        return "\n".join(map(requirement_text, value))
    return ""


def match_in(pattern, text, field):
    match = re.search(pattern, text, flags=re.IGNORECASE) if isinstance(pattern, str) else pattern.search(text)
    if match is None:
        return None
    return Match(field, text[max(0, match.start() - 32):match.end() + 45].strip())


def skip_detail_for_title(title):
    """Only skip unambiguous routine notices. Ambiguous titles reach the detail parser."""
    return (
        bool(ADMIN.search(title))
        and bool(re.search(r"(?:안내|공지|고지|일정|시간|휴관|점검|발급)\s*[.!]?$", title))
        and not re.search(r"프로그램|참가|참여|비교과|대학생|학습\s*지원|특별|모집", title)
        and not INTAKE.search(title)
        and not any(re.search(pattern, title, re.IGNORECASE) for pattern in CATEGORY_PATTERNS.values())
        and not any(re.search(pattern, title) for pattern in CHANGES.values())
    )


def is_explorable(title, evidence):
    """Keep archived/admin notices addressable for existing user records."""
    decision = ((evidence or {}).get("classification") or {}).get("decision")
    academic = re.search(r"계절학기\s*(?:운영\s*|수강신청\s*)?안내\s*$|학점\s*교류\s*안내\s*$", title)
    return not (decision == "EXCLUDE" or academic or skip_detail_for_title(title)
                or RESULT.search(title) and not INTAKE.search(title))


def body_change_match(pattern, body):
    for hit in re.finditer(pattern, body):
        tail = body[hit.end():].split("\n", 1)[0].strip()
        if re.match(r"(?:될\s*수|시\b|가능|방법|절차|예정)", tail):
            continue
        if (
            hit[0].endswith(("안내", "공지", "되었습니다", "됨"))
            or re.match(r"(?:을|를)?\s*(?:하였|합니다|하오니|되었|됐|공지|안내)", tail)
            or not tail and not body[body.rfind("\n", 0, hit.start()) + 1:hit.start()].strip()
        ):
            return Match("body", body[hit.start():hit.end() + min(len(tail) + 1, 40)].strip())
    return None


def category_matches(title, program_type, activity, body):
    matches = {}
    category_order = {code: index for index, code in enumerate(CATEGORY_PRIORITY)}
    purposes = [
        ("program_type", program_type, 4),
        ("title", title, 3),
        ("activity_content", activity, 2),
    ]
    purposes.extend(
        ("body", part, 1)
        for part in SEGMENTS.split(body)
        if INTAKE.search(part) or re.search(r"(?:주요\s*활동|활동(?:\s*내용)?|교육\s*내용|프로그램\s*유형)\s*[:：]", part)
    )
    for field, value, weight in purposes:
        for part in SEGMENTS.split(value):
            if RESULT.search(part):
                continue
            part_matches = {
                code: hit for code, pattern in CATEGORY_PATTERNS.items()
                if (hit := match_in(pattern, part, field))
            }
            # A contest about volunteering or a seminar about internships has one format.
            if "HACKATHON" in part_matches and not re.search(r"별도|동시|연계", part):
                part_matches.pop("COMPETITION", None)
            elif "COMPETITION" in part_matches:
                part_matches.pop("VOLUNTEERING", None)
                part_matches.pop("STUDENT_ACTIVITY", None)
            if "SEMINAR" in part_matches and re.search(r"(?:인턴십|현장실습)\s*(?:설명회|특강|세미나)", part):
                part_matches.pop("INTERNSHIP", None)
            if "CERTIFICATION" in part_matches and "SEMINAR" in part_matches:
                part_matches.pop("SEMINAR", None)
            if "SEMINAR" in part_matches and "CAREER_EDUCATION" in part_matches:
                redundant = "SEMINAR" if re.search(r"실습|실무|부트\s*캠프", part) else "CAREER_EDUCATION"
                part_matches.pop(redundant)
            if "SEMINAR" in part_matches and re.search(r"(?:동아리|서포터즈)\s*(?:연합|주최|주관)", part):
                part_matches.pop("STUDENT_ACTIVITY", None)
            for code, hit in part_matches.items():
                if code not in matches or weight > matches[code][0]:
                    matches[code] = weight, hit

    ordered = sorted(matches, key=lambda code: (-matches[code][0], category_order[code]))
    return {code: vars(matches[code][1]) for code in ordered}


def audience_matches(title, body, record):
    information = (record.get("evidence") or {}).get("information")
    if isinstance(information, dict):
        audience = information.get("audience", {})
        conflicts = information.get("conflicts", {})
        if "target" in conflicts or "requirements" in conflicts:
            return None, None, None
        if audience.get("eligible") or audience.get("excluded"):
            from .info_extractor import STUDENT_GROUPS

            excluded = set(audience.get("excluded", []))
            eligible = set(audience.get("eligible", [])) - excluded
            if "UNDERGRAD" in excluded:
                eligible -= {"SUWON_UNDERGRAD", "OTHER_UNIVERSITIES"}
            text = text_value(record, "target") or ", ".join(sorted(eligible))
            if eligible & STUDENT_GROUPS:
                return Match("target", text), None, None
            if eligible == {"STAFF"}:
                return None, Match("target", text), None
            if eligible == {"ALUMNI"}:
                return None, None, Match("target", text)
            return None, None, None
    labelled = [("body", match[1]) for match in TARGET_LABEL.finditer(body)]
    labelled.extend(
        (name, text_value(record, name))
        for name in ("target", "eligibility", "grade_requirement", "department_requirement")
    )
    labelled.append(("requirements", requirement_text(record.get("requirements"))))
    audiences = [
        *labelled,
        ("title", title),
    ]
    student = staff = alumni = None
    for field, phrase in audiences:
        # Stop at the next common field label within single-line HTML text.
        phrase = re.split(r"\s+(?:기간|방법|장소|문의|일시|모집\s*인원)\s*[:：]", phrase, maxsplit=1)[0]
        if field == "title":
            join = r"\s*(?:및|,|·|/)\s*"
            student_pattern = (
                rf"(?:{STUDENTS})\s*(?:대상|전용|참여|참가|모집)|학생\s*동아리|"
                rf"(?:{STUDENTS}){join}(?:{STAFF})\s*대상|"
                rf"(?:{STAFF}){join}(?:{STUDENTS})\s*대상"
            )
            staff_pattern = rf"(?:{STAFF})(?:\s*및\s*{STAFF})*\s*(?:전용|한정|대상)"
        else:
            student_pattern = STUDENTS
            staff_pattern = STAFF if (field == "target" or field == "body") else rf"(?:{STAFF})\s*(?:전용|한정|만)"
        student = student or match_in(student_pattern, phrase, field)
        if not re.search(STUDENTS, phrase) and (field == "title" or not re.search(r"누구나|전체|일반인", phrase)):
            staff = staff or match_in(staff_pattern, phrase, field)
            if field != "title":
                alumni = alumni or match_in(r"^\s*졸업생\s*(?:만|한정|전용)?\s*$", phrase, field)

    # An explicit audience clause in unlabelled body text also counts.
    student = student or match_in(
        rf"(?:{STUDENTS})(?:이라면)?\s*(?:누구나|대상으로|대상\s|참여\s*가능|신청\s*가능)", body, "body",
    )
    # Explicitly open attendance also includes university students.
    student = student or match_in(r"누구나\s*(?:참여|참가|신청|참석)\s*가능", title, "title")
    student = student or match_in(r"누구나\s*(?:참여|참가|신청|참석)\s*가능", body, "body")
    staff = staff or match_in(rf"(?:{STAFF})\s*(?:전용|한정|만\s*(?:신청|참여)\s*가능)", body, "body")
    return student, staff, alumni


def cutoff_date(as_of):
    return as_of.replace(year=as_of.year - 1, day=28 if as_of.month == 2 and as_of.day == 29 else as_of.day)


def classify_notice(record: Mapping, *, detail_text=None, as_of=None, publication_date_reliable=True):
    as_of = as_of or seoul_now().date()
    title = text_value(record, "title")
    body = detail_text if isinstance(detail_text, str) and detail_text.strip() else text_value(record, "summary")
    program = normalize_program(record).program
    published = program.created_date if publication_date_reliable else None
    start, end = program.apply_start, program.apply_end
    content = f"{title}\n{body}"
    signals = {}

    def record_signal(name, hit):
        if hit:
            signals[name] = vars(hit)
        return bool(hit)

    changes = [
        code for code, pattern in CHANGES.items()
        if record_signal(code, match_in(pattern, title, "title") or body_change_match(pattern, body))
    ]
    title_result = match_in(RESULT, title, "title")
    has_result = record_signal("RESULT", title_result or match_in(RESULT_BODY, body, "body"))
    has_admin = record_signal("ADMIN", match_in(ADMIN, title, "title"))
    has_promotion = record_signal("PROMOTION", match_in(PROMOTION, title, "title"))
    always = record_signal("ALWAYS_OPEN", match_in(ALWAYS, title, "title") or match_in(ALWAYS, body, "body"))
    first = record_signal("FIRST_COME", match_in(FIRST, title, "title") or match_in(FIRST, body, "body"))
    title_intake = match_in(INTAKE, title, "title")
    body_intake = match_in(INTAKE, body, "body")
    intake = record_signal("INTAKE", title_intake or body_intake)
    source_closed = text_value(record, "status") == "마감"
    closed = (
        bool(CLOSED.search(title)) or source_closed
        or program.recruitment_status in {"CLOSED", "CANCELLED"}
    )
    if source_closed:
        signals["SOURCE_CLOSED"] = vars(Match("status", "마감"))
    for field in ("application_method", "application_url"):
        value = text_value(record, field)
        if value:
            intake = record_signal(field.upper(), Match(field, value[:120])) or intake
    if start or end:
        signals["APPLICATION_PERIOD"] = {
            "start": start.isoformat() if start else None,
            "end": end.isoformat() if end else None,
        }
        intake = True
    reported_open = program.recruitment_status in {"OPEN", "ALWAYS_OPEN", "FIRST_COME"}
    if reported_open:
        signals["STRUCTURED_RECRUITMENT_STATUS"] = vars(Match("recruitment_status", program.recruitment_status))
    intake = intake or always or first or reported_open
    open_now = (
        not closed and (not start or start <= as_of) and (not end or end >= as_of)
        and (
            (start is not None and end is not None)
            or reported_open
            or (always and published == as_of and not EXPIRY_VAGUE.search(content))
        )
    )
    schedule_evidence = program.evidence.get("schedule")
    if isinstance(schedule_evidence, dict):
        # A freshly computed schedule state carries time/conflict evidence the date-only fallback lacks.
        evaluated_at = schedule_evidence.get("status_as_of")
        open_now = (
            isinstance(evaluated_at, str) and evaluated_at[:10] == as_of.isoformat()
            and program.recruitment_status in {"OPEN", "ALWAYS_OPEN", "FIRST_COME"}
        )
    student, staff, alumni = audience_matches(title, body, record)
    record_signal("STUDENT_ELIGIBLE", student)
    record_signal("STAFF_AUDIENCE", staff)
    record_signal("ALUMNI_ONLY", alumni)
    information = program.evidence.get("information") or {}
    summaries = information.get("fields", {}).get("summary", [])
    attached_summary = program.summary if any(
        row.get("value") == program.summary and row["source"].startswith(("attachment:", "ocr:")) for row in summaries
    ) else ""
    categories = category_matches(
        title,
        text_value(record, "program_type") or text_value(record, "recruitment_type"),
        text_value(record, "activity_content") or attached_summary or "",
        body,
    )

    reasons, reviews = [], []
    if published is None:
        reviews.append("UNKNOWN_PUBLICATION_DATE" if publication_date_reliable else "UNVERIFIED_PUBLICATION_DATE")
    elif published > as_of:
        reviews.append("FUTURE_PUBLICATION_DATE")
    if not student:
        reviews.append("UNKNOWN_STUDENT_ELIGIBILITY")
    if not intake:
        reviews.append("NO_APPLICATION_EVIDENCE")
    if not categories:
        reviews.append("UNCLASSIFIED_CATEGORY")

    cutoff = cutoff_date(as_of)
    if changes:
        decision = "UPDATE"
        reasons.extend(changes)
        reviews.append("UNRESOLVED_UPDATE_RELATION")
    elif (staff or alumni) and not student:
        decision = "EXCLUDE"
        reasons.append("STAFF_ONLY" if staff else "ALUMNI_ONLY")
    elif has_result and not (title_intake or body_intake or open_now or program.application_method or program.application_url):
        decision = "EXCLUDE"
        reasons.append("RESULT_OR_RECAP")
    elif (has_admin or has_promotion) and not (student and intake and categories):
        decision = "EXCLUDE"
        reasons.append("ADMINISTRATIVE" if has_admin else "PROMOTION_ONLY")
    elif published is not None and published < cutoff and not open_now:
        decision = "EXCLUDE"
        reasons.append("OUTSIDE_ONE_YEAR_WINDOW")
    elif ((published is None and not open_now) or (published and published > as_of)
          or not student or not intake or not categories or has_result or staff):
        decision = "REVIEW"
        if has_result and intake:
            reviews.append("MIXED_RESULT_AND_RECRUITMENT")
        if staff and student:
            reviews.append("CONFLICTING_AUDIENCE")
        reasons.extend(reviews)
    else:
        decision = "INCLUDE"
        reasons.append("CURRENTLY_RECRUITING" if open_now else "WITHIN_ONE_YEAR_WINDOW")

    return Classification(
        decision=decision, category=next(iter(categories), None), categories=tuple(categories),
        reasons=tuple(reasons), review_reasons=tuple(reviews) if decision != "EXCLUDE" else (),
        evidence={
            "as_of": as_of.isoformat(), "cutoff": cutoff.isoformat(), "decision": decision,
            "reasons": reasons, "change_types": changes, "signals": signals,
            "categories": categories, "current_recruitment": open_now,
            "publication_date": published.isoformat() if published else None,
            **({"update_relation": "UNRESOLVED"} if changes else {}),
        },
    )


def annotate_notice(record, **kwargs):
    result = classify_notice(record, **kwargs)
    record.update(
        category=result.category, categories=list(result.categories),
        review_reasons=list(dict.fromkeys([*(record.get("review_reasons") or []), *result.review_reasons])),
        evidence={**(record.get("evidence") or {}), "classification": result.evidence},
        verification_status="PENDING",
    )
    return result
