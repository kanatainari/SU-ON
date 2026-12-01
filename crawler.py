import argparse
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from crawler_support import explicitly_empty, publish_snapshot, run_storage, storage_options
from crawler_utils.attachment_parser import discover_attachments, enrich_attachments, merge_attachment_packet
from crawler_utils.classifier import annotate_notice, skip_detail_for_title
from crawler_utils.ai_parser import enrich_notice
from crawler_utils.deduplicator import original_links
from crawler_utils.date_parser import (
    ScheduleText, board_publication, build_schedule, determine_status, extract_schedule_info,
    extract_schedule_text, html_publication, html_schedule_text,
)
from crawler_utils.info_extractor import Fact, annotate_information, html_facts, public_excerpt
from crawler_utils.source_capture import application_links, structured_html
from crawler_utils.ocr_parser import OCRBatch, discover_posters
from crawler_utils.normalizer import check_legacy_snapshot

TARGET_URL = 'https://www.suwon.ac.kr/index.html?menuno=674'
DATA_DIR = Path(__file__).resolve().parent / 'crawler_data'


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


def detail_info(session, boardno, bbsno):
    params = {'menuno': '674', 'act': 'view', 'boardno': boardno, 'bbsno': bbsno}
    link = 'https://www.suwon.ac.kr/index.html?' + urlencode(params)
    soup = get_soup(session, link)
    content = soup.select_one('#frontBoardVo .board_viewcont')
    if content is None:
        raise RuntimeError(f'상세 본문을 찾지 못했습니다: {link}')
    if not content.get_text(strip=True) and content.find(['img', 'a']) is None:
        raise RuntimeError(f'상세 본문이 비어 있습니다: {link}')
    table_lines, body_lines = html_schedule_text(content)
    text = '\n'.join(table_lines + body_lines)
    fields = [
        *html_publication(soup, 'detail'),
        *extract_schedule_text(table_lines, 'detail_table'),
        *extract_schedule_text(body_lines),
    ]
    facts = list(html_facts(content))
    writer = soup.select_one('#frontBoardVo .board_viewtitle .writer')
    writer = writer.get_text(' ', strip=True) if writer else None
    published = soup.select_one('#frontBoardVo .board_viewtitle .date')
    published = published.get_text(' ', strip=True) if published else None
    if published:
        fields.insert(0, ScheduleText('created_at', published, 'detail_header'))
    if writer:
        facts.append(Fact('department', '작성 부서', writer, 'detail_header', 'site_field'))
    if text and not any(fact.field == 'summary' for fact in facts):
        excerpt = public_excerpt(text)
        facts.append(Fact('summary', '', excerpt[:300] + ('…' if len(excerpt) > 300 else ''),
                          'detail', 'body_excerpt'))
    return {
        'link': link,
        '_classification_text': text,
        '_original_links': original_links(content, link),
        '_schedule_fields': fields,
        '_information_facts': facts,
        '_ocr_images': discover_posters(content, soup.select(
            '#frontBoardVo .board_thumb img, #frontBoardVo .board_thumbnail img, '
            '#frontBoardVo .view_thumb img, #frontBoardVo .view_thumbnail img'
        ), link, source="board"),
        '_attachments': discover_attachments(soup.select_one('#frontBoardVo') or content, link),
        'source_capture': {
            'native_id': str(bbsno), 'board_id': str(boardno), 'body_html': structured_html(content),
            'writer': writer, 'published': published,
            'application_links': application_links(content, link),
            'public_attachments': [tag.get_text(' ', strip=True) for tag in soup.select('#frontBoardVo .board_viewfile a')],
        },
    }


def parse_notice(detail, notice_id, title, list_fields=(), *, ocr_enabled=None, legacy_ai=False):
    detail = dict(detail)
    detail_text = detail.pop('_classification_text')
    links = detail.pop('_original_links', ())
    ocr = OCRBatch(enabled=ocr_enabled, deduplicate=True, track_posters=True)
    ocr.urls(detail.pop('_ocr_images'))
    packet, attachment_dates, attachment_facts = enrich_attachments(
        detail.pop('_attachments'), document_hook=ocr,
    )
    schedule = build_schedule(
        [*list_fields, *detail.pop('_schedule_fields'), *attachment_dates, *ocr.dates], title=title, text=detail_text,
    )
    merge_attachment_packet(schedule, packet)
    ocr.merge(schedule)
    schedule['schedule_note'] = (
        '일정 확인 필요. 원문과 상세 근거는 evidence.schedule 참고'
        if schedule['review_reasons'] else '일정 원문과 세부 근거는 evidence.schedule 참고'
    )
    facts = detail.pop('_information_facts')
    notice = {
        'notice_id': notice_id,
        'site': '수원대 통합공지',
        'title': title,
        **detail,
        **schedule,
    }
    annotate_information(notice, [*facts, *attachment_facts, *ocr.facts])
    ocr.check_qr(notice)
    classification = annotate_notice(notice, detail_text=detail_text)
    if legacy_ai:
        enrich_notice(notice, classification.decision, body=detail_text, facts=[*facts, *attachment_facts, *ocr.facts])
    return notice, detail_text, links, classification


