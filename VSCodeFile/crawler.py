import argparse
import json
import logging
import re
import time
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlencode, urljoin

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

TARGET_URL = 'https://www.suwon.ac.kr/index.html?menuno=674'
DATA_DIR = Path(__file__).resolve().parent / 'crawler_data'
TARGET_KEYWORDS = ['공모전', '대회', '프로그램', '학술제', '세미나', '참여자']
DATE_RE = re.compile(r'(?<!\d)(?:(\d{4})\s*[년./-]\s*)?(\d{1,2})\s*[월./-]\s*(\d{1,2})(?:\s*일)?(?!\d)')
APPLY_RE = re.compile(r'(?:신\s*청|접\s*수|모\s*집|지\s*원|제\s*출)\s*(?:기간|일정|마감|기한|일시)')
EVENT_RE = re.compile(
    r'(?:(?:행사|운영|참여|활동|사업|교육|특강|세미나|개최|대회|강의|진행)\s*(?:일\s*시|일\s*정|기\s*간|날\s*짜)'
    r'|(?:^|[■●▶○:：\s])(?:일\s*시|일\s*정|날\s*짜|기\s*간)\s*[:：])'
)


def parse_date_range(text, fallback_year):
    values = []
    year = int(fallback_year)
    previous_month = None
    for match in DATE_RE.finditer(text):
        y, m, d = match.groups()
        m, d = int(m), int(d)
        if y:
            year = int(y)
        elif previous_month == 12 and m == 1:
            year += 1
        try:
            value = date(year, m, d).isoformat()
        except ValueError:
            continue
        values.append(value)
        previous_month = m
    if not values:
        return '', ''
    # 마감일만 있으면 시작일을 임의로 만들지 않는다.
    if len(values) == 1:
        if re.search(r'마감|기한|까지', text):
            return '', values[0]
        if re.search(r'부터', text):
            return values[0], ''
        return values[0], values[0]
    return values[0], values[1]


def content_lines(content):
    clone = BeautifulSoup(str(content), 'html.parser')
    for tag in clone.select('script, style'):
        tag.decompose()
    for tag in clone.select('br'):
        tag.replace_with('\n')

    # 1) 표(table)의 행/열 구조를 먼저 분석해 '항목명 : 값' 형태의 줄로 변환
    table_lines = []
    for table in clone.select('table'):
        rows = table.select('tr')
        grid = []
        for tr in rows:
            cells = [re.sub(r'\s+', ' ', c.get_text(' ', strip=True)).strip() for c in tr.select('th, td')]
            if any(cells):
                grid.append(cells)

        # 가로형 표 (같은 행의 왼쪽 칸이 라벨, 오른쪽 칸이 내용)
        for row in grid:
            if len(row) >= 2:
                for idx in range(len(row) - 1):
                    if row[idx] and row[idx + 1]:
                        table_lines.append(f"{row[idx]} : {row[idx + 1]}")

        # 세로형 표 (윗 행이 헤더 라벨, 아랫 행이 날짜 데이터)
        for r_idx in range(len(grid) - 1):
            if len(grid[r_idx]) == len(grid[r_idx + 1]):
                for c_idx in range(len(grid[r_idx])):
                    head = grid[r_idx][c_idx]
                    val = grid[r_idx + 1][c_idx]
                    if head and val:
                        table_lines.append(f"{head} : {val}")

        table.decompose()  # 일반 문단 추출 시 중복 방지

    # 2) 표 바깥의 일반 문단 처리
    for tag in clone.select('p, div, li, h1, h2, h3, h4'):
        tag.insert_before('\n')
        tag.insert_after('\n')
    text = clone.get_text(' ', strip=False).replace('\xa0', ' ')
    normal_lines = [re.sub(r'[\t\r ]+', ' ', line).strip() for line in text.split('\n') if line.strip()]

    return table_lines + normal_lines


