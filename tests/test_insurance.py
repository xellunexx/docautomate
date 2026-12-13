"""Застраховки: medical-insurance requests to the insurer for workers in „Интервю за виза“.

The program prepares one Excel and one mail per employer; the operator presses „Изпрати“. Nothing is sent
automatically. All names, numbers and addresses below are synthetic test values."""
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import date
from io import BytesIO
from pathlib import Path

import pytest

from docautomate import insurance as ins
from docautomate.db import connect

STATUS = "Интервю за виза"
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


# ------------------------------------------------------------------ dates
def test_add_months_clamps_to_the_last_day_of_the_month():
    assert ins.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert ins.add_months(date(2028, 1, 31), 1) == date(2028, 2, 29)      # leap year
    assert ins.add_months(date(2028, 2, 29), 12) == date(2029, 2, 28)
    assert ins.add_months(date(2026, 12, 10), 6) == date(2027, 6, 10)


def test_dates_start_one_month_after_the_interview_and_run_six_months_to_the_same_day():
    assert ins.dates(date(2026, 11, 10)) == (date(2026, 12, 10), date(2027, 6, 10))
    assert ins.dates("2026-11-10") == (date(2026, 12, 10), date(2027, 6, 10))
    assert ins.dates(None) is None


# ------------------------------------------------------------------ fixtures
def _db(app):
    return connect(Path(app.config["DATABASE"]))


def _seed(app):
    """Two employers (one with a complete card), workers in and out of the status."""
    conn = _db(app)
    country = conn.execute("INSERT INTO country (name, name_official) VALUES ('Тестова държава', "
                           "'Република Тестова държава')").lastrowid
    full = conn.execute("INSERT INTO employer (name, eik, address, rep_name, rep_egn) VALUES "
                        "('Тест Фирма Едно', '111222333', 'гр. Тестово, ул. Първа 1', 'Иван Тестов', '7001010000')"
                        ).lastrowid
    part = conn.execute("INSERT INTO employer (name, eik, address, rep_name) VALUES "
                        "('Тест Фирма Две', '444555666', 'гр. Тестово, ул. Втора 2', 'Петър Тестов')").lastrowid

    def worker(name, emp, status=STATUS, interview="2026-11-10", passport="X0000001", birth="1990-05-06"):
        return conn.execute(
            "INSERT INTO candidate (name_lat, citizenship_id, birth_date, passport_no, status, visa_interview_date,"
            " employer_id) VALUES (?,?,?,?,?,?,?)", (name, country, birth, passport, status, interview, emp)).lastrowid
    ids = {
        "digits": worker("TEST WORKER ONE", full, passport="012345678"),
        "later": worker("TEST WORKER TWO", full, interview="2026-11-20", passport="AB1234567"),
        "nodate": worker("TEST WORKER THREE", full, interview=None),
        "other_status": worker("TEST WORKER FOUR", full, status="Отказ"),   # ends the process: never listed
        "sent": worker("TEST WORKER FIVE", full),
        "marked": worker("TEST WORKER SIX", full),
        "w_part": worker("TEST WORKER SEVEN", part),
    }
    for key, state in (("sent", "sent"), ("marked", "marked")):
        conn.execute("INSERT INTO insurance_request (candidate_id, employer_id, interview_date, start_date, end_date,"
                     " state) VALUES (?,?,?,?,?,?)", (ids[key], full, "2026-11-10", "2026-12-10", "2027-06-10", state))
    conn.commit()
    conn.close()
    return {"full": full, "part": part, **ids}


