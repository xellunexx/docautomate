"""Front-door rule (docautomate/crossorigin.py): a change that a page of another site causes in a signed-in
browser is refused before any page of the program sees it, the gateway's relay included.

Every request here states its own marks (Sec-Fetch-Site, Origin, Referer): all clients are bare()."""
import json
import logging
import shutil
import threading
import uuid
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from conftest import bare, make_user
from docautomate import portal
from docautomate.app import create_app
from docautomate.db import connect
from test_lease_portal import portal as open_portal
from test_lease_portal import seed

OWN = "http://localhost"            # the test client's address: Host is "localhost"
EVIL = "https://evil.example"
REFUSED_TEXT = "Заявката не беше приета"
SAME = {"Sec-Fetch-Site": "same-origin"}
CROSS = {"Sec-Fetch-Site": "cross-site"}
LOGIN = {"username": "test", "password": "parola-123"}


def _rows(app):
    conn = connect(Path(app.config["DATABASE"]))
    try:
        return sorted(tuple(r) for r in conn.execute("SELECT key, value FROM setting"))
    finally:
        conn.close()


def _set_cookies(r, name):
    return [v for v in r.headers.getlist("Set-Cookie") if v.startswith(name + "=")]


@pytest.fixture(scope="module")
def gw(tmp_path_factory, _seed_data_dir):
    """The gateway instance (portal key docautomate), one per module: refused requests change nothing."""
    target = tmp_path_factory.mktemp("gw") / "data"
    shutil.copytree(_seed_data_dir, target)
    app = create_app(data_dir=target, testing=True)
    make_user(app, "test", "Тест Тестов", is_super=True)
    return app


@pytest.fixture(scope="module")
def signed_in(gw):
    c = bare(gw.test_client())
    assert c.post("/login", data=LOGIN, headers=SAME).status_code == 302
    return c


@pytest.fixture(scope="module")
def sm(tmp_path_factory, _seed_data_dir):
    """A Staff Management instance: its role is fixed when it is built, with DOCAUTOMATE_PORTAL_KEY set."""
    target = tmp_path_factory.mktemp("sm") / "data"
    shutil.copytree(_seed_data_dir, target)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")
        mp.setenv("DOCAUTOMATE_SESSION_COOKIE", "stafconsult_session")
        app = create_app(data_dir=target, testing=True)
    make_user(app, "test", "Тест Тестов", is_super=True)
    return app


