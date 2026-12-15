from __future__ import annotations

import io
from datetime import date, timedelta
from pathlib import Path

import pytest

from docautomate import mailer
from docautomate.app import create_app
from docautomate.db import connect

from conftest import make_user


def _sm_client(monkeypatch, tmp_path):
    monkeypatch.setenv("DOCAUTOMATE_LEASING", "1")
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")
    sm_app = create_app(data_dir=tmp_path / "sm", testing=True)
    make_user(sm_app, "sm", "SM Admin", is_super=True)
    c = sm_app.test_client()
    r = c.post("/login", data={"username": "sm", "password": "parola-123"})
    assert r.status_code == 302
    return sm_app, c


def _config_mail(app_obj):
    conn = connect(Path(app_obj.config["DATABASE"]))
    conn.execute("INSERT OR REPLACE INTO setting (key, value) VALUES ('smtp_host', 'smtp.example.test')")
    conn.execute("INSERT OR REPLACE INTO setting (key, value) VALUES ('smtp_port', '465')")
    conn.execute("INSERT OR REPLACE INTO setting (key, value) VALUES ('smtp_security', 'ssl')")
    conn.execute("INSERT OR REPLACE INTO setting (key, value) VALUES ('mail_from', 'office@staffconsulting-bg.com')")
    conn.execute("INSERT OR REPLACE INTO setting (key, value) VALUES ('base_url', 'https://staffconsult.tenderops.io')")
    conn.commit()
    conn.close()


def _seed_data(app_obj, leasing: bool = False) -> dict:
    conn = connect(Path(app_obj.config["DATABASE"]))
    npl = conn.execute("SELECT id FROM country WHERE iso3='NPL'").fetchone()["id"]
    uzb = conn.execute("SELECT id FROM country WHERE iso3='UZB'").fetchone()["id"]
    uid = conn.execute("SELECT id FROM app_user LIMIT 1").fetchone()["id"]

    e1 = conn.execute(
        "INSERT INTO employer (name, eik, address, rep_name, phone, email) VALUES (?,?,?,?,?,?)",
        ("Алфа ООД", "111222333", "София", "Иван Иванов", "0888111222", "hr@alpha.test"),
    ).lastrowid
    e2 = conn.execute(
        "INSERT INTO employer (name, eik, address, rep_name, phone, email) VALUES (?,?,?,?,?,?)",
        ("Бета ЕООД", "444555666", "Пловдив", "Петър Петров", "0888333444", ""),
    ).lastrowid

    p1 = conn.execute(
        "INSERT INTO position (employer_id, title) VALUES (?,?)", (e1, "Готвач")
    ).lastrowid
    p2 = conn.execute(
        "INSERT INTO position (employer_id, title) VALUES (?,?)", (e2, "Хигиенист")
    ).lastrowid

    soon = (date.today() + timedelta(days=5)).isoformat()
    w1 = conn.execute(
        "INSERT INTO candidate (name_cyr, name_lat, gender, birth_date, birth_place, citizenship_id,"
        " passport_no, passport_issue_date, passport_expiry, email,"
        " employer_id, position_id, status, visa_type, contact, assigned_user_id, visa_interview_date)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("Дипа Чаудхари", "Deepa Chaudhary", "F", "1996-05-12", "Dang", npl, "PA1839862",
         "2021-01-10", "2031-01-09", "deepa@example.test",
         e1, p1, "Интервю за виза", "3 години", "Partner A", uid, soon),
    ).lastrowid
    w2 = conn.execute(
        "INSERT INTO candidate (name_cyr, name_lat, gender, birth_date, birth_place, citizenship_id,"
        " passport_no, passport_issue_date, passport_expiry, email,"
        " employer_id, position_id, status, visa_type, contact)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("Азиз Каримов", "Aziz Karimov", "M", "1992-03-01", "Tashkent", uzb, "UZ9991112",
         "2020-02-02", "2030-02-01", "aziz@example.test",
         e1, p1, "Работещ", "1 година", "Partner B"),
    ).lastrowid
    w3 = conn.execute(
        "INSERT INTO candidate (name_cyr, name_lat, gender, birth_date, birth_place, citizenship_id,"
        " passport_no, passport_issue_date, passport_expiry, email,"
        " employer_id, position_id, status, visa_type)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("Рам Тапа", "Ram Thapa", "M", "1995-08-20", "Pokhara", npl, "PA7770001",
         "2022-04-01", "2032-03-31", "", e2, p2, "Нов", "3 години"),
    ).lastrowid
    w4 = conn.execute(
        "INSERT INTO candidate (name_cyr, name_lat, gender, citizenship_id, passport_no, email,"
        " employer_id, position_id, status)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        ("Бикрам Гурунг", "Bikram Gurung", "M", npl, "PB1234567", "bikram@example.test",
         e2, p2, "Отказ"),
    ).lastrowid

    if leasing:
        conn.execute(
            "INSERT INTO a3_worker (candidate_id, video_file, cv_file, inactive) VALUES (?,?,?,?)",
            (w1, "v1.mp4", "cv1.pdf", 0),
        )
        conn.execute(
            "INSERT INTO a3_worker (candidate_id, video_file, cv_file, inactive) VALUES (?,?,?,?)",
            (w2, "", "", 1),
        )
        conn.execute(
            "INSERT INTO a3_worker_intake (token_hash, token_tail, candidate_id, invite_email, status, expires_at)"
            " VALUES (?,?,?,?,?,datetime('now','localtime','+30 days'))",
            ("hash1", "tail1", w2, "aziz@example.test", "submitted"),
        )
        conn.execute(
            "INSERT INTO a3_reservation (candidate_id, employer_id, start_date, duration_n, duration_unit,"
            " hold_until, status) VALUES (?,?,?,?,?,?,?)",
            (w1, e1, date.today().isoformat(), 3, "months", soon, "pending"),
        )
        conn.execute(
            "INSERT INTO a3_invoice (employer_id, period, status, gross) VALUES (?,?,?,?)",
            (e1, "2026-12", "issued", "1200.00"),
        )
    conn.commit()
    conn.close()
    return {"e1": e1, "e2": e2, "p1": p1, "p2": p2, "w1": w1, "w2": w2, "w3": w3, "w4": w4, "npl": npl, "uzb": uzb}


