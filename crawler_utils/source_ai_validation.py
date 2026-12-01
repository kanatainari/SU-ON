"""Validate scoped Luna findings against independently captured source material."""
import re
import unicodedata

OUTCOMES = {"CONFIRMED", "SOURCE_ABSENT", "NOT_APPLICABLE", "REDUNDANT", "COLLECTION_FAILURE",
            "ANALYSIS_FAILURE", "VALIDATION_FAILURE", "CONFLICT", "UNDETERMINED"}
FIELDS = {"target", "requirements", "organizer", "activities", "location", "benefits", "application_method",
          "completion_requirements", "cautions", "capacity", "application_period", "learning_period",
          "submission_deadline", "event_schedule", "courses"}
PERIOD_FIELDS = {"application_period":"apply", "learning_period":"program", "submission_deadline":"document",
                 "event_schedule":"event"}
CORRECTION = re.compile(r"정정|변경\s*(?:후|일정|기간|내용)|최종\s*수정")
LABELS = {
    "target": r"대상|자격|재학생|졸업생|학부생|\d\s*학년|학생과\s*교직원|미취업\s*청년", "requirements":r"자격|조건|대상|필수|제외",
    "organizer": r"주관|주최|운영\s*기관|센터에서|학부에서|지원센터가",
    "activities": r"내용|프로그램|세션|활동|실습|교육|멘토링|체험",
    "location":r"장소|교육관|연구원|미래혁신관|온라인|호실|호\b|층|로비",
    "benefits":r"혜택|마일리지|장학|지원금|포상|이수증|수료증|학점|시상",
    "application_method":r"신청|접수|제출|등록", "completion_requirements":r"수료|이수|출석",
    "cautions":r"유의|주의|필수|금지|불가|제외|전까지|지참",
    "capacity":r"인원|정원|규모|선착순|명|팀",
    "application_period":r"신청|접수|모집", "learning_period":r"학습|활동|교육",
    "submission_deadline":r"제출", "event_schedule":r"행사|일시|시상|일정|교육|개최",
    "courses":r"교육|신청|장소|정원|모집",
}


def compact(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).casefold().rstrip(".。")


def has_quote(sources, source, quote):
    return (isinstance(source, str) and isinstance(quote, str) and len(compact(quote)) >= 4
            and bool(sources.get(source)) and "[삭제]" not in quote and compact(quote) in compact(sources[source]))


def exact_ocr_value(value):
    """Collapse typography only; keep punctuation, words and digits for literal matching."""
    return re.sub(r"[\s\u00ad\u200b\ufeff]+", "", unicodedata.normalize("NFKC", value)).casefold()


def semantic_label(field, quote, course=False):
    if field=="location" and re.search(r"대면\s*\([^)]*(?:강의동|상담실|교육관|호실)[^)]*\)",quote):
        return True
    if field=="application_method" and re.search(r"참여\s*방법|강좌\s*검색",quote):
        return True
    if field=="learning_period" and re.search(r"일경험\s*기간|수업\s*일정",quote):
        return True
    if field=="capacity" and course and re.search(r"\d+\s*/\s*\d+\s*신청\s*(?:마감|가능)",quote):
        return True
    return bool(re.search(LABELS[field],quote))


def judge_facts(response, sources):
    accepted, deferred, conflicts = [], [], []
    for row in response["facts"][:15]:
        if not isinstance(row, dict):
            continue
        field, value, source, quote, scope = (row.get(k) for k in ("field","value","source","quote","scope"))
        if not isinstance(field, str) or field not in FIELDS or not isinstance(value, str) or not value.strip() or len(value)>500:
            deferred.append({"field":str(field),"status":"VALIDATION_FAILURE","reason":"SCHEMA"})
            continue
        result = {"field":field,"value":value,"source":source,"quote":quote,"scope":scope}
        ocr = isinstance(source,str) and source.startswith("ocr-")
        ocr_literal = (ocr and isinstance(quote,str) and "[삭제]" not in quote
                       and len(exact_ocr_value(quote))>=8
                       and exact_ocr_value(quote) in exact_ocr_value(sources.get(source,"")))
        if not has_quote(sources,source,quote) and not ocr_literal:
            deferred.append({**result,"status":"VALIDATION_FAILURE",
                             "reason":"IMAGE_REVIEW" if source=="poster" else "QUOTE_NOT_FOUND"})
            continue
        course = re.fullmatch(r"course[- :]*(\d+)", str(scope))
        source_course = re.fullmatch(r"course-(\d+)", source)
        if (scope != "program" and not course) or (course and (not source_course or source_course[1]!=course[1])) or (
                scope=="program" and source_course):
            deferred.append({**result,"status":"VALIDATION_FAILURE","reason":"SCOPE_MISMATCH"})
            continue
        normalize = exact_ocr_value if ocr else compact
        if normalize(value) in normalize(quote) and semantic_label(field,quote,bool(course)):
            accepted.append({**result,"status":"CONFIRMED"})
        else:
            deferred.append({**result,"status":"VALIDATION_FAILURE","reason":"PARAPHRASE_OR_SEMANTIC_REVIEW"})
    for conflict in response["conflicts"][:8]:
        if not isinstance(conflict, dict) or not isinstance(conflict.get("field"), str) or conflict["field"] not in FIELDS:
            continue
        claims=[c for c in (conflict.get("claims") or []) if isinstance(c,dict)
                and has_quote(sources,c.get("source"),c.get("quote"))]
        unique={compact(c["quote"]) for c in claims}
        if len(unique)>1 and len({c["source"] for c in claims})>1:
            conflicts.append({"field":conflict["field"],"claims":claims,"status":"CONFLICT_REVIEW"})
    return accepted,deferred,conflicts


def missing_reason(field, row, extraction, facts, deferred, *, corpus_complete=False):
    info = extraction.get("information") or {}
    conflict = (info.get("conflicts") or {}).get(field)
    period = PERIOD_FIELDS.get(field)
    periods = (extraction.get("schedule") or {}).get("conflicts") or {}
    if conflict or period and periods.get(period):
        return "CONFLICT", conflict or periods[period]
    if field=="courses" and row.get("site")!="취창업지원처":
        return "NOT_APPLICABLE", "Separate application courses are a Career source field"
    grounded = [x for x in facts if x["field"]==field and x["scope"]=="program"]
    if grounded:
        return "CONFIRMED",grounded
    old = row.get(field)
    if old not in (None,"",[],{}):
        return "CONFIRMED","Existing verified field retained"
    rejected = [x for x in deferred if x["field"]==field and x.get("reason") not in {"QUOTE_NOT_FOUND","IMAGE_REVIEW"}]
    if rejected:
        return "VALIDATION_FAILURE",rejected
    observations = (info.get("fields") or {}).get(field) or []
    if observations:
        return "ANALYSIS_FAILURE",observations
    if corpus_complete:
        return "SOURCE_ABSENT","Complete source reviewed for this field"
    return "UNDETERMINED","No verified conclusion for this field"
