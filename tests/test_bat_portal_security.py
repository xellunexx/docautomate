"""Battery, portal group: the e-mail code and its limits hold under parallel requests (S1-01, S1-02), malformed
input is refused instead of a server error (S1-06), opening a link never signs another employer out and does not
pile up sessions (S1-07), and the portal's security promises each have a test that a regression turns red
(S9-03 logout, S9-04 new cookie after the code, S9-05 hostile `back`, S9-09 expired full link, D10-06 cache).
All data is invented."""
import threading
import time
from datetime import date, timedelta

from test_lease_portal import csrf_of, db, lapp, portal, reserve, seed, staff  # noqa: F401 (fixtures)

from docautomate import lease_notify, lease_portal

COOKIE = "naem_sid"


def sid_of(c):
    return c.get_cookie(COOKIE, path="/naem").value


def browser(app, sid):
    c = app.test_client()
    c.set_cookie(COOKIE, sid, path="/naem")
    return c


def opened(app, token):
    """A browser that opened the link and asked for a code, but did not enter it yet."""
    c = app.test_client()
    c.get(f"/naem/l/{token}")
    csrf = csrf_of(c.get("/naem/kod").get_data(as_text=True))
    return c, csrf


def burst(n, fn):
    out, threads = [], []
    lock = threading.Lock()

    def run(i):
        r = fn(i)
        with lock:
            out.append(r)
    for i in range(n):
        threads.append(threading.Thread(target=run, args=(i,)))
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    return out


# ------------------------------------------------------------------------------- S1-01 and S1-02: races

def test_parallel_wrong_codes_get_no_more_guesses_than_the_limit(lapp, monkeypatch):
    ns = seed(lapp)
    c, csrf = opened(lapp, ns.ta)
    c.post("/naem/kod/izprati", data={"csrf": csrf})
    sid = sid_of(c)
    real = lease_portal.hmac.compare_digest

    def slow(a, b):                       # widens the window between reading the code and counting the attempt
        time.sleep(0.03)
        return real(a, b)
    monkeypatch.setattr(lease_portal.hmac, "compare_digest", slow)
    conn = db(lapp)
    right = conn.execute("SELECT code_plain FROM a3_portal_code").fetchone()[0]
    conn.close()
    wrong = "000000" if right != "000000" else "111111"
    texts = burst(20, lambda i: browser(lapp, sid).post("/naem/kod", data={"csrf": csrf, "code": wrong})
                  .get_data(as_text=True))
    compared = sum("Грешен код" in t for t in texts)
    conn = db(lapp)
    attempts = conn.execute("SELECT attempts FROM a3_portal_code").fetchone()[0]
    conn.close()
    assert compared <= 5 and attempts <= 5, (compared, attempts)
    r = browser(lapp, sid).post("/naem/kod", data={"csrf": csrf, "code": right})
    assert r.status_code == 200 and "изтекъл" in r.get_data(as_text=True)    # the code is spent, even the right one


def test_a_burst_of_code_requests_stays_within_the_hourly_limit(lapp, monkeypatch):
    ns = seed(lapp)
    c, csrf = opened(lapp, ns.ta)
    sid = sid_of(c)
    real = lease_notify.mail_ready

    def slow(conn):                       # widens the window between counting the codes and adding one
        time.sleep(0.03)
        return real(conn)
    monkeypatch.setattr(lease_notify, "mail_ready", slow)
    codes = burst(20, lambda i: browser(lapp, sid).post("/naem/kod/izprati", data={"csrf": csrf}).status_code)
    assert set(codes) == {302}
    conn = db(lapp)
    made = conn.execute("SELECT count(*) FROM a3_portal_code WHERE link_id=?", (ns.la,)).fetchone()[0]
    conn.close()
    assert made == 5                                                      # codes_per_hour, not one per request


