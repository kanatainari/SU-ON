"""Extract and reconcile dated evidence without using the crawl date as a date anchor."""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
import re
from zoneinfo import ZoneInfo

from .validator import validate_date


SEOUL = ZoneInfo("Asia/Seoul")
DATE_TOKEN = re.compile(
    r"(?<![\d./])(?:(?P<year>\d{4}|\d{2})\s*(?:년|[./-])\s*)?"
    r"(?P<month>\d{1,2})\s*(?:월|[./-])\s*(?P<day>\d{1,2})(?:\s*일)?(?!\d)"
)
RELATIVE = re.compile(
    r"게시일\s*(?:(?:로)?부터\s*(\d{1,3})\s*일\s*(후|전)|당일|익일|다음\s*날)|"
    r"(?<![가-힣])(오늘|내일|모레)(?=\s|$|부터|까지|오전|오후|[.,~～])|"
    r"(?<![가-힣])(당일|익일)(?=\s|$|부터|까지|오전|오후|[.,~～])"
)
CLOCK = re.compile(
    r"(?<!\d)(?P<meridiem>오전|오후)?\s*(?:(?P<hour>\d{1,2})\s*"
    r"(?::\s*(?P<minute>\d{2})(?::\s*(?P<second>\d{2}))?|시(?:\s*(?P<kminute>\d{1,2})\s*분)?)(?!\d)|정오|자정)"
)
RANGE = re.compile(r"[~～∼–—-]|부터")
WEEKDAY = re.compile(r"^\s*\.?\s*\(\s*([월화수목금토일])(?:요일)?\s*\)")
DATE_LIKE = re.compile(r"\b\d{4}\s*[년./-]|\d{1,2}\s*월\s*\d+")
YEAR_CONTEXT = re.compile(r"(?<!\d)(\d{4})\s*년(?!\s*\d{1,2}\s*월)")
NEXT_YEAR = re.compile(r"다음\s*(?:해|연도)|이듬해|내년")
CURRENT_YEAR = re.compile(r"올해|금년")
REVISION = re.compile(r"(?:변경|수정|연장)\s*[전후]")
REVISED = re.compile(r"(?:변경|수정|연장)\s*(?:후|된)|(?:까지|로)\s*연장(?:합니다|되었|됩니다|됨|\s*$)")
SESSION = re.compile(r"(?:제\s*)?\d+\s*(?:회차|차시|차)(?![\w])")
LABELS = {
    "created_at": r"(?:최초\s*)?(?:게시|작성|등록)\s*(?:일시|일자|일)\s*[:：]",
    "document": r"(?:지원\s*서류|신청\s*서류|서류|신청서|지원서)\s*(?:제출\s*)?(?:마감(?:일)?|기한|기간|일정)|제출\s*(?:기간|마감(?:일)?|기한)",
    "interview": r"면접\s*(?:일시|일정|일자|기간|전형|일)",
    "result": r"(?:최종\s*)?(?:합격자?|선발\s*결과|선정\s*결과|합격\s*결과)\s*(?:발표|통보)",
    "presentation": r"(?:최종|중간)\s*발표(?:\s*(?:일시|일정))?",
    "award": r"시상\s*(?:식|일시|일정|(?=[:：(]))",
    "round": r"(?:예선|본선|결선)\s*(?:일시|일정|일자|(?=[:：]))",
    "orientation": r"오리엔테이션|\bOT\b",
    "deliverable": r"(?:결과물|과제|작품|보고서)\s*제출\s*(?:마감(?:일)?|기한|기간|일정)?",
    "education": r"교육\s*(?:일시|일정|일자|기간|일)",
    "apply_start": r"(?:신청|접수|모집|지원)\s*(?:시작|개시)\s*(?:일시|일자|시각|시간|일)?",
    "apply_end": r"(?:신청|접수|모집|지원)\s*(?:마감|기한|종료)\s*(?:일시|일자|시각|시간|일)?",
    "apply": r"(?:신청|접수|모집|지원)\s*(?:기간|일정|일시|(?=[:：]))",
    "program": (
        r"(?:(?:행사|운영|활동|사용|사업|특강|세미나|개최|대회|강의|수업|진행|해커톤)\s*"
        r"(?:일시|일정|기간|날짜|일자)|(?<![\w])(?:일시|일정|날짜|(?:일시|일자|날짜)\s*(?:및|·|/|와)\s*장소)\s*[:：])"
    ),
}
LABEL = re.compile("|".join(f"(?P<{kind}>{pattern})" for kind, pattern in LABELS.items()), re.I)
FIELD_BREAK = re.compile(r"(?:※|(?:장소|대상|문의|신청\s*방법|정원)\s*[:：])")


@dataclass(frozen=True)
class ScheduleText:
    kind: str
    raw: str
    source: str
    session: str | int | None = None

    def evidence(self, period):
        session = {"session": self.session} if self.session is not None else {}
        return {"source": self.source, "raw": self.raw, **session, **period.evidence()}


