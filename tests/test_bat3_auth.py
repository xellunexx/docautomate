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
    assert _row(app, "ip", "198.51.100.10") is None  # the row this attempt made is gone again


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


# ---------------------------------------------------------------- review round 3

def _full_row(app, kind, key):
    conn = connect(Path(app.config["DATABASE"]))
    try:
        row = conn.execute("SELECT failures, last_at, locked_until FROM login_throttle WHERE kind=? AND key=?",
                           (kind, key)).fetchone()
        return tuple(row) if row else None
    finally:
        conn.close()


def test_a_good_sign_in_past_the_address_limit_locks_nobody_and_keeps_the_forget_window(app, clock):
    """REV-AUTH-1: at IP_FAILS or more with the lock expired, a good sign-in leaves the address counter exactly as it
    found it (no new lock, last_at not moved), so the next colleague with the right password goes straight in."""
    office = "198.51.100.8"
    make_user(app, "boris")
    make_user(app, "vesela")
    for i in range(auth.IP_FAILS):  # colleagues' typos, other names
        _login(app.test_client(), f"typo{i}", "x", ip=office)
    clock[0] += auth.LOCK_BASE + 1  # the lock of the last typo is over
    before = _full_row(app, "ip", office)
    assert before[0] == auth.IP_FAILS and before[2] < clock[0]
    assert _login(app.test_client(), "boris", "parola-123", ip=office).status_code == 302
    assert _full_row(app, "ip", office) == before  # before the fix: (20, now, now+30) and last_at = now
    clock[0] += 5
    assert _login(app.test_client(), "vesela", "parola-123", ip=office).status_code == 302  # before the fix: 429
    assert _full_row(app, "ip", office) == before
    # good sign-ins never renew the forget window: an hour after the last typo the typos are forgotten
    for _ in range(3):
        clock[0] += auth.FORGET_AFTER / 4
        assert _login(app.test_client(), "boris", "parola-123", ip=office).status_code == 302
    clock[0] = before[1] + auth.FORGET_AFTER + 1
    _login(app.test_client(), "typo-late", "x", ip=office)
    assert _full_row(app, "ip", office)[0] == 1


def test_a_good_sign_in_alone_leaves_no_counter_behind(app, clock):
    make_user(app, "boris")
    assert _login(app.test_client(), "boris", "parola-123", ip="198.51.100.30").status_code == 302
    assert _full_row(app, "ip", "198.51.100.30") is None
    assert _full_row(app, "acct", "boris") is None


def test_an_attempt_counted_during_a_good_sign_in_stays_counted(app, monkeypatch, clock):
    """Another attempt counted between this one's count and its take-back keeps its own count."""
    office = "198.51.100.31"
    make_user(app, "boris")
    for i in range(3):
        _login(app.test_client(), f"typo{i}", "x", ip=office)
    real = auth.check_password_hash
    raced = []

    def racing(h, pw):
        if pw == "parola-123" and not raced:
            raced.append(1)
            _login(app.test_client(), "typo-race", "x", ip=office)
        return real(h, pw)
    monkeypatch.setattr(auth, "check_password_hash", racing)
    assert _login(app.test_client(), "boris", "parola-123", ip=office).status_code == 302
    assert raced and _full_row(app, "ip", office)[0] == 4


def _attack_past_ceiling(app):
    for a in range(auth.ACCT_FAILS + 5):
        _login(app.test_client(), "boss", "wrong", ip=f"198.51.100.{a + 1}")


def test_a_new_password_voids_every_known_browser_mark(app, clock):
    """REV-AUTH-2: the mark is signed together with a digest of the password hash and the active flag."""
    from werkzeug.security import generate_password_hash
    make_user(app, "boss", is_super=True)
    old = app.test_client()
    assert _login(old, "boss", "parola-123", ip="192.0.2.10").status_code == 302
    conn = connect(Path(app.config["DATABASE"]))
    try:  # however the password changes (/users, /account, a script), the stored hash is what changes
        conn.execute("UPDATE app_user SET password_hash=? WHERE username='boss'",
                     (generate_password_hash("nova-parola-1"),))
        conn.commit()
    finally:
        conn.close()
    _attack_past_ceiling(app)
    assert _login(old, "boss", "nova-parola-1", ip="192.0.2.11").status_code == 429  # before the fix: 302


