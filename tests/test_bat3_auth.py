"""Battery 3, group auth: one account guessed from many addresses (AUTH-1), a good sign-in takes back only its own
count (AUTH-2), the visitor address and the Cloudflare marks (AUTH-3), the /account password check counted like the
sign-in (AUTH-4), and a refused attempt takes no write lock (AUTH-5)."""
from pathlib import Path

import pytest

from conftest import make_user
from docautomate import auth, portal
from docautomate.db import connect


def _login(c, user, pw, ip="198.51.100.1", **kw):
    return c.post("/login", data={"username": user, "password": pw}, environ_base={"REMOTE_ADDR": ip}, **kw)


@pytest.fixture
def checks(monkeypatch):
    """Counts the password checks really made (a refused attempt makes none)."""
    n = [0]
    real = auth.check_password_hash

    def counting(h, pw):
        n[0] += 1
        return real(h, pw)
    monkeypatch.setattr(auth, "check_password_hash", counting)
    return n


@pytest.fixture
def clock(monkeypatch):
    now = [5_000_000.0]
    monkeypatch.setattr(auth, "_now", lambda: now[0])
    return now


def _row(app, kind, key):
    conn = connect(Path(app.config["DATABASE"]))
    try:
        return conn.execute("SELECT failures, locked_until FROM login_throttle WHERE kind=? AND key=?",
                            (kind, key)).fetchone()
    finally:
        conn.close()


# ---------------------------------------------------------------- AUTH-1 one account, many addresses

def test_guessing_one_account_from_many_addresses_is_slowed_down(app, checks, clock):
    make_user(app, "boss", is_super=True)
    refused = 0
    for a in range(40):
        c = app.test_client()
        for i in range(auth.USER_FAILS):
            if _login(c, "boss", f"wrong-{i}", ip=f"198.51.{100 + a // 200}.{a % 200 + 1}").status_code == 429:
                refused += 1
    assert checks[0] == auth.ACCT_FAILS  # before the fix: 200 checks, no refusal
    assert refused == 40 * auth.USER_FAILS - auth.ACCT_FAILS
    # the slow path is a fixed wait after the last attempt, never a lock
    c = app.test_client()
    r = _login(c, "boss", "still-wrong", ip="203.0.113.50")
    assert r.status_code == 429 and "сек." in r.get_data(as_text=True)
    clock[0] += auth.ACCT_DELAY
    assert _login(c, "boss", "still-wrong", ip="203.0.113.50").status_code == 200
    assert checks[0] == auth.ACCT_FAILS + 1
    assert _login(c, "boss", "parola-123", ip="203.0.113.50").status_code == 429  # again within ACCT_DELAY


def test_a_browser_that_signed_in_before_skips_the_slow_path(app, clock):
    make_user(app, "boss", is_super=True)
    owner = app.test_client()
    assert _login(owner, "boss", "parola-123", ip="192.0.2.10").status_code == 302
    assert owner.get_cookie(app.config["SESSION_COOKIE_NAME"] + portal.KNOWN_SUFFIX) is not None
    owner.post("/logout")
    for a in range(auth.ACCT_FAILS + 5):  # the attack goes on: the name is past the ceiling
        _login(app.test_client(), "boss", "wrong", ip=f"198.51.100.{a + 1}")
    assert _login(app.test_client(), "boss", "parola-123", ip="192.0.2.99").status_code == 429  # unknown browser
    assert _login(owner, "boss", "parola-123", ip="192.0.2.11").status_code == 302  # the owner's browser: straight in


def test_a_known_browser_mark_is_only_for_its_own_user(app, clock):
    make_user(app, "boss", is_super=True)
    make_user(app, "insider")
    c = app.test_client()
    assert _login(c, "insider", "parola-123").status_code == 302
    for a in range(auth.ACCT_FAILS):
        _login(app.test_client(), "boss", "wrong", ip=f"198.51.100.{a + 1}")
    assert _login(c, "boss", "parola-123", ip="198.51.100.200").status_code == 429
    c.set_cookie(app.config["SESSION_COOKIE_NAME"] + portal.KNOWN_SUFFIX, "forged.value")
    assert _login(c, "boss", "parola-123", ip="198.51.100.201").status_code == 429


# ---------------------------------------------------------------- AUTH-2 a good sign-in takes back only its own count

