import argparse
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urljoin

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from crawler_support import explicitly_empty, publish_snapshot, run_storage, storage_options
from crawler_utils.attachment_parser import (
    discover_attachments, enrich_attachments, merge_attachment_packet,
)
from crawler_utils.classifier import annotate_notice
from crawler_utils.ai_parser import enrich_notice
from crawler_utils.deduplicator import original_links
from crawler_utils.date_parser import (
    ScheduleText, build_schedule, extract_schedule_text, html_publication, html_schedule_text, legacy_status,
)
from crawler_utils.info_extractor import Fact, annotate_information, field_for, html_facts, public_excerpt
from crawler_utils.source_capture import application_links, career_publisher_fields, structured_html
from crawler_utils.ocr_parser import OCRBatch, STANDING_WINDOW, discover_posters
from crawler_utils.normalizer import check_legacy_snapshot

BASE_DOMAIN = "https://career.suwon.ac.kr"
LIST_URL = f"{BASE_DOMAIN}/Career/CareerTask/ProgramList.aspx"

MAX_PAGES = 3
ONLY_ONGOING = False
REQUEST_DELAY = 0.5

DATA_DIR = Path(__file__).resolve().parent / "crawler_data"

OUTPUT_FILE = DATA_DIR / "notices_career.json"
JS_OUTPUT_FILE = DATA_DIR / "notices_career.js"
JS_VAR_NAME = "window.NOTICES_CAREER"

PROGRAM_ID_PATTERN = re.compile(
    r"""goView\(\s*(['"])(.*?)\1\s*\)""",
    re.IGNORECASE,
)


def create_session():
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Referer": f"{LIST_URL}?_category=procurr",
    })

    retry = Retry(
        total=3,
        backoff_factor=1,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
        respect_retry_after_header=True,
    )
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def get_text(parent, selector):
    element = parent.select_one(selector)
    if element is None:
        return ""
    return element.get_text(" ", strip=True)


def career_images(content, representative, page_url):
    return discover_posters(content, representative, page_url, source="career")


def section_facts(text):
    """Keep marked editor sections and their numbered lists together."""
    labels = re.compile(r"(?:^|\s)[■●▶]\s*([^:：■●▶]{1,35})\s*[:：]", re.M)
    sections = list(labels.finditer(text))
    for index, match in enumerate(sections):
        label = match[1].strip()
        key = field_for(label)
        if key not in {"summary", "benefits", "application_method", "contact"}:
            continue
        end = sections[index + 1].start() if index + 1 < len(sections) else len(text)
        value = " ".join(text[match.end():end].split())
        if key == "contact":
            if re.fullmatch(r"031[ .-]22[09][ .-]\d{4}", value):
                yield Fact(key, label, value, "detail", "career_public_contact")
            continue
        entries = re.split(r"\s+(?=\d+[.)]\s*\S)", value) if key == "benefits" else [value]
        for entry in entries:
            if entry:
                yield Fact(key, label, entry, "detail", "career_editor_section")


