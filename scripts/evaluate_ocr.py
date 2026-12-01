"""Offline OCR inventory and opt-in, bounded public sample evaluation."""

import argparse
from collections import Counter
from datetime import date, datetime, time
import json

from crawler_utils.classifier import classify_notice
from crawler_utils.date_parser import SEOUL, ScheduleText, build_schedule, extract_schedule_text, html_publication, html_schedule_text
from crawler_utils.info_extractor import annotate_information, html_facts, stored_facts
from crawler_utils.ocr_parser import ImageCandidate, OCRBatch
from scripts.evaluate_dates import stored_rows
from scripts.evaluate_information import evaluate


FIELDS = ("apply_start", "apply_end", "apply_end_time", "program_start", "program_end", "target",
          "grade_requirement", "department_requirement", "requirements", "capacity", "location",
          "application_method", "application_url", "cost", "benefits")


def inventory(as_of):
    records = list(evaluate(as_of))
    flagged = [row for _, row, *_ in records if row.get("poster_url")]
    return {
        "stored_notices": len(records), "stored_poster_urls": len(flagged),
        "unverified_ocr_candidates": len(flagged), "unique_candidate_urls": len({row["poster_url"] for row in flagged}),
        "analyzed": 0, "parsed": 0, "failed": 0, "qr_decoded": 0,
        "additional_fields": dict.fromkeys(FIELDS, 0),
        "collection_decisions": dict(Counter(current for *_, current in records)),
        "ocr_review_changes": 0,
    }


def stored_dates(source, row):
    for key in ("created_at", "apply_start", "apply_end", "program_start", "program_end"):
        value = row.get(key)
        if not value or key == "created_at" and source == "career":
            continue
        if key == "created_at":
            yield ScheduleText(key, value, "stored_board_listing")
        elif key.startswith("apply"):
            yield ScheduleText(key, value, "stored_dates")
    if row.get("program_start") and row.get("program_end"):
        yield ScheduleText("program", f"{row['program_start']} ~ {row['program_end']}", "stored_dates")


def summarize(row, baseline, schedule, ocr, facts, as_of):
    ocr.merge(schedule)
    result = {**row, **schedule}
    annotate_information(result, [*facts, *ocr.facts])
    ocr.check_qr(result)
    analysis = classify_notice(result, as_of=as_of)
    summary = {
        "notice_id": row["notice_id"], "decision": analysis.decision,
        "additional_fields": [field for field in FIELDS if not baseline.get(field) and result.get(field)],
        "date_conflicts": sorted(result["evidence"]["schedule"]["conflicts"]),
        "information_conflicts": sorted(result["evidence"]["information"]["conflicts"]),
        "review_reasons": result["review_reasons"],
        "images": [{
            "status": item["status"], "error": item.get("error"), "http_status": item.get("http_status"),
            "location": item.get("location"), "seconds": item.get("seconds"), "steps": item.get("steps"),
            "qr": item.get("qr", {}).get("status"),
            "qr_types": [candidate["kind"] for candidate in item.get("qr", {}).get("candidates", [])],
        } for item in ocr.images],
        "ocr_candidate_fields": sorted({fact.field for fact in ocr.facts}),
        "ocr_date_kinds": sorted({field.kind for field in ocr.dates}),
    }
    return summary


def public_html_context(site, row):
    import requests
    from bs4 import BeautifulSoup

    selector = {
        "suwon": "#frontBoardVo .board_viewcont",
        "dsml": "#frontBoardVo .table_wrap.view td.content",
        "career": "#Info, .viewcontent2",
    }[site]
    try:
        response = requests.get(row["link"], timeout=(5, 10), allow_redirects=False)
    except requests.RequestException:
        return [], [], "PUBLIC_DETAIL_REQUEST_FAILED"
    if response.status_code != 200:
        return [], [], f"DETAIL_HTTP_{response.status_code}"
    response.encoding = "utf-8"
    soup = BeautifulSoup(response.text, "html.parser")
    roots = soup.select(selector)
    if not roots:
        return [], [], "PUBLIC_DETAIL_STRUCTURE_CHANGED"
    dates = list(html_publication(soup, "detail"))
    if site == "career":
        dates.extend(ScheduleText("apply", node.get_text(" ", strip=True), "detail_application_field")
                     for node in soup.select("#rsDate"))
    facts = []
    for root in roots:
        table, lines = html_schedule_text(root)
        dates.extend(extract_schedule_text(table + lines, "detail"))
        facts.extend(html_facts(root))
    return dates, facts, None