def test_a_wrong_code_still_says_how_many_tries_are_left(lapp):
    ns = seed(lapp)
    c, csrf = opened(lapp, ns.ta)
    c.post("/naem/kod/izprati", data={"csrf": csrf})
    texts = [c.post("/naem/kod", data={"csrf": csrf, "code": "abc"}).get_data(as_text=True) for _ in range(6)]
    assert "Остават 4 опита" in texts[0] and "Остават 1 опита" in texts[3]
    assert "Поискайте нов код" in texts[4] and "изтекъл" in texts[5]


# ------------------------------------------------------------------------------- S1-06: malformed input

def test_a_worker_id_sqlite_cannot_hold_is_refused_not_a_server_error(lapp):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    for raw in ("99999999999999999999", "-1", "0", str(2 ** 63)):
        r = reserve(a, raw)
        assert r.status_code == 302 and r.headers["Location"].endswith("/naem/"), raw
        assert "Изберете поне един работник" in a.get("/naem/").get_data(as_text=True)


def test_a_back_address_with_a_line_break_goes_home(lapp):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    for back in ("/naem/\r\nX-Injected: 1", "/naem/\x00", "/naem/\\evil.example"):
        r = a.post("/naem/rezervacia", data={"csrf": a.csrf, "back": back})
        assert r.status_code == 302 and r.headers["Location"] == "/naem/" and "X-Injected" not in r.headers, back


# ------------------------------------------------------------------------------- S9-05: hostile back

def test_the_reservation_form_never_sends_the_browser_to_another_site(lapp):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    for back in ("https://evil.example/naem/", "//evil.example/naem/", "/leasing", "/naem", "", "javascript:x"):
        r = a.post("/naem/rezervacia", data={"csrf": a.csrf, "back": back})
        assert r.status_code == 302 and r.headers["Location"] == "/naem/", back
    r = a.post("/naem/rezervacia", data={"csrf": a.csrf, "back": "/naem/?view=b"})
    assert r.headers["Location"] == "/naem/?view=b"                     # a portal page is kept


# ------------------------------------------------------------------------------- S1-07: opening a link

def test_opening_another_link_does_not_sign_this_browser_out(lapp):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    before = sid_of(a)
    r = a.get(f"/naem/l/{ns.tb}")                                        # e.g. a link someone else sent
    assert r.status_code == 200 and "Отворихте друг линк" in r.get_data(as_text=True)
    assert COOKIE not in r.headers.get("Set-Cookie", "")
    assert sid_of(a) == before and a.get("/naem/").status_code == 200
    assert "Хотел Алфа" in a.get("/naem/").get_data(as_text=True)
    # a forged „Продължи“ without the session's token changes nothing
    r = a.post(f"/naem/l/{ns.tb}", data={"csrf": "x"})
    assert r.status_code == 400 and a.get("/naem/").status_code == 200
    # the employer's own „Продължи“ switches: the old session ends, the new link asks for its code
    r = a.post(f"/naem/l/{ns.tb}", data={"csrf": a.csrf})
    assert r.status_code == 302 and r.headers["Location"].endswith("/naem/kod")
    assert browser(lapp, before).get("/naem/").status_code == 403


def test_opening_the_same_link_again_reuses_the_session(lapp):
    ns = seed(lapp)
    c = lapp.test_client()
    for _ in range(5):
        r = c.get(f"/naem/l/{ns.ta}")
        assert r.status_code == 302 and r.headers["Location"].endswith("/naem/kod")
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_portal_session WHERE link_id=?", (ns.la,)).fetchone()[0] == 1
    conn.close()


def test_new_sessions_per_link_and_address_are_limited(lapp):
    ns = seed(lapp)
    for _ in range(lease_portal.SESSIONS_PER_HOUR):
        assert lapp.test_client().get(f"/naem/l/{ns.ta}").status_code == 302
    r = lapp.test_client().get(f"/naem/l/{ns.ta}")
    assert r.status_code == 429 and COOKIE not in r.headers.get("Set-Cookie", "")
    assert lapp.test_client().get(f"/naem/l/{ns.tb}").status_code == 302          # another link is not affected