@dataclass(frozen=True)
class Period:
    start: date | None = None
    end: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    reasons: tuple[str, ...] = ()
    year_basis: tuple[str, ...] = ()

    def values(self):
        return {key: getattr(self, key) for key in ("start", "end", "start_time", "end_time")}

    def evidence(self):
        return {
            **{key: value.isoformat() if value is not None else None for key, value in self.values().items()},
            "year_basis": list(self.year_basis), "review_reasons": list(self.reasons),
        }


def unique(values):
    return tuple(dict.fromkeys(values))


def parse_clock(text, *, start=False):
    matches = list(CLOCK.finditer(text))
    if not matches:
        return None, None
    if len(matches) != 1:
        return None, "AMBIGUOUS_TIME"
    match = matches[0]
    if match[0].strip() == "정오":
        return time(12), None
    if match[0].strip() == "자정":
        return (time(0), None) if start else (None, "AMBIGUOUS_MIDNIGHT")
    hour, minute = int(match["hour"]), int(match["minute"] or match["kminute"] or 0)
    if match["meridiem"]:
        if not 1 <= hour <= 12:
            return None, "INVALID_TIME"
        hour = hour % 12 + (12 if match["meridiem"] == "오후" else 0)
    if hour == 24:
        return None, "AMBIGUOUS_MIDNIGHT"
    try:
        return time(hour, minute, int(match["second"] or 0)), None
    except ValueError:
        return None, "INVALID_TIME"


def deadline_clock(day, text):
    if re.search(r"다음\s*날\s*(?:자정|0\s*시|00:00)(?!\d)", text):
        try:
            return day + timedelta(days=1), time(0), None
        except OverflowError:
            return day, None, "INVALID_DATE"
    clock, issue = parse_clock(text)
    return day, clock, issue


def resolve_day(token, published, anchor_year, context, inherited=False):
    given = token["year"]
    if given and len(given) == 4:
        year, basis = int(given), "EXPLICIT_YEAR"
    elif given:
        reference = anchor_year or (published.year if published else None)
        choices = [y for y in range(reference - 1, reference + 2) if y % 100 == int(given)] if reference else []
        if len(choices) != 1:
            return None, None, "UNRESOLVED_SHORT_YEAR"
        year, basis = choices[0], "SHORT_YEAR_CONTEXT" if anchor_year else "SHORT_YEAR_PUBLICATION"
    elif NEXT_YEAR.search(context):
        if not (anchor_year or published):
            return None, None, "UNKNOWN_YEAR"
        reference = anchor_year or published.year
        year, basis = reference + 1, "EXPLICIT_NEXT_YEAR_CONTEXT"
    elif CURRENT_YEAR.search(context) and published:
        year, basis = published.year, "EXPLICIT_CURRENT_YEAR_CONTEXT"
    elif anchor_year:
        year, basis = anchor_year, "RANGE_YEAR" if inherited else "EXPLICIT_YEAR_CONTEXT"
    elif published:
        if int(token["month"]) in (1, 12) and {int(token["month"]), published.month} == {1, 12}:
            return None, None, "AMBIGUOUS_YEAR_BOUNDARY"
        year, basis = published.year, "PUBLICATION_YEAR"
    else:
        return None, None, "UNKNOWN_YEAR"
    iso, issue = validate_date(f"{year:04}-{int(token['month']):02}-{int(token['day']):02}")
    return (date.fromisoformat(iso) if iso else None), basis, issue or None


def relative_day(match, published):
    if match[4]:
        return None, "AMBIGUOUS_RELATIVE_DATE_ANCHOR"
    if not published:
        return None, "MISSING_RELATIVE_DATE_ANCHOR"
    if match[1]:
        offset = int(match[1]) * (-1 if match[2] == "전" else 1)
    elif match[3]:
        offset = {"오늘": 0, "내일": 1, "모레": 2}[match[3]]
    else:
        offset = 0 if "당일" in match[0] else 1
    try:
        return published + timedelta(days=offset), None
    except OverflowError:
        return None, "INVALID_DATE"