def _mail_settings(app, smtp=True, insurer=True):
    conn = _db(app)
    vals = {}
    if smtp:
        vals.update(smtp_host="smtp.test.invalid", smtp_port="465", smtp_security="ssl", mail_from="office@test.invalid")
    if insurer:
        vals["insurer_to"] = "insurer@test.invalid, second@test.invalid"
    for k, v in vals.items():
        conn.execute("INSERT INTO setting (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (k, v))
    conn.commit()
    conn.close()


@pytest.fixture(autouse=True)
def _fixed_today(monkeypatch):
    monkeypatch.setattr(ins, "_today", lambda: date(2026, 11, 1))


@pytest.fixture(autouse=True)
def _no_env_mail(monkeypatch):
    for name in ("SMTP_HOST", "SMTP_PORT", "SMTP_SECURITY", "SMTP_USER", "SMTP_PASSWORD", "MAIL_FROM", "MAIL_TO"):
        monkeypatch.delenv("DOCAUTOMATE_" + name, raising=False)


class FakeSMTP:
    sent = []
    fail = None
    connects, logins = [], []

    def __init__(self, host, port, timeout=None, context=None):
        self.host = host
        FakeSMTP.connects.append(host)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        FakeSMTP.logins.append((self.host, user, password))

    def send_message(self, msg):
        if FakeSMTP.fail:
            raise OSError(FakeSMTP.fail)
        FakeSMTP.sent.append(msg)


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.sent, FakeSMTP.fail, FakeSMTP.connects, FakeSMTP.logins = [], None, [], []
    monkeypatch.setattr(ins.mailer.smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setattr(ins.mailer.smtplib, "SMTP", FakeSMTP)
    return FakeSMTP


# ------------------------------------------------------------------ pending
def test_pending_lists_workers_by_interview_date_not_yet_sent_or_marked_grouped_by_employer(app):
    ids = _seed(app)
    conn = _db(app)
    groups = {g["employer"]["id"]: g for g in ins.pending(conn)}
    conn.close()
    assert set(groups) == {ids["full"], ids["part"]}
    full = groups[ids["full"]]
    assert {r["id"] for r in full["rows"]} == {ids["digits"], ids["later"]}
    assert [r["id"] for r in full["missing"]] == [ids["nodate"]]
    one = next(r for r in full["rows"] if r["id"] == ids["digits"])
    assert (one["start"], one["end"]) == (date(2026, 12, 10), date(2027, 6, 10))
    assert one["citizenship"] == "Република Тестова държава"
    assert [r["id"] for r in groups[ids["part"]]["rows"]] == [ids["w_part"]]


def test_the_interview_date_column_decides_who_is_listed_whatever_the_status(app):
    """Client, 04.12.2026: „Колона интервю за виза – 1 месец след тази дата“. Listed = an interview date today or later,
    not yet sent/marked, any status except Отказ / Уволнен / Избягал. In „Интервю за виза“ with no date = a warning."""
    conn = _db(app)
    emp = conn.execute("INSERT INTO employer (name) VALUES ('Тест Фирма Дата')").lastrowid

    def worker(name, status, interview):
        return conn.execute("INSERT INTO candidate (name_lat, status, visa_interview_date, employer_id) VALUES (?,?,?,?)",
                            (name, status, interview, emp)).lastrowid
    ids = {
        "permit_future": worker("DATE ONE", "Получено разрешение", "2026-11-15"),
        "passed_future": worker("DATE TWO", "Преминал интервю", "2026-11-20"),
        "today": worker("DATE THREE", STATUS, "2026-11-01"),
        "status_past": worker("DATE FOUR", STATUS, "2026-10-31"),
        "refused": worker("DATE FIVE", "Отказ", "2026-11-15"),
        "fired": worker("DATE SIX", "Уволнен", "2026-11-15"),
        "ran": worker("DATE SEVEN", "Избягал", "2026-11-15"),
        "no_date_new": worker("DATE EIGHT", "Нов", None),
        "no_date_status": worker("DATE NINE", STATUS, ""),
    }
    conn.commit()
    group = next(g for g in ins.pending(conn) if g["employer"] and g["employer"]["id"] == emp)
    conn.close()
    assert {r["id"] for r in group["rows"]} == {ids["permit_future"], ids["passed_future"], ids["today"]}
    assert [r["id"] for r in group["missing"]] == [ids["no_date_status"]]


# ------------------------------------------------------------------ Excel
def _sheet(data: bytes) -> dict:
    """{cell ref: (value, number format or '', type)} of the only sheet."""
    z = zipfile.ZipFile(BytesIO(data))
    sheets = [n for n in z.namelist() if n.startswith("xl/worksheets/sheet")]
    assert sheets == ["xl/worksheets/sheet1.xml"]
    strings = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", NS):
            strings.append("".join(t.text or "" for t in si.iter("{%s}t" % NS["m"])))
    styles = ET.fromstring(z.read("xl/styles.xml"))
    fmts = {n.get("numFmtId"): n.get("formatCode") for n in styles.iter("{%s}numFmt" % NS["m"])}
    xfs = [x.get("numFmtId") for x in styles.find("m:cellXfs", NS).findall("m:xf", NS)]
    out = {}
    for c in ET.fromstring(z.read(sheets[0])).iter("{%s}c" % NS["m"]):
        v = c.find("m:v", NS)
        if v is None:
            is_ = c.find("m:is", NS)
            val = "".join(t.text or "" for t in is_.iter("{%s}t" % NS["m"])) if is_ is not None else None
        else:
            val = v.text
        typ = c.get("t", "n")
        if typ == "s":
            val = strings[int(val)]
        fmt = fmts.get(xfs[int(c.get("s", 0))], "") if c.get("s") else ""
        out[c.get("r")] = (val, fmt, typ)
    return out


def test_xlsx_has_no_header_data_in_a_to_e_from_row_2_and_the_policyholder_footer(app):
    ids = _seed(app)
    conn = _db(app)
    group = next(g for g in ins.pending(conn) if g["employer"]["id"] == ids["full"])
    conn.close()
    cells = _sheet(ins.build_xlsx(group["employer"], group["rows"]))
    assert not [r for r in cells if r.endswith("1") and len(r) == 2]          # row 1 empty: no header
    rows = sorted(group["rows"], key=lambda r: r["name_lat"])
    assert [r["id"] for r in group["rows"]] == [r["id"] for r in rows]
    a2, b2, c2, d2, e2 = (cells[k + "2"] for k in "ABCDE")
    assert a2[0] == "TEST WORKER ONE" and b2[0] == "Тест Фирма Едно" and c2[0] == "Република Тестова държава"
    assert d2[2] == "n" and float(d2[0]) > 30000 and d2[1] == "dd.mm.yyyy"     # a real Excel date
    assert e2 == ("012345678", "", "s") or (e2[0] == "012345678" and e2[2] in ("s", "str", "inlineStr"))
    assert cells["E3"][0] == "AB1234567"
    assert "A4" not in cells                                                    # one empty row
    assert cells["A5"][0] == "Тест Фирма Едно ЕИК 111222333"
    assert cells["A6"][0] == "гр. Тестово, ул. Първа 1"
    assert cells["A7"][0] == "ИВАН ТЕСТОВ"
    assert cells["A8"][0] == "ЕГН 7001010000"


def test_mail_text_names_the_employer_and_one_line_per_start_date(app):
    ids = _seed(app)
    conn = _db(app)
    group = next(g for g in ins.pending(conn) if g["employer"]["id"] == ids["full"])
    conn.close()
    subject, body = ins.mail_text(group["employer"], group["rows"])
    assert "Тест Фирма Едно" in subject
    assert "Тест Фирма Едно" in body and body.startswith("Здравейте")
    assert "Начало 10.12.2026, срок 6 месеца (до 10.06.2027) – 1 работник" in body
    assert "Начало 20.12.2026, срок 6 месеца (до 20.06.2027) – 1 работник" in body
    assert "TEST WORKER ONE" in body and "TEST WORKER THREE" not in body


# ------------------------------------------------------------------ page, send, mark
def test_page_lists_pending_workers_with_a_warning_for_a_missing_interview_date(app, client):
    _seed(app)
    html = client.get("/insurance").get_data(as_text=True)
    assert "Застраховки" in html
    assert "TEST WORKER ONE" in html and "TEST WORKER SEVEN" in html
    assert "TEST WORKER FOUR" not in html and "TEST WORKER FIVE" not in html and "TEST WORKER SIX" not in html
    assert "TEST WORKER THREE" in html and "няма дата на интервю" in html
    assert "10.12.2026" in html and "10.06.2027" in html
    assert 'href="/insurance"' in client.get("/").get_data(as_text=True)


def test_every_control_on_the_page_has_help_and_a_hover_text(app, client):
    from docautomate import help as H
    from test_help import Controls, LAYOUT_KEYS
    _seed(app)
    _mail_settings(app)
    html = client.get("/insurance").get_data(as_text=True)
    known = {c["key"] for c in H.PAGES["insurance"]["controls"]} | LAYOUT_KEYS
    p = Controls()
    p.feed(html)
    bad = [(it["tag"], it["a"]) for it in p.items
           if it["a"].get("data-help") not in known or not (it["a"].get("title") or "").strip()]
    assert not bad
    assert re.search(r'data-help="ins-send"', html) and re.search(r'data-help="ins-mark"', html)


def test_download_gives_the_employer_file(app, client):
    ids = _seed(app)
    r = client.get(f"/insurance/{ids['full']}.xlsx")
    assert r.status_code == 200
    assert "_%D0%97%D0%90%D0%A1%D0%A2%D0%A0%D0%90%D0%A5%D0%9E%D0%92%D0%9A%D0%98.xlsx" in r.headers["Content-Disposition"]
    assert _sheet(r.data)["A2"][0] == "TEST WORKER ONE"


def test_safe_filename_strips_path_and_reserved_characters():
    assert ins.filename({"name": 'А/Б\\В:Г*?"<>|'}) == "А_Б_В_Г_ЗАСТРАХОВКИ.xlsx"
    assert ins.filename({"name": "   "}) == "работодател_ЗАСТРАХОВКИ.xlsx"


def test_send_is_disabled_with_a_reason_for_each_missing_piece(app, client):
    ids = _seed(app)
    conn = _db(app)
    groups = {g["employer"]["id"]: g for g in ins.pending(conn)}
    s = ins.mail_settings(conn)
    reasons_full = ins.blockers(s, groups[ids["full"]])
    reasons_part = ins.blockers(s, groups[ids["part"]])
    conn.close()
    assert any("пощата" in x for x in reasons_full) and any("застрахователя" in x for x in reasons_full)
    assert any("ЕГН на представляващия" in x for x in reasons_part)
    html = client.get("/insurance").get_data(as_text=True)
    assert re.search(r'<button[^>]*data-help="ins-send"[^>]*disabled', html)
    r = client.post(f"/insurance/{ids['full']}/send", follow_redirects=True)
    assert "не може да се изпрати" in r.get_data(as_text=True)
    conn = _db(app)
    assert conn.execute("SELECT count(*) FROM mail_log").fetchone()[0] == 0
    conn.close()


def test_send_mails_the_insurer_with_one_attachment_and_records_the_workers(app, client, smtp):
    ids = _seed(app)
    _mail_settings(app)
    r = client.post(f"/insurance/{ids['full']}/send", follow_redirects=True)
    assert r.status_code == 200
    assert len(smtp.sent) == 1
    msg = smtp.sent[0]
    assert msg["To"] == "insurer@test.invalid, second@test.invalid"
    assert msg["Cc"] == "office@test.invalid" and msg["Reply-To"] == "office@test.invalid"
    atts = [p for p in msg.iter_attachments()]
    assert len(atts) == 1 and atts[0].get_filename().endswith(".xlsx")
    conn = _db(app)
    log = conn.execute("SELECT * FROM mail_log WHERE kind='insurance'").fetchall()
    assert len(log) == 1 and log[0]["ok"] == 1
    sent = {r["candidate_id"]: r for r in conn.execute("SELECT * FROM insurance_request WHERE state='sent'"
                                                       " AND mail_log_id=?", (log[0]["id"],))}
    assert set(sent) == {ids["digits"], ids["later"]}
    assert sent[ids["digits"]]["start_date"] == "2026-12-10" and sent[ids["digits"]]["end_date"] == "2027-06-10"
    assert conn.execute("SELECT count(*) FROM audit_log WHERE entity='candidate' AND entity_id=?",
                        (ids["digits"],)).fetchone()[0] == 1
    conn.close()
    html = client.get("/insurance").get_data(as_text=True)
    assert "TEST WORKER ONE" not in html and "TEST WORKER THREE" in html


def test_copy_and_answers_go_to_the_address_for_answers_when_one_is_set(app, client, smtp, monkeypatch):
    """13.12.2026: the mailbox that sends may be one nobody reads. The insurer's answer and the office's copy go to
    the address for answers from „Имейл рапорти“; with none set they go to the sender's address, as before."""
    monkeypatch.delenv("DOCAUTOMATE_MAIL_REPLY_TO", raising=False)
    ids = _seed(app)
    _mail_settings(app)
    conn = _db(app)
    conn.execute("INSERT INTO setting (key, value) VALUES ('reply_to', 'people@test.invalid')")
    conn.commit()
    conn.close()
    assert "people@test.invalid" in client.get("/insurance").get_data(as_text=True)     # the page says where
    client.post(f"/insurance/{ids['full']}/send")
    msg = smtp.sent[0]
    assert msg["From"] == "office@test.invalid"
    assert msg["Cc"] == "people@test.invalid" and msg["Reply-To"] == "people@test.invalid"
    conn = _db(app)
    to = conn.execute("SELECT recipients FROM mail_log WHERE kind='insurance'").fetchone()[0]
    conn.close()
    assert to == "insurer@test.invalid, second@test.invalid, people@test.invalid"       # the log names who got it


def _office_mailbox_with_a_password(app):
    conn = _db(app)
    ins.mailer.save_settings(conn, {"smtp_user": "office@test.invalid", "smtp_password": "office-secret"})
    conn.close()


def test_the_insurer_mail_signs_in_to_the_server_the_password_was_typed_for(app, client, smtp):
    ids = _seed(app)
    _mail_settings(app)
    _office_mailbox_with_a_password(app)
    client.post(f"/insurance/{ids['full']}/send")
    assert smtp.logins == [("smtp.test.invalid", "office@test.invalid", "office-secret")] and len(smtp.sent) == 1


def test_the_insurer_mail_is_not_sent_while_the_password_is_for_another_server(app, client, smtp):
    """13.12.2026: the file carries passport data. With the server changed and the password not typed again, the
    mail must not go to the new server at all: the button is off, and a request sent anyway connects to nobody."""
    ids = _seed(app)
    _mail_settings(app)
    _office_mailbox_with_a_password(app)
    conn = _db(app)
    ins.mailer.save_settings(conn, {"smtp_host": "smtp.other.invalid"})
    conn.close()
    html = client.get("/insurance").get_data(as_text=True)
    assert re.search(r'<button[^>]*data-help="ins-send"[^>]*disabled', html) and "няма парола" in html
    r = client.post(f"/insurance/{ids['full']}/send", follow_redirects=True)
    assert "не може да се изпрати" in r.get_data(as_text=True)
    assert smtp.connects == [] and smtp.logins == [] and smtp.sent == []
    conn = _db(app)
    assert conn.execute("SELECT count(*) FROM mail_log").fetchone()[0] == 0
    conn.close()


def test_send_failure_shows_the_error_logs_it_and_records_nobody(app, client, smtp):
    ids = _seed(app)
    _mail_settings(app)
    smtp.fail = "connection refused"
    r = client.post(f"/insurance/{ids['full']}/send", follow_redirects=True)
    assert "Изпращането не успя" in r.get_data(as_text=True)
    conn = _db(app)
    log = conn.execute("SELECT * FROM mail_log WHERE kind='insurance'").fetchall()
    assert len(log) == 1 and log[0]["ok"] == 0 and "connection refused" in log[0]["error"]
    assert conn.execute("SELECT count(*) FROM insurance_request WHERE state='sent'").fetchone()[0] == 1  # the seed
    conn.close()


def test_mark_as_sent_records_the_workers_and_sends_nothing(app, client, smtp):
    ids = _seed(app)
    r = client.post(f"/insurance/{ids['part']}/mark", follow_redirects=True)
    assert r.status_code == 200 and not smtp.sent
    conn = _db(app)
    rows = conn.execute("SELECT * FROM insurance_request WHERE candidate_id=?", (ids["w_part"],)).fetchall()
    assert [r["state"] for r in rows] == ["marked"] and rows[0]["mail_log_id"] is None
    assert conn.execute("SELECT count(*) FROM mail_log").fetchone()[0] == 0
    conn.close()
    assert "TEST WORKER SEVEN" not in client.get("/insurance").get_data(as_text=True)


def test_a_changed_interview_date_offers_request_again(app, client):
    ids = _seed(app)
    conn = _db(app)
    conn.execute("UPDATE candidate SET visa_interview_date='2026-11-25' WHERE id=?", (ids["sent"],))
    conn.commit()
    req = conn.execute("SELECT id FROM insurance_request WHERE candidate_id=?", (ids["sent"],)).fetchone()[0]
    conn.close()
    html = client.get("/insurance").get_data(as_text=True)
    assert "Сменена дата на интервю" in html and "TEST WORKER FIVE" in html and "Заяви отново" in html
    client.post(f"/insurance/requests/{req}/again")
    conn = _db(app)
    assert conn.execute("SELECT state FROM insurance_request WHERE id=?", (req,)).fetchone()[0] == "superseded"
    groups = {g["employer"]["id"]: g for g in ins.pending(conn)}
    conn.close()
    assert ids["sent"] in {r["id"] for r in groups[ids["full"]]["rows"]}


def test_insurer_address_is_saved_by_a_super_user_only(app, client):
    from conftest import make_user
    client.post("/insurance/settings", data={"insurer_to": "a@test.invalid, b@test.invalid"})
    conn = _db(app)
    assert ins.mail_settings(conn)["insurer_to"] == "a@test.invalid, b@test.invalid"
    conn.close()
    make_user(app, "plain", "Обикновен Потребител")
    c = app.test_client()
    c.post("/login", data={"username": "plain", "password": "parola-123"})
    assert c.get("/insurance").status_code == 200
    assert c.post("/insurance/settings", data={"insurer_to": "x@test.invalid"}).status_code == 403


def test_nothing_is_sent_without_the_operator(app):
    src = Path(ins.__file__).read_text(encoding="utf-8")
    assert "Thread" not in src and "start_scheduler" not in src and "before_request" not in src


# ------------------------------------------------------------------ review fixes: overlap and header crash
def test_two_overlapping_sends_for_one_employer_mail_the_insurer_once(app, smtp, monkeypatch):
    """A double-click (or two operators) must not mail the insurer twice nor record a worker twice."""
    import threading
    import time
    ids = _seed(app)
    _mail_settings(app)
    real = FakeSMTP.send_message

    def slow(self, msg):        # the SMTP talk takes a while: the second request arrives meanwhile
        time.sleep(0.5)
        real(self, msg)
    monkeypatch.setattr(FakeSMTP, "send_message", slow)
    results = []

    def one():
        conn = _db(app)
        try:
            results.append(ins.send(conn, ids["full"]))
        finally:
            conn.close()
    workers = [threading.Thread(target=one) for _ in range(2)]
    for w in workers:
        w.start()
        time.sleep(0.1)
    for w in workers:
        w.join(10)
    assert len(smtp.sent) == 1
    assert sorted(ok for ok, _, _ in results) == [False, True]
    conn = _db(app)
    active = conn.execute("SELECT candidate_id, count(*) FROM insurance_request WHERE state IN ('sent','marked')"
                          " GROUP BY candidate_id HAVING count(*) > 1").fetchall()
    assert active == []
    conn.close()


def test_the_database_refuses_a_second_active_request_for_a_worker(app):
    import sqlite3
    ids = _seed(app)
    conn = _db(app)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO insurance_request (candidate_id, employer_id, interview_date, start_date, end_date,"
                     " state) VALUES (?,?,?,?,?,'marked')", (ids["sent"], ids["full"], "2026-11-10", "2026-12-10",
                                                            "2027-06-10"))
    conn.execute("UPDATE insurance_request SET state='superseded' WHERE candidate_id=?", (ids["sent"],))
    conn.execute("INSERT INTO insurance_request (candidate_id, employer_id, interview_date, start_date, end_date,"
                 " state) VALUES (?,?,?,?,?,'sent')", (ids["sent"], ids["full"], "2026-11-10", "2026-12-10",
                                                       "2027-06-10"))   # superseded rows do not count
    conn.close()


def test_send_buttons_disable_themselves_on_submit(app, client):
    ids = _seed(app)
    html = client.get("/insurance").get_data(as_text=True)
    for action in (f"/insurance/{ids['full']}/send", f"/insurance/{ids['full']}/mark"):
        form = re.search(r'<form[^>]*action="' + re.escape(action) + r'"[^>]*>', html).group(0)
        assert "disabled=true" in form.replace(" ", "")


def test_line_breaks_in_the_employer_name_or_insurer_address_do_not_break_the_mail(app, client, smtp):
    ids = _seed(app)
    _mail_settings(app)
    conn = _db(app)
    conn.execute("UPDATE employer SET name=? WHERE id=?", ("Тест Фирма\r\nЕдно", ids["full"]))
    conn.execute("UPDATE setting SET value=? WHERE key='insurer_to'", ("insurer@test.invalid\nsecond@test.invalid",))
    conn.commit()
    conn.close()
    r = client.post(f"/insurance/{ids['full']}/send")
    assert r.status_code == 302
    assert len(smtp.sent) == 1
    msg = smtp.sent[0]
    assert "\n" not in msg["Subject"] and "Тест Фирма Едно" in msg["Subject"]
    assert msg["To"] == "insurer@test.invalid, second@test.invalid"
    conn = _db(app)
    assert [x["ok"] for x in conn.execute("SELECT ok FROM mail_log WHERE kind='insurance'")] == [1]
    conn.close()


def test_a_mail_that_cannot_be_built_is_a_logged_failure_not_a_crash(app, client, smtp):
    ids = _seed(app)
    _mail_settings(app)
    conn = _db(app)
    conn.execute("UPDATE setting SET value=? WHERE key='mail_from'", ("office@test.invalid\nBcc: x@test.invalid",))
    conn.commit()
    conn.close()
    r = client.post(f"/insurance/{ids['full']}/send")
    assert r.status_code == 302
    assert "Изпращането не успя" in client.get("/insurance").get_data(as_text=True)
    assert smtp.sent == []
    conn = _db(app)
    log = conn.execute("SELECT ok FROM mail_log WHERE kind='insurance'").fetchall()
    assert [x["ok"] for x in log] == [0]
    assert conn.execute("SELECT count(*) FROM insurance_request WHERE state='sent'").fetchone()[0] == 1  # the seed
    conn.close()


# ------------------------------------------------------------------ Стаф Мениджмънт
@pytest.fixture
def sm_client(tmp_path, monkeypatch):
    from conftest import make_user
    from docautomate.app import create_app
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")
    monkeypatch.setenv("DOCAUTOMATE_NO_AIRTABLE", "1")
    monkeypatch.setenv("DOCAUTOMATE_NO_MAILER", "1")
    app = create_app(data_dir=tmp_path / "data-sm", testing=True)
    make_user(app, "sm", "Тест СМ", is_super=True)
    c = app.test_client()
    c.post("/login", data={"username": "sm", "password": "parola-123"})
    return c


def test_staff_management_has_no_insurance_page(sm_client):
    assert sm_client.get("/insurance").status_code == 404
    assert sm_client.post("/insurance/1/send").status_code == 404
    assert 'href="/insurance"' not in sm_client.get("/").get_data(as_text=True)