def test_a_stopped_user_s_mark_no_longer_counts(app):
    make_user(app, "boss", is_super=True)
    c = app.test_client()
    assert _login(c, "boss", "parola-123", ip="192.0.2.10").status_code == 302
    mark = c.get_cookie(app.config["SESSION_COOKIE_NAME"] + portal.KNOWN_SUFFIX).value
    conn = connect(Path(app.config["DATABASE"]))
    try:
        u = dict(conn.execute("SELECT * FROM app_user WHERE username='boss'").fetchone())
    finally:
        conn.close()
    cookie = f"{app.config['SESSION_COOKIE_NAME']}{portal.KNOWN_SUFFIX}={mark}"
    with app.test_request_context("/login", headers={"Cookie": cookie}):
        assert auth._known_browser(u)
        assert not auth._known_browser(dict(u, is_active=0))
        assert not auth._known_browser(dict(u, id=u["id"] + 1))


def test_changing_your_own_password_keeps_this_browser_known(app, clock):
    make_user(app, "boss", is_super=True)
    c = app.test_client()
    assert _login(c, "boss", "parola-123", ip="192.0.2.10").status_code == 302
    r = c.post("/account", data={"old_password": "parola-123", "password": "nova-parola-1",
                                 "password2": "nova-parola-1"}, environ_base={"REMOTE_ADDR": "192.0.2.10"})
    assert r.status_code == 302
    c.post("/logout")
    _attack_past_ceiling(app)
    assert _login(c, "boss", "nova-parola-1", ip="192.0.2.12").status_code == 302