def parse_period(raw, kind="program", published=None, *, context_year=None):
    """Return typed boundaries and reasons for one labelled expression."""
    if kind == "program":
        raw = re.sub(r"^\s*(일시|일자|날짜)\s*(?:및|·|/|와)\s*장소\s*[:：]", r"\1:", raw)
    text = FIELD_BREAK.split(raw, maxsplit=1)[0].strip()
    if kind == "created_at" and "T" in text:
        try:
            timestamp = datetime.fromisoformat(text)
        except ValueError:
            pass
        else:
            if timestamp.utcoffset() is not None:
                return Period(start=timestamp.astimezone(SEOUL).date(), year_basis=("EXPLICIT_TIMESTAMP_ZONE",))
    absolute = list(DATE_TOKEN.finditer(text))
    relative = [
        match for match in RELATIVE.finditer(text)
        if match[4] != "당일" or not any(
            date_match.end() <= match.start() and not text[date_match.end():match.start()].strip(" .")
            for date_match in absolute
        )
    ]
    tokens = sorted(absolute + relative, key=lambda token: token.start())
    if not tokens:
        if kind in {"apply_start", "apply_end"} and CLOCK.search(text) and not DATE_LIKE.search(text):
            clock, issue = parse_clock(text, start=kind == "apply_start")
            return Period(
                start_time=clock if kind == "apply_start" else None,
                end_time=clock if kind == "apply_end" else None,
                reasons=(issue,) if issue else (),
            )
        return Period(reasons=("UNPARSED_DATE",) if DATE_LIKE.search(text) else ())
    if len(tokens) > 2:
        return Period(reasons=("AMBIGUOUS_DATE_RANGE",))

    first, last = tokens[0], tokens[-1]
    tail = text[last.end():]
    connector = text[first.end():last.start()]
    compact_day = None
    if len(tokens) == 1 and first in absolute:
        compact_day = re.search(
            r"(?:[~～∼–—-]|부터)\s*(\d{1,2})(?:\s*일|(?=\s*(?:까지|$)))(?!\d|\s*[:시])", tail,
        )
    if kind == "created_at" and (len(tokens) != 1 or compact_day):
        return Period(reasons=("AMBIGUOUS_PUBLICATION_DATE",))
    if len(tokens) == 2 and not RANGE.search(connector):
        return Period(reasons=("AMBIGUOUS_DATE_RANGE",))

    context = YEAR_CONTEXT.search(text)
    context_year = int(context[1]) if context else context_year
    reference = next((int(token["year"]) for token in absolute if token["year"] and len(token["year"]) == 4), None)
    days, bases, issues = [], [], []
    for i, token in enumerate(tokens):
        if token in relative:
            day, issue = relative_day(token, published)
            basis = "RELATIVE_TO_PUBLICATION"
        else:
            prefix = text[(tokens[i - 1].end() if i else 0):token.start()]
            anchor = (days[0].year if days and days[0] else reference) if len(tokens) == 2 else context_year
            if not days and NEXT_YEAR.search(prefix):
                anchor = context_year
            anchor = anchor or context_year
            day, basis, issue = resolve_day(token, published, anchor, prefix, inherited=len(tokens) == 2)
        suffix = connector if i == 0 and len(tokens) == 2 else tail
        weekday = WEEKDAY.match(suffix)
        if day and weekday and day.weekday() != "월화수목금토일".index(weekday[1]):
            issue = "WEEKDAY_MISMATCH"
        days.append(day)
        if basis:
            bases.append(basis)
        if issue:
            issues.append(issue)
    if compact_day and days[0]:
        try:
            days.append(date(days[0].year, days[0].month, int(compact_day[1])))
            bases.append("RANGE_MONTH_AND_YEAR")
            weekday = WEEKDAY.match(tail[compact_day.end():])
            if weekday and days[-1].weekday() != "월화수목금토일".index(weekday[1]):
                issues.append("WEEKDAY_MISMATCH")
        except ValueError:
            issues.append("INVALID_DATE")
    if issues:
        return Period(reasons=unique(issues), year_basis=tuple(bases))

    group = "apply" if kind.startswith("apply") else "program" if kind == "program" else kind
    start, end, start_time, end_time = None, None, None, None
    if len(days) == 2:
        start, end = days
        if compact_day:
            start_time, issue = parse_clock(tail[:compact_day.start()], start=True)
            end, end_time, end_issue = deadline_clock(end, tail[compact_day.end():])
            issues.extend(filter(None, (issue, end_issue)))
        else:
            start_time, issue = parse_clock(connector, start=True)
            end, end_time, end_issue = deadline_clock(end, tail)
            issues.extend(filter(None, (issue, end_issue)))
    else:
        # Same-day time ranges carry one date and two independent clock values.
        time_tokens = list(CLOCK.finditer(tail))
        if len(time_tokens) == 2 and RANGE.search(tail[time_tokens[0].end():time_tokens[1].start()]):
            start = end = days[0]
            start_time, issue = parse_clock(time_tokens[0][0], start=True)
            end_text = time_tokens[1][0]
            if time_tokens[0]["meridiem"] == "오후" and time_tokens[1]["meridiem"] is None:
                hour = time_tokens[1]["hour"]
                if hour and 1 <= int(hour) <= 11 and "시" in end_text:
                    end_text = "오후 " + end_text.strip()
            end_context = tail[time_tokens[0].end():time_tokens[1].start()]
            end, end_time, end_issue = deadline_clock(end, end_context + end_text)
            issues.extend(filter(None, (issue, end_issue)))
        elif group == "created_at":
            start = days[0]
        elif kind == "apply_start":
            start = days[0]
            start_time, issue = parse_clock(tail, start=True)
            if issue:
                issues.append(issue)
        elif (kind == "apply_end" or kind in {"document", "deliverable"} and "부터" not in text
              or re.search(r"마감|기한|까지", text)):
            end, end_time, issue = deadline_clock(days[0], tail)
            if issue:
                issues.append(issue)
        elif "부터" in text:
            start = days[0]
            start_time, issue = parse_clock(tail, start=True)
            if issue:
                issues.append(issue)
        elif group not in {"apply", "program"} or re.search(r"일\s*시|날\s*짜|일자|회차|차시", text):
            start = end = days[0]
            start_time, issue = parse_clock(tail, start=True)
            if issue:
                issues.append(issue)
        else:
            start = days[0]
            start_time, issue = parse_clock(tail, start=True)
            if issue:
                issues.append(issue)

    if start and end and (start > end or start == end and start_time and end_time and start_time > end_time):
        return Period(reasons=(f"INVALID_{group.upper()}_DATE_RANGE",), year_basis=tuple(bases))
    return Period(start, end, start_time, end_time, unique(issues), tuple(bases))


