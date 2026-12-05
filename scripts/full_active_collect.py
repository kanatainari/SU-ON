"""Resume targeted public collection for the existing 113 active local programs."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, time
from html import escape
import json
from pathlib import Path
import sqlite3
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
import requests

import crawler
import crawler_canvas
import crawler_career
from crawler_utils.catalog_sources import CANVAS_SITE, CAREER_SITE, DSML_SITE, NOTICE_SITE
from crawler_utils.ocr_parser import DEFAULT_READER
from crawler_utils.recruitment import current_recruitment
from crawler_utils.validator import source_snapshot
from scripts.local_source_storage import PREVIEW, save_records

OUT=Path("artifacts/full-active")
SNAP=OUT/"baseline.db"
BOARD_ARCHIVE=Path("artifacts/board-posters")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path,data):
    temp=path.with_suffix(path.suffix+".tmp")
    temp.write_text(json.dumps(source_snapshot(data),ensure_ascii=False,indent=2),encoding="utf-8")
    temp.replace(path)


def api_state(row):
    values=dict(row)
    for key in ("apply_start","apply_end","created_date","program_start","program_end"):
        if isinstance(values.get(key),str) and values[key]:
            values[key]=date.fromisoformat(values[key])
    for key in ("apply_start_time","apply_end_time"):
        if isinstance(values.get(key),str) and values[key]:
            values[key]=time.fromisoformat(values[key])
    return current_recruitment(values)[0]


def baseline():
    OUT.mkdir(exist_ok=True)
    if not SNAP.exists():
        with sqlite3.connect(PREVIEW) as live, sqlite3.connect(SNAP) as backup:
            live.backup(backup)
            assert backup.execute("pragma integrity_check").fetchone()[0]=="ok"
    with sqlite3.connect(SNAP) as backup:
        backup.row_factory=sqlite3.Row
        rows=[dict(row) for row in backup.execute("SELECT * FROM programs WHERE site<>?",(DSML_SITE,))]
    assert len(rows)==113
    for row in rows:
        row["evidence"]=json.loads(row["evidence"] or "{}") or {}
    return sorted(rows,key=lambda row:(api_state(row)!="UNKNOWN",row["id"]))


def canvas_listing():
    raw={}
    with requests.Session() as session:
        headers=crawler_canvas.anonymous_headers(session)
        for page in crawler_canvas.public_pages(session,5,headers=headers):
            for row in page:
                if row.get("published") is True and row.get("exposed") is not False:
                    raw[row["course_id"]]=row
    return raw


def career_listing(targets):
    found={}
    with crawler_career.create_session() as session:
        for page in range(1,8):
            try:
                _,cards=crawler_career.fetch_page(session,page)
            except (requests.RequestException, RuntimeError):
                break
            if not cards:break
            for card in cards:
                match=crawler_career.PROGRAM_ID_PATTERN.search(card.get("onclick",""))
                if match and match[2] in targets:found.setdefault(match[2],str(card))
            if len(found)==len(targets):break
    return found


def acquire(row, canvas, cards, *, cached=False):
    parts=urlsplit(row["link"])
    query=parse_qs(parts.query)
    if row["site"]==CANVAS_SITE:
        key=parts.path.rsplit("/",1)[-1]
        if key not in canvas:raise LookupError("COURSE_NOT_PUBLICLY_LISTED")
        if cached:
            data,_=crawler_canvas.parse_course(canvas[key],ocr_enabled=False)
        else:
            with requests.Session() as session:
                headers=crawler_canvas.media_headers(session,crawler_canvas.anonymous_headers(session))
                data,_=crawler_canvas.parse_course(canvas[key],ocr_enabled=True,request_headers=headers)
    elif row["site"]==CAREER_SITE:
        key=query["pgdx"][0]
        card=cards.get(key) or f"""<li onclick="goView('{escape(key)}')"><span class="prod1">{escape(row["title"])}</span></li>"""
        with crawler_career.create_session() as session:
            data=crawler_career.parse_program(session,BeautifulSoup(card,"html.parser").li,ocr_enabled=True)
        data["source_capture"]["list_fields"]["source"]="public_listing" if key in cards else "previous_identity_only"
    else:
        board, notice=query["boardno"][0],query["bbsno"][0]
        with crawler.create_session() as session:
            details=crawler.detail_info(session,board,notice)
            data,_,_,_=crawler.parse_notice(details,f"suwon_{board}_{notice}",row["title"],ocr_enabled=True)
    return {k:v for k,v in data.items() if not k.startswith("_")}


def collect():
    rows=baseline()
    DEFAULT_READER.disk_path=OUT/"ocr.sqlite3"
    DEFAULT_READER.seed_from_evidence(rows)
    archive={r["course_id"]:r for r in read(Path("artifacts/canvas/public.json"))}
    try:
        live=canvas_listing()
    except (requests.RequestException,RuntimeError) as error:
        print("CANVAS LIST FAILED",type(error).__name__,flush=True)
        live={}
    cards=career_listing({parse_qs(urlsplit(r["link"]).query)["pgdx"][0] for r in rows if r["site"]==CAREER_SITE})
    print("LIST",len(live),len(cards),flush=True)

    def task(row):
        id=row["id"]
        receipt=OUT/f"{id}-collection.json"
        if receipt.exists():return
        try:
            data=acquire(row,live,cards)
            if data["link"]!=row["link"]:
                raise ValueError("SOURCE_ID_CHANGED")
            data=source_snapshot(data)
            write(OUT/f"{id}-capture.json",data)
            result=save_records([data])[0]
            result["source_access"]="LIVE"
        except (requests.RequestException,sqlite3.Error,ValueError,RuntimeError,LookupError,KeyError,OSError) as error:
            result={"status":"FAILED","source_access":"FAILED","reason":str(error)[:220]}
            if row["site"]==CANVAS_SITE:
                key=urlsplit(row["link"]).path.rsplit("/",1)[-1]
                if key in archive:
                    result["archive_available"]=True
        result.update(id=id,site=row["site"],title=row["title"])
        write(receipt,result)
        print(id,row["site"],result["status"],result.get("reason",""),flush=True)

    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(task,rows))


if __name__=="__main__":
    collect()