def test_signing_in_to_your_own_account_does_not_reset_the_address_limit(app, checks, clock):
    make_user(app, "insider")
    for i in range(10):
        make_user(app, f"colleague{i}")
    c = app.test_client()
    spray = 0
    for i in range(10):
        for j in range(4):
            before = checks[0]
            _login(c, f"colleague{i}", f"guess-{j}", ip="198.51.100.7")
            spray += checks[0] - before
        _login(c, "insider", "parola-123", ip="198.51.100.7")
    assert spray <= auth.IP_FAILS  # before the fix: 40 guesses checked


def test_a_good_sign_in_takes_back_only_its_own_attempt(app, clock):
    make_user(app, "boss")
    c = app.test_client()
    for i in range(auth.IP_FAILS - 1):  # colleagues' typos behind one office address, other names
        _login(c, f"typo{i}", "x", ip="198.51.100.8")
    assert _login(c, "boss", "parola-123", ip="198.51.100.8").status_code == 302
    failures, locked = _row(app, "ip", "198.51.100.8")
    assert failures == auth.IP_FAILS - 1 and locked == 0  # not wiped, not locked
    assert _row(app, "user", "boss|198.51.100.8") is None


# ---------------------------------------------------------------- AUTH-3 visitor address and Cloudflare marks

def test_host_name_is_compared_without_port_trailing_dot_or_case():
    assert portal.host_name("StaffConsult.Example.:443") == "staffconsult.example"
    assert portal.host_name("[::1]:5000") == "::1"
    assert portal.host_name("") == ""


@pytest.mark.parametrize("host", ["staffconsult.example.", "STAFFCONSULT.example:443", "other.example"])
def test_a_browser_cannot_choose_its_address_on_the_gateway(app, monkeypatch, host):
    monkeypatch.setenv("PORTAL_HOSTS", "staffconsult.example")
    seen = []
    with app.test_request_context("/login", headers={"Host": host, "Cf-Connecting-Ip": "6.6.6.6", "Cf-Ray": "x",
                                                     "X-Forwarded-For": "203.0.113.7"},
                                  environ_base={"REMOTE_ADDR": "127.0.0.1"}):
        seen.append(portal.visitor_ip())
    assert seen[0] != "6.6.6.6"
    if host != "other.example":
        assert seen[0] == "203.0.113.7"  # the web server's own entry, whatever the spelling of the address


