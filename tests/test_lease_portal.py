"""Leasing, Stage 1: the employer portal and the staff side of contracts, links and reservations.

The security requirements of the brief (docs/leasing.md §5) each have a test here: link token, e-mail code, the
portal's own cookie, scoping by employer (404 for another employer's rows), the allow-list of worker fields,
CSRF and POST-only changes, and one winner when two employers reserve the same worker at the same moment.
All data is invented."""
import json
import re
import sqlite3
import threading
from datetime import date, timedelta
from pathlib import Path

import pytest

from conftest import make_user
from docautomate.app import create_app
from docautomate.db import connect
from docautomate.lease_portal import sha

# The portal's Content-Security-Policy, written out (docs/leasing.md §5): no inline script, no eval, no other site.
# Tests compare with this literal, never with lease_portal.CSP, so a change to the constant turns them red.
PORTAL_CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
              "font-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'; object-src 'none'")


def csp_directives(header: str) -> dict:
    return {p.split()[0]: p.split()[1:] for p in (x.strip() for x in header.split(";")) if p}


# values that must never reach a portal page (passport, phone, address, ЛНЧ, the Cyrillic name, pay rate)
SECRETS = {"passport": "PZ9988776", "phone": "0899123456", "address": "ул. Скрита 7", "lnch": "1002003004",
           "cyr": "Рамеш Кумарски", "pay": "3,21"}