def extract_schedule_text(lines, source="detail_body"):
    """Find labelled spans and keep adjacent dates attached to their own labels."""
    lines = list(lines)
    for index, line in enumerate(lines):
        matches = list(LABEL.finditer(line))
        # Dates under explicit round labels are independent sessions.
        if not matches and SESSION.search(line) and DATE_TOKEN.search(line):
            yield from numbered_sessions(line, "program_session", source)
        for position, match in enumerate(matches):
            end = matches[position + 1].start() if position + 1 < len(matches) else len(line)
            raw = line[match.start():end].strip()
            value_text = line[match.end():end]
            if (
                position == len(matches) - 1
                and not (DATE_TOKEN.search(value_text) or RELATIVE.search(value_text))
                and not DATE_LIKE.search(value_text)
                and index + 1 < len(lines)
                and not LABEL.search(lines[index + 1])
                and not FIELD_BREAK.search(lines[index + 1])
                and (DATE_TOKEN.search(lines[index + 1]) or RELATIVE.search(lines[index + 1]))
            ):
                raw += " " + lines[index + 1].strip()
            kind = match.lastgroup
            before = line[:match.start()]
            if kind == "program" and re.search(r"(?:게시|작성|등록|수정|갱신|업로드)\s*$", before):
                continue
            revision_prefix = re.search(r"(?:변경|수정|연장)\s*(?:후|된)\s*[:：\]]?\s*$", before)
            if revision_prefix and kind.startswith("apply"):
                raw = revision_prefix[0] + " " + raw
            if kind in {"program", "education", "apply", "apply_start", "apply_end"}:
                session = SESSION.search(raw)
                if session:
                    detail_kind = "apply_session" if kind.startswith("apply") else "program_session" if kind == "program" else kind
                    yield from numbered_sessions(raw, detail_kind, source)
                    continue
                prefix = line[matches[position - 1].end() if position else 0:match.start()]
                if SESSION.search(prefix):
                    kind = "apply_session" if kind.startswith("apply") else "program_session" if kind == "program" else kind
                    raw = prefix.strip() + " " + raw
            if not (
                DATE_TOKEN.search(raw) or RELATIVE.search(raw) or DATE_LIKE.search(raw)
                or kind in {"apply_start", "apply_end"} and CLOCK.search(raw)
            ):
                continue
            revisions = list(REVISION.finditer(raw))
            if len(revisions) > 1:
                for item, boundary in enumerate(revisions):
                    stop = revisions[item + 1].start() if item + 1 < len(revisions) else len(raw)
                    yield ScheduleText(kind, raw[boundary.start():stop].strip(), source)
            else:
                yield ScheduleText(kind, raw, source)


def numbered_sessions(raw, kind, source):
    markers = list(SESSION.finditer(raw))
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(raw)
        segment = raw[marker.start():end].strip()
        if DATE_TOKEN.search(segment) or RELATIVE.search(segment) or DATE_LIKE.search(segment):
            yield ScheduleText(kind, segment, source, marker[0])


