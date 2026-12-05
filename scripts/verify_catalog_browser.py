"""Exercise the actual frontend and API with disposable local catalog and user data."""

from contextlib import closing
import argparse
from datetime import date, time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
from pathlib import Path
from shutil import copyfile
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
import uvicorn
import jwt
from sqlalchemy import event

from backend.programs_api import DATES, DETAIL_TIMES, programs
from scripts.migrate_programs import load_records, prepare_rows


ROOT = Path(__file__).resolve().parents[1]


def get(url, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    with urlopen(Request(url, headers=headers), timeout=2) as response:
        return json.load(response)


def login(base, **payload):
    request = Request(f"{base}/auth/login", json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, help="public read-only audit projection")
    args = parser.parse_args()
    with closing(socket.socket()) as listener, TemporaryDirectory(prefix="suon-catalog-test-") as directory:
        listener.bind(("127.0.0.1", 0))
        api_port = listener.getsockname()[1]
        folder = Path(directory)
        os.environ["DATABASE_URL"] = f"sqlite:///{(folder / 'users.db').as_posix()}"
        os.environ["SUON_JWT_SECRET"] = secrets.token_hex(32)
        from backend import main as backend

        backend.engine.dispose()

        @event.listens_for(backend.engine, "connect")
        def attach(connection, _record):
            connection.execute("ATTACH DATABASE ? AS public", (str(folder / "catalog.db"),))

        fixture = json.loads(args.fixture.read_text(encoding="utf-8")) if args.fixture else {}
        legacy = fixture.get("id") or prepare_rows(list(load_records()))[0][0]["id"]
        item = dict(id=legacy, title="Stage Twelve Browser Fixture", site="Fixture",
                    link="https://example.org", recruitment_status="UNKNOWN", activity_status="UNKNOWN",
                    category="MENTORING", categories=["MENTORING"], evidence={}, review_reasons=[])
        item.update({key: value for key, value in fixture.items() if key in programs.c})
        for key in DATES | set(DETAIL_TIMES):
            if item.get(key):
                item[key] = (date if key in DATES else time).fromisoformat(item[key])
        for key in ("requirements", "preferred_qualifications", "benefits"):
            if key in item:
                item[key] = [{"text": value} for value in item[key]]
        if "attachments" in item:
            item["attachments"] = [{**attachment, "download_method": "GET"} for attachment in item["attachments"]]
        with backend.engine.begin() as db:
            programs.create(db)
            db.execute(programs.insert().values(**item))
        with backend.SessionLocal.begin() as db:
            user = backend.User(student_id="9999999999", password="이전 비밀번호")
            blank_user = backend.User(student_id="9999999998")
            db.add_all([user, blank_user])
            db.flush()
            db.add(backend.UserProgramState(user_id=user.id, program_id=legacy,
                                           liked=True, applied=True, starred=True, completed=True))
            db.add(backend.ProgramRecord(user_id=user.id, program_id=legacy, note="isolated note"))
            legacy_user_id = user.id

        assets = folder / "frontend"
        assets.mkdir()
        for name in ("index.html", "data.js", "app.js", "auth.js", "mypage.js", "styles.css", "mypage.css"):
            copyfile(ROOT / name, assets / name)
        for name in ("app.js", "mypage.js"):
            asset = assets / name
            asset.write_text(asset.read_text(encoding="utf-8").replace(
                "http://localhost:8000", f"http://127.0.0.1:{api_port}",
            ), encoding="utf-8")
        html_path = assets / "index.html"
        html_path.write_text(html_path.read_text(encoding="utf-8").replace("</body>", """
<script>
let loginSubmitted=false;
const verify=setInterval(()=>{
  if(!sessionStorage.getItem('suon_token')){
    const button=document.querySelector('#login-button');
    if(button && !loginSubmitted){
      button.click();
      const form=document.querySelector('#login-form');
      if(!form) return;
      form.elements.student_id.value='9999999997';
      form.elements.name.value='Browser Fixture';
      form.elements.password.value='새 비밀번호';
      form.requestSubmit();
      loginSubmitted=true;
    }
    return;
  }
  document.body.dataset.loginVerified='true';
  const trigger=document.querySelector('[data-action=detail]');
  if(trigger && !document.getElementById('detail-dialog').open) trigger.click();
  const image=document.querySelector('.program-poster img');
  if(image?.complete && image.naturalWidth>0) document.body.dataset.posterVerified='true';
  const detail=document.querySelector('#detail-dialog .modal-content');
  if(detail && getComputedStyle(detail).overflowY==='auto') document.body.dataset.detailScrollable='true';
},100);
</script></body>"""), encoding="utf-8")
        static = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=assets))
        Thread(target=static.serve_forever, daemon=True).start()
        api = uvicorn.Server(uvicorn.Config(backend.app, log_level="warning"))
        api_thread = Thread(target=api.run, kwargs={"sockets": [listener]})
        api_thread.start()
        try:
            end = monotonic() + 10
            while not api.started and api_thread.is_alive() and monotonic() < end:
                sleep(0.1)
            if not api.started:
                raise RuntimeError("Local fixture API did not start")
            base = f"http://127.0.0.1:{api_port}/api/v1"
            legacy_id = "9999999999"
            assert login(base, student_id=legacy_id)[0] == 422
            assert login(base, student_id=legacy_id, password="wrong")[0] == 401
            assert login(base, student_id="9999999998", password="unverified claim")[0] == 401
            too_long = "x" * 201
            code, error = login(base, student_id=legacy_id, password=too_long)
            assert code == 422 and too_long not in str(error)
            code, legacy_auth = login(base, student_id=legacy_id, password="이전 비밀번호")
            assert code == 200 and legacy_auth["user"]["id"] == legacy_user_id
            token = legacy_auth["access_token"]
            assert login(base, student_id=legacy_id, password="이전 비밀번호")[0] == 200
            new_id = "9999999997"
            assert login(base, student_id=new_id)[0] == 422
            assert login(base, student_id=new_id, password="새 비밀번호")[0] == 200
            assert login(base, student_id=new_id, password="wrong")[0] == 401
            with backend.SessionLocal() as db:
                for student_id in (legacy_id, new_id):
                    assert db.query(backend.User).filter_by(
                        student_id=student_id).one().password.startswith("$argon2id$")
            from scripts import reset_user_password

            with (patch.object(sys, "argv", ["reset_user_password", "9999999998", "--apply"]),
                  patch.object(reset_user_password, "getpass", side_effect=["reset password"] * 2)):
                reset_user_password.main()
            assert login(base, student_id="9999999998", password="reset password")[0] == 200
            assert get(f"{base}/users/me", token)["id"] == legacy_user_id
            claims = jwt.decode(token, backend.SECRET_KEY, algorithms=[backend.ALGORITHM])
            old_token = jwt.encode(claims, secrets.token_bytes(32), algorithm=backend.ALGORITHM)
            try:
                get(f"{base}/users/me", old_token)
            except HTTPError as error:
                assert error.code == 401
            else:
                raise AssertionError("Token signed with a different key was accepted")

            row = get(f"{base}/programs/{legacy}")
            assert row["id"] == legacy
            if not fixture:
                assert row["apply_end"] is None
            states = get(f"{base}/me/programs/states", token)
            assert all(states[key] == [legacy] for key in ("liked", "applied", "stars", "completed"))
            assert get(f"{base}/me/records/{legacy}", token)["note"] == "isolated note"
            edge = Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe")
            result = subprocess.run(
                [str(edge), "--headless", "--disable-gpu", "--disable-background-networking",
                 f"--user-data-dir={folder / 'edge'}", "--virtual-time-budget=8000", "--dump-dom",
                 f"http://127.0.0.1:{static.server_port}/#home"],
                capture_output=True, timeout=35, check=True,
            )
            html = result.stdout.decode("utf-8", errors="replace")
            assert 'data-login-verified="true"' in html, "Browser could not sign in with a password"
            assert item["title"] in html and "미확인" in html and "program-detail-grid" in html, "Catalog did not render"
            if fixture:
                assert "참가 비용" in html and "참가 혜택" in html, "Detail fields did not render"
                rendered = BeautifulSoup(html, "html.parser")
                image = rendered.select_one(".program-poster img")
                expected = urlsplit(fixture["poster_url"])
                actual = urlsplit(image["src"]) if image else urlsplit("")
                assert (actual.scheme, actual.hostname, actual.path) == (
                    expected.scheme, expected.hostname, expected.path), "Poster source did not render"
                assert "2027.01.14" in html and "모집 인원</dt><dd>미확인" in html
                assert rendered.body.get("data-detail-scrollable") == "true"
                link = next((link for link in rendered.select(".program-detail-grid a[href]")
                             if "신청 페이지" in link.get_text()), None)
                assert link and urlsplit(link["href"]).hostname != urlsplit(fixture["link"]).hostname
                print(f"Actual notice detail rendered; browser image decoded={'data-poster-verified=' in html}")
            print("Local Edge login, API registration and credential migration, JWT, catalog, and user records passed")
        finally:
            api.should_exit = True
            api_thread.join(timeout=10)
            static.shutdown()
            static.server_close()
            backend.engine.dispose()


if __name__ == "__main__":
    main()
