"""Extract program facts from labelled HTML and recruitment text."""

from collections import defaultdict
from dataclasses import dataclass
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from .validator import valid_url


FIELDS = {
    "target": r"(?:모집|지원|신청|신청가능|참여|참가|교육|수강)\s*대상(?:자)?|대상(?:자)?",
    "grade_requirement": r"(?:지원\s*가능\s*)?학\s*년",
    "department_requirement": r"(?:지원|대상|해당)\s*(?:학과|전공|단과대학)|학과|전공|단과대학",
    "requirements": r"지원\s*(?:자격|조건)|신청\s*(?:자격|조건)|필수\s*(?:조건|자격)|제출\s*서류|제외\s*대상",
    "preferred_qualifications": r"우대\s*(?:사항|조건|대상)|우대|가산점|권장\s*사항|우선\s*선발",
    "team_requirement": r"팀\s*(?:구성|인원|조건)|참가\s*단위",
    "capacity": r"(?:총\s*)?(?:모집|참가|참여|선발|수강)\s*(?:인원|정원)|정원|인원",
    "application_method": r"(?:신청|접수|지원|참가)\s*(?:방법|절차)",
    "application_url": r"(?:신청|접수|지원|참가)\s*(?:링크|URL|페이지)|온라인\s*신청서",
    "location": r"(?:(?:회차별|활동|교육|운영|행사|개최|참가)\s*)?장소|교육장|강의실|활동\s*방식",
    "cost": r"참가\s*비용|교육\s*비용|수강\s*비용|참가비|교육비|수강비|수\s*강\s*료|수강금액|보증금|비용|교통비|숙박비",
    "benefits": r"(?:참여|지원|참가)\s*혜택|혜택|지원\s*내용|장학금|활동비|상금|시상\s*내역",
    "organizer": r"주최\s*/\s*주관|주최(?:\s*기관)?|주관(?:\s*기관)?|운영\s*기관",
    "department": r"담당\s*(?:부서|기관)|부서",
    "contact": r"프로그램\s*문의|상담\s*문의|문의\s*처|담당\s*부서\s*연락처|문의|운영\s*사무국",
    "summary": r"프로그램\s*(?:소개|개요)|활동\s*내용|교육\s*내용",
    "poster_url": r"(?:프로그램\s*)?(?:안내\s*)?(?:포스터|홍보\s*포스터)",
}
LABEL = re.compile(r"(?<![\w])(?P<label>" + "|".join(FIELDS.values()) + r")\s*[:：]", re.I)
FIELD_LABELS = {key: re.compile(value, re.I) for key, value in FIELDS.items()}
NON_FACT = re.compile(r"^(?:미정|미확인|없음|추후\s*(?:공지|안내|확정)|별도\s*안내|홈페이지\s*(?:참고|확인)|[-–])\s*[.。]?$")
EXCLUDE = re.compile(r"제외|불가|불허|지원할 수 없|신청할 수 없|참여할 수 없")
ELIGIBILITY_EXCLUDE = re.compile(
    r"(?:신청|지원|참여|참가|접수)\s*(?:불가|불허|할\s*수\s*없)|"
    r"(?:휴학생|재학생|졸업생|대학원생|교직원|학부생)(?:은|는|을|를)?\s*제외"
)
PREFERRED = re.compile(r"우대|우선\s*선발|가산점|권장")
REQUIRED = re.compile(r"필수|반드시|지원\s*자격|신청\s*조건|소지자|이수자|참여\s*가능자|제출\s*서류")
GRADE = re.compile(r"전\s*학년|\d\s*(?:[~～–-]\s*\d|(?:\s*[,·]\s*\d)+)?\s*학년(?:\s*(?:이상|이하))?")
DEPARTMENT = re.compile(r"전\s*학과|[가-힣A-Za-z0-9&·]+(?:학과|학부|대학|전공)(?![가-힣])")
TEAM = re.compile(
    r"개인\s*(?:(?:및|또는|/)\s*팀\s*)?신청(?:\s*가능)?|팀\s*신청|"
    r"팀당\s*(?:최대\s*)?\d+(?:\s*[~～–-]\s*\d+)?\s*명|"
    r"(?:개인\s*(?:및|또는)\s*)?\d+(?:\s*[~～–-]\s*\d+)?\s*인(?:\s*이내)?\s*(?:으로\s*구성\s*된\s*)?팀"
)
CAPACITY = re.compile(r"제한\s*없음|(?:총\s*|선착순\s*|학과별\s*|회차별\s*)?\d+(?:\s*[~～–-]\s*\d+)?\s*(?:명|팀)(?!\w)")
CAPACITY_SCOPE = re.compile(r"^[-·•\s]*(?P<group>[\w가-힣]{1,14}\s*(?:클래스|분반|과정|회차))\s*[:：]?\s*(?P<count>\d+\s*(?:명|팀))$")
CAPACITY_EXPANSION = re.compile(
    r"^(?P<scope>차시별|회차별|분반별|과정별|총)\s*(?P<previous>\d+)\s*(?P<unit>명|팀)"
    r"\s*(?:→|에서)?\s*(?P=scope)\s*(?P<current>\d+)\s*(?P=unit)\s*(?:으로|로)?\s*확대[!.\s]*$"
)
NOT_CAPACITY = re.compile(r"수상|최우수상|우수상|장려상|상금|시상|선정\s*결과|지원\s*실적")
BENEFIT_CONTEXT = re.compile(r"기숙사(?:비|\s*신청)|장학금|환급|지원금|수당|활동비|교재\s*지원")
PRICE_ITEM = re.compile(r"(?P<course>[\w][\w+· /-]{0,55}?)\s*(?P<mode>비대면|대면)\s*과정\s*\(\s*(?P<amount>[\d,]+\s*(?:만\s*원|원))\s*\)")
METHOD = re.compile(r"학교\s*(?:커리어\s*사이트|포털)|커리어\s*사이트|외부\s*홈페이지|온라인\s*신청서|이메일\s*(?:접수|제출)|방문\s*접수|QR\s*코드|첨부\s*신청서", re.I)
COST_SUPPORT = re.compile(r"(?:지원|지급|제공)(?!\s*자격)")
REVISED = re.compile(r"^(?:(?:변경|수정)\s*후|정정)\s*[:：]")
REVISION_MARK = re.compile(r"(?:변경|수정)\s*(?:전|후)\s*[:：]")
APPLICATION_ANCHOR = re.compile(r"(?:신청|접수|지원|참가)\s*(?:하기|링크|페이지|바로가기)|온라인\s*신청서")
POSTER_HINT = re.compile(r"포스터|홍보\s*이미지|안내\s*이미지")
CONTACT_VALUE = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}|(?:02|0[3-6]\d|070)[ .-]\d{3,4}[ .-]\d{4}(?:~\d+)?|(?:15\d\d|16\d\d|18\d\d)[ -]\d{4}", re.I)
OFFICE = re.compile(r"담당\s*부서|사무국|운영\s*(?:팀|실|국)|지원\s*(?:팀|센터)|대표|센터|학과\s*사무실|상담\s*문의")
AUDIENCE = {
    "SUWON_UNDERGRAD": r"(?:수원대학교|본교)\s*(?:학부\s*)?재학생",
    "UNDERGRAD": r"재학생|학부생|대학\s*생|대학\s*재학생",
    "OTHER_UNIVERSITIES": r"타\s*대학|타교|전국\s*대학",
    "LEAVE_OF_ABSENCE": r"휴학생",
    "GRADUATING": r"졸업\s*예정자",
    "ALUMNI": r"졸업생",
    "GRADUATE_STUDENT": r"대학원생",
    "STAFF": r"교직원|교원",
    "PUBLIC": r"일반인",
}
STUDENT_GROUPS = {"SUWON_UNDERGRAD", "UNDERGRAD", "OTHER_UNIVERSITIES", "LEAVE_OF_ABSENCE", "GRADUATING", "GRADUATE_STUDENT"}
TEXT_FIELDS = tuple(FIELDS)
SPLIT_TEXT = re.compile(r"\n|[;；]|(?<=[.。])\s+|\s*[■●▶※]\s*")