def test_candidate_email_column_and_form_edit(app, client):
    ids = _seed_data(app)
    r = client.get(f"/candidates/{ids['w1']}")
    assert r.status_code == 200
    assert "deepa@example.test" in r.get_data(as_text=True)

    r2 = client.post(f"/candidates/{ids['w3']}", data={
        "name_cyr": "Рам Тапа",
        "name_lat": "Ram Thapa",
        "birth_date": "20.08.1995",
        "birth_place": "Pokhara",
        "citizenship_id": str(ids["npl"]),
        "passport_no": "PA7770001",
        "passport_issue_date": "01.04.2022",
        "passport_expiry": "31.03.2032",
        "employer_id": str(ids["e2"]),
        "position_id": str(ids["p2"]),
        "email": "ram.thapa@example.test",
    })
    assert r2.status_code == 302
    conn = connect(Path(app.config["DATABASE"]))
    row = conn.execute("SELECT email FROM candidate WHERE id=?", (ids["w3"],)).fetchone()
    conn.close()
    assert row["email"] == "ram.thapa@example.test"


def test_worker_and_employer_filters_non_leasing(app, client):
    ids = _seed_data(app, leasing=False)

    # Non-leasing hides SM-specific selects
    r = client.get("/communications")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "comm-intake-status" not in html
    assert "Deepa Chaudhary" in html
    assert "Aziz Karimov" in html

    # Exclude Нов / Отказ
    r = client.get("/communications?exclude_new_refused=1")
    html = r.get_data(as_text=True)
    assert "Deepa Chaudhary" in html
    assert "Aziz Karimov" in html
    assert "Ram Thapa" not in html
    assert "Bikram Gurung" not in html

    # Country + upcoming interview preset + contact
    r = client.get(f"/communications?country={ids['npl']}&stage_preset=upcoming_interview&contact=Partner+A")
    html = r.get_data(as_text=True)
    assert "Deepa Chaudhary" in html
    assert "Aziz Karimov" not in html

    # Missing email filter
    r = client.get("/communications?email_state=missing")
    html = r.get_data(as_text=True)
    assert "Ram Thapa" in html
    assert "Deepa Chaudhary" not in html

    # Employers tab + has_workers + has_email
    r = client.get("/communications?audience=employers&emp_filter=has_workers&email_state=has")
    html = r.get_data(as_text=True)
    assert "Алфа ООД" in html
    assert "Бета ЕООД" not in html