def html_schedule_text(content):
    """Keep labeled table cells separate from prose, and retain table provenance."""
    from bs4 import BeautifulSoup

    clone = BeautifulSoup(str(content), "html.parser")
    for node in clone.select("script, style"):
        node.decompose()
    for node in clone.select("br"):
        node.replace_with("\n")
    table_lines = []
    tables = clone.select("table")
    for table in tables:
        rows = [
            [(cell.name, cell.get_text(" ", strip=True)) for cell in tr.find_all(["td", "th"], recursive=False)]
            for tr in table.select("tr") if tr.find_parent("table") is table
        ]
        rows = [row for row in rows if row]
        for row in rows:
            for index, (_, value) in enumerate(row[:-1]):
                if LABEL.search(value + ":") and not DATE_TOKEN.search(value):
                    next_value = row[index + 1][1]
                    if (DATE_TOKEN.search(next_value) or RELATIVE.search(next_value)
                            or DATE_LIKE.search(next_value) or CLOCK.search(next_value)):
                        table_lines.append(f"{value} : {next_value}")
        if len(rows) > 1 and all(tag == "th" for tag, _ in rows[0]):
            for row in rows[1:]:
                if len(row) != len(rows[0]):
                    continue
                for (_, header), (_, value) in zip(rows[0], row):
                    if DATE_TOKEN.search(value) or RELATIVE.search(value) or DATE_LIKE.search(value) or CLOCK.search(value):
                        subject = row[0][1]
                        label = subject if LABEL.search(subject + ":") and not DATE_TOKEN.search(subject) else header
                        if SESSION.search(subject) and subject != value:
                            label = f"{subject} {label}"
                        table_lines.append(f"{label} : {value}")
    for table in tables:
        if not table.decomposed:
            table.decompose()
    for node in clone.select("p, div, li, h1, h2, h3, h4, dt, dd"):
        node.insert_before("\n")
        node.insert_after("\n")
    text = clone.get_text(" ").replace("\xa0", " ")
    lines = [re.sub(r"[\t\r ]+", " ", line).strip() for line in text.splitlines() if line.strip()]
    return table_lines, lines


PUBLISH_LABEL = re.compile(r"(?:최초\s*)?(?:등록|작성|게시)\s*(?:일시|일자|일)\s*[:：]?")
PUBLISH_META = {
    "article:published_time", "datepublished", "dcterms.issued", "og:published_time", "pubdate",
}


def html_publication(soup, source):
    """Collect explicitly labelled publication fields. Ignore modification dates."""
    for tag in soup.select("meta[content], time[datetime]"):
        name = next((tag.get(key) for key in ("property", "itemprop", "name") if tag.get(key)), "")
        if name.lower() in PUBLISH_META or tag.name == "time" and tag.has_attr("pubdate"):
            raw = tag.get("content") or tag.get("datetime")
            if raw and raw.strip():
                yield ScheduleText("created_at", raw, source + "_metadata")
    for tag in soup.select("th, dt"):
        if PUBLISH_LABEL.fullmatch(tag.get_text(" ", strip=True)):
            value = tag.find_next_sibling(["td", "dd"])
            if value:
                yield ScheduleText("created_at", value.get_text(" ", strip=True), source + "_label")


def board_publication(row, anchor, selector):
    field = row.select_one(selector)
    if field:
        return [ScheduleText("created_at", field.get_text(" ", strip=True), "list_publication_column")]
    table = row.find_parent("table")
    if table:
        headers = table.select("thead th")
        cells = row.find_all("td", recursive=False)
        if len(headers) == len(cells):
            for header, cell in zip(headers, cells):
                if PUBLISH_LABEL.fullmatch(header.get_text(" ", strip=True)):
                    return [ScheduleText("created_at", cell.get_text(" ", strip=True), "list_publication_column")]
    # Historical markup may render the single metadata date as bare text.
    # Keep invalid date evidence, but do not accept unlabelled valid dates.
    bare = row.get_text(" ", strip=True).replace(anchor.get_text(" ", strip=True), "", 1).strip()
    match = re.fullmatch(r"\d{4}-\d{2}-\d{2}", bare)
    if match and validate_date(bare)[1]:
        return [ScheduleText("created_at", bare, "list_unlabelled_invalid_date")]
    return []


CANCELLED = re.compile(r"(?:모집|신청|접수)(?:이|가)?\s*취소(?:됐|되었|합니다|\s*안내|\s*공지|\s*\)|\s*$)")
EARLY_CLOSED = re.compile(r"(?:모집|신청|접수)(?:이|가)?\s*조기\s*(?:마감|종료)(?:됐|되었|합니다|\s*안내|\s*공지|\s*\)|\s*$)")
CLOSED = re.compile(r"\(\s*마감\s*\)|(?:모집|접수|신청)\s*마감(?:됐|되었|\s*\)|\s*$)")
ACTIVITY_CANCELLED = re.compile(r"(?:행사|활동|프로그램|개최)\s*취소(?:됐|되었|합니다|\s*안내|\s*공지|\s*\)|\s*$)")
ALWAYS = re.compile(r"상시\s*(?:모집|접수|신청)(?!\s*(?:예정|종료|중단))")
FIRST_COME = re.compile(r"선착순(?!\s*(?:(?:이|은)\s*아니|아님|미적용|으로\s*진행하지))(?:\s*(?:모집|접수|신청|마감|\d+\s*명))?")
LIMIT = re.compile(r"(?:정원|인원)\s*충원|마감\s*시까지|예산\s*소진")