@dataclass(frozen=True)
class Fact:
    field: str
    label: str
    raw: str
    source: str
    method: str


def field_for(label):
    label = re.sub(r"^[\d.\s·•▶■●○▷-]+|[:：\s]+$", "", label.strip())
    return next((key for key, pattern in FIELD_LABELS.items() if pattern.fullmatch(label)), None)


def labelled_facts(text, source="body"):
    text = re.sub(
        r"((?:신청|모집|수강|지원)\s*대상\s*[:：][^\r\n]{1,90}\d{2,4}\s*년)\s*\n\s*"
        r"((?:신입생|재학생|휴학생|졸업생)[^\r\n]{0,100})", r"\1 \2", text)
    pending = None
    for line in SPLIT_TEXT.split(text):
        line = line.strip()
        if not line:
            continue
        hits = list(LABEL.finditer(line))
        if hits:
            pending = None
            for index, hit in enumerate(hits):
                end = hits[index + 1].start() if index + 1 < len(hits) else len(line)
                key = field_for(hit["label"])
                value = line[hit.end():end].strip(" \t-|")
                if key and value:
                    yield Fact(key, hit["label"], value, source, "labelled_text")
                elif key:
                    pending = (key, hit["label"])
            continue
        heading = field_for(line)
        if heading:
            pending = (heading, line)
            continue
        if pending:
            yield Fact(*pending, line, source, "heading_block")
            # Keep structured condition/benefit lists until a new heading.
            if (pending[0] not in {"requirements", "preferred_qualifications", "benefits"}
                    and not (pending[0] == "capacity" and CAPACITY_SCOPE.fullmatch(line))):
                pending = None
            continue
        shorthand = re.match(r"^(모집\s*정원|모집\s*인원|선발\s*인원|정원|참가\s*비용|수강료|교육비|참가비)\s+(.{1,90})$", line)
        if shorthand and (key := field_for(shorthand[1])):
            value = shorthand[2]
            if key == "capacity" and CAPACITY.match(value):
                yield Fact(key, shorthand[1], value, source, "labelled_text")
            elif key == "cost" and re.match(r"(?:[\d,]+\s*(?:만\s*)?원|무료|유료|별도\s*부담)(?![\w])", value):
                yield Fact(key, shorthand[1], value, source, "labelled_text")
        if PREFERRED.search(line):
            yield Fact("preferred_qualifications", "", line, source, "explicit_preference")
        elif re.search(r"수당|장학금|활동비", line) and re.search(r"지급|지원", line):
            yield Fact("benefits", "", line, source, "explicit_benefit_wording")
        elif REQUIRED.search(line) or ELIGIBILITY_EXCLUDE.search(line):
            yield Fact("requirements", "", line, source, "explicit_condition")
        if TEAM.search(line) and len(line) <= 110:
            yield Fact("team_requirement", "", line, source, "explicit_team_wording")
        if re.search(r"(?:총|선착순|학과별|회차별)\s*\d+\s*(?:명|팀)|\d+\s*팀\s*모집", line) and len(line) <= 110:
            yield Fact("capacity", "", line, source, "explicit_capacity_wording")
        if METHOD.search(line) and re.search(r"신청|접수|제출", line) and len(line) <= 130:
            yield Fact("application_method", "", line, source, "explicit_application_wording")
        if re.search(r"^(?:무료\s*참가|참가비\s*무료)$", line):
            yield Fact("cost", "참가비", line, source, "explicit_cost_wording")


