"""One web address for Docautomate and Synchro: the chooser, the remembered choice and the pass-through to Synchro."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

TUNNEL = {"Cf-Connecting-Ip": "203.0.113.7", "Cf-Ray": "abc"}


class FakeSynchro(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, status, body, extra=()):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/api/auth/state"):
            return self._send(200, {"ok": True})
        if self.path.startswith("/api/missing"):
            return self._send(404, {"error": "Няма такъв адрес"})
        if self.path.startswith("/api/cut"):  # promises 100 bytes, sends 2, hangs up
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.end_headers()
            self.wfile.write(b"{}")
            self.wfile.flush()
            self.connection.shutdown(2)
            return
        if self.path.startswith("/api/who"):
            return self._send(200, {k: self.headers.get(k) for k in ("Cookie", "Authorization", "Cf-Connecting-Ip",
                                                                        "X-Forwarded-Proto", "X-Forwarded-For")})
        if self.path.startswith("/api/file"):
            data = b"<script>alert(1)</script>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Disposition", "inline; filename*=UTF-8''x.html")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path.startswith("/api/hop"):
            return self._send(200, {"x_hop": self.headers.get("X-Hop"), "enc": self.headers.get("Content-Encoding")},
                              [("Connection", "X-Up"), ("X-Up", "1"), ("Content-Encoding", "identity")])
        self._send(200, {"path": self.path, "cookie": self.headers.get("Cookie"), "cf": self.headers.get("Cf-Connecting-Ip")})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        self._send(200, {"got": body}, [("Set-Cookie", "erp_sid=abc; Path=/; HttpOnly"), ("Set-Cookie", "other=1; Path=/")])


@pytest.fixture
def synchro(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeSynchro)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("SYNCHRO_URL", f"http://127.0.0.1:{srv.server_address[1]}")
    yield srv
    srv.shutdown()


def test_internet_start_page_asks_where_to_go(app, synchro, monkeypatch):
    monkeypatch.setenv("DOCAUTOMATE_TRUST_CF", "1")  # battery 3 AUTH-3: the tunnel in front is declared; a gateway
    # believes the Cloudflare marks only then
    c = app.test_client()
    r = c.get("/", headers=TUNNEL)
    assert r.status_code == 302 and r.headers["Location"].endswith("/portal")
    page = c.get("/portal", headers=TUNNEL).get_data(as_text=True)
    assert "Къде отивате?" in page and "/portal/go/synchro" in page and "/portal/go/docautomate" in page
    assert "не работи" not in page


def test_local_opening_goes_straight_to_docautomate(app, synchro):
    r = app.test_client().get("/")
    assert r.status_code == 302 and "/portal" not in r.headers["Location"]


def test_choosing_synchro_passes_everything_on(app, synchro, monkeypatch):
    monkeypatch.setenv("DOCAUTOMATE_TRUST_CF", "1")  # battery 3 AUTH-3: the tunnel in front is declared; a gateway
    # believes the Cloudflare marks only then
    c = app.test_client()
    r = c.post("/portal/go/synchro", headers=TUNNEL)
    assert r.status_code == 302 and "portal=synchro" in r.headers["Set-Cookie"]
    got = c.get("/api/orders?status=active", headers=TUNNEL).get_json()
    assert got["path"] == "/api/orders?status=active"
    assert got["cf"] == "203.0.113.7", "Synchro still knows the request came from the internet"
    r = c.post("/api/auth/login", json={"username": "x"}, headers=TUNNEL)
    assert r.get_json() == {"got": {"username": "x"}}
    cookies = r.headers.getlist("Set-Cookie")
    assert any(v.startswith("erp_sid=abc") for v in cookies), "Synchro's login cookie gets through"
    assert not any(v.startswith("other=1") for v in cookies), "no other cookie may be set on the shared address"
    assert c.get("/api/missing").status_code == 404
    css = c.get("/static/style.css")
    assert css.status_code == 200 and "text/css" in css.headers["Content-Type"], "the chooser keeps its own styles"
    # the chooser stays reachable from Synchro, and going back to Docautomate works
    assert "Къде отивате?" in c.get("/portal").get_data(as_text=True)
    c.post("/portal/go/docautomate")
    r = c.get("/candidates")
    assert r.status_code == 302 and "/login" in r.headers["Location"] or "/setup" in r.headers["Location"]


def test_synchro_down_shows_a_way_back(app, monkeypatch):
    monkeypatch.setenv("SYNCHRO_URL", "http://127.0.0.1:9")
    c = app.test_client()
    assert "не отговаря" in c.get("/portal").get_data(as_text=True)
    c.post("/portal/go/synchro")
    r = c.get("/")
    assert r.status_code == 503 and "/portal/go/docautomate" in r.get_data(as_text=True)


def test_unknown_choice_and_spoofed_tunnel_header(app, synchro):
    c = app.test_client()
    assert c.get("/portal/go/evil").headers["Location"].endswith("/portal")
    # a Cloudflare header from a non-local address is not the tunnel
    r = c.get("/", headers=TUNNEL, environ_base={"REMOTE_ADDR": "198.51.100.1"})
    assert "/portal" not in r.headers["Location"]


def test_proxy_keeps_the_address_and_follows_http_rules(app, synchro):
    c = app.test_client()
    c.post("/portal/go/synchro")
    assert c.get("/api/orders/%D0%90%23x?q=%D0%B0").get_json()["path"] == "/api/orders/%D0%90%23x?q=%D0%B0"
    assert c.get("/api/orders/1?status=active").get_json()["path"] == "/api/orders/1?status=active"
    r = c.get("/api/hop", headers={"Connection": "X-Hop", "X-Hop": "secret", "Content-Encoding": "gzip"})
    assert r.get_json() == {"x_hop": None, "enc": "gzip"}, "a header named by Connection stays on this hop"
    assert "X-Up" not in r.headers and r.headers["Content-Encoding"] == "identity"
    r = c.get("/api/cut")
    assert r.status_code == 503 and "/portal/go/docautomate" in r.get_data(as_text=True)


def test_each_program_keeps_its_own_cookies_and_trusted_headers(app, synchro, monkeypatch):
    monkeypatch.setenv("DOCAUTOMATE_TRUST_CF", "1")  # battery 3 AUTH-3: the tunnel in front is declared; a gateway
    # believes the Cloudflare marks only then
    c = app.test_client()
    c.post("/portal/go/synchro")
    c.set_cookie("session", "docautomate-login")
    c.set_cookie("erp_sid", "s1")
    spoof = {"Authorization": "Basic eA==", "X-Forwarded-Proto": "https", "X-Forwarded-For": "1.2.3.4"}
    # opened on this computer, without the tunnel: nothing the browser claims is passed on
    got = c.get("/api/who", headers=spoof, environ_base={"REMOTE_ADDR": "127.0.0.1"}).get_json()
    assert "session=" not in got["Cookie"] and "erp_sid=s1" in got["Cookie"] and "portal=synchro" in got["Cookie"]
    assert got["Authorization"] is None and got["X-Forwarded-For"] is None
    assert got["X-Forwarded-Proto"] == "http"
    # another computer on the network looks public to Synchro (login limits per address, no first setup)
    got = c.get("/api/who", headers={**spoof, "Cf-Connecting-Ip": "1.2.3.4"},
                environ_base={"REMOTE_ADDR": "192.168.1.20"}).get_json()
    assert got["Cf-Connecting-Ip"] == "192.168.1.20"
    # through the tunnel: the visitor's address from Cloudflare, and https
    got = c.get("/api/who", headers=TUNNEL).get_json()
    assert got["Cf-Connecting-Ip"] == "203.0.113.7" and got["X-Forwarded-Proto"] == "https"


def test_an_uploaded_page_is_downloaded_not_opened(app, synchro):
    c = app.test_client()
    c.post("/portal/go/synchro")
    r = c.get("/api/file")
    assert r.headers["Content-Disposition"].startswith("attachment;") and "x.html" in r.headers["Content-Disposition"]
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert "Content-Disposition" not in c.get("/api/orders").headers, "ordinary answers stay as they are"


def test_public_address_behind_a_local_web_server_asks_where_to_go(app, synchro, monkeypatch):
    """Caddy on the same machine (no Cloudflare headers): PORTAL_HOSTS names the public addresses."""
    monkeypatch.setenv("PORTAL_HOSTS", "staffconsult.example.org")
    c = app.test_client()
    public = {"headers": {"Host": "staffconsult.example.org"}, "environ_base": {"REMOTE_ADDR": "127.0.0.1"}}
    r = c.get("/", **public)
    assert r.status_code == 302 and r.headers["Location"].endswith("/portal")
    assert "Къде отивате?" in c.get("/portal", **public).get_data(as_text=True)
    # the same host name from another machine (not through the local web server) is not trusted
    r = c.get("/", headers={"Host": "staffconsult.example.org"}, environ_base={"REMOTE_ADDR": "198.51.100.1"})
    assert "/portal" not in r.headers.get("Location", "")
    # another host name through the local web server: plain Docautomate
    r = c.get("/", headers={"Host": "127.0.0.1:5000"}, environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert "/portal" not in r.headers.get("Location", "")


def test_every_page_offers_one_click_to_synchro(app, client, synchro):
    """Client's note: the login page gave no way to Synchro once the browser had chosen Docautomate.
    The program switch is on every page, signed in or not, and leads straight into Synchro."""
    anon = app.test_client()
    anon.set_cookie("portal", "docautomate")
    r = anon.get("/", headers=TUNNEL)
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    login = anon.get("/login", headers=TUNNEL).get_data(as_text=True)
    assert login.count('action="/portal/go/synchro"') == 1
    signed_in = client.get("/").get_data(as_text=True)
    assert signed_in.count('action="/portal/go/synchro"') == 1
    r = anon.post("/portal/go/synchro", headers=TUNNEL)
    assert r.status_code == 302 and "portal=synchro" in r.headers["Set-Cookie"]
    assert anon.get("/", headers=TUNNEL).get_json()["path"] == "/"     # now Synchro answers


def test_the_chooser_and_the_down_page_have_no_second_switch(app, monkeypatch):
    c = app.test_client()
    assert 'class="apps"' not in c.get("/portal", headers=TUNNEL).get_data(as_text=True)
    monkeypatch.setenv("SYNCHRO_URL", "http://127.0.0.1:9")              # nothing listens there
    c.set_cookie("portal", "synchro")
    down = c.get("/", headers=TUNNEL)
    assert down.status_code == 503 and 'class="apps"' not in down.get_data(as_text=True)


class FakeStafConsult(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, status, body, extra=()):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/login"):
            return self._send(200, {"page": "stafconsult-login"})
        if self.path.startswith("/who"):
            return self._send(200, {"cookie": self.headers.get("Cookie"), "path": self.path})
        self._send(200, {"instance": "stafconsult", "path": self.path})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        self._send(
            302,
            {"ok": True},
            [
                ("Location", f"http://127.0.0.1:{self.server.server_address[1]}/employers"),
                ("Set-Cookie", "stafconsult_session=sc-tok; Path=/; HttpOnly"),
                ("Set-Cookie", "session=hijack; Path=/"),
            ],
        )


def test_stafconsult_portal_card_proxy_and_cookie_isolation(app, synchro, monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeStafConsult)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("STAFCONSULT_URL", f"http://127.0.0.1:{srv.server_address[1]}")
        c = app.test_client()
        page = c.get("/portal", headers=TUNNEL).get_data(as_text=True)
        assert "/portal/go/docautomate" in page and "/portal/go/stafconsult" in page and "/portal/go/synchro" in page
        assert "Docautomate – Стаф Мениджмънт" in page and "не отговаря" not in page

        # Switch to the separate Staff Management instance (both canonical and alias paths)
        r = c.post("/portal/go/staffmanagement", headers=TUNNEL)
        assert r.status_code == 302 and "portal=stafconsult" in r.headers["Set-Cookie"]
        r = c.post("/portal/go/stafconsult", headers=TUNNEL)
        assert r.status_code == 302 and "portal=stafconsult" in r.headers["Set-Cookie"]
        assert c.get("/employers", headers=TUNNEL).get_json()["instance"] == "stafconsult"

        # Strict cookie isolation: SC session and Synchro erp_sid never cross into Staf Consult
        c.set_cookie("session", "staffconsulting-secret")
        c.set_cookie("erp_sid", "synchro-secret")
        c.set_cookie("stafconsult_session", "stafconsult-secret")
        who = c.get("/who", headers=TUNNEL).get_json()
        assert "stafconsult_session=stafconsult-secret" in who["cookie"]
        assert "staffconsulting-secret" not in who["cookie"]
        assert "synchro-secret" not in who["cookie"]

        # Only stafconsult_session Set-Cookie is passed back, and loopback Location is rewritten to relative
        login_r = c.post("/login", data={"username": "u"}, headers=TUNNEL)
        assert login_r.status_code == 302 and login_r.headers["Location"] == "/employers"
        cookies = login_r.headers.getlist("Set-Cookie")
        assert any(v.startswith("stafconsult_session=sc-tok") for v in cookies)
        assert not any(v.startswith("session=hijack") for v in cookies)

        # Switching back to Docautomate (Staff Consulting) works immediately
        c.post("/portal/go/docautomate", headers=TUNNEL)
        r_back = c.get("/candidates", headers=TUNNEL)
        assert r_back.status_code == 302 and ("/login" in r_back.headers["Location"] or "/setup" in r_back.headers["Location"])
    finally:
        srv.shutdown()

    # When Staff Management is down, portal flags it and requests return 503 with link back
    monkeypatch.setenv("STAFCONSULT_URL", "http://127.0.0.1:9")
    c2 = app.test_client()
    assert "Стаф Мениджмънт не отговаря" in c2.get("/portal", headers=TUNNEL).get_data(as_text=True)
    c2.set_cookie("portal", "stafconsult")
    down = c2.get("/", headers=TUNNEL)
    assert down.status_code == 503 and "/portal/go/docautomate" in down.get_data(as_text=True)


def test_isolated_stafconsult_instance_uses_separate_db_cookie_and_no_airtable(app, tmp_path, monkeypatch):
    from pathlib import Path
    from docautomate import airtable_sync
    from docautomate.app import create_app
    from docautomate.db import connect

    monkeypatch.setenv("AIRTABLE_TOKEN", "pat_dummy_token")
    monkeypatch.setenv("DOCAUTOMATE_NO_AIRTABLE", "1")
    monkeypatch.setenv("DOCAUTOMATE_SESSION_COOKIE", "stafconsult_session")
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")
    monkeypatch.setenv("DOCAUTOMATE_APP_NAME", "Docautomate – Стаф Мениджмънт")
    monkeypatch.setenv("DOCAUTOMATE_APP_MARK", "СМ")

    assert airtable_sync.enabled() is False
    app2 = create_app(data_dir=tmp_path / "data-stafconsult", testing=True)
    assert app2.config["SESSION_COOKIE_NAME"] == "stafconsult_session"
    assert app2.config["DATABASE"] != app.config["DATABASE"]

    c2 = connect(Path(app2.config["DATABASE"]))
    c2.execute("INSERT INTO employer (name, eik) VALUES ('Само Стаф Мениджмънт ЕООД', '209999999')")
    c2.commit()
    c2.close()

    c1 = connect(Path(app.config["DATABASE"]))
    assert c1.execute("SELECT count(*) FROM employer").fetchone()[0] == 0
    c1.close()

    # Login page renders distinct Staff Management branding and links back to Docautomate and Synchro
    html = app2.test_client().get("/setup").get_data(as_text=True)
    assert "Docautomate – Стаф Мениджмънт" in html
    assert 'action="/portal/go/docautomate"' in html and 'action="/portal/go/synchro"' in html


class FakeLeasePortal(BaseHTTPRequestHandler):
    """The Staff Management instance as the pass-through sees it: echoes the path and the cookies it got, and
    tries to set the portal cookie plus two cookies that must not come back."""
    def log_message(self, *a):
        pass

    def _reply(self):
        data = json.dumps({"path": self.path, "cookie": self.headers.get("Cookie"),
                           "proto": self.headers.get("X-Forwarded-Proto")}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Set-Cookie", "naem_sid=new; Path=/naem; HttpOnly")
        self.send_header("Set-Cookie", "stafconsult_session=hijack; Path=/")
        self.send_header("Set-Cookie", "session=hijack; Path=/")
        self.end_headers()
        self.wfile.write(data)

    do_GET = _reply

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self._reply()


def test_employer_portal_prefix_crosses_to_staff_management_with_only_its_cookie(app, monkeypatch):
    """a3: an employer's link (/naem/...) reaches the Staff Management instance whatever the chooser cookie says,
    without a staff login; only the portal cookie goes there and only it comes back; nothing else crosses."""
    monkeypatch.setenv("DOCAUTOMATE_TRUST_CF", "1")  # battery 3 AUTH-3: the tunnel in front is declared; a gateway
    # believes the Cloudflare marks only then
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeLeasePortal)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("STAFCONSULT_URL", f"http://127.0.0.1:{srv.server_address[1]}")
        for chooser in (None, "docautomate", "synchro", "stafconsult"):
            c = app.test_client()
            if chooser:
                c.set_cookie("portal", chooser)
            for name in ("session", "stafconsult_session", "erp_sid"):
                c.set_cookie(name, f"{name}-secret")
            c.set_cookie("naem_sid", "employer-sid", path="/naem")
            r = c.get("/naem/l/abc", headers=TUNNEL)
            got = r.get_json()
            assert got["path"] == "/naem/l/abc" and got["cookie"] == "naem_sid=employer-sid", chooser
            assert got["proto"] == "https"
            back = r.headers.getlist("Set-Cookie")
            assert [v.split("=", 1)[0] for v in back] == ["naem_sid"], chooser
            assert c.post("/naem/rezervacia", data={"x": "1"}).get_json()["path"] == "/naem/rezervacia"
        # the bare prefix crosses too; anything else does not
        assert app.test_client().get("/naem").get_json()["path"] == "/naem"
        assert app.test_client().get("/naemx").status_code == 404
        assert app.test_client().get("/leasing").status_code == 404     # staff pages of leasing never cross
    finally:
        srv.shutdown()
    # without a Staff Management instance configured, /naem is just an unknown page here
    monkeypatch.delenv("STAFCONSULT_URL")
    assert app.test_client().get("/naem/l/abc").status_code == 404


def test_program_logo_is_the_brand_file_named_by_its_portal_key(app, tmp_path, monkeypatch):
    """A program shows static/brand/<portal key>.svg in the sidebar and as the browser-tab icon when that file
    exists; without one it keeps its letter mark (DOCAUTOMATE_APP_MARK). The /portal cards use the same files."""
    import xml.etree.ElementTree as ET
    from pathlib import Path
    from docautomate.app import create_app

    brand = Path(app.static_folder) / "brand"
    assert ET.parse(brand / "stafconsult.svg").getroot().tag == "{http://www.w3.org/2000/svg}svg"
    assert not (brand / "docautomate.svg").exists() and not (brand / "synchro.svg").exists()

    # Docautomate has no logo file: the letter tile as before, no tab icon
    html = app.test_client().get("/setup").get_data(as_text=True)
    assert '<span class="brand-mark" aria-hidden="true">D</span>' in html
    assert "brand-logo" not in html and 'rel="icon"' not in html

    # The chooser: Стаф Мениджмънт's card shows its logo; Docautomate and Synchro keep their letters
    monkeypatch.setenv("STAFCONSULT_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("SYNCHRO_URL", "http://127.0.0.1:9")
    page = app.test_client().get("/portal", headers=TUNNEL).get_data(as_text=True)
    assert '<img class="portal-logo" src="/static/brand/stafconsult.svg" alt="" width="48" height="48">' in page
    assert ">СМ</span>" not in page
    assert '<span class="portal-mark" aria-hidden="true">D</span>' in page
    assert '<span class="portal-mark s" aria-hidden="true">S</span>' in page

    # Стаф Мениджмънт's own program: the logo in the sidebar and on the tab, no letters
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")
    monkeypatch.setenv("DOCAUTOMATE_APP_MARK", "СМ")
    app2 = create_app(data_dir=tmp_path / "data-stafconsult", testing=True)
    html2 = app2.test_client().get("/setup").get_data(as_text=True)
    assert '<img class="brand-logo" src="/static/brand/stafconsult.svg" alt="" width="32" height="32">' in html2
    assert '<link rel="icon" type="image/svg+xml" href="/static/brand/stafconsult.svg">' in html2
    assert "brand-mark" not in html2 and ">СМ</span>" not in html2