def test_the_address_is_not_taken_from_a_header_the_visitor_sent(lapp, monkeypatch):
    ns = seed(lapp)
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")  # battery 3 AUTH-3: behind the gateway, as on the server;
    # only there a loopback Cf-Connecting-Ip is the gateway's own
    monkeypatch.setenv("PORTAL_HOSTS", "portal.example")
    spoof = {"Cf-Connecting-Ip": "198.51.100.9", "X-Forwarded-For": "198.51.100.9, 203.0.113.5"}
    lapp.test_client().get(f"/naem/l/{ns.ta}", headers={**spoof, "Host": "portal.example"})
    lapp.test_client().get(f"/naem/l/{ns.tb}", headers={"Cf-Connecting-Ip": "198.51.100.10", "Cf-Ray": "r1"})
    lapp.test_client().get(f"/naem/l/{ns.ta}", headers={"Cf-Connecting-Ip": "198.51.100.11"})
    conn = db(lapp)
    ips = [r[0] for r in conn.execute("SELECT ip FROM a3_portal_session ORDER BY id")]
    conn.close()
    # behind the web server: the address it appended; through the tunnel: Cloudflare's; a loopback request with
    # Cf-Connecting-Ip and no PORTAL_HOSTS address is the gateway in front (proxy() sets it, the browser's copy is
    # dropped): its value, as portal.visitor_ip() and the staff login limits take it (S1-05)
    assert ips == ["203.0.113.5", "198.51.100.10", "198.51.100.11"]


# ------------------------------------------------------------------------------- S9-03, S9-04, S9-09

def test_logout_ends_the_session_on_the_server(lapp):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    sid = sid_of(a)
    assert a.post("/naem/izhod", data={"csrf": a.csrf}).status_code == 200
    assert browser(lapp, sid).get("/naem/").status_code == 403         # a kept copy of the cookie is worthless
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_portal_session WHERE sid_hash=?",
                        (lease_portal.sha(sid),)).fetchone()[0] == 0
    conn.close()


def test_the_cookie_changes_when_the_code_is_confirmed(lapp):
    ns = seed(lapp)
    c, csrf = opened(lapp, ns.ta)
    planted = sid_of(c)
    c.post("/naem/kod/izprati", data={"csrf": csrf})
    conn = db(lapp)
    code = conn.execute("SELECT code_plain FROM a3_portal_code").fetchone()[0]
    conn.close()
    r = c.post("/naem/kod", data={"csrf": csrf, "code": code})
    assert r.status_code == 302 and COOKIE + "=" in r.headers["Set-Cookie"]
    assert sid_of(c) != planted and c.get("/naem/").status_code == 200
    assert browser(lapp, planted).get("/naem/").status_code == 403      # the value set before the code is dead


def test_an_expired_full_link_closes_the_portal(lapp):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    sid = sid_of(a)
    assert a.get("/naem/").status_code == 200
    conn = db(lapp)
    conn.execute("UPDATE a3_link SET valid_until=? WHERE id=?", ((date.today() - timedelta(days=1)).isoformat(), ns.la))
    conn.commit()
    conn.close()
    assert a.get("/naem/").status_code == 403
    assert lapp.test_client().get(f"/naem/l/{ns.ta}").status_code == 404
    conn = db(lapp)
    conn.execute("UPDATE a3_link SET valid_until=? WHERE id=?", (date.today().isoformat(), ns.la))   # the last day
    conn.commit()
    conn.close()
    assert browser(lapp, sid).get("/naem/").status_code == 200           # (the 403 above dropped a's cookie)


# ------------------------------------------------------------------------------- D10-06: the 1-hour cache

def test_portal_files_are_cached_for_one_hour_and_pages_never(lapp):
    ns = seed(lapp)
    c = lapp.test_client()
    for name in ("help.js", "lease-runway.js", "lease-runway.css", "lease.css"):
        r = c.get(f"/naem/static/{name}")
        cc = r.headers["Cache-Control"]
        assert r.status_code == 200 and "max-age=3600" in cc and "no-store" not in cc, (name, cc)
    assert c.get("/naem/static/nothing.js").headers["Cache-Control"] == "no-store"
    a = portal(lapp, ns.ta)
    assert a.get("/naem/").headers["Cache-Control"] == "no-store"