def html_facts(content, *, source="detail"):
    clone = BeautifulSoup(str(content), "html.parser")
    for node in clone.select("script, style, nav, header, footer, [role=navigation]"):
        node.decompose()
    body = clone.get_text(" ", strip=True)
    yield from contextual_facts(body, source)
    images = clone.select("img[src]")
    if len(images) == 1 and re.search(r"(?:모집|신청|접수)\s*(?:기한|대상|방법|기간)", body):
        image = images[0]
        if re.search(r"/upload/dext5editor/[^?#]+\.(?:png|jpe?g|webp)(?:$|\?)", image["src"], re.I):
            yield Fact("poster_url", "본문 안내 이미지", image["src"], source, "labelled_image")
    for link in clone.select("a[href]"):
        label = link.get_text(" ", strip=True) or link.get("aria-label", "")
        surrounding = link.parent.get_text(" ", strip=True)
        if APPLICATION_ANCHOR.search(label) or (
            link.parent.name in {"p", "li", "dd", "td", "div"}
            and len(surrounding) < 220 and not re.search(r"공지\s*보기|첨부|다운로드", label)
            and re.search(r"(?:신청|접수)\s*(?:방법|링크)\s*[:：]", surrounding)
        ):
            yield Fact("application_url", label, link["href"], source, "labelled_href")
    for structure in clone.select("table, dl"):
        if structure.decomposed:
            continue
        if structure.name == "dl":
            rows = [structure.find_all(["dt", "dd"], recursive=False)]
        else:
            rows = [row.find_all(["th", "td"], recursive=False) for row in structure.select("tr")
                    if row.find_parent("table") is structure]
        rows = [row for row in rows if row]
        if not rows:
            continue
        pairs = []
        if len(rows) > 1 and all(cell.name == "th" for cell in rows[0]) and all(
            field_for(cell.get_text(" ", strip=True)) for cell in rows[0]
        ):
            for row in rows[1:]:
                if len(row) == len(rows[0]):
                    pairs.extend(zip(rows[0], row))
        else:
            for row in rows:
                pairs.extend(zip(row, row[1:]))
        for heading, cell in pairs:
            label, raw = heading.get_text(" ", strip=True), cell.get_text(" ", strip=True)
            key = field_for(label)
            if key and raw:
                if key == "target" and LABEL.search(raw):
                    yield from labelled_facts(raw, source)
                    continue
                if key == "benefits" and label in {"장학금", "활동비", "상금"}:
                    raw = f"{label}: {raw}"
                yield Fact(key, label, raw, source, "html_structure")
                if key in {"application_method", "application_url"}:
                    for link in cell.select("a[href]"):
                        yield Fact("application_url", label, link["href"], source, "labelled_href")
        structure.decompose()
    for image in clone.select("img[src]"):
        label = " ".join((image.get("alt", ""), image.get("title", ""), image["src"].rsplit("/", 1)[-1]))
        if POSTER_HINT.search(label) or "poster" in label.lower():
            yield Fact("poster_url", label.strip(), image["src"], source, "labelled_image")
    for node in clone.select("br"):
        node.replace_with("\n")
    for node in clone.select("p, li, h1, h2, h3, h4, h5, div"):
        node.insert_before("\n")
        node.insert_after("\n")
    yield from labelled_facts(clone.get_text(" ", strip=False), source)