def fetch_program_detail(session, detail_url):
    """취창업지원처 프로그램 상세 페이지에서 본문 내용, 장소, 모집인원, 포스터 URL을 추출합니다."""
    info = {}
    res = session.get(detail_url, timeout=(10, 20))
    res.raise_for_status()
    res.encoding = "utf-8"
    soup = BeautifulSoup(res.text, "html.parser")

    content_el = (
        soup.select_one('#Info') or
        soup.select_one('[id*="Content"], [id*="content"], .view_con, .program_view, .board_view')
    )
    facts = []
    for root in soup.select(".viewcontent2"):
        facts.extend(html_facts(root, source="detail_application"))
    target_info = soup.select_one(".viewcontent2 #target")
    if target_info:
        for line in target_info.stripped_strings:
            value = re.fullmatch(r"\s*[-·]?\s*학년\s*[:：]\s*(.+)", line)
            if value:
                facts.append(Fact("grade_requirement", "참여 가능 학년", value[1],
                                  "detail_application", "site_field"))
    if content_el:
        facts.extend(html_facts(content_el))
    # Older layouts put the detail table beside the program description.
    if content_el and "program_view" in content_el.get("class", []):
        for table in content_el.find_next_siblings("table", limit=1):
            facts.extend(html_facts(table))
    representative = soup.select('.viewcontent1 #img img, img[src*="/upload/programPlan/imgMain/" i]')
    images = career_images(content_el, representative, detail_url)
    facts = [fact for fact in facts if fact.field != "poster_url" or fact.method != "labelled_image"]
    cover = next((item.url for item in career_images(None, representative, detail_url) if item.url), None)
    if cover:
        facts.append(Fact("poster_url", "program cover", cover, "detail", "site_image"))
    if content_el:
        for tag in content_el(["script", "style"]):
            tag.decompose()
        raw_text = content_el.get_text("\n", strip=True)
        lines = [re.sub(r"\s+", " ", line).strip() for line in raw_text.splitlines() if line.strip()]
        cleaned = "\n".join(lines)
        if cleaned:
            info["_classification_text"] = cleaned
            structured = list(section_facts(content_el.get_text(" ", strip=True)))
            structured_fields = {fact.field for fact in structured if fact.method == "career_editor_section"}
            facts = [fact for fact in facts if fact.source != "detail" or fact.field not in structured_fields]
            facts.extend(structured)
            if not any(fact.field == "summary" for fact in facts):
                excerpt = public_excerpt(cleaned)
                facts.append(Fact("summary", "", excerpt[:500] + ("..." if len(excerpt) > 500 else ""),
                                  "detail", "body_excerpt"))
    fields = list(html_publication(soup, "detail"))
    for node in soup.select("#rsDate"):
        fields.append(ScheduleText("apply", node.get_text(" ", strip=True), "detail_application_field"))
    for index, session in enumerate(soup.select(".i-inner2"), start=1):
        for node in session.select(".i-text"):
            raw = node.get_text(" ", strip=True)
            kind = "education" if raw.startswith("[교육기간]") else "apply_session" if raw.startswith("[신청기간]") else None
            if kind:
                fields.append(ScheduleText(kind, raw, "detail_session_field", index))
    if content_el:
        table_lines, body_lines = html_schedule_text(content_el)
        fields.extend(extract_schedule_text(table_lines, "detail_table"))
        fields.extend(extract_schedule_text(body_lines))
    if not info and not facts and not images and not any(item.kind != "created_at" for item in fields):
        raise RuntimeError("프로그램 상세 응답이 비어 있거나 구조를 확인하지 못했습니다.")
    info["_schedule_fields"] = fields
    info["_original_links"] = original_links(content_el, detail_url) if content_el else []
    info["_information_facts"] = facts
    info["_ocr_images"] = images
    info["_standing_windows"] = [
        {"source": "detail_body", "raw": line.strip()} for line in body_lines if STANDING_WINDOW.search(line)
    ] if content_el else []
    info["_attachments"] = discover_attachments(soup.select_one("#form1") or soup, detail_url)
    info["_source_capture"] = {
        "body_html": structured_html(content_el),
        "structured": career_publisher_fields(soup),
        "program_fields_html": [structured_html(node) for node in soup.select(".viewcontent1, .viewcontent2")],
        "courses_html": [structured_html(node) for node in soup.select(".i-inner2")],
        "application_links": application_links(content_el, detail_url),
    }
    return info


def fetch_page(session, page):
    response = session.get(
        LIST_URL,
        params={
            "_category": "procurr",
            "rp": page,
        },
        timeout=(10, 30),
    )
    response.raise_for_status()
    response.encoding = "utf-8"

    soup = BeautifulSoup(response.text, "html.parser")
    cards = soup.select('li[onclick*="goView" i]')
    if not cards and not explicitly_empty(soup):
        raise RuntimeError(f"{page}페이지에서 프로그램 목록 또는 정상 빈 목록 표시를 찾지 못했습니다.")

    return soup, cards


