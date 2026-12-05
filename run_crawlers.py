"""Run selected crawlers in order, or wait for the next Seoul time slot."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta
import logging
from logging.handlers import RotatingFileHandler
import json
import os
from pathlib import Path
import time

import crawler
import crawler_career
from crawler_support import run_storage
from crawler_utils.date_parser import SEOUL
from crawler_utils.ocr_parser import OCRBatch, OCRError

SITE_NAMES = {"suwon": "수원대 통합공지", "career": "취창업지원처", "canvas": "Canvas 비교과 과정"}


class AlreadyRunning(Exception):
    pass


@contextmanager
def execution_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise AlreadyRunning from error
        else:
            import fcntl

            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise AlreadyRunning from error
        yield


def next_slot(now):
    local = now.astimezone(SEOUL)
    return local.replace(hour=local.hour // 6 * 6, minute=0, second=0, microsecond=0) + timedelta(hours=6)


def run_once(pages, *, execute=False, details=False, ocr=None, automation=None, canvas=False,
             local_catalog=False, sources=("suwon", "career")):
    batch = OCRBatch(enabled=ocr)
    if batch.enabled:
        try:
            batch.available()
        except OCRError as error:
            logging.error("OCR preflight failed: %s", error)
            return 1
    logging.info("ocr_enabled=%s", batch.enabled)
    calls = (
        ("suwon", lambda collect: crawler.crawl(pages, collected=collect, ocr_enabled=ocr)),
        ("career", lambda collect: crawler_career.crawl(max_pages=pages, collected=collect, ocr_enabled=ocr)),
    )
    if canvas:
        import crawler_canvas
        calls += (("canvas", lambda collect: crawler_canvas.crawl(pages,collected=collect,ocr_enabled=ocr)),)
    calls = tuple((site, collect) for site, collect in calls if site in sources or site == "canvas")
    failed = False
    for site, collect in calls:
        logging.info("site=%s mode=%s page_limit=%s", site, "execute" if execute else "dry-run", pages)
        try:
            if local_catalog:
                from scripts.local_source_storage import save_records

                records = []
                collect(lambda record, _body, _links: records.append(record))
                for report in save_records(records):
                    logging.info("site=%s local=%s", site, report)
                continue
            options = {"details":details, "source_details":True}
            if automation:
                options["automation"] = automation
            result = run_storage(collect, execute, **options)
        except Exception as error:
            logging.error("site=%s error=%s", site, type(error).__name__)
            result = 1
        logging.info("site=%s result=%d", site, result)
        failed |= bool(result)
    if execute:
        from crawler_utils.storage import engine_from_env, reconcile_recruitment_states

        engine = None
        try:
            engine = engine_from_env()
            sites = tuple(SITE_NAMES[site] for site, _ in calls)
            logging.info("recruitment_states_refreshed=%d", reconcile_recruitment_states(engine, sites=sites))
        except Exception as error:
            logging.error("Recruitment state refresh failed (%s)", type(error).__name__)
            failed = True
        finally:
            if engine is not None:
                engine.dispose()
    return int(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=int, default=20, help="maximum list pages per site")
    parser.add_argument("--execute-storage", action="store_true")
    parser.add_argument("--details", action="store_true")
    parser.add_argument("--ocr", action="store_true", default=None, help="enable local Tesseract OCR")
    parser.add_argument("--schedule", action="store_true", help="wait for the Seoul 00/06/12/18 time slots")
    parser.add_argument("--source", choices=("suwon", "career"), action="append",
                        help="run only the selected source; repeat to select both")
    parser.add_argument("--incremental-ai", action="store_true", help="analyze only eligible new or changed notices")
    parser.add_argument("--ai-pricing-profile", type=Path, help="reviewed account pricing JSON")
    parser.add_argument("--daily-ai-credits", default=os.environ.get("SUON_AI_DAILY_CREDITS","50"))
    parser.add_argument("--canvas-public", action="store_true", help="include the anonymous public Canvas catalog")
    parser.add_argument("--canvas-authorized", action="store_true", help="confirm permission for Canvas operational collection")
    parser.add_argument("--local-catalog", action="store_true", help="write captures to the local preview only")
    args = parser.parse_args()
    if args.pages < 1:
        parser.error("--pages must be positive")
    if args.canvas_public and args.execute_storage and not args.canvas_authorized:
        parser.error("Canvas production storage requires --canvas-authorized")
    if args.local_catalog and (args.schedule or args.execute_storage or args.incremental_ai):
        parser.error("Local capture storage is a one-off run with no paid AI")
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".cache") / "suon"
    local.mkdir(parents=True,exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(),RotatingFileHandler(
                            local / "crawler.log",maxBytes=2_000_000,backupCount=4,encoding="utf-8")])
    automation = None
    if args.incremental_ai and not args.execute_storage:
        parser.error("--incremental-ai requires --execute-storage")
    try:
        with execution_lock(local / "crawler.lock"):
            from crawler_utils.ocr_parser import DEFAULT_READER
            DEFAULT_READER.disk_path = local / "poster-ocr.sqlite3"
            if args.incremental_ai:
                from crawler_utils.ai_parser import AIError
                from crawler_utils.auto_update import configured_auto_update
                from crawler_utils.storage import StorageError
                profile = {}
                if args.ai_pricing_profile:
                    try:
                        profile = json.loads(args.ai_pricing_profile.read_text(encoding="utf-8"))
                        if not isinstance(profile,dict):
                            raise ValueError
                    except (OSError, ValueError):
                        logging.warning("AI pricing profile unavailable; eligible notices stay pending")
                try:
                    automation = configured_auto_update(profile, daily_limit=args.daily_ai_credits)
                except (AIError, StorageError, OSError, ValueError, TypeError, AttributeError):
                    logging.warning("AI account configuration unavailable; rule-based collection continues")
                args.ocr = True
            sources = args.source or ("suwon", "career")
            if not args.schedule:
                return run_once(args.pages, execute=args.execute_storage, details=args.details, ocr=args.ocr,
                                automation=automation, canvas=args.canvas_public, local_catalog=args.local_catalog,
                                sources=sources)
            while True:
                upcoming = next_slot(datetime.now(SEOUL))
                logging.info("next_run=%s", upcoming.isoformat())
                while (remaining := (upcoming - datetime.now(SEOUL)).total_seconds()) > 0:
                    time.sleep(min(remaining, 60))
                run_once(args.pages, execute=args.execute_storage, details=args.details, ocr=args.ocr,
                         automation=automation, canvas=args.canvas_public, sources=sources)
    except AlreadyRunning:
        logging.warning("Another integrated crawl is running")
        return 1
    except OSError as error:
        logging.error("Cannot open crawler lock (%s)", type(error).__name__)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