def contextual_facts(text, source):
    text = " ".join(text.split())
    for block in re.split(r"[■□①②③④⑤★▶※]", text):
        for course in PRICE_ITEM.finditer(block):
            yield Fact("cost", "과정별 수강료", course[0].strip(), source, "course_price")
        if item := re.match(r"\s*(?:신청|접수)\s*방법\s*[:：]\s*(.{1,220})", block):
            value = re.split(r"(?:신청|접수)\s*(?:링크|URL)\s*[:：]", item[1], maxsplit=1)[0].strip()
            yield Fact("application_method", "", value, source, "scoped_application")
            links = re.findall(r"(?<![\w/])(?:https?://|www\.)[\w./?&=%+#:-]+", value)
            if len(links) == 1:
                link = links[0].rstrip(".,")
                yield Fact("application_url", "", "https://" + link if link.startswith("www.") else link,
                           source, "labelled_address")
        if item := re.match(r"\s*(?:수업|교육|운영)\s*(?:방법|방식)\s*[:：]\s*(.{1,130})", block):
            if re.search(r"오프라인|대면|비대면|화상|온라인", item[1]):
                yield Fact("location", "운영 방식", item[1].strip(), source, "delivery_mode")
        if item := re.match(r"\s*(상담\s*문의)\s*[:：]\s*(.{1,150})", block):
            yield Fact("contact", item[1], item[2], source, "public_office_contact")
    for item in re.finditer(
        r"(?:^|[□■]\s*)(장학금\s*지급|장학금\s*환급\s*기준|환급제한|졸업인증\s*반영|정기시험\s*제공|\d+\s*학점\s*반영|무료\s*제공)"
        r"\s*[:：]?\s*([^■□①②③④⑤★]{3,330})", text,
    ):
        value = item[2].strip()
        if value:
            parts = re.split(r"(?=수강료의\s*\d+\s*%)", value)
            for index, part in enumerate(parts):
                if part.strip():
                    label = item[1] if index == 0 else "환급률"
                    yield Fact("benefits", label, f"{label}: {part.strip()}", source, "scoped_benefit")
    if item := re.search(r"기숙사비\s*지원\s*\[\s*선착순\s*\d+\s*명\s*\].{0,180}?기숙사비\s*[\d,]+\s*(?:만\s*원|원)\s*지원", text):
        yield Fact("benefits", "기숙사비 지원", item[0], source, "scoped_benefit")
        scoped = re.split(r"[①②③④⑤■]", text[item.start():], maxsplit=1)[0]
        if len(scoped) <= 1000:
            yield Fact("benefit_scope", "기숙사비 지원 조건", scoped, source, "scoped_benefit_context")
            for item in re.split(r"[●★*]", scoped):
                if re.search(r"자기소개서|발급일자|검진서|수업 종료 후", item):
                    yield Fact("benefits", "기숙사비 지원 조건", item.strip(), source, "scoped_benefit")