@pytest.fixture
def lapp(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCAUTOMATE_LEASING", "1")
    return create_app(data_dir=tmp_path / "data", testing=True)


@pytest.fixture
def staff(lapp):
    make_user(lapp, "admin", "Админ Тестов", is_super=True)
    c = lapp.test_client()
    assert c.post("/login", data={"username": "admin", "password": "parola-123"}).status_code == 302
    return c


def db(app):
    return connect(Path(app.config["DATABASE"]))


class NS(dict):
    __getattr__ = dict.__getitem__


def seed(app) -> NS:
    """Employer of record, two client employers with signed contracts and links, five workers."""
    conn = db(app)
    ns = NS()
    emp = "INSERT INTO employer (name, eik, address, rep_name, phone, email) VALUES (?,?,?,?,?,?)"
    ns["eor"] = conn.execute(emp, ("Работодател по договор ООД", "200000001", "София", "Иван Иванов", "02", "r@example.com")).lastrowid
    ns["a"] = conn.execute(emp, ("Хотел Алфа ЕООД", "200000002", "Варна", "Петър Петров", "052", "a@example.com")).lastrowid
    ns["b"] = conn.execute(emp, ("Ресторант Бета ООД", "200000003", "Бургас", "Мария Маринова", "056", "b@example.com")).lastrowid
    conn.execute("INSERT INTO a3_client (employer_id, contact_email, public_label) VALUES (?, 'a@example.com', 'Хотел, Варна')", (ns.a,))
    conn.execute("INSERT INTO a3_client (employer_id, contact_email, public_label) VALUES (?, 'b@example.com', 'Ресторант, Бургас')", (ns.b,))
    w = ("INSERT INTO candidate (name_lat, name_cyr, gender, birth_date, passport_no, phone, address_bg, lnch, status,"
         " arrival_date, employer_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)")
    ns["ramesh"] = conn.execute(w, ("Ramesh Kumar", SECRETS["cyr"], "M", "1994-03-12", SECRETS["passport"], SECRETS["phone"],
                                    SECRETS["address"], SECRETS["lnch"], "Пристигане България", "2026-01-10", ns.eor)).lastrowid
    ns["sunita"] = conn.execute(w, ("Sunita Rai", "Сунита Рай", "F", "1992-05-19", "PX1111111", "", "", "", "Работещ", None, ns.eor)).lastrowid
    ns["mohammed"] = conn.execute(w, ("Mohammed Islam", "Мохамед Ислам", "M", "2000-01-07", "PX2222222", "", "", "", "Изпратен легализация",
                                      (date.today() + timedelta(days=40)).isoformat(), ns.eor)).lastrowid
    ns["gone"] = conn.execute(w, ("Gone Worker", "Напуснал Работник", "M", "1990-01-01", "PX3333333", "", "", "", "Отказ", None, ns.eor)).lastrowid
    ns["anil"] = conn.execute(w, ("Anil Sharma", "Анил Шарма", "M", "1996-11-03", "PX4444444", "", "", "", "Работещ", None, ns.eor)).lastrowid
    conn.execute("INSERT INTO a3_worker (candidate_id, profession, experience, languages) VALUES (?, 'Готвач', '7 г. в кухня', 'хинди, английски')", (ns.ramesh,))
    conn.execute("INSERT INTO a3_worker (candidate_id, profession) VALUES (?, 'Камериерка')", (ns.sunita,))
    conn.execute("INSERT INTO a3_worker (candidate_id, profession) VALUES (?, 'Помощник-готвач')", (ns.anil,))
    con = "INSERT INTO a3_contract (employer_id, number, status, signed_date, payment_term_days) VALUES (?,?,'signed','2026-12-01',15)"
    ns["ca"] = conn.execute(con, (ns.a, "Д-А1")).lastrowid
    ns["cb"] = conn.execute(con, (ns.b, "Д-Б1")).lastrowid
    conn.execute("INSERT INTO a3_contract_rate (contract_id, position, hour_type, rate) VALUES (?, 'Готвач', '', '10.00')", (ns.ca,))
    link = "INSERT INTO a3_link (contract_id, employer_id, token_hash, token_tail, contact_email) VALUES (?,?,?,?,?)"
    ns["ta"], ns["tb"] = "A" * 43, "B" * 43
    ns["la"] = conn.execute(link, (ns.ca, ns.a, sha(ns.ta), ns.ta[-6:], "a@example.com")).lastrowid
    ns["lb"] = conn.execute(link, (ns.cb, ns.b, sha(ns.tb), ns.tb[-6:], "b@example.com")).lastrowid
    conn.commit()
    conn.close()
    return ns


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def portal(app, token, headers=None):
    """A browser that opened the link and confirmed the e-mail code (no mail set up: staff read the code)."""
    c = app.test_client()
    r = c.get(f"/naem/l/{token}", headers=headers or {})
    assert r.status_code == 302 and r.headers["Location"].endswith("/naem/kod")
    csrf = csrf_of(c.get("/naem/kod").get_data(as_text=True))
    c.post("/naem/kod/izprati", data={"csrf": csrf})
    conn = db(app)
    code = conn.execute("SELECT code_plain FROM a3_portal_code ORDER BY id DESC LIMIT 1").fetchone()[0]
    conn.close()
    r = c.post("/naem/kod", data={"csrf": csrf, "code": code})
    assert r.status_code == 302 and r.headers["Location"].endswith("/naem/"), r.get_data(as_text=True)
    c.csrf = csrf
    return c



def hint_of(html: str):
    return json.loads(re.search(r'<script id="help-data" type="application/json">(.*?)</script>', html, re.S).group(1))["hint"]


def test_the_portal_offers_the_one_time_hint_only_after_the_email_code(lapp, staff):
    """„Първи път тук?“ is spent where it is shown: not on the code page, and an office login in the same browser
    does not count as signed in to the portal."""
    ns = seed(lapp)
    staff.get(f"/naem/l/{ns.ta}")
    assert hint_of(staff.get("/naem/kod").get_data(as_text=True)) is False
    c = portal(lapp, ns.tb)
    assert hint_of(c.get("/naem/").get_data(as_text=True)) is True

def reserve(c, worker_id, start=None, duration="months:3", **extra):
    start = start or (date.today() + timedelta(days=7)).isoformat()
    return c.post("/naem/rezervacia", data={"csrf": c.csrf, "worker": str(worker_id), "start": start,
                                             "duration": duration, "work_from": "07:00", "work_to": "15:00",
                                             **extra})


# ---------------------------------------------------------------------------------------- link and code

def test_link_token_is_random_long_shown_once_and_stored_only_as_a_hash(lapp, staff):
    ns = seed(lapp)
    r = staff.post(f"/leasing/contracts/{ns.ca}/link")
    html = r.get_data(as_text=True)
    token = re.search(r"/naem/l/([A-Za-z0-9_-]+)", html).group(1)
    assert len(token) >= 43                                        # 32 random bytes, URL-safe
    conn = db(lapp)
    row = conn.execute("SELECT * FROM a3_link WHERE token_hash=?", (sha(token),)).fetchone()
    assert row is not None
    assert all(token not in str(v) for v in dict(row).values())   # never the token itself
    assert token not in str(conn.execute("SELECT group_concat(new_value) FROM audit_log").fetchone()[0])
    conn.close()
    page = staff.get(f"/leasing/links/{row['id']}").get_data(as_text=True)
    assert token not in page and f"…{token[-6:]}" in page          # afterwards only its tail
    assert lapp.test_client().get(f"/naem/l/{token}").status_code == 302


def test_a_draft_contract_gives_no_link_and_a_terminated_one_closes_it(lapp, staff):
    ns = seed(lapp)
    c = portal(lapp, ns.ta)
    conn = db(lapp)
    conn.execute("UPDATE a3_contract SET status='draft' WHERE id=?", (ns.ca,))
    conn.commit()
    r = staff.post(f"/leasing/contracts/{ns.ca}/link", follow_redirects=True)
    assert "само за подписан договор" in r.get_data(as_text=True)
    assert c.get("/naem/").status_code == 403
    conn.execute("UPDATE a3_contract SET status='terminated' WHERE id=?", (ns.ca,))
    conn.commit()
    conn.close()
    assert lapp.test_client().get(f"/naem/l/{ns.ta}").status_code == 404


def test_first_open_needs_the_email_code_and_without_mail_staff_see_it(lapp, staff):
    ns = seed(lapp)
    c = lapp.test_client()
    c.get(f"/naem/l/{ns.ta}")
    assert c.get("/naem/").headers["Location"].endswith("/naem/kod")       # nothing before the code
    assert c.get(f"/naem/rabotnik/{ns.ramesh}").status_code == 302
    csrf = csrf_of(c.get("/naem/kod").get_data(as_text=True))
    c.post("/naem/kod/izprati", data={"csrf": csrf})
    page = c.get("/naem/kod").get_data(as_text=True)
    assert "Кодът е при" in page                                            # no mail: ask your contact
    conn = db(lapp)
    code = conn.execute("SELECT code_plain, delivery FROM a3_portal_code").fetchone()
    assert code["delivery"] == "staff" and len(code["code_plain"]) == 6
    assert code["code_plain"] in staff.get("/leasing").get_data(as_text=True)
    assert code["code_plain"] in staff.get(f"/leasing/links/{ns.la}").get_data(as_text=True)
    # wrong codes: a few attempts, then the code is dead even if the right one comes
    wrong = "000000" if code["code_plain"] != "000000" else "111111"
    for _ in range(5):
        c.post("/naem/kod", data={"csrf": csrf, "code": wrong})
    r = c.post("/naem/kod", data={"csrf": csrf, "code": code["code_plain"]})
    assert r.status_code == 200 and "изтекъл" in r.get_data(as_text=True)
    # a new code works and confirms the link's e-mail
    c.post("/naem/kod/izprati", data={"csrf": csrf})
    new = conn.execute("SELECT code_plain FROM a3_portal_code ORDER BY id DESC LIMIT 1").fetchone()[0]
    r = c.post("/naem/kod", data={"csrf": csrf, "code": new})
    assert r.status_code == 302 and c.get("/naem/").status_code == 200
    assert conn.execute("SELECT email_confirmed_at FROM a3_link WHERE id=?", (ns.la,)).fetchone()[0]
    assert conn.execute("SELECT count(*) FROM audit_log WHERE entity='a3_portal' AND username='Работодател: Хотел Алфа ЕООД'").fetchone()[0] == 1
    conn.close()


def test_codes_are_rate_limited_and_expire(lapp):
    ns = seed(lapp)
    c = lapp.test_client()
    c.get(f"/naem/l/{ns.ta}")
    csrf = csrf_of(c.get("/naem/kod").get_data(as_text=True))
    for _ in range(5):
        c.post("/naem/kod/izprati", data={"csrf": csrf})
    c.post("/naem/kod/izprati", data={"csrf": csrf})
    assert "твърде много кодове" in c.get("/naem/kod").get_data(as_text=True)
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_portal_code").fetchone()[0] == 5
    last = conn.execute("SELECT id, code_plain FROM a3_portal_code ORDER BY id DESC LIMIT 1").fetchone()
    conn.execute("UPDATE a3_portal_code SET expires_at='2000-01-01 00:00:00' WHERE id=?", (last["id"],))
    conn.commit()
    conn.close()
    r = c.post("/naem/kod", data={"csrf": csrf, "code": last["code_plain"]})
    assert "изтекъл" in r.get_data(as_text=True) and c.get("/naem/").status_code == 302


def test_suspend_and_renew_end_the_sessions_at_once(lapp, staff):
    ns = seed(lapp)
    c = portal(lapp, ns.ta)
    watcher = portal(lapp, ns.ta)                                         # a second device, idle meanwhile
    assert c.get("/naem/").status_code == 200
    staff.post(f"/leasing/links/{ns.la}/suspend")
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_portal_session WHERE link_id=?", (ns.la,)).fetchone()[0] == 0
    conn.close()
    assert c.get("/naem/").status_code == 403
    assert lapp.test_client().get(f"/naem/l/{ns.ta}").status_code == 404
    staff.post(f"/leasing/links/{ns.la}/resume")
    assert watcher.get("/naem/").status_code == 403                       # its session ended with the suspension
    c2 = portal(lapp, ns.ta)
    html = staff.post(f"/leasing/links/{ns.la}/renew").get_data(as_text=True)
    new_token = re.search(r"/naem/l/([A-Za-z0-9_-]+)", html).group(1)
    assert c2.get("/naem/").status_code == 403
    assert lapp.test_client().get(f"/naem/l/{ns.ta}").status_code == 404  # the old link is dead
    assert portal(lapp, new_token).get("/naem/").status_code == 200


# ---------------------------------------------------------------------------------------- the portal cookie

def test_the_portal_cookie_is_its_own_and_never_a_staff_login(lapp, staff, monkeypatch):
    ns = seed(lapp)
    c = lapp.test_client()
    r = c.get(f"/naem/l/{ns.ta}")
    cookie = r.headers["Set-Cookie"]
    assert cookie.startswith("naem_sid=") and "HttpOnly" in cookie and "SameSite=Lax" in cookie
    assert "Path=/naem" in cookie and "Secure" not in cookie
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")  # battery 3 AUTH-3: behind the gateway, as on the server;
    # only there a loopback Cf-Connecting-Ip is the gateway's own
    r = lapp.test_client().get(f"/naem/l/{ns.ta}", headers={"Cf-Connecting-Ip": "203.0.113.7", "Cf-Ray": "x"})
    assert "Secure" in r.headers["Set-Cookie"]                            # opened through the tunnel
    c = portal(lapp, ns.ta)
    assert c.get_cookie("naem_sid", path="/naem") is not None
    assert c.get_cookie("session") is None                                # the staff session cookie never set
    # staff pages do not accept it, even sent to them on purpose
    sid = c.get_cookie("naem_sid", path="/naem").value
    other = lapp.test_client()
    other.set_cookie("naem_sid", sid, path="/")
    for url in ("/leasing", "/candidates", "/leasing/reservations"):
        r = other.get(url)
        assert r.status_code == 302 and "/login" in r.headers["Location"]
    # and a staff login does not open the portal
    assert staff.get("/naem/").status_code == 403


def test_portal_forms_need_the_csrf_token_and_changes_are_post_only(lapp):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    b = portal(lapp, ns.tb)
    start = (date.today() + timedelta(days=7)).isoformat()
    data = {"worker": str(ns.ramesh), "start": start, "duration": "months:3"}
    assert a.post("/naem/rezervacia", data=data).status_code == 400
    assert a.post("/naem/rezervacia", data={**data, "csrf": b.csrf}).status_code == 400
    assert a.get("/naem/rezervacia").status_code == 405
    assert reserve(a, ns.ramesh).status_code == 302
    rid = db(lapp).execute("SELECT id FROM a3_reservation").fetchone()[0]
    assert a.get(f"/naem/rezervacii/{rid}/otkaz").status_code == 405
    assert a.post(f"/naem/rezervacii/{rid}/otkaz", data={}).status_code == 400
    assert a.post("/naem/izhod", data={}).status_code == 400


def test_portal_responses_are_not_cached_or_framed_and_leak_no_referrer(lapp):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    r = a.get("/naem/")
    assert r.headers["Cache-Control"] == "no-store" and r.headers["Referrer-Policy"] == "no-referrer"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Content-Security-Policy"] == PORTAL_CSP                # the literal policy, not the constant
    from test_lease_runway import inline_scripts
    assert inline_scripts(r.get_data(as_text=True)) == []                  # no inline script under that policy
    assert lapp.test_client().get("/naem/static/lease.css").status_code == 200
    assert lapp.test_client().get("/naem/static/../lease_portal.py").status_code == 404
    assert lapp.test_client().get("/naem/static/agrid.js").status_code == 404


# ---------------------------------------------------------------------------------------- scope and privacy

def test_another_employers_reservation_by_id_is_404(lapp):
    ns = seed(lapp)
    a, b = portal(lapp, ns.ta), portal(lapp, ns.tb)
    reserve(a, ns.ramesh)
    rid = db(lapp).execute("SELECT id FROM a3_reservation").fetchone()[0]
    assert b.post(f"/naem/rezervacii/{rid}/otkaz", data={"csrf": b.csrf}).status_code == 404
    assert "Ramesh" not in b.get("/naem/rezervacii").get_data(as_text=True)
    assert db(lapp).execute("SELECT status FROM a3_reservation").fetchone()[0] == "pending"
    assert a.post(f"/naem/rezervacii/{rid}/otkaz", data={"csrf": a.csrf}).status_code == 302
    assert db(lapp).execute("SELECT status FROM a3_reservation").fetchone()[0] == "cancelled"


def test_portal_pages_never_show_a_forbidden_field(lapp, staff):
    ns = seed(lapp)
    b = portal(lapp, ns.tb)
    reserve(b, ns.sunita)                                         # B reserved Sunita: A must not learn who
    a = portal(lapp, ns.ta)
    reserve(a, ns.ramesh)
    rid = db(lapp).execute("SELECT id FROM a3_reservation WHERE candidate_id=?", (ns.ramesh,)).fetchone()[0]
    staff.post(f"/leasing/reservations/{rid}", data={
        "employer_of_record_id": str(ns.eor), "position": "Готвач", "site": "Хотел, корпус А",
        "start_date": (date.today() + timedelta(days=7)).strftime("%d.%m.%Y"),
        "end_date": (date.today() + timedelta(days=60)).strftime("%d.%m.%Y"), "work_from": "07:00",
        "work_to": "15:00", "pay_rate": SECRETS["pay"], "bill_rate": "10", "notes": ""})
    pages = []
    for url in ("/naem/", "/naem/?view=b", "/naem/rezervacii", "/naem/rezervacii?tab=confirmed",
                "/naem/rezervacii?tab=closed", f"/naem/rabotnik/{ns.ramesh}", f"/naem/rabotnik/{ns.sunita}",
                f"/naem/rabotnik/{ns.mohammed}", f"/naem/rabotnik/{ns.anil}"):
        r = a.get(url)
        assert r.status_code == 200, url
        pages.append(r.get_data(as_text=True))
    text = "\n".join(pages)
    for name, value in SECRETS.items():
        assert value not in text, name
    assert "Ресторант Бета" not in text and "Ресторант, Бургас" not in text   # who else reserved
    assert "Резервирана до" in text                                          # only that she is reserved
    assert a.get(f"/naem/rabotnik/{ns.gone}").status_code == 404             # inactive: not visible at all


def test_link_visibility_all_by_profession_and_hand_picked(lapp, staff):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    names = lambda: {n for n in ("Ramesh", "Sunita", "Mohammed", "Anil", "Gone") if n in a.get("/naem/").get_data(as_text=True)}  # noqa: E731
    assert names() == {"Ramesh", "Sunita", "Mohammed", "Anil"}
    staff.post(f"/leasing/links/{ns.la}", data={"visibility": "professions", "profession": ["Готвач"],
                                                "contact_email": "a@example.com"})
    assert names() == {"Ramesh"}
    assert a.get(f"/naem/rabotnik/{ns.sunita}").status_code == 404
    reserve(a, ns.sunita)
    assert db(lapp).execute("SELECT count(*) FROM a3_reservation").fetchone()[0] == 0
    staff.post(f"/leasing/links/{ns.la}", data={"visibility": "picked", "worker": [str(ns.anil), str(ns.gone)],
                                                "contact_email": "a@example.com"})
    assert names() == {"Anil"}
    conn = db(lapp)
    conn.execute("UPDATE a3_worker SET hidden=1 WHERE candidate_id=?", (ns.anil,))
    conn.commit()
    conn.close()
    assert names() == set()


# ---------------------------------------------------------------------------------------- reservations

def test_reservation_holds_the_worker_then_expires_by_itself(lapp):
    ns = seed(lapp)
    a, b = portal(lapp, ns.ta), portal(lapp, ns.tb)
    r = reserve(a, ns.ramesh)
    assert r.headers["Location"].endswith("/naem/rezervacii")
    conn = db(lapp)
    row = conn.execute("SELECT * FROM a3_reservation").fetchone()
    assert row["status"] == "pending" and row["hold_until"] > date.today().isoformat()
    assert "Резервиран до" in b.get(f"/naem/rabotnik/{ns.ramesh}").get_data(as_text=True)
    reserve(b, ns.ramesh)
    assert "вече е резервиран" in b.get("/naem/").get_data(as_text=True)
    assert conn.execute("SELECT count(*) FROM a3_reservation").fetchone()[0] == 1
    # the hold day passes: nothing runs, yet the worker is free again and the reservation reads „Изтекла“
    conn.execute("UPDATE a3_reservation SET hold_until=?", ((date.today() - timedelta(days=1)).isoformat(),))
    conn.commit()
    assert "Свободен" in b.get(f"/naem/rabotnik/{ns.ramesh}").get_data(as_text=True)
    assert "Изтекла" in a.get("/naem/rezervacii?tab=closed").get_data(as_text=True)
    reserve(b, ns.ramesh)
    rows = conn.execute("SELECT employer_id, status FROM a3_reservation ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [(ns.a, "expired"), (ns.b, "pending")]
    conn.close()


def test_two_employers_reserving_at_the_same_moment_exactly_one_wins(lapp):
    from docautomate import lease_reserve
    ns = seed(lapp)
    start = date.today() + timedelta(days=7)
    barrier = threading.Barrier(2)
    results = {}

    def go(employer):
        conn = db(lapp)
        conn.execute("PRAGMA busy_timeout=10000")
        barrier.wait()
        created, refused = lease_reserve.reserve(
            conn, employer_id=employer, contract_id=None, link_id=None, worker_ids=[ns.ramesh], start=start,
            n=3, unit="months", work_from="", work_to="", note="", today=date.today(), who="тест")
        results[employer] = (created, refused)
        conn.close()

    threads = [threading.Thread(target=go, args=(e,)) for e in (ns.a, ns.b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(len(c) for c, _ in results.values()) == 1
    assert sum(len(r) for _, r in results.values()) == 1
    # and the database itself refuses a second pending row, whatever the program checks
    c1, c2 = db(lapp), db(lapp)
    row = c1.execute("SELECT * FROM a3_reservation").fetchone()
    with pytest.raises(sqlite3.IntegrityError):
        c2.execute("INSERT INTO a3_reservation (candidate_id, employer_id, start_date, duration_n, duration_unit,"
                   " hold_until) VALUES (?,?,?,3,'months',?)", (ns.ramesh, ns.b, row["start_date"], row["hold_until"]))
    c1.close()
    c2.close()


def test_reservation_details_rules_and_journal(lapp, staff):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    assert "Началната дата е минала" in (reserve(a, ns.ramesh, start=(date.today() - timedelta(days=1)).isoformat())
                                         and a.get("/naem/").get_data(as_text=True))
    reserve(a, ns.ramesh, duration="months:7")                              # not an offered duration
    assert db(lapp).execute("SELECT count(*) FROM a3_reservation").fetchone()[0] == 0
    a.post("/naem/rezervacia", data={"csrf": a.csrf, "worker": str(ns.ramesh), "duration": "months:3",
                                     "start": (date.today() + timedelta(days=7)).isoformat(), "work_from": "25:00"})
    assert db(lapp).execute("SELECT count(*) FROM a3_reservation").fetchone()[0] == 0
    reserve(a, ns.ramesh, note="кухня, почивни дни неделя")
    conn = db(lapp)
    row = conn.execute("SELECT * FROM a3_reservation").fetchone()
    assert (row["work_from"], row["work_to"], row["note"], row["link_id"]) == ("07:00", "15:00", "кухня, почивни дни неделя", ns.la)
    j = conn.execute("SELECT * FROM audit_log WHERE entity='a3_reservation'").fetchone()
    assert j["username"] == "Работодател: Хотел Алфа ЕООД" and j["new_value"] == "Чака потвърждение"
    conn.close()
    assert "Ramesh Kumar" in staff.get("/leasing").get_data(as_text=True)    # the admin's notice


def test_preliminary_reservation_for_a_worker_still_preparing_documents(lapp, staff):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    page = a.get("/naem/").get_data(as_text=True)
    arrival = (date.today() + timedelta(days=40)).strftime("%d.%m.%Y")
    assert f"Подготовка документи · пристига ~{arrival}" in page and "Предварителна резервация" in page
    reserve(a, ns.mohammed, start=(date.today() + timedelta(days=40)).isoformat())
    conn = db(lapp)
    assert conn.execute("SELECT preliminary FROM a3_reservation").fetchone()[0] == 1
    conn.close()
    mine = a.get("/naem/rezervacii").get_data(as_text=True)
    # once reserved the worker's status is „Резервиран“, yet the expected arrival must still be shown (mockup 4)
    assert "Предварителна резервация" in mine and f"Пристига ~{arrival}, ще бъде потвърдена при пристигане" in mine
    assert "предварителна" in staff.get("/leasing/reservations").get_data(as_text=True)
    conn = db(lapp)
    rid = conn.execute("SELECT id FROM a3_reservation").fetchone()[0]
    conn.close()
    assert f"пристига ~{arrival}" in staff.get(f"/leasing/reservations/{rid}").get_data(as_text=True)


def test_multi_reserve_from_the_table_view(lapp):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    page = a.get("/naem/?view=b").get_data(as_text=True)
    assert page.count('name="worker"') == 4                            # every reservable worker has a tick-box
    a.post("/naem/rezervacia", data={"csrf": a.csrf, "worker": [str(ns.ramesh), str(ns.anil)], "duration": "weeks:4",
                                     "start": (date.today() + timedelta(days=3)).isoformat()})
    conn = db(lapp)
    rows = conn.execute("SELECT candidate_id, batch FROM a3_reservation ORDER BY candidate_id").fetchall()
    assert {r[0] for r in rows} == {ns.ramesh, ns.anil} and len({r[1] for r in rows}) == 1 and rows[0][1]
    conn.close()


def test_confirm_makes_an_assignment_and_refuses_an_overlap(lapp, staff):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    reserve(a, ns.ramesh)
    conn = db(lapp)
    rid = conn.execute("SELECT id FROM a3_reservation").fetchone()[0]
    page = staff.get(f"/leasing/reservations/{rid}").get_data(as_text=True)
    assert 'value="10.00"' in page                                 # billing rate from the contract (Готвач)
    start, end = date.today() + timedelta(days=7), date.today() + timedelta(days=97)
    # an assignment already in that period (made elsewhere) blocks the confirmation
    other = conn.execute("INSERT INTO a2_assignment (candidate_id, employer_id, start_date, end_date) VALUES (?,?,?,?)",
                         (ns.ramesh, ns.eor, (start + timedelta(days=30)).isoformat(), None)).lastrowid
    conn.commit()
    form = {"employer_of_record_id": str(ns.eor), "position": "Готвач", "site": "Хотел, корпус А",
            "start_date": start.strftime("%d.%m.%Y"), "end_date": end.strftime("%d.%m.%Y"), "work_from": "07:00",
            "work_to": "15:00", "pay_rate": "3,20", "bill_rate": "10,00", "notes": ""}
    r = staff.post(f"/leasing/reservations/{rid}", data=form)
    assert r.status_code == 200 and "не може да се застъпват" in r.get_data(as_text=True)
    assert conn.execute("SELECT status FROM a3_reservation").fetchone()[0] == "pending"
    conn.execute("DELETE FROM a2_assignment WHERE id=?", (other,))
    conn.commit()
    assert staff.post(f"/leasing/reservations/{rid}", data=form).status_code == 302
    res = conn.execute("SELECT * FROM a3_reservation").fetchone()
    asg = conn.execute("SELECT a.*, t.* FROM a2_assignment a JOIN a3_assignment t ON t.assignment_id=a.id").fetchone()
    assert res["status"] == "confirmed" and res["assignment_id"] == asg["id"]
    assert (asg["candidate_id"], asg["employer_id"], asg["client_employer_id"]) == (ns.ramesh, ns.eor, ns.a)
    assert (asg["start_date"], asg["end_date"], asg["site"], asg["pay_rate"], asg["bill_rate"]) == (
        start.isoformat(), end.isoformat(), "Хотел, корпус А", "3.20", "10.00")
    assert "Потвърдени (1)" in a.get("/naem/rezervacii").get_data(as_text=True)
    actions = [r[0] for r in conn.execute("SELECT entity FROM audit_log WHERE entity LIKE 'a3_%' ORDER BY id")]
    assert actions[-2:] == ["a3_reservation", "a3_assignment"]
    conn.close()


def test_staff_refuse_frees_the_worker_and_the_employer_sees_why(lapp, staff):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    reserve(a, ns.ramesh)
    rid = db(lapp).execute("SELECT id FROM a3_reservation").fetchone()[0]
    staff.post(f"/leasing/reservations/{rid}/refuse", data={"reason": "работникът е зает"})
    assert "работникът е зает" in a.get("/naem/rezervacii?tab=closed").get_data(as_text=True)
    assert "Свободен" in a.get(f"/naem/rabotnik/{ns.ramesh}").get_data(as_text=True)
    r = staff.post(f"/leasing/reservations/{rid}/refuse", data={"reason": "пак"}, follow_redirects=True)
    assert "вече не чака потвърждение" in r.get_data(as_text=True)


# ---------------------------------------------------------------------------------------- catalogue

def test_catalogue_counters_filters_and_price(lapp):
    ns = seed(lapp)
    conn = db(lapp)
    conn.execute("INSERT INTO a2_assignment (candidate_id, employer_id, start_date, end_date) VALUES (?,?,?,?)",
                 (ns.anil, ns.eor, (date.today() - timedelta(days=30)).isoformat(),
                  (date.today() + timedelta(days=10)).isoformat()))
    conn.commit()
    conn.close()
    a = portal(lapp, ns.ta)
    page = a.get("/naem/").get_data(as_text=True)
    assert re.search(r"<strong>2</strong><span>свободни сега</span>", page)          # Ramesh, Sunita
    assert re.search(r"<strong>1</strong><span>свободни до 30 дни</span>", page)      # Anil, at work 10 more days
    free_from = (date.today() + timedelta(days=11)).strftime("%d.%m")
    assert f"Резервирай от {free_from}" in page
    only_prep = a.get("/naem/?status=preparing").get_data(as_text=True)
    assert "Mohammed" in only_prep and "Ramesh" not in only_prep
    assert "Ramesh" in a.get("/naem/?q=готвач").get_data(as_text=True)
    assert "Sunita" not in a.get("/naem/?prof=Готвач").get_data(as_text=True)
    profile = a.get(f"/naem/rabotnik/{ns.ramesh}").get_data(as_text=True)
    assert "10,00 евро/час без ДДС" in profile and "7 г. в кухня" in profile and "роден 12.03.1994" in profile
    assert "Свободна" in a.get(f"/naem/rabotnik/{ns.sunita}").get_data(as_text=True)


def settings_form(**over):
    """A complete leasing settings form (every setting the page posts), with `over` replacing values."""
    form = {"hold_working_days": "5", "holidays": "", "soon_days": "30", "notice_days": "30",
            "hours_confirm_days": "5", "unconfirmed_hours_accepted": "off",
            "previous_employer_display": "generalised", "birth_display": "age",
            "docs_ready_stages": ["Пристигане България", "Работещ"], "inactive_stages": ["Нов", "Отказ"],
            "employer_of_record_id": "", "default_pay_rate": "", "employee_contribution_pct": "",
            "employer_contribution_pct": "", "income_tax_pct": "", "min_insurable_income": "",
            "max_insurable_income": "", "vat_pct": "", "own_invoice_numbering": "off", "invoice_next_number": "1",
            "code_minutes": "10", "code_attempts": "5", "codes_per_hour": "5", "device_days": "30",
            "portal_name": "Тест Наем", "preview_days": "14", "preview_max_days": "30", "preview_card": "short",
            "portal_contact": "", "intake_notify_email": "office@staffconsulting-bg.com"}
    return {**form, **over}


def test_settings_drive_the_portal_text_and_only_the_super_user_edits_them(lapp, staff):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    assert "държи работника за вас 2 работни дни" in a.get("/naem/").get_data(as_text=True)
    assert staff.post("/leasing/settings", data=settings_form()).status_code == 302
    page = a.get("/naem/").get_data(as_text=True)
    assert "държи работника за вас 5 работни дни" in page and "Тест Наем" in page
    from docautomate import lease_status
    ramesh = re.search(r'data-id="%d">(.*?)</article>' % ns.ramesh, page, re.S).group(1)
    assert f"{lease_status.age('1994-03-12', date.today())} г." in ramesh             # age instead of the date
    assert "12.03.1994" not in ramesh
    make_user(lapp, "ivana", "Ивана Колева")
    plain = lapp.test_client()
    plain.post("/login", data={"username": "ivana", "password": "parola-123"})
    assert plain.get("/leasing/settings").status_code == 403
    assert plain.get("/leasing").status_code == 200
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM audit_log WHERE entity='a3_setting'").fetchone()[0] >= 3
    conn.close()


# ---------------------------------------------------------------------------------------- through the main instance

def test_employer_link_works_through_the_main_instance(tmp_path, monkeypatch):
    """The real setup: the main Docautomate answers the public address and passes /naem to the Staff Management
    instance, without the chooser cookie and without a staff login."""
    from werkzeug.serving import make_server
    main = create_app(data_dir=tmp_path / "main", testing=True)
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")
    monkeypatch.setenv("DOCAUTOMATE_SESSION_COOKIE", "stafconsult_session")
    sm = create_app(data_dir=tmp_path / "sm", testing=True)
    monkeypatch.delenv("DOCAUTOMATE_PORTAL_KEY")
    assert sm.config["LEASING"] and not main.config["LEASING"]
    ns = seed(sm)
    srv = make_server("127.0.0.1", 0, sm, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("STAFCONSULT_URL", f"http://127.0.0.1:{srv.server_port}")
        c = main.test_client()
        c.set_cookie("portal", "synchro")                                # whatever the chooser said
        c.set_cookie("stafconsult_session", "staff-secret")
        monkeypatch.setenv("DOCAUTOMATE_TRUST_CF", "1")  # battery 3 AUTH-3: a declared tunnel in front
        tunnel = {"Cf-Connecting-Ip": "203.0.113.7", "Cf-Ray": "x"}
        r = c.get(f"/naem/l/{ns.ta}", headers=tunnel)
        assert r.status_code == 302 and r.headers["Location"] == "/naem/kod"
        assert r.headers["Set-Cookie"].startswith("naem_sid=") and "Secure" in r.headers["Set-Cookie"]
        csrf = csrf_of(c.get("/naem/kod", headers=tunnel).get_data(as_text=True))
        c.post("/naem/kod/izprati", data={"csrf": csrf}, headers=tunnel)
        conn = db(sm)
        code = conn.execute("SELECT code_plain FROM a3_portal_code").fetchone()[0]
        session = conn.execute("SELECT ip FROM a3_portal_session").fetchone()[0]
        conn.close()
        assert session == "203.0.113.7"                                  # the visitor's address, not the proxy's
        assert c.post("/naem/kod", data={"csrf": csrf, "code": code}, headers=tunnel).status_code == 302
        page = c.get("/naem/", headers=tunnel)
        assert page.status_code == 200 and "Ramesh Kumar" in page.get_data(as_text=True)
        assert c.get("/naem/static/lease.css", headers=tunnel).status_code == 200
        # staff pages of the Staff Management instance do not cross this way
        r = c.get("/leasing", headers=tunnel)
        assert r.status_code != 200 or "Ramesh" not in r.get_data(as_text=True)
    finally:
        srv.shutdown()


class FakeSMTP:
    sent, fail = [], False

    def __init__(self, host, port, timeout=None, context=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, *a):
        pass

    def send_message(self, msg):
        if FakeSMTP.fail:
            raise OSError("пощата не отговаря")
        FakeSMTP.sent.append(msg)


def test_with_mail_set_up_the_link_the_code_and_the_notice_go_by_mail(lapp, staff, monkeypatch):
    from docautomate import mailer
    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", FakeSMTP)
    FakeSMTP.sent, FakeSMTP.fail = [], False
    ns = seed(lapp)
    make_user(lapp, "boss", "Шеф", is_super=True)
    conn = db(lapp)
    conn.execute("UPDATE app_user SET email='boss@example.com' WHERE username='boss'")
    for k, v in (("smtp_host", "smtp.example.com"), ("mail_from", "office@example.com")):
        conn.execute("INSERT INTO setting (key, value) VALUES (?,?)", (k, v))
    conn.commit()
    html = staff.post(f"/leasing/contracts/{ns.ca}/link").get_data(as_text=True)
    token = re.search(r"/naem/l/([A-Za-z0-9_-]+)", html).group(1)
    assert "изпратен на a@example.com" in html
    link_mail = FakeSMTP.sent[-1]
    assert link_mail["To"] == "a@example.com" and token in link_mail.get_body(("html",)).get_content()
    c = lapp.test_client()
    c.get(f"/naem/l/{token}")
    csrf = csrf_of(c.get("/naem/kod").get_data(as_text=True))
    c.post("/naem/kod/izprati", data={"csrf": csrf})
    row = conn.execute("SELECT * FROM a3_portal_code ORDER BY id DESC LIMIT 1").fetchone()
    assert row["delivery"] == "mail" and row["code_plain"] == ""          # by mail: no readable copy kept
    code = re.search(r"<strong>(\d{6})</strong>", FakeSMTP.sent[-1].get_body(("html",)).get_content()).group(1)
    assert "Изпратихме код на <strong>a***@example.com</strong>" in c.get("/naem/kod").get_data(as_text=True)
    assert code not in staff.get("/leasing").get_data(as_text=True)
    c.post("/naem/kod", data={"csrf": csrf, "code": code})
    c.csrf = csrf
    reserve(c, ns.ramesh)
    notice = FakeSMTP.sent[-1]
    assert notice["To"] == "boss@example.com" and "Ramesh Kumar" in notice.get_body(("html",)).get_content()
    # the mail server fails: the code is handed to staff instead, so nobody is locked out
    FakeSMTP.fail = True
    other = lapp.test_client()
    other.get(f"/naem/l/{token}")
    csrf2 = csrf_of(other.get("/naem/kod").get_data(as_text=True))
    other.post("/naem/kod/izprati", data={"csrf": csrf2})
    row = conn.execute("SELECT * FROM a3_portal_code ORDER BY id DESC LIMIT 1").fetchone()
    assert row["delivery"] == "staff" and len(row["code_plain"]) == 6
    assert row["code_plain"] in staff.get("/leasing").get_data(as_text=True)
    assert conn.execute("SELECT count(*) FROM mail_log WHERE ok=0").fetchone()[0] == 1
    conn.close()