class Echo(BaseHTTPRequestHandler):
    """Staff Management as the relay sees it: answers with the method, the path and the host header it got."""

    def log_message(self, *a):
        pass

    def _reply(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        data = json.dumps({"method": self.command, "path": self.path,
                           "fwd": self.headers.get_all("X-Docautomate-Host")}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = _reply
    do_POST = _reply


@pytest.fixture
def upstream(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Echo)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    monkeypatch.setenv("STAFCONSULT_URL", f"http://127.0.0.1:{srv.server_address[1]}")
    yield srv
    srv.shutdown()
    srv.server_close()


# ---------------------------------------------------------------------------------------- the rule

REFUSED = {
    "cross-site": CROSS,
    "cross-site with own Origin": {"Sec-Fetch-Site": "cross-site", "Origin": OWN, "Referer": OWN + "/"},
    "same-site": {"Sec-Fetch-Site": "same-site"},
    "unknown value": {"Sec-Fetch-Site": "same-origin-please"},
    "empty Sec-Fetch-Site": {"Sec-Fetch-Site": ""},
    "duplicate joined by the server": {"Sec-Fetch-Site": "same-origin, cross-site"},
    "none + foreign Origin": {"Sec-Fetch-Site": "none", "Origin": EVIL},
    "none + Origin null": {"Sec-Fetch-Site": "none", "Origin": "null"},
    "foreign Origin, no Sec-Fetch-Site": {"Origin": EVIL},
    "Origin with another port": {"Origin": "http://localhost:8080"},
    "Origin with user@host": {"Origin": "http://user@localhost"},
    "unparsable Origin": {"Origin": "http://[::1"},
    "foreign Referer, no Origin": {"Referer": EVIL + "/page.html"},
    "no marks, session cookie": {},
}


@pytest.mark.parametrize("marks", REFUSED.values(), ids=REFUSED.keys())
def test_forged_post_is_refused_and_changes_nothing(gw, signed_in, marks):
    before = _rows(gw)
    r = signed_in.post("/settings/mail", data={"smtp_host": "smtp.evil.example", "mail_extra": "x@evil.example"},
                       headers=marks)
    assert r.status_code == 403
    assert _rows(gw) == before


ACCEPTED = {
    "same-origin": SAME,
    "none + own Origin": {"Sec-Fetch-Site": "none", "Origin": OWN},
    "own Origin, no Sec-Fetch-Site": {"Origin": OWN},
    "own Referer alone": {"Referer": OWN + "/settings/mail"},
}


@pytest.mark.parametrize("marks", ACCEPTED.values(), ids=ACCEPTED.keys())
def test_post_from_the_programs_own_page_is_accepted(gw, signed_in, marks):
    value = uuid.uuid4().hex[:10] + "@example.com"
    r = signed_in.post("/settings/mail", data={"mail_extra": value}, headers=marks)
    assert r.status_code == 302
    assert ("mail_extra", value) in _rows(gw)


def test_a_tool_without_cookies_may_sign_in(gw):
    r = bare(gw.test_client()).post("/login", data=LOGIN)
    assert r.status_code == 302 and _set_cookies(r, "session")


def test_safe_methods_are_never_judged(gw, signed_in):
    assert signed_in.get("/settings/mail", headers=CROSS).status_code == 200
    assert signed_in.head("/settings/mail", headers=CROSS).status_code == 200
    assert signed_in.options("/settings/mail", headers=CROSS).status_code == 200
    assert bare(gw.test_client()).get("/login", headers=CROSS).status_code == 200


def test_the_refusal_is_its_own_page_or_json_and_one_log_line(gw, caplog):
    c = bare(gw.test_client())
    c.set_cookie("probe", "cookie-value-never-logged")
    with caplog.at_level(logging.WARNING, logger="docautomate.crossorigin"):
        r = c.post("/login", data={"username": "test", "password": "body-value-never-logged"},
                   headers={**CROSS, "Origin": EVIL, "Referer": EVIL + "/x.html",
                            "Accept": "text/html,application/xhtml+xml;q=0.9", "User-Agent": "TestBrowser/1"})
    assert r.status_code == 403 and r.mimetype == "text/html"
    page = r.get_data(as_text=True)
    assert REFUSED_TEXT in page
    assert "Само за супер юзър" not in page, "not the super-user page of abort(403)"
    for absent in ("Docautomate", "Стаф", 'href="/"', "<script", "evil.example", "help-data"):
        assert absent not in page, absent
    assert "/static/style.css" in page
    records = [x for x in caplog.records if x.name == "docautomate.crossorigin"]
    assert len(records) == 1 and records[0].levelno == logging.WARNING
    line = records[0].getMessage()
    assert "POST" in line and "/login" in line and "cross-site" in line and "evil.example" in line
    assert "TestBrowser/1" in line and "localhost" in line
    assert "cookie-value-never-logged" not in caplog.text and "body-value-never-logged" not in caplog.text

    r = c.post("/settings/mail", json={"mail_extra": "x@evil.example"}, headers={**CROSS, "Accept": "application/json"})
    assert r.status_code == 403
    body = r.get_json()
    assert body["ok"] is False and REFUSED_TEXT in body["error"] and body["errors"] == {"": body["error"]}


def test_forged_sign_in_and_sign_out_are_refused(gw):
    c = bare(gw.test_client())
    r = c.post("/login", data=LOGIN, headers=CROSS)
    assert r.status_code == 403 and not _set_cookies(r, "session")
    c = bare(gw.test_client())
    assert c.post("/login", data=LOGIN, headers=SAME).status_code == 302
    assert c.post("/logout", headers=CROSS).status_code == 403
    assert c.get("/settings/mail").status_code == 200, "still signed in"
    assert c.post("/logout", headers=SAME).status_code == 302


def test_sign_in_cookie_carries_samesite_lax(gw, sm):
    r = bare(gw.test_client()).post("/login", data=LOGIN, headers=SAME)
    (cookie,) = _set_cookies(r, "session")
    assert "SameSite=Lax" in cookie
    r = bare(sm.test_client()).post("/login", data=LOGIN, headers=SAME)
    (cookie,) = _set_cookies(r, "stafconsult_session")
    assert "SameSite=Lax" in cookie


# ---------------------------------------------------------------------------------------- the relay

def test_gateway_drops_the_browsers_host_header_and_sends_its_own(gw, upstream):
    c = bare(gw.test_client())
    c.set_cookie("portal", "stafconsult", domain="staff.example.org")
    public = {"Host": "staff.example.org", "X-Docautomate-Host": "evil.example"}
    got = c.get("/who", headers=public).get_json()
    assert got["path"] == "/who" and got["fwd"] == ["staff.example.org"]
    got = c.post("/login", data={"username": "u"}, headers={**public, "Origin": "https://staff.example.org"}).get_json()
    assert got["method"] == "POST" and got["fwd"] == ["staff.example.org"]
    # judged at the gateway, before the relay: the browser's copy of the header is no help there
    r = c.post("/login", data={"username": "u"}, headers={**public, "Origin": "https://evil.example"})
    assert r.status_code == 403


def test_staff_management_trusts_the_relayed_host_only_from_this_machine(sm, monkeypatch):
    monkeypatch.delenv("DOCAUTOMATE_PORTAL_KEY", raising=False)
    assert portal.instance_key() == "docautomate", "the role was fixed when the app was built, not now"
    relayed = {"Host": "127.0.0.1:5001", "X-Docautomate-Host": "staff.example.org"}
    here = {"REMOTE_ADDR": "127.0.0.1"}

    def post(headers, environ_base):
        return bare(sm.test_client()).post("/login", data=LOGIN, headers=headers, environ_base=environ_base)

    assert post({**relayed, "Origin": "https://staff.example.org"}, here).status_code == 302
    assert post({**relayed, "Referer": "https://staff.example.org/login"}, here).status_code == 302
    assert post({**relayed, "Origin": EVIL}, here).status_code == 403
    assert post({**relayed, "Origin": "http://127.0.0.1:5001"}, here).status_code == 403, "the relay's address"
    # an empty relayed header counts as none: the Host header decides
    assert post({"Host": "127.0.0.1:5001", "X-Docautomate-Host": "", "Origin": "http://127.0.0.1:5001"},
                here).status_code == 302
    # another computer cannot supply the header
    lan = {"REMOTE_ADDR": "192.168.1.20"}
    assert post({"Host": "10.0.0.5:5001", "X-Docautomate-Host": "staff.example.org",
                 "Origin": "https://staff.example.org"}, lan).status_code == 403
    assert post({"Host": "10.0.0.5:5001", "X-Docautomate-Host": "staff.example.org",
                 "Origin": "http://10.0.0.5:5001"}, lan).status_code == 302


def test_gateway_role_is_fixed_when_it_is_built(gw, monkeypatch):
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")
    r = bare(gw.test_client()).post("/login", data=LOGIN, headers={"X-Docautomate-Host": "staff.example.org",
                                                                  "Origin": "https://staff.example.org"})
    assert r.status_code == 403, "the gateway never takes the host from a header"


# ---------------------------------------------------------------------------------------- employer portal

@pytest.fixture
def leasing_app(tmp_path, monkeypatch, _seed_data_dir):
    target = tmp_path / "data"
    shutil.copytree(_seed_data_dir, target)
    monkeypatch.setenv("DOCAUTOMATE_LEASING", "1")
    return create_app(data_dir=target, testing=True)


def test_employer_portal_keeps_its_own_token_check(leasing_app):
    ns = seed(leasing_app)
    c = bare(open_portal(leasing_app, ns.ta))
    form = {"csrf": c.csrf, "worker": str(ns.ramesh), "start": (date.today() + timedelta(days=7)).isoformat(),
            "duration": "months:3", "work_from": "07:00", "work_to": "15:00"}

    def reservations():
        conn = connect(Path(leasing_app.config["DATABASE"]))
        try:
            return conn.execute("SELECT count(*) FROM a3_reservation").fetchone()[0]
        finally:
            conn.close()

    assert c.post("/naem/rezervacia", data=form, headers={"Origin": EVIL}).status_code == 403
    assert c.post("/naem/rezervacia", data=form, headers={**CROSS, "Origin": "null"}).status_code == 403
    assert c.post("/naem/rezervacia", data={**form, "csrf": "x"}, headers={"Origin": "null"}).status_code == 400
    assert reservations() == 0
    # the portal's pages send no Referer on purpose, so their own posts carry Origin: null
    assert c.post("/naem/rezervacia", data=form, headers={"Origin": "null"}).status_code == 302
    assert reservations() == 1
    # a path under /naem that is not a portal page gets the full rule
    assert c.post("/naem/nyama-takava", data={"csrf": c.csrf}, headers={"Origin": "null"}).status_code == 403


def test_gateway_relays_employer_portal_posts_only_when_the_portal_will_judge_them(gw, upstream, monkeypatch):
    c = bare(gw.test_client())
    c.set_cookie("naem_sid", "employer-sid", path="/naem")
    for marks in ({"Origin": "null"}, {}, SAME, {"Sec-Fetch-Site": "none", "Origin": "null"}):
        got = c.post("/naem/rezervacia", data={"csrf": "t"}, headers=marks).get_json()
        assert got["method"] == "POST" and got["path"] == "/naem/rezervacia", marks
    for marks in ({"Origin": EVIL}, CROSS, {"Sec-Fetch-Site": "same-site", "Origin": "null"}):
        assert c.post("/naem/rezervacia", data={"csrf": "t"}, headers=marks).status_code == 403, marks
    # without a Staff Management instance /naem is no portal here: the full rule
    monkeypatch.delenv("STAFCONSULT_URL")
    assert c.post("/naem/rezervacia", data={"csrf": "t"}, headers={"Origin": "null"}).status_code == 403


# ---------------------------------------------------------------------------------------- program switch

def test_program_switch_changes_only_on_a_post_from_the_program(gw):
    c = bare(gw.test_client())
    r = c.get("/portal/go/synchro")
    assert r.status_code == 302 and r.headers["Location"].endswith("/portal") and not _set_cookies(r, "portal")
    r = c.post("/portal/go/synchro", headers=CROSS)
    assert r.status_code == 403 and not _set_cookies(r, "portal")
    r = c.post("/portal/go/synchro", headers=SAME)
    assert r.status_code == 302 and r.headers["Location"] == "/"
    (cookie,) = _set_cookies(r, "portal")
    assert cookie.startswith("portal=synchro;")