def condition(raw, label):
    and_ = bool(re.search(r"\s(?:및|그리고)\s|모두|동시에|동시\s*충족", raw))
    or_ = bool(re.search(r"\s(?:또는|혹은)\s|중\s*(?:하나|택\s*1)|택\s*1", raw))
    if and_ and or_:
        operator = "UNRESOLVED"
    elif and_ or or_:
        operator = "AND" if and_ else "OR"
    else:
        operator = "UNSPECIFIED"
    return {
        "text": raw, "label": label, "operator": operator,
        "polarity": "EXCLUDE" if EXCLUDE.search(raw) or label == "제외 대상" else "REQUIRE",
    }


def audiences(raw, label=""):
    # Split only where the text clearly starts another eligibility clause.
    groups = defaultdict(set)
    for part in re.split(r"[,;；\n()]|\s+(?:단,?|다만,?|제외하고)\s+|(?<=가능)\s+및\s+", raw):
        found = {code for code, pattern in AUDIENCE.items() if re.search(pattern, part)}
        groups["excluded" if ELIGIBILITY_EXCLUDE.search(part) or label == "제외 대상" else "eligible"].update(found)
    return groups


def url_value(value, page_url, *, application=False):
    candidate = value.strip().replace(" ", "%20")
    if re.match(r"^www\.[\w.-]+\.[a-z]{2,}(?:[/?#]|$)", candidate, re.I):
        candidate = "https://" + candidate
    if not candidate or candidate.startswith(("#", "?")) and not page_url:
        return None
    try:
        joined = urljoin(page_url, candidate)
        if "\\" in joined or not valid_url(joined):
            return None
        if application:
            parsed = urlsplit(joined)
            notice = urlsplit(page_url)
            if (parsed._replace(fragment="") == notice._replace(fragment="")
                    or parsed.hostname == notice.hostname and not parsed.path.strip("/") and not parsed.query):
                return None
        return joined
    except ValueError:
        return None


def business_contacts(raw, label):
    office = OFFICE.search(label + " " + raw)
    contacts = []
    for match in CONTACT_VALUE.finditer(raw):
        value = match[0]
        if "@" in value:
            local, domain = value.lower().rsplit("@", 1)
            if not ((domain.endswith(".ac.kr") or domain.endswith(".go.kr") or domain.endswith(".edu"))
                    and (office or re.search(r"^(?:info|office|career|support|admin|contact|center)", local))):
                continue
        elif not office:
            continue
        contacts.append(value)
    # Only retain the confirmed public office endpoints.
    return " / ".join(dict.fromkeys(contacts)) or None


def public_excerpt(text):
    text = re.sub(r"\b01[016789][ -]?\d{3,4}[ -]?\d{4}\b", "[연락처 생략]", text)
    return CONTACT_VALUE.sub(
        lambda match: match[0] if business_contacts(match[0], "") else "[연락처 생략]", text,
    )


def combine_team_facts(values):
    sizes, modes = [], []
    for value in values:
        if re.search(r"팀당\s*(?:최대\s*)?\d|\d+\s*인", value):
            sizes.append(value)
        elif re.search(r"(?:개인|팀)\s*신청", value) and not re.search(r"불가|전용|만\s*가능", value):
            modes.append(value)
        else:
            return None
    if len(sizes) <= 1 and modes:
        return " / ".join(sizes + modes)
    return None