def extract_schedule_info(lines, fallback_year):
    result = {'apply_start': '', 'apply_end': '', 'program_start': '', 'program_end': ''}
    evidence = {'apply': '', 'program': ''}
    for i, line in enumerate(lines):
        apply_match = APPLY_RE.search(line)
        event_match = EVENT_RE.search(line) if not apply_match else None
        if not apply_match and not event_match:
            continue
        kind = 'apply' if apply_match else 'program'
        label = apply_match or event_match
        segment = line[label.start():]
        # 날짜가 다음 줄에 있는 경우만 제한적으로 연결한다.
        for following in lines[i + 1:i + 3]:
            if DATE_RE.search(segment):
                break
            if APPLY_RE.search(following) or EVENT_RE.search(following):
                break
            if re.search(r'장소|대상|문의|방법|링크|강사', following):
                break
            segment += ' ' + following
        # 같은 문단에 다른 일정 항목이 있으면 그 앞에서 자른다.
        other = EVENT_RE.search(segment, 1) if kind == 'apply' else APPLY_RE.search(segment, 1)
        if other:
            segment = segment[:other.start()]
        start, end = parse_date_range(segment, fallback_year)
        if (start or end) and not evidence[kind]:
            result[kind + '_start'] = start
            result[kind + '_end'] = end
            evidence[kind] = segment
    result['schedule_evidence'] = evidence
    return result

CLOSED_RE = re.compile(r'(?:모집|접수|신청|행사|프로그램)\s*(?:마감|종료)|마감\s*되었습니다|\(\s*마감\s*\)')

def determine_status(title, summary, apply_end, program_end):
    """제목, 본문, 추출된 날짜, 학기 정보를 종합해 진행/마감 상태를 판별합니다."""
    today_iso = date.today().isoformat()
    today_month = date.today().month

    if CLOSED_RE.search(title) or CLOSED_RE.search(summary):
        return '마감'
    if apply_end and apply_end < today_iso:
        return '마감'
    if not apply_end and program_end and program_end < today_iso:
        return '마감'
    if '1학기' in title and today_month >= 8:
        return '마감'
    if apply_end or program_end:
        return '진행중'
    return '확인필요'


def create_session():
    session = requests.Session()
    session.headers.update({'User-Agent': 'Mozilla/5.0', 'Referer': TARGET_URL})
    retry = Retry(total=3, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504], allowed_methods=['GET'], respect_retry_after_header=True)
    session.mount('https://', HTTPAdapter(max_retries=retry))
    return session


def get_soup(session, url, params=None):
    response = session.get(url, params=params, timeout=(10, 30))
    response.raise_for_status()
    response.encoding = 'utf-8'
    return BeautifulSoup(response.text, 'html.parser')


def detail_info(session, boardno, bbsno, created_at):
    params = {'menuno': '674', 'act': 'view', 'boardno': boardno, 'bbsno': bbsno}
    link = 'https://www.suwon.ac.kr/index.html?' + urlencode(params)
    soup = get_soup(session, link)
    content = soup.select_one('#frontBoardVo .board_viewcont')
    if content is None:
        raise RuntimeError(f'상세 본문을 찾지 못했습니다: {link}')
    lines = content_lines(content)
    text = '\n'.join(lines)
    result = extract_schedule_info(lines, created_at[:4] or str(date.today().year))
    images = []
    for img in content.select('img[src]'):
        src = img['src'].strip()
        if src and not src.startswith('data:'):
            images.append(urljoin(link, src))
    found = any(result[k] for k in ['apply_start', 'apply_end', 'program_start', 'program_end'])
    result.update({
        'link': link,
        'summary': text[:300] + ('…' if len(text) > 300 else ''),
        'poster_url': images[0] if images else '',
        'schedule_note': '추출된 날짜의 원문은 schedule_evidence 참고' if found else ('HTML 본문에서 일정 미확인. 이미지 또는 첨부파일에만 있을 수 있음' if images else 'HTML 본문에서 일정 미확인. 첨부파일 또는 원문 확인 필요'),
    })
    return result