def test_sm_mode_leasing_filters(monkeypatch, tmp_path):
    sm_app, c = _sm_client(monkeypatch, tmp_path)
    _seed_data(sm_app, leasing=True)

    r = c.get("/communications")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "comm-intake-status" in html
    assert "{{intake_link}}" in html

    # Intake submitted + inactive + no_video
    r = c.get("/communications?intake_status=submitted&lease_state=inactive&media_filter=no_video")
    html = r.get_data(as_text=True)
    assert "Aziz Karimov" in html
    assert "Deepa Chaudhary" not in html

    # Reserved + has_video
    r = c.get("/communications?lease_state=reserved&media_filter=has_video")
    html = r.get_data(as_text=True)
    assert "Deepa Chaudhary" in html
    assert "Aziz Karimov" not in html

    # Employer unpaid invoices filter
    r = c.get("/communications?audience=employers&emp_filter=unpaid_invoices")
    html = r.get_data(as_text=True)
    assert "Алфа ООД" in html
    assert "Бета ЕООД" not in html


def test_bulk_email_import_passport_and_name(app, client):
    ids = _seed_data(app)
    # Use Cyrillic lookalike РА7770001 to verify norm_passport matching, plus name-only line
    csv_text = "РА7770001,ram.imported@example.test\nUnknown Person,nope@example.test\n"
    r = client.post(
        "/communications/import-emails",
        data={
            "raw_emails": csv_text,
            "email_file": (io.BytesIO(b""), ""),
        },
        follow_redirects=True,
    )
    assert r.status_code == 200
    assert "съвпадения 1" in r.get_data(as_text=True)
    conn = connect(Path(app.config["DATABASE"]))
    email = conn.execute("SELECT email FROM candidate WHERE id=?", (ids["w3"],)).fetchone()["email"]
    audit = conn.execute(
        "SELECT new_value FROM audit_log WHERE entity='candidate' AND entity_id=? AND field='email'",
        (ids["w3"],),
    ).fetchone()
    conn.close()
    assert email == "ram.imported@example.test"
    assert audit and audit["new_value"] == "ram.imported@example.test"


def test_preview_test_send_campaign_dedup_retry_and_templates(monkeypatch, tmp_path):
    sm_app, c = _sm_client(monkeypatch, tmp_path)
    _config_mail(sm_app)
    ids = _seed_data(sm_app, leasing=True)

    sent_msgs = []
    fail_for = {"bikram@example.test"}

    class FakeSMTP:
        def __init__(self, host, port, timeout=30, context=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, u, p):
            pass

        def send_message(self, msg):
            to_addr = str(msg["To"])
            if to_addr in fail_for:
                raise RuntimeError("SMTP temporary 451 failure")
            sent_msgs.append(msg)

    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", FakeSMTP)

    # Preview returns personalized HTML & variable substitution
    pr = c.post("/communications/preview", data={
        "audience": "workers",
        "subject": "Hello {{name_lat}}",
        "body": "Employer={{employer}}\nLink={{intake_link}}",
        "recipient_ids": [str(ids["w1"]), str(ids["w3"])],
    })
    assert pr.status_code == 200
    pdata = pr.get_json()
    assert pdata["subject"] == "Hello Deepa Chaudhary"
    assert pdata["selected"] == 2
    assert pdata["sendable"] == 1
    assert "Алфа ООД" in pdata["html"]

    # Test-only send
    tr = c.post("/communications/send", data={
        "audience": "workers",
        "subject": "Hi {{name_lat}}",
        "body": "Test body {{employer}}",
        "recipient_ids": [str(ids["w1"])],
        "test_only": "1",
        "test_email": "tester@example.test",
    })
    assert tr.status_code == 302
    assert len(sent_msgs) == 1
    assert sent_msgs[0]["Subject"] == "[ТЕСТ] Hi Deepa Chaudhary"
    assert sent_msgs[0]["To"] == "tester@example.test"
    sent_msgs.clear()

    # Bulk campaign with {{intake_link}}, attachment, 1 success + 1 failed
    cr = c.post("/communications/send", data={
        "audience": "workers",
        "subject": "Invite {{name_lat}}",
        "body": "Open: {{intake_link}}",
        "recipient_ids": [str(ids["w1"]), str(ids["w4"])],
        "attachments": (io.BytesIO(b"%PDF-1.4 sample"), "info.pdf"),
    })
    assert cr.status_code == 302
    camp_url = cr.headers["Location"]
    cid = int(camp_url.rstrip("/").split("/")[-1])

    assert len(sent_msgs) == 1
    assert sent_msgs[0]["To"] == "deepa@example.test"
    atts = list(sent_msgs[0].iter_attachments())
    assert len(atts) == 1
    assert atts[0].get_filename() == "info.pdf"

    # Verify intake invite generated for Deepa with real token link
    conn = connect(Path(sm_app.config["DATABASE"]))
    camp = conn.execute("SELECT * FROM comm_campaign WHERE id=?", (cid,)).fetchone()
    assert camp["status"] == "partial"
    assert camp["sent_count"] == 1 and camp["failed_count"] == 1
    rec_w1 = conn.execute(
        "SELECT rendered_html FROM comm_recipient WHERE campaign_id=? AND entity_id=?", (cid, ids["w1"])
    ).fetchone()
    assert "https://staffconsult.tenderops.io/intake/" in rec_w1["rendered_html"]
    invites = conn.execute("SELECT count(*) FROM a3_worker_intake WHERE candidate_id=?", (ids["w1"],)).fetchone()[0]
    assert invites >= 1
    conn.close()

    # Status JSON & campaign view
    assert c.get(f"/communications/{cid}/status").get_json()["status"] == "partial"
    assert c.get(f"/communications/{cid}").status_code == 200
    assert c.get("/communications/history").status_code == 200

    # Retry failed now succeeds
    fail_for.clear()
    sent_msgs.clear()
    rr = c.post(f"/communications/{cid}/retry")
    assert rr.status_code == 302
    assert len(sent_msgs) == 1
    assert sent_msgs[0]["To"] == "bikram@example.test"
    assert c.get(f"/communications/{cid}/status").get_json()["status"] == "done"

    # 24h dedup prevents accidental duplicate to w1 unless force_resend=1
    sent_msgs.clear()
    dr = c.post("/communications/send", data={
        "audience": "workers",
        "subject": "Invite {{name_lat}}",
        "body": "Repeat",
        "recipient_ids": [str(ids["w1"])],
    })
    assert dr.status_code == 302
    assert len(sent_msgs) == 0

    fr = c.post("/communications/send", data={
        "audience": "workers",
        "subject": "Invite {{name_lat}}",
        "body": "Forced repeat",
        "recipient_ids": [str(ids["w1"])],
        "force_resend": "1",
    })
    assert fr.status_code == 302
    assert len(sent_msgs) == 1

    # Template create + delete
    tcreate = c.post("/communications/templates", data={
        "name": "Тестов шаблон",
        "audience": "workers",
        "subject": "Здравейте {{name_lat}}",
        "body": "Текст",
    })
    assert tcreate.status_code == 302
    conn = connect(Path(sm_app.config["DATABASE"]))
    tid = conn.execute("SELECT id FROM comm_template WHERE name='Тестов шаблон'").fetchone()["id"]
    conn.close()
    assert c.post(f"/communications/templates/{tid}/delete").status_code == 302