def extract_information(facts, *, page_url, existing=None):
    """Reconcile independent observations into common-model fields and evidence."""
    existing = existing or {}
    variants = []
    observations = defaultdict(list)
    reviews = []
    audience_evidence = defaultdict(set)
    evidence = dict(existing.get("evidence") or {})
    for fact in dict.fromkeys(facts):
        key, raw = fact.field, " ".join(fact.raw.split()).strip()
        if not raw:
            continue
        if key == "requirements" and PREFERRED.search(raw):
            clauses = re.split(r"\s*[,;；]\s*", raw)
            if len(clauses) > 1 and any(REQUIRED.search(x) for x in clauses) and any(PREFERRED.search(x) for x in clauses):
                variants.extend(Fact("preferred_qualifications" if PREFERRED.search(clause) else key,
                                     fact.label, clause, fact.source, "explicit_condition_clause")
                                for clause in clauses)
                continue
        scoped_variants = list(REVISION_MARK.finditer(raw))
        if len(scoped_variants) > 1:
            for index, marker in enumerate(scoped_variants):
                end = scoped_variants[index + 1].start() if index + 1 < len(scoped_variants) else len(raw)
                variants.append(Fact(key, fact.label, raw[marker.start():end].strip(" /,;"), fact.source, fact.method))
            continue
        variants.append(fact)
        if key == "application_method" and re.search(r"https?://", raw):
            variants.append(Fact("application_url", fact.label, raw, fact.source, "labelled_text"))
    scoped = [item.raw for item in variants if item.field == "benefit_scope"]
    rejected = defaultdict(list)
    for fact in variants:
        key, raw = fact.field, " ".join(fact.raw.split()).strip()
        if key == "benefit_scope":
            continue
        if key == "capacity" and (BENEFIT_CONTEXT.search(raw) or NOT_CAPACITY.search(raw)):
            total = None if NOT_CAPACITY.search(raw) else re.match(r"총\s*\d+\s*(?:명|팀)(?!\w)", raw)
            if total:
                raw = total[0]
            else:
                rejected[key].append(raw)
                continue
        if key == "requirements" and (
            any(raw in section for section in scoped)
            or fact.method == "explicit_condition" and
            re.search(r"(?:기숙사비|장학금|환급)\s*(?:지원|신청|지급|불가)|기숙사\s*신청", raw)
        ):
            rejected[key].append(raw)
            continue
        revision = bool(REVISED.match(raw)) and not fact.source.startswith('ocr:')
        value = REVISED.sub("", raw).strip()
        value = re.sub(r"^(?:변경|수정)\s*전\s*[:：]\s*", "", value)
        if key == "target" and (preference := re.fullmatch(r"(.+?)\s*\(([^()]*(?:우대|우선\s*선발|가산점)[^()]*)\)", value)):
            condition_text = public_excerpt(preference[2].strip())
            observations["preferred_qualifications"].append({
                "label": fact.label, "raw": raw, "value": {"text": condition_text, "label": fact.label},
                "source": fact.source, "method": "target_preference_clause", "revised": revision,
            })
            value = preference[1].strip()
        if key in {"target", "department_requirement", "grade_requirement", "requirements"} and PREFERRED.search(value):
            # Unseparated mixed clauses must stay reviewable rather than becoming a preference only.
            if REQUIRED.search(value) or EXCLUDE.search(value):
                reviews.append("AMBIGUOUS_CONDITION_SCOPE")
                key = "unresolved_condition"
            else:
                key = "preferred_qualifications"
        if key == "location" and re.search(r"^(?:추후|미정)|홈페이지\s*(?:참고|확인)|^(?:문의|주소)\s*[:：]", value):
            value = None
        if key == "location" and re.search(r"회차별|\d+\s*회차", fact.label + " " + (value or "")):
            key = "session_locations"
        if key == "location" and re.match(r"^-?\s*(?:[월화수목금토일]요일|[A-Z]\s*클래스)\s*(?:\(|:)", value or ""):
            key = "session_locations"
        if key == "capacity":
            expansion = CAPACITY_EXPANSION.fullmatch(value)
            if expansion and int(expansion["current"]) > int(expansion["previous"]):
                value = f"{expansion['scope']} {expansion['current']}{expansion['unit']}"
                revision = not fact.source.startswith("ocr:")
            if not CAPACITY.search(value or "") or re.search(r"팀당|팀\s*구성", value or ""):
                value = None
        if key == "cost" and COST_SUPPORT.search(value or ""):
            separation = re.fullmatch(r"(.*?(?:[\d,]+\s*(?:만\s*원|원)|무료))\s*\((.+)\)", value)
            if separation and BENEFIT_CONTEXT.search(separation[2]):
                scoped_text = public_excerpt(separation[2])
                observations["benefits"].append({
                    "label": fact.label, "raw": scoped_text, "value": {"text": scoped_text, "label": fact.label},
                    "source": fact.source, "method": "cost_benefit_split", "revised": revision,
                })
                value = separation[1].strip()
            else:
                key = "benefits"
                value = f"{fact.label}: {value}" if fact.label else value
        if key == "contact":
            if (fact.method == "career_public_contact"
                    and re.fullmatch(r"031[ .-]22[09][ .-]\d{4}", value or "")):
                value = re.sub(r"[ .-]", "-", value)
            else:
                value = business_contacts(value or "", fact.label)
            if not value:
                continue
            raw = value
        if key in {"application_url", "poster_url"}:
            # A labelled text field may contain a URL alongside instructions.
            urls = re.findall(r"https?://[^\s<>]+", value or "")
            if fact.method not in {"labelled_href", "labelled_address", "labelled_image", "site_image", "stored_value"}:
                value = urls[0].rstrip(".,)") if len(urls) == 1 else None
            url = url_value(value, page_url, application=key == "application_url") if value else None
            if not url:
                reviews.append(f"UNVERIFIED_{key.upper()}")
            value = url
        if value and NON_FACT.fullmatch(value):
            value = None
        if key == "target" and value and EXCLUDE.search(value):
            excluded = audiences(value, fact.label)
            if not excluded["eligible"]:
                key = "requirements"
        if key == "target" and value:
            if re.match(r"^[\d,.]+\s*(?:만\s*원|원)", value):
                continue  # '대상' may be a prize rank.
            if hit := GRADE.search(value):
                observations["grade_requirement"].append({
                    "label": fact.label, "raw": raw, "value": hit[0], "source": fact.source,
                    "method": "target_clause", "revised": revision,
                })
            if hit := DEPARTMENT.search(value):
                if "학과" in hit[0] or "학부" in hit[0] or re.search(r"소속|전공자", value):
                    observations["department_requirement"].append({
                        "label": fact.label, "raw": raw, "value": hit[0], "source": fact.source,
                        "method": "target_clause", "revised": revision,
                    })
            if hit := TEAM.search(value):
                observations["team_requirement"].append({
                    "label": fact.label, "raw": raw, "value": hit[0], "source": fact.source,
                    "method": "target_clause", "revised": revision,
                })
        if key in {"requirements", "preferred_qualifications"} and value:
            value = condition(value, fact.label) if key == "requirements" else {"text": value, "label": fact.label}
            if value.get("operator") == "UNRESOLVED":
                reviews.append("AMBIGUOUS_CONDITION_RELATION")
        if key == "benefits" and value:
            value = {"text": value, "label": fact.label}
        if key not in {"application_url", "poster_url", "contact"}:
            raw = public_excerpt(raw)
            if isinstance(value, str):
                value = public_excerpt(value)
            elif isinstance(value, dict) and "text" in value:
                value["text"] = public_excerpt(value["text"])
        observation = {"label": fact.label, "raw": raw, "value": value, "source": fact.source,
                       "method": fact.method, "revised": revision}
        observations[key].append(observation)
        if not value:
            reviews.append(f"UNCONFIRMED_{key.upper()}")
    values, conflicts = {}, {}
    for key, candidates in observations.items():
        active = [row for row in candidates if row["revised"]] or candidates
        if key == "cost" and any(row["method"] == "course_price" for row in active):
            active = [row for row in active if row["method"] == "course_price"]
        if key == "benefits" and any(row["method"] == "scoped_benefit" and row["source"] == "detail" for row in active):
            active = [row for row in active if row["method"] == "scoped_benefit" and row["source"] == "detail"]
        if key == "application_method" and any(row["method"] == "scoped_application" for row in active):
            active = [row for row in active if row["method"] == "scoped_application"]
        if key in {"summary", "benefits", "application_method"} and any(
            row["method"] == "career_editor_section" for row in candidates
        ):
            active = [row for row in candidates if row["method"] == "career_editor_section"
                      or row["source"].startswith(("ocr:", "attachment"))]
        if key == "application_url":
            urls = [urlsplit(row["value"]) for row in active if row["value"]]
            if urls and len({(url.hostname, url.path.rstrip("/"), url.query, url.fragment) for url in urls}) == 1:
                active = [row for row in active if row["method"] == "labelled_href" and row["value"]] or active
        if key == "capacity":
            groups = [row for row in active if row["value"] and not row["source"].startswith("ocr:")
                      and CAPACITY_SCOPE.fullmatch(row["value"])]
            by_group = defaultdict(set)
            for row in groups:
                matched = CAPACITY_SCOPE.fullmatch(row["value"])
                by_group["".join(matched["group"].split())].add("".join(matched["count"].split()))
            if len(by_group) >= 2 and all(len(counts) == 1 for counts in by_group.values()):
                # Preserve independently labelled cohorts without summing them.
                active = groups
                values[key] = "\n".join(dict.fromkeys(row["value"] for row in active))
                continue
        if key == "target":
            explicit = [row for row in active if row["value"] and row["source"] == "detail"
                        and re.search(r"(?:모집|지원|수강|참여)\s*대상", row["label"])]
            explicit_text = {"".join(row["value"].split()) for row in explicit}
            corroborating = [row for row in active if row["method"] == "poster_heading_block"
                             and "".join((row["value"] or "").split()) in explicit_text]
            if explicit and all(row in explicit or row in corroborating or row["source"] in {"detail_application", "list"}
                                for row in active if row["value"]):
                active = [*explicit, *corroborating]
            active = [row for row in active if not (
                row["value"] and re.search(r"\d{2,4}\s*년$", row["value"])
                and any(other["source"] == row["source"] and (other["value"] or "").startswith(row["value"] + " ")
                        for other in active))]
        if key == "summary" and not any(row["source"].startswith("ocr:") for row in active):
            active = [row for row in active if row["method"] != "body_excerpt"] or active
        if key == "target":
            for row in active:
                if row["value"]:
                    for polarity, tokens in audiences(row["value"], row["label"]).items():
                        audience_evidence[polarity].update(tokens)
        if key == "requirements":
            for row in active:
                if row["value"] and row["value"]["polarity"] == "EXCLUDE":
                    audience_evidence["excluded"].update(audiences(row["value"]["text"], row["label"])["excluded"])
        distinct = []
        for row in active:
            value = row["value"]
            if isinstance(value, str) and row["source"].startswith("ocr:"):
                # OCR tokenization frequently inserts spaces between Korean syllables.
                # Match exactly apart from whitespace, while retaining every raw observation.
                value = next((
                    candidate["value"] for candidate in active
                    if isinstance(candidate["value"], str) and not candidate["source"].startswith("ocr:")
                    and "".join(candidate["value"].split()) == "".join(value.split())
                ), value)
            if value is not None and value not in distinct:
                distinct.append(value)
        if key in {"requirements", "preferred_qualifications", "benefits"}:
            by_origin = defaultdict(set)
            for row in active:
                if row["value"]:
                    prefix = row["source"].split(":", 1)[0]
                    origin = prefix if prefix in {"ocr", "attachment"} else "html"
                    item = row["value"]
                    by_origin[origin].add((item["text"], item.get("operator"), item.get("polarity")))

            # Different undocumented sets may be complementary or contradictory.
            if len({frozenset(values) for values in by_origin.values()}) > 1:
                conflicts[key] = active
                values[key] = None
                reviews.append(f"CONFLICTING_{key.upper()}")
            else:
                values[key] = distinct or None
        elif key == "cost" and all(row["method"] == "course_price" for row in active):
            values[key] = "\n".join(distinct) or None
        elif key == "location" and distinct and all(row["method"] == "delivery_mode" for row in active):
            values[key] = "\n".join(distinct)
        elif key in {"unresolved_condition", "session_locations"}:
            continue
        elif key == "team_requirement" and len(distinct) > 1 and (combined := combine_team_facts(distinct)):
            values[key] = combined
        elif key == "organizer" and len(distinct) > 1:
            roles = defaultdict(set)
            for row in active:
                if row["value"]:
                    roles[row["label"]].add(row["value"])
            if len(roles) > 1 and all(len(items) == 1 for items in roles.values()):
                values[key] = " / ".join(f"{role}: {next(iter(items))}" for role, items in roles.items())
            else:
                conflicts[key] = active
                values[key] = None
                reviews.append("CONFLICTING_ORGANIZER")
        elif len(distinct) > 1:
            conflicts[key] = active
            values[key] = None
            reviews.append(f"CONFLICTING_{key.upper()}")
        else:
            values[key] = distinct[0] if distinct else None
    summary = values.get("summary")
    if summary is None or all(row["method"] == "body_excerpt" for row in observations.get("summary", [])):
        pieces = [f"대상 · {values['target']}" if values.get("target") else "",
                  f"운영 · {' / '.join(values['location'].splitlines())}" if values.get("location") else "",
                  f"수강료 · {' / '.join(values['cost'].splitlines())}" if values.get("cost") else ""]
        pieces = [piece for piece in pieces if piece and len(piece) <= 180]
        if len(pieces) >= 2:
            values["summary"] = "\n".join(pieces)
    evidence["information"] = {
        "fields": dict(observations), "conflicts": conflicts,
        "audience": {polarity: sorted(tokens) for polarity, tokens in audience_evidence.items()},
        **({"rejected_benefit_context": dict(rejected)} if rejected else {}),
    }
    values["evidence"] = evidence
    values["review_reasons"] = list(dict.fromkeys([*(existing.get("review_reasons") or []), *reviews]))
    return values


def stored_facts(record):
    for key in TEXT_FIELDS:
        raw = record.get(key)
        if isinstance(raw, str) and raw.strip():
            yield Fact(key, key, raw, "stored_fields", "stored_value")


def annotate_information(record, facts):
    information = extract_information(facts, page_url=record["link"], existing=record)
    record.update(information)
    for key in ("target", "location", "capacity", "department", "summary", "poster_url"):
        record[key] = record.get(key) or ""