def parse_program(session, card, *, ocr_enabled=None):
    match = PROGRAM_ID_PATTERN.search(card.get("onclick", ""))
    if not match:
        raise ValueError('프로그램 ID 또는 제목을 확인하지 못했습니다.')

    program_id = match.group(2)
    title = get_text(card, ".prod1")

    if not program_id or not title:
        raise ValueError('프로그램 ID 또는 제목을 확인하지 못했습니다.')

    source_status = re.sub(r"\s+", "", get_text(card, '[id$="_finishDate"]'))
    schedule_fields = list(html_publication(card, "list"))
    for kind, selector in (("apply", '[id$="_DateTime_txt"]'), ("program", '[id$="_eduArea"]')):
        raw = get_text(card, selector)
        if raw:
            schedule_fields.append(ScheduleText(kind, raw, "list_field"))

    department = get_text(card, '[id$="_deptrels_txt"]')
    department = re.sub(r"^부서\s*", "", department).strip()

    target = get_text(card, '[id$="_targeDept_txt"]')
    target = re.sub(r"^대상자\s*:\s*", "", target).strip()

    detail_link = (
        urljoin(BASE_DOMAIN, "/community/Program/programView.aspx")
        + "?"
        + urlencode({"pgdx": program_id})
    )

    detail_info = fetch_program_detail(session, detail_link)
    time.sleep(0.3)
    detail_text = detail_info.get("_classification_text", "")
    ocr = OCRBatch(enabled=ocr_enabled, deduplicate=True, track_posters=True)
    ocr.urls(detail_info["_ocr_images"])
    packet, attachment_dates, attachment_facts = enrich_attachments(detail_info["_attachments"], document_hook=ocr)
    schedule = build_schedule(
        [*schedule_fields, *detail_info["_schedule_fields"], *attachment_dates, *ocr.dates],
        title=title, text=detail_text, live_status=source_status,
    )

    merge_attachment_packet(schedule, packet)
    ocr.merge(schedule)
    standing = [*detail_info["_standing_windows"], *ocr.standing]
    evidence = schedule["evidence"]["schedule"]
    dated_application = [item for item in evidence["candidates"].get("apply", []) if item["start"] or item["end"]]
    if standing and dated_application:
        evidence["conflicts"].setdefault("apply", {})["standing"] = [*standing, *dated_application]
        for key in ("apply_start", "apply_end", "apply_start_time", "apply_end_time"):
            schedule[key] = None
        if "CONFLICTING_APPLY_PERIOD" not in schedule["review_reasons"]:
            schedule["review_reasons"].append("CONFLICTING_APPLY_PERIOD")
        schedule["recruitment_status"] = "UNKNOWN"
        schedule["status"] = legacy_status("UNKNOWN")
        evidence["recruitment_status"] = {"value": "UNKNOWN", "source": "conflicting_period"}
    record = {
        "_classification_text": detail_text,
        "notice_id": f"career_{program_id}",
        "site": "취창업지원처",
        "title": title,
        "link": detail_link,
        **schedule,
    }
    facts = [
        Fact("target", "대상자", target, "list", "site_field"),
        Fact("department", "부서", department, "list", "site_field"),
        *detail_info["_information_facts"],
        *attachment_facts,
        *ocr.facts,
    ]
    annotate_information(record, facts)
    record["source_capture"] = {**detail_info.get("_source_capture", {}), "native_id": program_id,
        "list_fields": {"department": department, "target": target, "image": card.img.get("src") if card.img else None,
                        "title": title, "periods": [{"kind": field.kind, "raw": field.raw} for field in schedule_fields]}}
    ocr.check_qr(record)
    record["_ai_facts"] = facts
    record["_original_links"] = detail_info.get("_original_links", ())
    return record


