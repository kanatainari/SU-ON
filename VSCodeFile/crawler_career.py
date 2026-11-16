import json
import re
import time
from pathlib import Path
from urllib.parse import urlencode, urljoin

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE_DOMAIN = "https://career.suwon.ac.kr"
LIST_URL = f"{BASE_DOMAIN}/Career/CareerTask/ProgramList.aspx"

MAX_PAGES = 3
ONLY_ONGOING = False
REQUEST_DELAY = 0.5

DATA_DIR = Path("crawler_data")
DATA_DIR.mkdir(parents=True, exist_ok=True)

OUTPUT_FILE = DATA_DIR / "notices_career.json"
JS_OUTPUT_FILE = DATA_DIR / "notices_career.js"
JS_VAR_NAME = "window.NOTICES_CAREER"
DEBUG_FILE = Path("career_debug.html")

PROGRAM_ID_PATTERN = re.compile(
    r"""goView\(\s*(['"])(.*?)\1\s*\)""",
    re.IGNORECASE,
)
DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")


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


def get_period(parent, selector):
    dates = DATE_PATTERN.findall(get_text(parent, selector))
    start = dates[0] if dates else ""
    end = dates[1] if len(dates) >= 2 else ""
    return start, end


def fetch_program_detail(session, detail_url):
    """취창업지원처 프로그램 상세 페이지에서 본문 내용, 장소, 모집인원, 포스터 URL을 추출합니다."""
    info = {
        "summary": "",
        "location": "",
        "capacity": "",
        "poster_url": "",
    }
    try:
        res = session.get(detail_url, timeout=(10, 20))
        res.raise_for_status()
        res.encoding = "utf-8"
        soup = BeautifulSoup(res.text, "html.parser")

        # 1) 표(th/td) 기반 메타 정보 추출
        for row in soup.select("tr"):
            th = row.find(["th", "dt"])
            td = row.find(["td", "dd"])
            if not th or not td:
                continue
            label = th.get_text(" ", strip=True)
            val = td.get_text(" ", strip=True)
            if any(k in label for k in ["장소", "교육장", "강의실"]):
                info["location"] = val
            elif any(k in label for k in ["인원", "정원", "모집"]):
                if "기간" not in label:
                    info["capacity"] = val

        # 2) 본문 상세 설명 및 포스터 이미지 추출
        content_el = (
            soup.select_one('[id*="Content"], [id*="content"], .view_con, .program_view, .board_view')
        )
        search_root = content_el if content_el else soup

        for img in search_root.select("img"):
            src = img.get("src", "").strip()
            if not src or src.startswith("data:"):
                continue
            if any(skip in src.lower() for skip in ["icon", "btn", "logo", "bullet", "bg_"]):
                continue
            info["poster_url"] = urljoin(detail_url, src)
            break

        if content_el:
            for tag in content_el(["script", "style"]):
                tag.decompose()
            raw_text = content_el.get_text("\n", strip=True)
            lines = [re.sub(r"\s+", " ", line).strip() for line in raw_text.splitlines() if line.strip()]
            cleaned = "\n".join(lines)
            if cleaned:
                info["summary"] = cleaned[:500] + ("..." if len(cleaned) > 500 else "")
        else:
            candidates = [
                re.sub(r"\s+", " ", el.get_text(" ", strip=True))
                for el in soup.select("td, div.col-lg-12, div.card-body")
            ]
            longest = max(candidates, key=len, default="")
            if len(longest) > 40:
                info["summary"] = longest[:500] + ("..." if len(longest) > 500 else "")

    except Exception:
        pass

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
    cards = soup.select('li[onclick*="goView("]')

    if not cards:
        DEBUG_FILE.write_text(response.text, encoding="utf-8")
        raise RuntimeError(
            f"{page}페이지에서 프로그램 카드를 찾지 못했습니다. "
            f"최종 URL: {response.url}\n"
            f"응답 HTML을 {DEBUG_FILE.resolve()}에 저장했습니다."
        )

    return soup, cards


def parse_program(session, card):
    match = PROGRAM_ID_PATTERN.search(card.get("onclick", ""))
    if not match:
        return None

    program_id = match.group(2)
    title = get_text(card, ".prod1")

    if not program_id or not title:
        return None

    status = get_text(card, '[id$="_finishDate"]')

    apply_start, apply_end = get_period(card, '[id$="_DateTime_txt"]')
    program_start, program_end = get_period(card, '[id$="_eduArea"]')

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

    return {
        "notice_id": f"career_{program_id}",
        "site": "취창업지원처",
        "title": title,
        "link": detail_link,
        "created_at": apply_start,
        "status": status,
        "department": department,
        "target": target,
        "apply_start": apply_start,
        "apply_end": apply_end,
        "program_start": program_start,
        "program_end": program_end,
        "summary": detail_info["summary"],
        "location": detail_info["location"],
        "capacity": detail_info["capacity"],
        "poster_url": detail_info["poster_url"],
    }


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


def crawl():
    programs = {}
    seen_page_signatures = set()
    page = 1

    with create_session() as session:
        while MAX_PAGES is None or page <= MAX_PAGES:
            print(f"[요청] {page}페이지 목록 및 상세/포스터 정보 수집 중...")

            soup, cards = fetch_page(session, page)

            parsed = []
            for card in cards:
                program = parse_program(session, card)
                if program:
                    parsed.append(program)

            if not parsed:
                raise RuntimeError(f"{page}페이지의 프로그램 정보를 해석하지 못했습니다.")

            signature = tuple(p["notice_id"] for p in parsed)
            if signature in seen_page_signatures:
                break
            seen_page_signatures.add(signature)

            added = 0
            for program in parsed:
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
                break

            if MAX_PAGES is not None and page >= MAX_PAGES:
                break

            page += 1
            time.sleep(REQUEST_DELAY)

    results = list(programs.values())
    results.sort(key=lambda x: x.get("apply_start", ""), reverse=True)
    results.sort(key=lambda x: 0 if "진행" in x.get("status", "") else 1)

    json_str = json.dumps(results, ensure_ascii=False, indent=4)

    temporary_file = OUTPUT_FILE.with_suffix(".json.tmp")
    temporary_file.write_text(json_str, encoding="utf-8")
    temporary_file.replace(OUTPUT_FILE)

    js_temporary_file = JS_OUTPUT_FILE.with_suffix(".js.tmp")
    js_temporary_file.write_text(f"{JS_VAR_NAME} = {json_str};\n", encoding="utf-8")
    js_temporary_file.replace(JS_OUTPUT_FILE)

    ongoing_count = sum(1 for r in results if "진행" in r.get("status", ""))
    print(f"\n총 {len(results)}건 저장 완료 (진행중 {ongoing_count}건 / 마감 {len(results) - ongoing_count}건)")


if __name__ == "__main__":
    try:
        crawl()
    except (requests.RequestException, RuntimeError, OSError) as error:
        print(f"\n수집 실패: {error}")
        print("기존 파일들은 교체하지 않았습니다.")
        raise SystemExit(1)