def crawl(max_pages=1, *, collected=None, ocr_enabled=None):
    notices = {}
    seen_pages = set()
    failures = 0
    with create_session() as session:
        for page in range(1, max_pages + 1):
            soup = get_soup(session, TARGET_URL, {'pageIndex': page})
            rows = soup.select('#frontBoardVo .board_basic_list > li')
            listing = soup.select_one('#frontBoardVo')
            board = soup.select_one('input[name="boardno"]')
            if listing is None or not board or not board.get('value', '').isdigit():
                raise RuntimeError('목록 구조 또는 게시판 ID를 확인하지 못했습니다. 기존 파일 보존')
            if not rows or all(explicitly_empty(row) for row in rows):
                if explicitly_empty(listing):
                    break
                raise RuntimeError('정상 빈 목록 표시를 확인하지 못했습니다. 기존 파일 보존')
            entries = []
            for row in rows:
                anchor = row.select_one('.subject a[onclick]')
                if anchor is None:
                    if not explicitly_empty(row):
                        logging.warning('목록 %s페이지: 공지 링크를 해석하지 못했습니다.', page)
                        failures += 1
                    continue
                match = re.search(r"submitForm\(\s*this\s*,\s*['\"]view['\"]\s*,\s*(\d+)\s*\)", anchor['onclick'])
                if match:
                    entries.append((row, anchor, match.group(1)))
                else:
                    logging.warning('목록 %s페이지: 공지 ID를 해석하지 못했습니다.', page)
                    failures += 1
            signature = tuple(x[2] for x in entries)
            if not signature:
                raise RuntimeError('게시글 ID를 찾지 못했습니다. 기존 파일 보존')
            if signature in seen_pages:
                raise RuntimeError('목록 반복 감지: 페이지 이동 확인 필요. 기존 파일 보존')
            seen_pages.add(signature)
            for row, anchor, bbsno in entries:
                title = anchor.get('title') or anchor.get_text(' ', strip=True)
                if not title.strip():
                    logging.warning('공지 %s: 제목을 찾지 못했습니다.', bbsno)
                    failures += 1
                    continue
                if skip_detail_for_title(title):
                    logging.info('정규 학사·시설 안내 제외: %s', title)
                    continue
                notice_id = f"suwon_{board['value']}_{bbsno}"
                if notice_id in notices:
                    continue
                list_fields = board_publication(row, anchor, '.date')
                try:
                    observed_at = datetime.now(timezone.utc) if collected is not None else None
                    detail = detail_info(session, board['value'], bbsno)
                except (requests.RequestException, RuntimeError, ValueError) as error:
                    logging.warning('공지 %s 수집 실패: %s', notice_id, error)
                    failures += 1
                    continue
                notice, detail_text, links, classification = parse_notice(
                    detail, notice_id, title, list_fields, ocr_enabled=ocr_enabled, legacy_ai=collected is None,
                )
                if classification.decision == 'EXCLUDE':
                    if collected is not None:
                        collected(notice, detail_text, links)
                    logging.info('공지 제외 %s: %s', notice_id, ', '.join(classification.reasons))
                else:
                    notices[notice_id] = notice
                    if collected is not None:
                        collected({**notice, 'last_crawled_at': observed_at}, detail_text, links)
                logging.info('%s [%s] | 신청 %s~%s | 행사 %s~%s', title, notice['status'], notice['apply_start'], notice['apply_end'], notice['program_start'], notice['program_end'])
                time.sleep(1)
            next_pages = []
            for link in soup.select('#frontBoardVo a[onclick]'):
                found = re.search(r"submitForm\(\s*this\s*,\s*['\"]list['\"]\s*,\s*(\d+)", link.get('onclick', ''))
                if found:
                    next_pages.append(int(found.group(1)))
            if not any(n > page for n in next_pages):
                if collected is not None:
                    logging.info('다음 페이지 링크 없음: 게시판에서 확인 가능한 범위까지 탐색했습니다.')
                break
            if page == max_pages:
                logging.warning('페이지 제한으로 이후 게시일·모집 여부를 확인하지 못했습니다.')
                break
            time.sleep(1)
    if failures:
        raise RuntimeError(f'일부 공지 수집 실패: {failures}건 (수집 성공 {len(notices)}건). 기존 파일 보존')
    if collected is not None:
        return
    output = sorted(notices.values(), key=lambda x: x['created_at'], reverse=True)
    check_legacy_snapshot(output)
    publish_snapshot(DATA_DIR / 'notices_suwon.json', DATA_DIR / 'notices_suwon.js',
                     'window.NOTICES_SUWON', output)
    logging.info('저장 완료: %s건', len(output))


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    parser = argparse.ArgumentParser()
    storage_options(parser)
    parser.add_argument('--pages', type=int, default=1, help='최대 수집 페이지 수')
    parser.add_argument('--interval', type=int, default=0, help='반복 대기 초. 0이면 한 번 실행')
    args = parser.parse_args()
    if args.pages < 1 or args.interval < 0:
        parser.error('pages는 1 이상, interval은 0 이상이어야 합니다.')
    if args.storage_dry_run or args.execute_storage or args.storage_details:
        if args.interval:
            parser.error('storage mode runs once')
        raise SystemExit(run_storage(lambda collect: crawl(args.pages, collected=collect), args.execute_storage,
                                     details=args.storage_details))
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