def seoul_now(now=None):
    if now is None:
        return datetime.now(SEOUL)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must include a timezone")
    return now.astimezone(SEOUL)


def recruitment_state(period, *, title="", text="", published=None, live_status="", now=None, conflicted=False):
    now = seoul_now(now)
    today = now.date()
    lines = (title, *text.splitlines())
    for code, pattern in (("CANCELLED", CANCELLED), ("CLOSED", EARLY_CLOSED), ("CLOSED", CLOSED)):
        for line in lines:
            if (hit := pattern.search(line.strip())):
                return code, {"source": "notice_text", "raw": hit[0]}, ()
    live_status = live_status.strip()
    if live_status in ("마감", "접수마감", "신청마감"):
        return "CLOSED", {"source": "live_source_status", "raw": live_status}, ()
    if conflicted:
        return "UNKNOWN", {"source": "conflicting_period"}, ()
    if period.end and (period.end < today or period.end == today and period.end_time and now.time() >= period.end_time):
        return "CLOSED", {"source": "application_end"}, ()
    if period.start and (period.start > today or period.start == today and period.start_time and now.time() < period.start_time):
        return "UPCOMING", {"source": "application_start"}, ()
    live_open = live_status in ("진행중", "신청가능", "접수중", "모집중")
    current_open = bool(published == today and re.search(r"(?:모집|신청|접수)\s*중(?![\w])", title))
    if period.end == today and period.end_time is None and not (live_open or current_open):
        return "UNKNOWN", {"source": "application_end", "raw": "date_only"}, ("MISSING_DEADLINE_TIME",)

    combined = "\n".join(lines)
    standing = ALWAYS.search(combined)
    first = FIRST_COME.search(title) if not re.search(r"기숙사|장학금|혜택|지원금", title) else None
    if not first:
        for line in text.splitlines():
            if (re.search(r"^(?:[\s■□※*·-]*)(?:신청|접수|모집)\s*(?:기간|방법|안내|인원)?\s*[:：]",
                          line) or re.search(r"선착순\s*(?:모집|접수|신청)", line)) and not re.search(
                              r"기숙사|장학금|혜택|지원금", line):
                if first := FIRST_COME.search(line):
                    break
    has_window = period.start is not None and period.end is not None
    standing_today = bool(standing and published == today and not LIMIT.search(combined))
    if has_window or live_open or standing_today or current_open:
        basis = "application_window" if has_window else "live_source_status" if live_open else "published_today"
        detail = {"source": basis}
        if first:
            return "FIRST_COME", {**detail, "raw": first[0], "remaining_capacity": None}, ()
        if standing:
            return "ALWAYS_OPEN", {**detail, "raw": standing[0]}, ()
        if live_open:
            detail["raw"] = live_status
        return "OPEN", detail, ()
    if standing or first:
        return "UNKNOWN", {"source": "unverified_recruitment_wording", "raw": (standing or first)[0]}, (
            "UNVERIFIED_STANDING_RECRUITMENT" if standing else "UNVERIFIED_FIRST_COME_AVAILABILITY",
        )
    return "UNKNOWN", {"source": "insufficient_application_evidence"}, ()


def activity_state(period, *, title="", text="", now=None):
    now = seoul_now(now)
    today = now.date()
    for line in (title, *text.splitlines()):
        if (hit := ACTIVITY_CANCELLED.search(line.strip())):
            return "CANCELLED", {"source": "notice_text", "raw": hit[0]}
    if period.end and (period.end < today or period.end == today and period.end_time and now.time() >= period.end_time):
        return "COMPLETED", {"source": "activity_end"}
    if period.start and (period.start > today or period.start == today and period.start_time and now.time() < period.start_time):
        return "UPCOMING", {"source": "activity_start"}
    if period.start and period.end and period.start <= today <= period.end:
        return "ONGOING", {"source": "activity_window"}
    return "UNKNOWN", {"source": "insufficient_activity_evidence"}


def reconcile_period(kind, candidates):
    values, conflicts = {}, {}
    revised_bounds = set()
    for name in ("start", "end", "start_time", "end_time"):
        bound = name.removesuffix("_time")
        available = [
            (item, getattr(period, name)) for item, period in candidates
            if getattr(period, name) is not None
            and (
                bound == name or bound in values and (
                    getattr(period, bound) == values[bound]
                    or getattr(period, bound) is None and (bound not in revised_bounds or REVISED.search(item.raw))
                )
            )
        ]
        revised = [(item, value) for item, value in available if REVISED.search(item.raw) and not item.source.startswith("ocr:")]
        current = revised or available
        distinct = unique(value for _, value in current)
        if len(distinct) == 1:
            values[name] = distinct[0]
            if revised and name == bound:
                revised_bounds.add(bound)
        elif len(distinct) > 1:
            conflicts[name] = [{"source": item.source, "raw": item.raw, "value": value.isoformat()} for item, value in current]
    start, end = values.get("start"), values.get("end")
    start_time, end_time = values.get("start_time"), values.get("end_time")
    if start and end and (start > end or start == end and start_time and end_time and start_time > end_time):
        return Period(reasons=(f"INVALID_{kind.upper()}_DATE_RANGE",)), conflicts
    reasons = (f"CONFLICTING_{kind.upper()}_PERIOD",) if conflicts else ()
    return Period(**values, reasons=reasons), conflicts