def test_communications_suggest_dropdown_and_cyrillic_search(monkeypatch, tmp_path):
    sm_app, c = _sm_client(monkeypatch, tmp_path)
    _seed_data(sm_app, leasing=True)

    # Autocomplete container is wired in the rendered page
    page_html = c.get("/communications").get_data(as_text=True)
    assert 'id="comm-ac-menu"' in page_html
    assert 'data-suggest-url="/communications/suggest"' in page_html

    # Lowercase Cyrillic query matches both Cyrillic name and Cyrillic->Latin transliterated query
    s1 = c.get("/communications/suggest?audience=workers&q=дипа")
    assert s1.status_code == 200
    d1 = s1.get_json()
    assert d1["total"] == 1
    assert d1["items"][0]["display_name"] == "Deepa Chaudhary"
    assert d1["items"][0]["valid_email"] == "deepa@example.test"
    assert d1["items"][0]["country_name"] == "Непал"
    assert d1["items"][0]["status"] == "Интервю за виза"
    assert d1["items"][0]["employer_name"] == "Алфа ООД"
    assert d1["items"][0]["visa_type"] == "3 години"
    assert d1["items"][0]["passport_no"] == "PA1839862"
    assert d1["items"][0]["profile_url"].startswith("/candidates/")

    # Cyrillic query matching Latin surname & filter form submit also work case-insensitively
    s2 = c.get("/communications/suggest?audience=workers&q=чаудхари")
    assert s2.get_json()["total"] == 1
    f_html = c.get("/communications?audience=workers&q=дипа").get_data(as_text=True)
    assert "Deepa Chaudhary" in f_html and "Aziz Karimov" not in f_html

    # Employers audience suggest returns email, EIK, rep, counts
    se = c.get("/communications/suggest?audience=employers&q=алфа")
    assert se.status_code == 200
    de = se.get_json()
    assert de["total"] == 1
    assert de["items"][0]["display_name"] == "Алфа ООД"
    assert de["items"][0]["valid_email"] == "hr@alpha.test"
    assert de["items"][0]["eik"] == "111222333"
    assert de["items"][0]["worker_count"] == 2
