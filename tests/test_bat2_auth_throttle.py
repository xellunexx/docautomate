"""Round 2, group auth: the sign-in lock is per (name, address) so a stranger cannot lock a colleague out
(AUTH-1); a good sign-in clears the address counter too (AUTH-2); the 30-day cap ends an old sign-in when the
cookie is used (AUTH-3); an attempt is counted before the password check, atomically, so a burst gets no
more guesses than the limit (AUTH-4)."""
import threading
from pathlib import Path

from conftest import make_user
from docautomate import auth
from docautomate.db import connect

ATTACKER, OWNER, OFFICE = "203.0.113.9", "198.51.100.7", "192.0.2.1"


def _login(c, user, pw, ip):
    return c.post("/login", data={"username": user, "password": pw}, environ_base={"REMOTE_ADDR": ip})


def _rows(app, sql, args=()):
    conn = connect(Path(app.config["DATABASE"]))
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def test_auth1_wrong_passwords_from_one_address_do_not_lock_the_owner_elsewhere(app, monkeypatch):
    make_user(app, "boss", is_super=True)
    monkeypatch.setattr(auth, "_now", lambda: 1_000_000.0)
    c = app.test_client()
    for i in range(auth.USER_FAILS):
        assert _login(c, "boss", f"wrong-{i}", ATTACKER).status_code == 200
    assert _login(c, "boss", "parola-123", ATTACKER).status_code == 429  # the guessing address is locked
    assert _login(app.test_client(), "boss", "parola-123", OWNER).status_code == 302  # the owner is not


def test_auth1_the_lock_still_holds_for_the_name_at_that_address_across_case(app, monkeypatch):
    make_user(app, "boss", is_super=True)
    monkeypatch.setattr(auth, "_now", lambda: 1_000_000.0)
    c = app.test_client()
    for i in range(auth.USER_FAILS):
        _login(c, "Boss" if i % 2 else "boss", f"wrong-{i}", ATTACKER)
    assert _login(c, "BOSS", "parola-123", ATTACKER).status_code == 429


def test_auth2_a_good_sign_in_takes_back_only_its_own_attempt(app, monkeypatch):
    """Battery 3 AUTH-2: a good sign-in no longer wipes the address counter (one known account must not reset the
    count for guessing the others); it takes back only its own attempt, so it never pushes the office into a lock."""
    make_user(app, "boss", is_super=True)
    monkeypatch.setattr(auth, "_now", lambda: 2_000_000.0)
    c = app.test_client()
    for i in range(auth.IP_FAILS - 1):  # typos by many colleagues behind one office address
        _login(c, f"nobody{i}", "x", OFFICE)
    assert _login(c, "boss", "parola-123", OFFICE).status_code == 302
    assert [tuple(r) for r in _rows(app, "SELECT failures, last_at, locked_until FROM login_throttle"
                                    " WHERE kind='ip' AND key=?", (OFFICE,))] \
        == [(auth.IP_FAILS - 1, 2_000_000.0, 0)]
    assert _login(app.test_client(), "boss", "parola-123", OFFICE).status_code == 302  # and again


def test_auth3_a_sign_in_older_than_the_cap_ends_when_the_cookie_is_used(app):
    make_user(app, "boss", is_super=True)
    c = app.test_client()
    assert _login(c, "boss", "parola-123", OWNER).status_code == 302
    assert c.get("/candidates").status_code == 200
    conn = connect(Path(app.config["DATABASE"]))
    conn.execute("UPDATE app_session SET created_at=datetime('now','localtime',?)",
                 (f"-{auth.SESSION_MAX_DAYS - 1} days",))
    conn.commit()
    assert c.get("/candidates").status_code == 200  # inside the cap: still signed in
    conn.execute("UPDATE app_session SET created_at=datetime('now','localtime',?)",
                 (f"-{auth.SESSION_MAX_DAYS + 1} days",))
    conn.commit()
    conn.close()
    r = c.get("/candidates")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_auth4_a_burst_gets_no_more_password_checks_than_the_limit(app, monkeypatch):
    make_user(app, "boss", is_super=True)
    monkeypatch.setattr(auth, "_now", lambda: 3_000_000.0)
    real, checks, lock = auth.check_password_hash, [0], threading.Lock()

    def slow_check(h, pw):
        with lock:
            checks[0] += 1
        threading.Event().wait(0.3)  # every request in flight overlaps the others' checks
        return real(h, pw)

    monkeypatch.setattr(auth, "check_password_hash", slow_check)
    n, codes, gate = 12, [], threading.Barrier(12)

    def go(i):
        c = app.test_client()
        gate.wait()
        codes.append(_login(c, "boss", f"wrong-{i}", ATTACKER).status_code)

    ts = [threading.Thread(target=go, args=(i,)) for i in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert checks[0] == auth.USER_FAILS
    assert sorted(codes) == [200] * auth.USER_FAILS + [429] * (n - auth.USER_FAILS)


def test_auth4_the_right_password_works_on_the_last_allowed_attempt(app, monkeypatch):
    make_user(app, "boss", is_super=True)
    monkeypatch.setattr(auth, "_now", lambda: 4_000_000.0)
    c = app.test_client()
    for i in range(auth.USER_FAILS - 1):
        _login(c, "boss", f"wrong-{i}", ATTACKER)
    # the reservation of this attempt reaches the limit, yet the correct password still signs in
    assert _login(c, "boss", "parola-123", ATTACKER).status_code == 302
    # battery 3 AUTH-2: the name|address row goes; the address and name-anywhere rows keep the 4 earlier failures
    assert _rows(app, "SELECT * FROM login_throttle WHERE kind='user'") == []
    got = sorted((r[0], r[2], r[4]) for r in _rows(app, "SELECT * FROM login_throttle"))
    assert got == [("acct", auth.USER_FAILS - 1, 0), ("ip", auth.USER_FAILS - 1, 0)]