def period_group(kind):
    return "apply" if kind in {"apply_start", "apply_end"} else kind


def corroborate_yearless_period(item, original, candidates):
    if original.reasons not in {("UNKNOWN_YEAR",), ("UNRESOLVED_SHORT_YEAR",)}:
        return original
    matches = []
    for reference, period in candidates:
        if reference.source not in {"list_field", "detail_application_field"}:
            continue
        if period_group(reference.kind) != period_group(item.kind) or "EXPLICIT_YEAR" not in period.year_basis:
            continue
        for year in unique(bound.year for bound in (period.start, period.end) if bound):
            trial = parse_period(item.raw, item.kind, context_year=year)
            if trial.start or trial.end:
                if ((not trial.start or trial.start == period.start) and (not trial.end or trial.end == period.end)):
                    matches.append(trial)
    if len(unique(matches)) == 1:
        return replace(matches[0], year_basis=(*matches[0].year_basis, "MATCHED_STRUCTURED_PERIOD"))
    return original


def build_schedule(fields, *, title="", text="", live_status="", now=None):
    """Build JSON-compatible legacy fields and structured common-model evidence."""
    fields = list(dict.fromkeys(fields))
    now = seoul_now(now)
    parsed = defaultdict(list)
    errors, reviews, details, conflicts = {}, [], [], {}

    def collect(item, period):
        kind = period_group(item.kind)
        parsed[kind].append((item, period))
        if period.reasons:
            errors.setdefault(kind, period.reasons[0])
            reviews.extend(period.reasons)

    for item in fields:
        if item.kind == "created_at":
            collect(item, parse_period(item.raw, item.kind))
    published_values = unique(period.start for _, period in parsed["created_at"] if period.start)
    published = published_values[0] if len(published_values) == 1 else None
    if len(published_values) > 1:
        errors["created_at"] = "CONFLICTING_PUBLICATION_DATE"
        reviews.append(errors["created_at"])
        conflicts["created_at"] = [
            {"source": item.source, "raw": item.raw, "value": period.start.isoformat()}
            for item, period in parsed["created_at"] if period.start
        ]
    elif published is None:
        reviews.append("UNKNOWN_PUBLICATION_DATE")

    title_year = re.match(r"\s*(\d{4})(?:\s*(학년도|년도|년))?\s+", title)
    def parse_observation(item):
        dates = list(DATE_TOKEN.finditer(item.raw))
        year = None
        if title_year and dates:
            reference = int(title_year[1])
            if all(match["year"] for match in dates):
                year = reference
            elif len(dates) == 2:
                start, end = dates
                beginning = (int(start["month"]), int(start["day"]))
                ending = (int(end["month"]), int(end["day"]))
                academic = title_year[2] == "학년도"
                if (not (start["year"] or end["year"]) and beginning <= ending
                        and (not academic or beginning[0] >= 3)):
                    year = reference
                elif (not start["year"] and end["year"] in {str(reference + 1), str(reference + 1)[-2:]}
                      and beginning[0] == 12 and ending[0] == 1):
                    year = reference
        return parse_period(item.raw, item.kind, published, context_year=year)

    dated = [(item, parse_observation(item)) for item in fields if item.kind != "created_at"]
    for item, period in dated:
        collect(item, corroborate_yearless_period(item, period, dated) if published is None else period)

    selected = {}
    for kind in ("apply", "program"):
        candidates = parsed[kind]
        # Different activities explicitly given within one source are preserved as sessions.
        if kind == "program" and len(unique(
            (item.source, period.start, period.end)
            for item, period in candidates if period.start or period.end
        )) > 1 and len({item.source for item, _ in candidates}) == 1:
            selected[kind] = Period(reasons=("MULTIPLE_PROGRAM_SCHEDULES",))
            details.extend({"kind": "program_session", **item.evidence(period)}
                           for item, period in candidates)
        else:
            selected[kind], disagreement = reconcile_period(kind, candidates)
            if disagreement:
                conflicts[kind] = disagreement
        if selected[kind].reasons:
            errors[kind] = selected[kind].reasons[0]
            reviews.extend(selected[kind].reasons)

    for kind, candidates in parsed.items():
        if kind not in {"created_at", "apply", "program"}:
            details.extend({"kind": kind, **item.evidence(period)}
                           for item, period in candidates)

    apply, program = selected["apply"], selected["program"]
    if not (program.start or program.end) and "program" not in conflicts:
        sessions = [(item, period) for item, period in parsed["education"]
                    if item.source == "detail_session_field" and period.start and period.end and not period.reasons]
        if len({(period.start, period.end) for _, period in sessions}) == 1:
            item, program = sessions[0]
            parsed["program"].append((item, program))
    starts = list(re.finditer(r"(" + DATE_TOKEN.pattern + r"(?:\s*\([월화수목금토일](?:요일)?\))?)\s*(?:개강|개최|활동\s*시작)(?![\w])", title))
    if len(starts) == 1:
        raw = starts[0][1]
        item = ScheduleText("program_start", raw, "title_explicit_activity")
        identified = parse_period(raw, "program", published, context_year=int(title_year[1]) if title_year else None)
        if identified.start:
            details.append({"kind": "program_start", **item.evidence(replace(identified, end=None))})
            if (not program.start and "program" not in conflicts
                    and not any(bound.start or bound.end for _, bound in parsed["program"])
                    and (program.end is None or identified.start <= program.end)):
                program = replace(program, start=identified.start)
                parsed["program"].append((item, replace(identified, end=None)))
    if any(
        getattr(period, f"{bound}_time") is not None and getattr(apply, bound) is None
        for _, period in parsed["apply"] for bound in ("start", "end")
    ):
        reviews.append("UNANCHORED_APPLICATION_TIME")
    if not apply.start and not apply.end:
        reviews.append("NO_RECRUITMENT_PERIOD_EVIDENCE")
    if not program.start and not program.end:
        reviews.append("NO_ACTIVITY_PERIOD_EVIDENCE")
    status, status_basis, status_reviews = recruitment_state(
        apply, title=title, text=text, published=published, live_status=live_status, now=now,
        conflicted="apply" in conflicts or bool(apply.reasons),
    )
    activity, activity_basis = activity_state(program, title=title, text=text, now=now)
    reviews.extend(status_reviews)

    def raw_period(kind):
        candidates = parsed[kind]
        if kind in conflicts:
            return None
        if not candidates:
            return None
        item, _ = max(candidates, key=lambda pair: (
            bool(pair[1].start or pair[1].end), bool(REVISED.search(pair[0].raw)) and not pair[0].source.startswith("ocr:"),
            sum(value is not None for value in pair[1].values().values()),
        ))
        return item.raw

    apply_raw, program_raw = raw_period("apply"), raw_period("program")
    revisions = {
        kind: [item.evidence(period) for item, period in parsed[kind] if REVISED.search(item.raw) and not item.source.startswith("ocr:")]
        for kind in ("apply", "program")
        if any(REVISED.search(item.raw) for item, _ in parsed[kind])
    }
    result = {
        "created_at": published.isoformat() if published else "",
        "apply_start": apply.start.isoformat() if apply.start else "",
        "apply_end": apply.end.isoformat() if apply.end else "",
        "program_start": program.start.isoformat() if program.start else "",
        "program_end": program.end.isoformat() if program.end else "",
        "apply_start_time": apply.start_time.isoformat() if apply.start_time else None,
        "apply_end_time": apply.end_time.isoformat() if apply.end_time else None,
        "apply_period_raw": apply_raw,
        "program_period_raw": program_raw,
        "schedule_details": details,
        "recruitment_status": status,
        "activity_status": activity,
        "status": legacy_status(status),
        "schedule_evidence": {"apply": apply_raw or "", "program": program_raw or ""},
        "review_reasons": list(unique(reviews)),
        "evidence": {"schedule": {
            "method": "labelled_html_and_calendar_validation",
            "candidates": {kind: [
                {"field": item.kind, **item.evidence(period)}
                for item, period in candidates
            ] for kind, candidates in parsed.items() if candidates},
            "conflicts": conflicts, "revisions": revisions, "status_as_of": now.isoformat(),
            "recruitment_status": {"value": status, **status_basis},
            "activity_status": {"value": activity, **activity_basis},
        }},
    }
    if errors:
        result["schedule_errors"] = errors
        if "created_at" in errors and parsed["created_at"]:
            result["schedule_evidence"]["created_at"] = parsed["created_at"][0][0].raw
    return result


def legacy_status(status):
    if status in {"CLOSED", "CANCELLED"}:
        return "마감"
    if status in {"OPEN", "ALWAYS_OPEN", "FIRST_COME"}:
        return "진행중"
    return "확인필요"


def determine_status(title, apply_start, apply_end):
    """Compatibility entry point for the original board status interface."""
    period = Period(*(date.fromisoformat(value) if value else None for value in (apply_start, apply_end)))
    return legacy_status(recruitment_state(period, title=title)[0])


def extract_schedule_info(lines):
    """Compatibility entry point for parsing already-separated board text."""
    return build_schedule(extract_schedule_text(lines))
