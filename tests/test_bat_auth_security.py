"""Battery group auth: sign-in throttling, revocable sessions, first-start race, username timing, password-change
negative paths, the visitor address behind a local web server, and upstream cookie scoping."""
import http.client
import io
import threading
from pathlib import Path

import pytest

from conftest import make_user
from docautomate import auth, portal
from docautomate.db import connect


def _login(c, user="test", pw="parola-123", **kw):
    return c.post("/login", data={"username": user, "password": pw}, **kw)


def _hash(app, user):
    conn = connect(Path(app.config["DATABASE"]))
    try:
        return conn.execute("SELECT password_hash FROM app_user WHERE username=?", (user,)).fetchone()[0]
    finally:
        conn.close()


def _cookie(c, app):
    return c.get_cookie(app.config["SESSION_COOKIE_NAME"]).value


def _replay(app, value):
    c = app.test_client()
    c.set_cookie(app.config["SESSION_COOKIE_NAME"], value)
    return c.get("/candidates")


# ---------------------------------------------------------------- D1-02 throttling

def test_repeated_wrong_passwords_lock_the_account_for_a_while(app, monkeypatch):
    make_user(app, "boss", is_super=True)
    now = [1_000_000.0]
    monkeypatch.setattr(auth, "_now", lambda: now[0])
    c = app.test_client()
    for i in range(auth.USER_FAILS):
        assert _login(c, "boss", f"wrong-{i}").status_code == 200
    r = _login(c, "boss", "parola-123")  # right password, but locked now
    assert r.status_code == 429 and "Твърде много неуспешни опити" in r.get_data(as_text=True)
    now[0] += auth.LOCK_BASE + 1
    assert _login(c, "boss", "parola-123").status_code == 302  # the wait is over
    conn = connect(Path(app.config["DATABASE"]))
    assert conn.execute("SELECT count(*) FROM login_throttle WHERE kind='user' AND key LIKE 'boss|%'").fetchone()[0] == 0
    conn.close()


def test_one_address_trying_many_names_is_slowed_down(app, monkeypatch):
    make_user(app, "boss", is_super=True)
    monkeypatch.setattr(auth, "_now", lambda: 2_000_000.0)
    c = app.test_client()
    for i in range(auth.IP_FAILS):
        _login(c, f"nobody{i}", "x")
    assert _login(c, "boss", "parola-123").status_code == 429


def test_failed_logins_are_logged(app, caplog):
    make_user(app, "boss", is_super=True)
    with caplog.at_level("WARNING"):
        _login(app.test_client(), "boss", "wrong")
    assert any("boss" in m and "login failed" in m for m in caplog.messages)


# ---------------------------------------------------------------- D1-04 / D3-03 revocable sessions

def test_a_cookie_is_dead_after_logout(app):
    make_user(app, "clerk")
    c = app.test_client()
    assert _login(c, "clerk").status_code == 302
    old = _cookie(c, app)
    assert _replay(app, old).status_code == 200
    c.post("/logout")
    assert _replay(app, old).status_code == 302


def test_a_password_change_ends_other_sessions_but_not_this_one(app):
    make_user(app, "clerk")
    other, c = app.test_client(), app.test_client()
    _login(other, "clerk")
    _login(c, "clerk")
    stolen = _cookie(other, app)
    r = c.post("/account", data={"old_password": "parola-123", "password": "nova-parola-9", "password2": "nova-parola-9"})
    assert r.status_code == 302
    assert c.get("/candidates").status_code == 200  # the one who changed it stays in
    assert _replay(app, stolen).status_code == 302


def test_an_admin_password_reset_ends_that_users_sessions(client, app):
    make_user(app, "clerk")
    victim = app.test_client()
    _login(victim, "clerk")
    stolen = _cookie(victim, app)
    uid = connect(Path(app.config["DATABASE"])).execute("SELECT id FROM app_user WHERE username='clerk'").fetchone()[0]
    client.post(f"/users/{uid}", data={"full_name": "", "email": "", "is_active": "1", "password": "reset-parola-1"})
    assert _replay(app, stolen).status_code == 302
    assert client.get("/candidates").status_code == 200  # the admin is untouched


# ---------------------------------------------------------------- D1-05 first-start race