def has_next_page(soup, current_page):
    for link in soup.select("a.page-link"):
        source = " ".join([
            link.get("href", ""),
            link.get("onclick", ""),
        ])
        match = re.search(r"[?&]rp=(\d+)", source)
        if match and int(match.group(1)) > current_page:
            return True
    return False


def crawl(*, collected=None, max_pages=MAX_PAGES, ocr_enabled=None):
    programs = {}
    seen_page_signatures = set()
    page = 1
    failures = 0

    with create_session() as session:
        while max_pages is None or page <= max_pages:
            print(f"[요청] {page}페이지 목록 및 상세/포스터 정보 수집 중...")

            soup, cards = fetch_page(session, page)

            if not cards:
                break
            signature = tuple(card.get("onclick", "") for card in cards)
            if signature in seen_page_signatures:
                raise RuntimeError("목록 반복 감지: 기존 파일 보존")
            seen_page_signatures.add(signature)

            parsed = []
            for card in cards:
                try:
                    observed_at = datetime.now(timezone.utc) if collected is not None else None
                    program = parse_program(session, card, ocr_enabled=ocr_enabled)
                    if observed_at is not None:
                        program["last_crawled_at"] = observed_at
                    parsed.append(program)
                except (requests.RequestException, RuntimeError, ValueError) as error:
                    logging.warning("프로그램 상세 수집 실패 (%s): %s", get_text(card, ".prod1"), error)
                    failures += 1

            added = 0
            for program in parsed:
                detail_text = program.pop("_classification_text")
                classification = annotate_notice(program, detail_text=detail_text)
                facts = program.pop("_ai_facts", ())
                links = program.pop("_original_links", ())
                if collected is None:
                    enrich_notice(program, classification.decision, body=detail_text, facts=facts)
                if classification.decision == "EXCLUDE":
                    if collected is not None:
                        collected(program, detail_text, links)
                    logging.info("공지 제외 %s: %s", program["notice_id"], ", ".join(classification.reasons))
                    continue
                if collected is not None:
                    collected(program, detail_text, links)
                if ONLY_ONGOING and "진행" not in program["status"]:
                    continue

                notice_id = program["notice_id"]
                if notice_id not in programs:
                    programs[notice_id] = program
                    added += 1

            print(
                f"[완료] 화면 {len(parsed)}건 / "
                f"신규 저장 {added}건 / 누적 {len(programs)}건"
            )

            if not has_next_page(soup, page):
                if collected is not None:
                    logging.info('다음 페이지 링크 없음: 게시일 기준 1년 범위는 확인할 수 없습니다.')
                break

            if max_pages is not None and page >= max_pages:
                logging.warning('페이지 제한으로 이후 게시일·모집 여부를 확인하지 못했습니다.')
                break

            page += 1
            time.sleep(REQUEST_DELAY)

    if failures:
        raise RuntimeError(f"일부 프로그램 수집 실패: {failures}건 (수집 성공 {len(programs)}건). 기존 파일 보존")
    if collected is not None:
        return
    results = sorted(programs.values(), key=lambda program: program["apply_start"], reverse=True)
    results.sort(key=lambda program: program["status"] != "진행중")
    check_legacy_snapshot(results)
    publish_snapshot(OUTPUT_FILE, JS_OUTPUT_FILE, JS_VAR_NAME, results, indent=4)
    print(f"\n총 {len(results)}건 저장 완료")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    storage_options(parser)
    parser.add_argument("--pages", type=int, help="maximum list pages")
    args = parser.parse_args()
    if args.pages is not None and args.pages < 1:
        parser.error("pages must be positive")
    if args.storage_dry_run or args.execute_storage or args.storage_details:
        raise SystemExit(run_storage(lambda collect: crawl(collected=collect, max_pages=args.pages or 1),
                                     args.execute_storage, details=args.storage_details))
    try:
        crawl(max_pages=args.pages or MAX_PAGES)
    except (requests.RequestException, RuntimeError, OSError) as error:
        print(f"\n수집 실패: {error}")
        print("수집 및 출력 상태를 확인해 주세요.")
        raise SystemExit(1)