def atomic_text(path, text):
    temp = path.with_name(path.name + '.tmp')
    temp.write_text(text, encoding='utf-8')
    temp.replace(path)


def crawl(max_pages=1):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    notices = {}
    seen_pages = set()
    with create_session() as session:
        for page in range(1, max_pages + 1):
            soup = get_soup(session, TARGET_URL, {'pageIndex': page})
            rows = soup.select('#frontBoardVo .board_basic_list > li')
            board = soup.select_one('input[name="boardno"]')
            if not rows or not board:
                raise RuntimeError('목록 구조 변경 또는 오류 응답: 기존 파일 보존')
            entries = []
            for row in rows:
                anchor = row.select_one('.subject a[onclick]')
                if anchor is None:
                    continue
                match = re.search(r"submitForm\(\s*this\s*,\s*['\"]view['\"]\s*,\s*(\d+)\s*\)", anchor['onclick'])
                if match:
                    entries.append((row, anchor, match.group(1)))
            signature = tuple(x[2] for x in entries)
            if not signature:
                if page == 1:
                    raise RuntimeError('게시글 ID를 찾지 못했습니다. 기존 파일 보존')
                break
            if signature in seen_pages:
                raise RuntimeError('목록 반복 감지: 페이지 이동 확인 필요. 기존 파일 보존')
            seen_pages.add(signature)
            for row, anchor, bbsno in entries:
                title = anchor.get('title') or anchor.get_text(' ', strip=True)
                if not any(k in title for k in TARGET_KEYWORDS):
                    continue
                notice_id = f"suwon_{board['value']}_{bbsno}"
                if notice_id in notices:
                    continue
                match = re.search(r'\d{4}-\d{2}-\d{2}', row.get_text(' ', strip=True))
                created_at = match.group(0) if match else ''
                detail = detail_info(session, board['value'], bbsno, created_at)
                status = determine_status(title, detail['apply_end'], detail['program_end'])
                notices[notice_id] = {
                    'notice_id': notice_id,
                    'site': '수원대 통합공지',
                    'title': title,
                    'created_at': created_at,
                    'status': status,
                    'department': '수원대학교',
                    'target': '',
                    **detail,
                }
                logging.info('%s [%s] | 신청 %s~%s | 행사 %s~%s', title, status, detail['apply_start'], detail['apply_end'], detail['program_start'], detail['program_end'])
                time.sleep(1)
            next_pages = []
            for link in soup.select('#frontBoardVo a[onclick]'):
                found = re.search(r"submitForm\(\s*this\s*,\s*['\"]list['\"]\s*,\s*(\d+)", link.get('onclick', ''))
                if found:
                    next_pages.append(int(found.group(1)))
            if not any(n > page for n in next_pages):
                break
            time.sleep(1)
    output = sorted(notices.values(), key=lambda x: x['created_at'], reverse=True)
    encoded = json.dumps(output, ensure_ascii=False, indent=2)
    atomic_text(DATA_DIR / 'notices_suwon.json', encoded)
    atomic_text(DATA_DIR / 'notices_suwon.js', 'window.NOTICES_SUWON = ' + encoded + ';\n')
    logging.info('저장 완료: %s건', len(output))


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    parser = argparse.ArgumentParser()
    parser.add_argument('--pages', type=int, default=1, help='최대 수집 페이지 수')
    parser.add_argument('--interval', type=int, default=0, help='반복 대기 초. 0이면 한 번 실행')
    args = parser.parse_args()
    if args.pages < 1 or args.interval < 0:
        parser.error('pages는 1 이상, interval은 0 이상이어야 합니다.')
    while True:
        try:
            crawl(args.pages)
        except Exception:
            logging.exception('수집 실패. 기존 출력 파일을 유지합니다.')
            if not args.interval:
                raise SystemExit(1)
        if not args.interval:
            break
        time.sleep(args.interval)