def test_first_start_makes_exactly_one_super_user_under_concurrency(app):
    barrier = threading.Barrier(6)
    results = []

    def go(i):
        c = app.test_client()
        barrier.wait()
        r = c.post("/setup", data={"username": f"first{i}", "password": "parola-123", "password2": "parola-123"})
        results.append(r.status_code)

    ts = [threading.Thread(target=go, args=(i,)) for i in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    conn = connect(Path(app.config["DATABASE"]))
    assert conn.execute("SELECT count(*) FROM app_user").fetchone()[0] == 1
    conn.close()


# ---------------------------------------------------------------- D1-06 username timing

@pytest.mark.parametrize("who", ["nobody_zz", "sleeper"])
def test_unknown_or_stopped_user_still_costs_one_password_check(app, monkeypatch, who):
    make_user(app, "sleeper")
    conn = connect(Path(app.config["DATABASE"]))
    conn.execute("UPDATE app_user SET is_active=0 WHERE username='sleeper'")
    conn.commit()
    conn.close()
    calls = []
    real = auth.check_password_hash
    monkeypatch.setattr(auth, "check_password_hash", lambda h, p: calls.append(h) or real(h, p))
    assert _login(app.test_client(), who, "whatever-1").status_code == 200
    assert len(calls) == 1


# ---------------------------------------------------------------- D9-05 password-change negative paths

@pytest.mark.parametrize("form, msg", [
    ({"old_password": "wrong-old-1", "password": "nova-parola-9", "password2": "nova-parola-9"}, "Сегашната парола не е вярна"),
    ({"old_password": "parola-123", "password": "nova-parola-9", "password2": "druga-parola-9"}, "Двете нови пароли не съвпадат"),
    ({"old_password": "parola-123", "password": "short", "password2": "short"}, "поне 8 знака"),
])
def test_own_password_change_refusals_keep_the_old_password(client, app, form, msg):
    before = _hash(app, "test")
    r = client.post("/account", data=form)
    assert r.status_code == 200 and msg in r.get_data(as_text=True)
    assert _hash(app, "test") == before


def test_admin_reset_refuses_a_short_password(client, app):
    make_user(app, "clerk")
    before = _hash(app, "clerk")
    uid = connect(Path(app.config["DATABASE"])).execute("SELECT id FROM app_user WHERE username='clerk'").fetchone()[0]
    r = client.post(f"/users/{uid}", data={"full_name": "", "email": "", "is_active": "1", "password": "short"},
                    follow_redirects=True)
    assert "Паролата трябва да е поне 8 знака" in r.get_data(as_text=True)
    assert _hash(app, "clerk") == before


# ---------------------------------------------------------------- D9-03 / D3-07 (guard of ba3f6b5)

def test_tab_in_next_does_not_leave_the_site(app):
    make_user(app, "u1")
    r = app.test_client().post("/login?next=/%09/evil.example.com", data={"username": "u1", "password": "parola-123"})
    assert r.status_code == 302 and "evil" not in r.headers["Location"]


def test_a_plain_link_does_not_switch_the_program(client):
    r = client.get("/portal/go/synchro")
    assert r.status_code == 302 and "portal=" not in r.headers.get("Set-Cookie", "")


# ---------------------------------------------------------------- D1-03 / S5-06 visitor address, D1-07 cookie scope

class _Upstream:
    def __init__(self, set_cookies=()):
        self.sent = None
        self.set_cookies = set_cookies

    def open(self, req, timeout=None):
        self.sent = dict(req.header_items())
        msg = http.client.HTTPMessage()
        msg["Content-Type"] = "text/plain"
        for c in self.set_cookies:
            msg["Set-Cookie"] = c
        resp = io.BytesIO(b"ok")
        resp.status, resp.headers = 200, msg
        return resp


def _sent_ip(up):
    return {k.lower(): v for k, v in up.sent.items()}.get("cf-connecting-ip")


def test_behind_the_local_web_server_the_browser_cannot_choose_its_address(app, monkeypatch):
    monkeypatch.setenv("PORTAL_HOSTS", "staffconsult.example")
    up = _Upstream()
    monkeypatch.setattr(portal, "_opener", up)
    c = app.test_client()
    c.set_cookie("portal", "synchro", domain="staffconsult.example")
    c.get("http://staffconsult.example/api/x", headers={"Cf-Connecting-Ip": "6.6.6.6",
                                                        "X-Forwarded-For": "9.9.9.9, 203.0.113.7"},
          environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert _sent_ip(up) == "203.0.113.7"  # the right-most entry: the one the local web server added


def test_the_cloudflare_tunnel_still_gives_the_visitor_address(app, monkeypatch):
    monkeypatch.delenv("PORTAL_HOSTS", raising=False)
    monkeypatch.setenv("DOCAUTOMATE_TRUST_CF", "1")  # battery 3 AUTH-3: the tunnel in front is declared; a gateway
    # believes the Cloudflare marks only then
    up = _Upstream()
    monkeypatch.setattr(portal, "_opener", up)
    c = app.test_client()
    c.set_cookie("portal", "synchro")
    c.get("/api/x", headers={"Cf-Connecting-Ip": "198.51.100.4", "Cf-Ray": "abc"},
          environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert _sent_ip(up) == "198.51.100.4"


def test_upstream_cannot_widen_its_cookie_to_another_domain(app, monkeypatch):
    up = _Upstream(set_cookies=["erp_sid=ok; Path=/; Domain=example.org; HttpOnly", "other=x; Path=/"])
    monkeypatch.setattr(portal, "_opener", up)
    c = app.test_client()
    c.set_cookie("portal", "synchro")
    r = c.get("/api/x")
    got = r.headers.getlist("Set-Cookie")
    assert got == ["erp_sid=ok; Path=/; HttpOnly"]
