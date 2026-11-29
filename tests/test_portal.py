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


def test_internet_start_page_asks_where_to_go(app, synchro):
    c = app.test_client()
    r = c.get("/", headers=TUNNEL)
    assert r.status_code == 302 and r.headers["Location"].endswith("/portal")
    page = c.get("/portal", headers=TUNNEL).get_data(as_text=True)
    assert "Къде отивате?" in page and "/portal/go/synchro" in page and "/portal/go/docautomate" in page
    assert "не работи" not in page


def test_local_opening_goes_straight_to_docautomate(app, synchro):
    r = app.test_client().get("/")
    assert r.status_code == 302 and "/portal" not in r.headers["Location"]


def test_choosing_synchro_passes_everything_on(app, synchro):
    c = app.test_client()
    r = c.get("/portal/go/synchro", headers=TUNNEL)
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
    c.get("/portal/go/docautomate")
    r = c.get("/candidates")
    assert r.status_code == 302 and "/login" in r.headers["Location"] or "/setup" in r.headers["Location"]


def test_synchro_down_shows_a_way_back(app, monkeypatch):
    monkeypatch.setenv("SYNCHRO_URL", "http://127.0.0.1:9")
    c = app.test_client()
    assert "не отговаря" in c.get("/portal").get_data(as_text=True)
    c.get("/portal/go/synchro")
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
    c.get("/portal/go/synchro")
    assert c.get("/api/orders/%D0%90%23x?q=%D0%B0").get_json()["path"] == "/api/orders/%D0%90%23x?q=%D0%B0"
    assert c.get("/api/orders/1?status=active").get_json()["path"] == "/api/orders/1?status=active"
    r = c.get("/api/hop", headers={"Connection": "X-Hop", "X-Hop": "secret", "Content-Encoding": "gzip"})
    assert r.get_json() == {"x_hop": None, "enc": "gzip"}, "a header named by Connection stays on this hop"
    assert "X-Up" not in r.headers and r.headers["Content-Encoding"] == "identity"
    r = c.get("/api/cut")
    assert r.status_code == 503 and "/portal/go/docautomate" in r.get_data(as_text=True)


def test_each_program_keeps_its_own_cookies_and_trusted_headers(app, synchro):
    c = app.test_client()
    c.get("/portal/go/synchro")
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
    c.get("/portal/go/synchro")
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
    assert login.count('href="/portal/go/synchro"') == 1
    signed_in = client.get("/").get_data(as_text=True)
    assert signed_in.count('href="/portal/go/synchro"') == 1
    r = anon.get("/portal/go/synchro", headers=TUNNEL)
    assert r.status_code == 302 and "portal=synchro" in r.headers["Set-Cookie"]
    assert anon.get("/", headers=TUNNEL).get_json()["path"] == "/"     # now Synchro answers


def test_the_chooser_and_the_down_page_have_no_second_switch(app, monkeypatch):
    c = app.test_client()
    assert 'class="apps"' not in c.get("/portal", headers=TUNNEL).get_data(as_text=True)
    monkeypatch.setenv("SYNCHRO_URL", "http://127.0.0.1:9")              # nothing listens there
    c.set_cookie("portal", "synchro")
    down = c.get("/", headers=TUNNEL)
    assert down.status_code == 503 and 'class="apps"' not in down.get_data(as_text=True)