def test_spoofed_cf_header_cannot_lock_the_office_out(app, monkeypatch, clock):
    monkeypatch.setenv("PORTAL_HOSTS", "staffconsult.example")
    make_user(app, "boss", is_super=True)
    c = app.test_client()
    for i in range(auth.IP_FAILS):
        c.post("/login", data={"username": f"n{i}", "password": "x"},
               headers={"Host": "staffconsult.example.", "Cf-Connecting-Ip": "203.0.113.7",
                        "X-Forwarded-For": "198.51.100.66"}, environ_base={"REMOTE_ADDR": "127.0.0.1"})
    r = c.post("http://staffconsult.example/login", data={"username": "boss", "password": "parola-123"},
               headers={"X-Forwarded-For": "203.0.113.7"}, environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert r.status_code == 302


def test_the_gateway_believes_cloudflare_only_when_told(app, monkeypatch):
    monkeypatch.delenv("PORTAL_HOSTS", raising=False)
    hdr = {"Cf-Connecting-Ip": "198.51.100.4", "Cf-Ray": "abc"}
    with app.test_request_context("/", headers=hdr, environ_base={"REMOTE_ADDR": "127.0.0.1"}):
        assert portal.visitor_ip() == "127.0.0.1" and not portal.via_tunnel()
    monkeypatch.setenv("DOCAUTOMATE_TRUST_CF", "1")
    with app.test_request_context("/", headers=hdr, environ_base={"REMOTE_ADDR": "127.0.0.1"}):
        assert portal.visitor_ip() == "198.51.100.4" and portal.via_tunnel()
    with app.test_request_context("/", headers=hdr, environ_base={"REMOTE_ADDR": "192.168.1.5"}):
        assert portal.visitor_ip() == "192.168.1.5" and not portal.via_tunnel()


def test_behind_the_gateway_the_relayed_address_is_believed(app, monkeypatch):
    """Staff Management (not the gateway) keeps taking the gateway's Cf-Connecting-Ip (also for /intake, /naem)."""
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")
    with app.test_request_context("/intake/x", headers={"Cf-Connecting-Ip": "198.51.100.4", "Cf-Ray": "docautomate"},
                                  environ_base={"REMOTE_ADDR": "127.0.0.1"}):
        assert portal.visitor_ip() == "198.51.100.4" and portal.via_tunnel()
    with app.test_request_context("/", headers={"Cf-Connecting-Ip": "198.51.100.4"},
                                  environ_base={"REMOTE_ADDR": "10.0.0.9"}):
        assert portal.visitor_ip() == "10.0.0.9"


def test_the_gateway_relays_staff_managements_known_browser_cookie(app, monkeypatch):
    import http.client
    import io
    sent = {}

    class Up:
        def open(self, req, timeout=None):
            sent.update({k.lower(): v for k, v in req.header_items()})
            msg = http.client.HTTPMessage()
            msg["Content-Type"] = "text/plain"
            msg["Set-Cookie"] = "stafconsult_session_known=v2; Path=/"
            resp = io.BytesIO(b"ok")
            resp.status, resp.headers = 200, msg
            return resp
    monkeypatch.setenv("STAFCONSULT_URL", "http://127.0.0.1:5999")
    monkeypatch.setattr(portal, "_opener", Up())
    c = app.test_client()
    c.set_cookie("portal", "stafconsult")
    c.set_cookie("stafconsult_session_known", "v1")
    c.set_cookie(app.config["SESSION_COOKIE_NAME"] + portal.KNOWN_SUFFIX, "main-only")
    r = c.get("/candidates")
    assert "stafconsult_session_known=v1" in sent.get("cookie", "") and "main-only" not in sent.get("cookie", "")
    assert any(h.startswith("stafconsult_session_known=v2") for h in r.headers.getlist("Set-Cookie"))


# ---------------------------------------------------------------- AUTH-4 /account counts like the sign-in

def test_account_password_check_is_counted(app, checks, clock):
    make_user(app, "u1")
    c = app.test_client()
    assert _login(c, "u1", "parola-123", ip="198.51.100.9").status_code == 302
    before = checks[0]
    codes = [c.post("/account", data={"old_password": f"bad{i}", "password": "nova-parola-1",
                                      "password2": "nova-parola-1"}, environ_base={"REMOTE_ADDR": "198.51.100.9"}
                    ).status_code for i in range(50)]
    assert checks[0] - before == auth.USER_FAILS  # before the fix: 50
    assert codes.count(429) == 50 - auth.USER_FAILS


def test_account_right_password_still_changes_it(app, clock):
    make_user(app, "u2")
    c = app.test_client()
    _login(c, "u2", "parola-123", ip="198.51.100.10")
    r = c.post("/account", data={"old_password": "parola-123", "password": "nova-parola-1",
                                 "password2": "nova-parola-1"}, environ_base={"REMOTE_ADDR": "198.51.100.10"})
    assert r.status_code == 302
    assert _row(app, "user", "u2|198.51.100.10") is None
    assert _row(app, "ip", "198.51.100.10")[0] == 0


# ---------------------------------------------------------------- AUTH-5 a refused attempt only reads

def test_a_refused_attempt_takes_no_write_lock(app, monkeypatch, clock):
    make_user(app, "boss")
    c = app.test_client()
    for i in range(auth.USER_FAILS):
        _login(c, "boss", f"w{i}", ip="198.51.100.11")
    calls = []
    real = auth._begin_write
    monkeypatch.setattr(auth, "_begin_write", lambda d: (calls.append(1), real(d)))
    assert _login(c, "boss", "parola-123", ip="198.51.100.11").status_code == 429
    assert calls == []  # before the fix: 1


def test_the_lock_is_checked_again_inside_the_write(app, monkeypatch, clock):
    """Two attempts that both pass the first (read-only) check: the second is still judged inside the write."""
    make_user(app, "boss")
    c = app.test_client()
    for i in range(auth.USER_FAILS - 1):
        _login(c, "boss", f"w{i}", ip="198.51.100.12")
    real = auth._wait_seconds
    first = [True]

    def stale_first(d, keys, now, known=False):
        if first[0] and not d.in_transaction:  # the read-only check sees the state before a racing attempt
            first[0] = False
            _login_racing()
            return 0
        return real(d, keys, now, known)

    def _login_racing():
        monkeypatch.setattr(auth, "_wait_seconds", real)
        _login(app.test_client(), "boss", "w-race", ip="198.51.100.12")
        monkeypatch.setattr(auth, "_wait_seconds", stale_first)
    monkeypatch.setattr(auth, "_wait_seconds", stale_first)
    assert _login(c, "boss", "parola-123", ip="198.51.100.12").status_code == 429