def test_cf_ray_on_the_gateway_without_trust_cf_is_warned_once(app, monkeypatch, caplog):
    """REV-AUTH-3: a Cloudflare tunnel in front of a gateway that was not told about it fails open (every visitor is
    127.0.0.1); the operator gets one WARNING naming DOCAUTOMATE_TRUST_CF."""
    monkeypatch.setattr(portal, "_cf_warned", False)
    c = app.test_client()
    hdr = {"Cf-Ray": "abc", "Cf-Connecting-Ip": "198.51.100.4"}
    with caplog.at_level("WARNING"):
        c.get("/login", headers=hdr, environ_base={"REMOTE_ADDR": "127.0.0.1"})
        c.get("/login", headers=hdr, environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert sum("DOCAUTOMATE_TRUST_CF" in m for m in caplog.messages) == 1


@pytest.mark.parametrize("env,addr,hdr", [
    ({"DOCAUTOMATE_TRUST_CF": "1"}, "127.0.0.1", {"Cf-Ray": "abc"}),  # declared tunnel
    ({}, "192.168.1.5", {"Cf-Ray": "abc"}),  # a browser on the network sending the header
    ({}, "127.0.0.1", {}),  # local use, no tunnel
])
def test_no_cf_warning_where_nothing_is_wrong(app, monkeypatch, caplog, env, addr, hdr):
    monkeypatch.setattr(portal, "_cf_warned", False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    with caplog.at_level("WARNING"):
        app.test_client().get("/login", headers=hdr, environ_base={"REMOTE_ADDR": addr})
    assert not any("DOCAUTOMATE_TRUST_CF" in m for m in caplog.messages)


@pytest.mark.parametrize("proto,secure", [("http", False), ("https", True)])
def test_the_known_mark_is_secure_only_over_https(app, monkeypatch, proto, secure):
    """REV-AUTH-4: behind the gateway an office browser on plain http is relayed with Cf-Connecting-Ip (via_tunnel
    is True), but X-Forwarded-Proto says http; a Secure cookie would be dropped by the browser."""
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")
    make_user(app, "boss", is_super=True)
    r = app.test_client().post("/login", data={"username": "boss", "password": "parola-123"},
                               headers={"Cf-Connecting-Ip": "192.168.1.5", "Cf-Ray": "docautomate",
                                        "X-Forwarded-Proto": proto},
                               environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert r.status_code == 302
    known = [h for h in r.headers.getlist("Set-Cookie")
             if h.startswith(app.config["SESSION_COOKIE_NAME"] + portal.KNOWN_SUFFIX)]
    assert known and ("Secure" in known[0]) is secure


def test_https_visitor_follows_the_relayed_scheme(app, monkeypatch):
    from docautomate import lease_portal
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")
    relay = {"Cf-Connecting-Ip": "192.168.1.5", "Cf-Ray": "docautomate"}
    for proto, want in (("http", False), ("https", True)):
        with app.test_request_context("/naem/x", headers=dict(relay, **{"X-Forwarded-Proto": proto}),
                                      environ_base={"REMOTE_ADDR": "127.0.0.1"}):
            assert portal.https_visitor() is want and lease_portal._secure() is want
    # a browser on the network cannot claim https: its X-Forwarded-Proto is not believed
    with app.test_request_context("/", headers={"X-Forwarded-Proto": "https"},
                                  environ_base={"REMOTE_ADDR": "192.168.1.5"}):
        assert portal.https_visitor() is False
    with app.test_request_context("https://x.example/", environ_base={"REMOTE_ADDR": "192.168.1.5"}):
        assert portal.https_visitor() is True


# ---------------------------------------------------------------- review round 4

class _Upstream:
    """Stands in for the Staff Management instance behind the gateway: records the headers it was sent."""

    def __init__(self):
        self.sent = {}

    def open(self, req, timeout=None):
        import http.client
        import io
        self.sent = {k.lower(): v for k, v in req.header_items()}
        msg = http.client.HTTPMessage()
        msg["Content-Type"] = "text/plain"
        resp = io.BytesIO(b"ok")
        resp.status, resp.headers = 200, msg
        return resp


@pytest.mark.parametrize("proto", ["http", "https"])
def test_the_gateway_relays_the_scheme_it_worked_out(app, monkeypatch, proto):
    """R3-AUTH-A: a tunnel visitor (the web server for a PORTAL_HOSTS address) on plain http reaches /naem through the
    gateway; Staff Management must hear http, or its cookies are Secure and the browser drops them."""
    up = _Upstream()
    monkeypatch.setenv("PORTAL_HOSTS", "staffconsult.example")
    monkeypatch.setenv("STAFCONSULT_URL", "http://127.0.0.1:5999")
    monkeypatch.setattr(portal, "_opener", up)
    r = app.test_client().get("/naem/link-x", headers={"Host": "staffconsult.example",
                                                        "X-Forwarded-For": "203.0.113.70",
                                                        "X-Forwarded-Proto": proto},
                              environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert r.status_code == 200
    assert up.sent.get("x-forwarded-proto") == proto  # before the fix: always https behind the tunnel
    assert up.sent.get("cf-connecting-ip") == "203.0.113.70"


def _ip_row(app, ip):
    conn = connect(Path(app.config["DATABASE"]))
    try:
        row = conn.execute("SELECT failures, last_at, locked_until FROM login_throttle WHERE kind='ip' AND key=?",
                           (ip,)).fetchone()
        return tuple(row) if row else None
    finally:
        conn.close()


def _during_the_check_of(monkeypatch, password, colleague):
    """While the password check of `password` runs, `colleague` signs in from another thread; the check returns only
    once the colleague's request has reached its own password check or has been answered."""
    import threading
    real = auth.check_password_hash
    out, started, answered = {}, threading.Event(), threading.Event()

    def checking(h, pw):
        if pw == password and "code" not in out and not started.is_set():
            started.set()
            t = threading.Thread(target=lambda: (out.update(code=colleague()), answered.set()))
            t.start()
            out["thread"] = t
            answered.wait(0.5)  # the colleague is answered at once (before the fix: 429) or waits for this check
        return real(h, pw)
    monkeypatch.setattr(auth, "check_password_hash", checking)
    return out


def test_a_good_sign_in_in_flight_does_not_lock_out_a_colleague(app, monkeypatch, clock):
    """R3-AUTH-C: the address counter is at IP_FAILS-1; while one colleague's good sign-in is being checked, another
    colleague signs in with the right password from the same office. Before the fix the first reservation wrote the
    lock and the second got 429."""
    office = "198.51.100.40"
    make_user(app, "boris")
    make_user(app, "vesela")
    for i in range(auth.IP_FAILS - 1):
        _login(app.test_client(), f"typo{i}", "x", ip=office)
    before = _ip_row(app, office)
    out = _during_the_check_of(monkeypatch, "parola-123",
                               lambda: _login(app.test_client(), "vesela", "parola-123", ip=office).status_code)
    assert _login(app.test_client(), "boris", "parola-123", ip=office).status_code == 302
    out["thread"].join(10)
    assert out.get("code") == 302
    assert _ip_row(app, office) == before  # both took back only their own count: no lock, last_at not moved


def test_a_failure_in_flight_still_decides_for_the_attempt_behind_it(app, monkeypatch, clock):
    """The check-then-count guarantee holds: at IP_FAILS-1, a wrong password in flight that ends in a failure locks
    the address, and the attempt that came in during its check is refused, not checked."""
    office = "198.51.100.41"
    make_user(app, "vesela")
    for i in range(auth.IP_FAILS - 1):
        _login(app.test_client(), f"typo{i}", "x", ip=office)
    out = _during_the_check_of(monkeypatch, "wrong-last",
                               lambda: _login(app.test_client(), "vesela", "parola-123", ip=office).status_code)
    assert _login(app.test_client(), "attacker", "wrong-last", ip=office).status_code == 200
    out["thread"].join(10)
    assert out.get("code") == 429
    failures, _, locked = _ip_row(app, office)
    assert failures == auth.IP_FAILS and locked > clock[0]


def test_overlapping_good_sign_ins_leave_the_counter_as_they_found_it(app, monkeypatch, clock):
    """R3-AUTH-B: two good sign-ins overlap and the first one counted is the first one taken back (the second is
    counted during the first one's check and still checking when the first ends). Before: the reservation wrote
    last_at, the first take-back found a row it had not written and kept that last_at, so overlapping good sign-ins
    renewed the forget window (and, past the limit, could renew a lock)."""
    import threading
    office = "198.51.100.42"
    make_user(app, "boris", password="parola-boris")
    make_user(app, "vesela", password="parola-vesela")
    for i in range(3):
        _login(app.test_client(), f"typo{i}", "x", ip=office)
    before = _ip_row(app, office)
    clock[0] += 600
    real = auth.check_password_hash
    out, vesela_checking, boris_done = {}, threading.Event(), threading.Event()

    def vesela():
        out["code"] = _login(app.test_client(), "vesela", "parola-vesela", ip=office).status_code

    def checking(h, pw):
        if pw == "parola-boris" and "thread" not in out:
            out["thread"] = threading.Thread(target=vesela)
            out["thread"].start()
            assert vesela_checking.wait(5)  # vesela is counted and in her own check
        elif pw == "parola-vesela":
            vesela_checking.set()
            boris_done.wait(5)  # boris is taken back first
        return real(h, pw)
    monkeypatch.setattr(auth, "check_password_hash", checking)
    assert _login(app.test_client(), "boris", "parola-boris", ip=office).status_code == 302
    boris_done.set()
    out["thread"].join(10)
    assert out.get("code") == 302
    assert _ip_row(app, office) == before  # before the fix: last_at moved to the sign-ins' time


def test_an_old_throttle_table_keeps_its_counters_and_gains_the_attempt_table(tmp_path):
    """A database made before the attempts in flight were tracked keeps its counters as they are; the attempts in
    flight get a table of their own."""
    import sqlite3
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.execute("CREATE TABLE candidate (id INTEGER PRIMARY KEY)")
    conn.execute("CREATE TABLE login_throttle (kind TEXT NOT NULL, key TEXT NOT NULL, failures INTEGER NOT NULL"
                 " DEFAULT 0, last_at REAL NOT NULL DEFAULT 0, locked_until REAL NOT NULL DEFAULT 0,"
                 " PRIMARY KEY (kind, key))")
    conn.execute("INSERT INTO login_throttle VALUES ('ip', '198.51.100.50', 3, 100.0, 0)")
    conn.commit()
    auth.init(conn)
    auth.init(conn)  # twice: nothing added the second time
    row = conn.execute("SELECT failures, last_at, locked_until FROM login_throttle").fetchone()
    attempts = conn.execute("SELECT count(*) FROM login_attempt").fetchone()[0]
    conn.close()
    assert row == (3, 100.0, 0) and attempts == 0


# ---------------------------------------------------------------- review round 5

def _attempts_in_flight(app):
    conn = connect(Path(app.config["DATABASE"]))
    try:
        return conn.execute("SELECT count(*) FROM login_attempt").fetchone()[0]
    finally:
        conn.close()


def _settle_hits(monkeypatch, make_error, times):
    """After the password check, the first `times` writes of the settlement raise make_error() (a write lock another
    writer holds past SQLite's busy timeout, or a fault in the settlement itself)."""
    real_check, real_begin = auth.check_password_hash, auth._begin_write
    state = {"checked": False, "left": times}

    def checking(h, pw):
        state["checked"] = True
        return real_check(h, pw)

    def begin(d):
        if state["checked"] and state["left"] > 0:
            state["left"] -= 1
            raise make_error()
        return real_begin(d)
    monkeypatch.setattr(auth, "check_password_hash", checking)
    monkeypatch.setattr(auth, "_begin_write", begin)
    return state


def test_a_settlement_that_cannot_get_the_write_lock_is_retried(app, monkeypatch, clock):
    """R4-AUTH-1: the settlement of a good sign-in meets a write lock held past the busy timeout. Before: the request
    raised 'database is locked' and the attempt stayed pending, so at IP_FAILS-1 every colleague waited 5 s and got
    429, and PENDING_STALE later counted the good sign-in as a failure. Now it is retried and nothing is left."""
    import sqlite3
    office = "198.51.100.70"
    make_user(app, "boris")
    make_user(app, "vesela")
    for i in range(auth.IP_FAILS - 1):
        _login(app.test_client(), f"typo{i}", "x", ip=office)
    before = _ip_row(app, office)
    monkeypatch.setattr(auth.time, "sleep", lambda s: None)  # the backoff between tries
    state = _settle_hits(monkeypatch, lambda: sqlite3.OperationalError("database is locked"), 1)
    assert _login(app.test_client(), "boris", "parola-123", ip=office).status_code == 302
    assert state["left"] == 0 and _attempts_in_flight(app) == 0
    monkeypatch.undo()
    assert _login(app.test_client(), "vesela", "parola-123", ip=office).status_code == 302
    assert _ip_row(app, office) == before


def test_a_settlement_that_keeps_failing_still_clears_its_own_attempt(app, monkeypatch, clock):
    """R4-AUTH-1: the settlement itself fails (not the lock). The request ends in an error, but the attempt's own
    reservation is cleared in a separate short write, so it neither blocks the office nor turns into a failure."""
    office = "198.51.100.71"
    make_user(app, "boris")
    make_user(app, "vesela")
    for i in range(auth.IP_FAILS - 1):
        _login(app.test_client(), f"typo{i}", "x", ip=office)
    before = _ip_row(app, office)
    monkeypatch.setattr(auth, "_fail_one", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("settle fault")))
    with pytest.raises(RuntimeError):
        _login(app.test_client(), "boris", "wrong", ip=office)
    assert _attempts_in_flight(app) == 0
    monkeypatch.undo()
    import time
    t0 = time.monotonic()
    assert _login(app.test_client(), "vesela", "parola-123", ip=office).status_code == 302
    assert time.monotonic() - t0 < 2  # before: waited PENDING_WAIT (5 s), then 429
    assert _ip_row(app, office) == before


def test_a_dead_check_goes_stale_on_its_own_at_a_busy_address(app, monkeypatch, clock):
    """R4-AUTH-2: a check whose process died never settles. Before: staleness was dated from the newest reservation at
    the key, so at an address signing in more often than PENDING_STALE the dead attempt stayed counted for good. Each
    reservation now has its own time: the dead one is dropped after PENDING_STALE, uncounted (its outcome is unknown)."""
    office = "198.51.100.72"
    make_user(app, "boris")
    for i in range(3):
        _login(app.test_client(), f"typo{i}", "x", ip=office)
    before = _ip_row(app, office)
    real_settle = auth._settle_attempt
    monkeypatch.setattr(auth, "_settle_attempt", lambda *a, **k: None)  # the process dies before settling
    _login(app.test_client(), "boris", "parola-123", ip=office)
    monkeypatch.setattr(auth, "_settle_attempt", real_settle)
    for _ in range(10):
        clock[0] += 100  # a sign-in every 100 s, less than PENDING_STALE apart
        assert _login(app.test_client(), "boris", "parola-123", ip=office).status_code == 302
    assert _attempts_in_flight(app) == 0
    assert _ip_row(app, office) == before  # before the fix: one more failure, still pending


def test_waiting_for_a_check_in_flight_takes_no_write_lock(app, monkeypatch, clock):
    """R4-AUTH-3: at IP_FAILS-1 a colleague arriving during another's check waits for its outcome. Before: each 20 ms
    poll took BEGIN IMMEDIATE (dozens per wait, competing with the staff's saves). Now the wait only reads; the write
    lock is taken once to count the attempt and once to settle it."""
    import threading
    import time
    office = "198.51.100.73"
    make_user(app, "boris")
    make_user(app, "vesela")
    for i in range(auth.IP_FAILS - 1):
        _login(app.test_client(), f"typo{i}", "x", ip=office)
    real_check, real_begin = auth.check_password_hash, auth._begin_write
    writes, out, vesela_waiting = {}, {}, threading.Event()

    def begin(d):
        writes[threading.get_ident()] = writes.get(threading.get_ident(), 0) + 1
        return real_begin(d)

    def vesela():
        out["ident"] = threading.get_ident()
        vesela_waiting.set()
        out["code"] = _login(app.test_client(), "vesela", "parola-123", ip=office).status_code

    def checking(h, pw):
        if "thread" not in out:
            out["thread"] = threading.Thread(target=vesela)
            out["thread"].start()
            vesela_waiting.wait(2)
            time.sleep(0.4)  # boris's check is slow; vesela waits for it
        return real_check(h, pw)
    monkeypatch.setattr(auth, "_begin_write", begin)
    monkeypatch.setattr(auth, "check_password_hash", checking)
    assert _login(app.test_client(), "boris", "parola-123", ip=office).status_code == 302
    out["thread"].join(10)
    assert out.get("code") == 302
    assert writes.get(out["ident"]) == 2  # before the fix: ~20
