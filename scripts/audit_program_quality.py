"""Bounded read-only comparison of public notice HTML with the catalog."""

import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from bs4 import BeautifulSoup
from sqlalchemy import text

import crawler
import crawler_career
import crawler_dsml
from crawler_utils.attachment_parser import discover_attachments
from crawler_utils.classifier import classify_notice
from crawler_utils.date_parser import html_publication, html_schedule_text, extract_schedule_text, build_schedule, ScheduleText
from crawler_utils.info_extractor import Fact, annotate_information, html_facts, public_excerpt
from crawler_utils.ocr_parser import OCRBatch, discover_images
from crawler_utils.storage import capture, decide, engine_from_env, reflect_programs
from crawler_utils.validator import source_snapshot


FIELDS = ("created_date", "apply_start", "apply_end", "program_start", "program_end", "target",
          "capacity", "cost", "benefits", "application_method", "application_url", "poster_url")


def evaluate(site, rows, *, fixture=None, ocr=False):
    module, selector, host = {
        "suwon": (crawler, "#frontBoardVo .board_viewcont", "www.suwon.ac.kr"),
        "dsml": (crawler_dsml, "#frontBoardVo .table_wrap.view td.content", "dsml.suwon.ac.kr"),
        "career": (crawler_career, "#Info, .program_view, .viewcontent2", "career.suwon.ac.kr"),
    }[site]
    with module.create_session() as session:
        if site == "career":
            _, cards = module.fetch_page(session, 1)
            rows = []
            for card in cards[:5]:
                match = module.PROGRAM_ID_PATTERN.search(card.get("onclick", ""))
                if match:
                    token = match[2]
                    rows.append({"notice_id": f"career_{token}", "title": module.get_text(card, ".prod1"),
                                 "link": f"{module.BASE_DOMAIN}/community/Program/programView.aspx?"
                                         + urlencode({"pgdx": token}),
                                 "site": site, "card": card})
        for row in rows:
            url = row["link"]
            if urlsplit(url).hostname != host:
                print(json.dumps({"site": site, "title": row["title"], "error": "UNEXPECTED_NOTICE_HOST"}, ensure_ascii=False))
                continue
            try:
                response = session.get(url, timeout=(5, 15), allow_redirects=False)
                if response.status_code != 200:
                    raise RuntimeError(f"HTTP_{response.status_code}")
                soup = BeautifulSoup(response.content.decode("utf-8", errors="replace"), "html.parser")
                roots = soup.select(selector)
                if not roots:
                    raise RuntimeError("DETAIL_STRUCTURE_UNAVAILABLE")
                dates = list(html_publication(soup, "detail"))
                card = row.get("card")
                if card:
                    dates.extend(ScheduleText(kind, value, "list_field") for kind, suffix in
                                 (("apply", "_DateTime_txt"), ("program", "_eduArea"))
                                 if (value := module.get_text(card, f"[id$='{suffix}']")))
                facts, lines = [], []
                for root in roots:
                    table, body = html_schedule_text(root)
                    lines.extend(table + body)
                    dates.extend(extract_schedule_text(table + body))
                    facts.extend(html_facts(root))
                title = row["title"]
                body = "\n".join(lines)
                if body and not any(fact.field == "summary" for fact in facts):
                    excerpt = public_excerpt(" ".join(body.split()))
                    facts.append(Fact("summary", "", excerpt[:300] + ("…" if len(excerpt) > 300 else ""),
                                      "detail", "body_excerpt"))
                batch = OCRBatch(enabled=ocr)
                if ocr:
                    batch.urls(discover_images(roots[0], url))
                record = {"notice_id": row["notice_id"], "title": title, "site": row["site"], "link": url,
                          **build_schedule(dates, title=title, text=body)}
                annotate_information(record, facts)
                listing = classify_notice(record, detail_text=body)
                extracted = {key: record.get("created_at" if key == "created_date" else key) for key in FIELDS}
                attachments = discover_attachments(soup.select_one("#frontBoardVo, #form1") or soup, url)
                output = {"site": site, "title": title, "decision": listing.decision,
                          "reasons": listing.reasons, "dates": {k: extracted[k] for k in FIELDS[:5]},
                          "capacity": extracted["capacity"], "target": extracted["target"], "cost": extracted["cost"],
                          "benefits": len(extracted["benefits"] or []), "method": bool(extracted["application_method"]),
                          "application_link": bool(extracted["application_url"]), "poster": bool(extracted["poster_url"]),
                          "inline_images": sum(len(root.select("img[src]")) for root in roots),
                          "attachments": len(attachments), "date_reviews": record.get("schedule_errors", {}),
                          "source_counts": dict(Counter(item.field for item in facts))}
                if ocr:
                    output["ocr_images"] = [{k: item.get(k) for k in ("status", "error")} for item in batch.images]
                if "id" in row:
                    output["db_differences"] = [key for key in FIELDS if source_snapshot(row[key]) != (extracted[key] or None)]
                    plan = decide(capture(record, body), row, [])
                    quality = (plan.get("values", {}).get("evidence") or {}).get("storage", {})
                    output["corrections"] = {key: value for key, value in quality.get("field_updates", {}).items()
                                             if value["reason"] == "VERIFIED_CONTEXT_CORRECTION"}
                    output["projected"] = {key: plan["values"].get(key) for key in FIELDS
                                           if key in plan.get("fields", [])}
                    if fixture:
                        from backend.programs_api import DETAIL_FIELDS, PUBLIC_FIELDS, public_detail

                        current = {**row, **plan.get("values", {})}
                        selected = {key: current.get(key) for key in (*DETAIL_FIELDS, *PUBLIC_FIELDS)}
                        selected["notice_kind"] = "REVIEW"
                        visible = public_detail(selected)
                        for key in ("schedule_details", "attachments"):
                            visible[key] = [item.model_dump() for item in visible[key]]
                        fixture.write_text(json.dumps(source_snapshot(visible), ensure_ascii=False), encoding="utf-8")
                print(json.dumps(source_snapshot(output), ensure_ascii=False))
            except Exception as error:
                code = str(error) if type(error) is RuntimeError else type(error).__name__
                print(json.dumps({"site": site, "title": row["title"], "error": code}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--focus", help="one stored board notice ID")
    parser.add_argument("--fixture", type=Path, help="local file for the selected public browser fixture")
    parser.add_argument("--ocr", action="store_true", help="also verify local OCR for the focused image")
    args = parser.parse_args()
    if (args.fixture or args.ocr) and not args.focus:
        parser.error("--fixture and --ocr require --focus")
    engine = engine_from_env()
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            reflect_programs(connection)
            if args.focus:
                record = connection.execute(text("SELECT * FROM public.programs WHERE notice_id=:notice_id"),
                                            {"notice_id": args.focus}).mappings().one_or_none()
                if record is None or args.focus.split("_", 1)[0] not in {"suwon", "dsml"}:
                    parser.error("A stored board notice is required")
                samples = {args.focus.split("_", 1)[0]: [dict(record)]}
            else:
                samples = {site: [dict(row) for row in connection.execute(text("""
                    SELECT * FROM public.programs WHERE notice_id LIKE :pattern
                    ORDER BY created_date DESC NULLS LAST, id DESC LIMIT 5
                """), {"pattern": f"{site}\\_%"}).mappings()] for site in ("suwon", "dsml")}
    finally:
        engine.dispose()
    if args.focus:
        site, rows = next(iter(samples.items()))
        evaluate(site, rows, fixture=args.fixture, ocr=args.ocr)
    else:
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda pair: evaluate(*pair), [*samples.items(), ("career", [])]))


if __name__ == "__main__":
    main()