def live_posters(as_of, per_site):
    seen = Counter()
    urls = set()
    now = datetime.combine(as_of, time(12), SEOUL)
    for site, row, _, _, stored_decision in evaluate(as_of):
        url = row.get("poster_url")
        if not url or url in urls or seen[site] >= per_site:
            continue
        seen[site] += 1
        urls.add(url)
        ocr = OCRBatch(enabled=True)
        ocr.urls([ImageCandidate(url, "stored_poster_url_unverified")])
        html_dates, html_facts_, error = public_html_context(site, row)
        if error:
            dates = list(stored_dates(site, row))
            facts = list(stored_facts(row))
        else:
            dates, facts = html_dates, html_facts_
            if not any(item.kind == "created_at" for item in dates):
                dates.extend(item for item in stored_dates(site, row) if item.kind == "created_at")
        baseline = {**row, **build_schedule(dates, title=row["title"], now=now)}
        annotate_information(baseline, facts)
        baseline_decision = classify_notice(baseline, as_of=as_of).decision
        schedule = build_schedule([*dates, *ocr.dates], title=row["title"], now=now)
        result = summarize(row, baseline, schedule, ocr, facts, as_of)
        yield {"site": site, "baseline_source": "stored" if error else "public_html",
               "html_error": error, "baseline_decision": baseline_decision,
               "stored_decision": stored_decision, **result}


def live_document(as_of):
    import requests
    from bs4 import BeautifulSoup
    from crawler_utils.attachment_parser import discover_attachments, enrich_attachments, merge_attachment_packet

    row = next(row for _, row in stored_rows() if row["notice_id"] == "suwon_667_88529")
    url = row["link"]
    try:
        response = requests.get(url, timeout=(5, 10), allow_redirects=False)
    except requests.RequestException:
        return {"notice_id": row["notice_id"], "error": "PUBLIC_DETAIL_REQUEST_FAILED"}
    if response.status_code != 200:
        return {"notice_id": row["notice_id"], "error": f"HTTP_{response.status_code}"}
    response.encoding = "utf-8"
    soup = BeautifulSoup(response.text, "html.parser")
    form = soup.select_one("#frontBoardVo")
    content = soup.select_one("#frontBoardVo .board_viewcont")
    if not form or not content:
        return {"notice_id": row["notice_id"], "error": "PUBLIC_DETAIL_STRUCTURE_CHANGED"}
    attachment = next((item for item in discover_attachments(form, url)
                       if item.filename.lower().endswith(".hwpx")), None)
    if not attachment:
        return {"notice_id": row["notice_id"], "error": "HWPX_SAMPLE_NOT_FOUND"}
    table, lines = html_schedule_text(content)
    html_dates = [*html_publication(soup, "detail"), *extract_schedule_text(table + lines)]
    html_facts_ = list(html_facts(content))
    ocr = OCRBatch(enabled=True)
    packet, doc_dates, doc_facts = enrich_attachments([attachment], document_hook=ocr)
    baseline = build_schedule([*html_dates, *doc_dates], title=row["title"])
    baseline.update(notice_id=row["notice_id"], title=row["title"], site=row["site"], link=url)
    annotate_information(baseline, [*html_facts_, *doc_facts])
    schedule = build_schedule([*html_dates, *doc_dates, *ocr.dates], title=row["title"])
    merge_attachment_packet(schedule, packet)
    result = summarize(row, baseline, schedule, ocr, [*html_facts_, *doc_facts], as_of)
    return {**result, "document": [{key: item.get(key) for key in (
        "filename", "format", "download_method", "http_status", "status", "error", "ocr_locations",
    )} for item in packet["attachments"]]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument("--live-samples", action="store_true")
    parser.add_argument("--per-site", type=int, choices=range(1, 6), default=1)
    parser.add_argument("--document-sample", action="store_true")
    args = parser.parse_args()
    print(json.dumps(inventory(args.as_of), ensure_ascii=False))
    if args.live_samples:
        for row in live_posters(args.as_of, args.per_site):
            print(json.dumps(row, ensure_ascii=False))
    if args.document_sample:
        print(json.dumps(live_document(args.as_of), ensure_ascii=False))


if __name__ == "__main__":
    main()
