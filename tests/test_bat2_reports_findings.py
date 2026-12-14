"""Battery round 2, group `reports`: the review findings REP-1 … REP-7 on the round-1 fixes.

One test per finding (id in the name). All names, numbers and addresses are synthetic test values."""
from datetime import date, timedelta
from pathlib import Path

import pytest

from docautomate import db as dbm
from docautomate import insurance as ins
from docautomate import mailer, pipeline, reports
from docautomate import schedule as sched
from docautomate.db import connect

TODAY = date(2026, 12, 14)


def _db(app):
    return connect(Path(app.config["DATABASE"]))


def _row(**cols):
    base = {"status": "Нов", "status_changed_at": None, "created_at": "2026-01-01 08:00:00", "residence_until": None,
            "filed_date": None, "permit_date": None, "visa_interview_date": None, "visa_date": None,
            "arrival_date": None, "migration_reg_date": None, "lk_submit_date": None, "lk_pickup_date": None,
            "ref_no": 1, "name_cyr": "А", "visa_type": "3 години"}
    return {**base, **cols}


@pytest.fixture(autouse=True)
def _no_env_mail(monkeypatch):
    for name in ("SMTP_HOST", "SMTP_PORT", "SMTP_SECURITY", "SMTP_USER", "SMTP_PASSWORD", "MAIL_FROM", "MAIL_TO",
                 "MAIL_HOUR"):
        monkeypatch.delenv("DOCAUTOMATE_" + name, raising=False)


# ------------------------------------------------------------------ REP-1 family per worker
def test_rep_1_sm_instance_still_lists_a_worker_stalled_in_legalisation(monkeypatch):
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", sched.SM_INSTANCE)
    r = _row(status=sched.LEGALISATION_STATUS, status_changed_at="2026-11-01 08:00:00")
    out = pipeline.stalled([r], TODAY)
    assert [x["days"] for x in out] == [43] and out[0]["next"] == "Готови документи"
    # the SM-only stage keeps the SM path on the SM instance
    a = _row(status=sched.APOSTILLE_STATUS, status_changed_at="2026-11-01 08:00:00")
    assert [x["next"] for x in pipeline.stalled([a], TODAY)] == ["Готови документи"]
    # „Нов“ is on the SM path: its next step there is the apostille
    assert pipeline.family_for("Нов", "3 години") == pipeline.FAMILY_SM
    assert pipeline.family_for(sched.LEGALISATION_STATUS, "3 години") == pipeline.FAMILY_SC
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "docautomate")
    assert pipeline.family_for("Нов", "3 години") == pipeline.FAMILY_SC
    assert pipeline.stalled([a], TODAY) == []


def test_rep_1_profile_uses_the_same_family_as_the_dashboard(client, app, monkeypatch):
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", sched.SM_INSTANCE)
    c = _db(app)
    changed = (date.today() - timedelta(days=10)).isoformat() + " 08:00:00"
    cid = c.execute("INSERT INTO candidate (name_cyr, status, visa_type, created_at, status_changed_at) VALUES"
                    " ('Бат Апостил', ?, '3 години', ?, ?)", (sched.APOSTILLE_STATUS, changed, changed)).lastrowid
    c.commit()
    c.close()
    html = client.get(f"/candidates/{cid}").get_data(as_text=True)
    assert "Без движение 10 дни" in html
    assert "Следваща стъпка: Готови документи" in html


# ------------------------------------------------------------------ REP-2 a reused id does not inherit history
def test_rep_2_new_worker_on_a_reused_id_counts_from_its_own_creation(app):
    c = _db(app)
    old = c.execute("INSERT INTO candidate (name_cyr, status, created_at, status_changed_at) VALUES"
                    " ('Бат Стар', 'Нов', '2025-01-01 08:00:00', '2025-02-01 09:00:00')").lastrowid
    c.execute("INSERT INTO status_history (candidate_id, old_status, new_status, changed_at) VALUES"
              " (?, 'Готови документи', 'Нов', '2025-02-01 09:00:00')", (old,))
    dbm.retire_status_history(c, old)                           # as worker_delete (REPORTS-1): tagged, kept
    c.execute("DELETE FROM candidate WHERE id=?", (old,))
    new = c.execute("INSERT INTO candidate (name_cyr, status, created_at) VALUES"
                    " ('Бат Нов', 'Нов', '2026-12-13 08:00:00')").lastrowid
    c.commit()
    assert new == old                                            # SQLite reused the id
    rows = {r["id"]: r for r in reports.workers(c)}
    info = sched.addition_info(rows[new], TODAY)
    assert info["days_in_status"] == 1 and info["delay"] == ""
    assert pipeline.stalled([rows[new]], TODAY) == []
    c.close()


def test_rep_2_status_start_ignores_a_return_before_creation():
    # REPORTS-1: a deleted worker's rows never reach status_start (tagged in status_history), so the return row
    # is trusted as given; no created_at comparison
    assert sched.status_start("Нов", None, "2026-12-13 08:00:00", None) == date(2026, 12, 13)
    assert sched.status_start("Нов", None, "2026-01-01 08:00:00", "2026-12-13 09:00:00") == date(2026, 12, 13)
    assert sched.status_start("Нов", None, None, "2026-12-13 09:00:00") == date(2026, 12, 13)


# ------------------------------------------------------------------ REP-3 grid, profile and JSON agree
def test_rep_3_grid_profile_and_save_count_a_return_to_new_from_the_return(client, app):
    c = _db(app)
    today = date.today()
    created = (today - timedelta(days=400)).isoformat() + " 08:00:00"
    back = (today - timedelta(days=1)).isoformat() + " 08:00:00"
    cid = c.execute("INSERT INTO candidate (name_cyr, status, visa_type, created_at, status_changed_at) VALUES"
                    " ('Бат Върнат', 'Нов', '3 години', ?, ?)", (created, back)).lastrowid
    c.execute("INSERT INTO status_history (candidate_id, old_status, new_status, changed_at) VALUES"
              " (?, 'Работещ', 'Нов', ?)", (cid, back))
    c.commit()
    c.close()
    grid = client.get("/schedule?group=none").get_data(as_text=True)
    assert 'data-out="days">1<' in grid and 'data-out="days">400<' not in grid
    profile = client.get(f"/candidates/{cid}").get_data(as_text=True)
    assert "1 ден в този статус" in profile and "400 дни" not in profile
    assert "1 ден в „Нов“" in profile    # R4-RECORDS-N1: 1 ден, not 1 дни
    r = client.post(f"/schedule/{cid}", json={"lk_submit_date": ""})
    assert r.get_json()["days_in_status"] == 1 and r.get_json()["days_word"] == "ден"


# ------------------------------------------------------------------ REP-4 dd.mm.yyyy is not proof when future
def test_rep_4_future_date_in_bulgarian_format_does_not_unblock_the_step():
    def blocked(status, **dates):
        w = {"status": status, "visa_type": "3 години", **dates}
        return pipeline.plan_step(w, attachments=set(), doc_plan=None, position=None, today=TODAY).blocked

    assert blocked("Преминал интервю", visa_date="15.12.2026")
    assert not blocked("Преминал интервю", visa_date="14.12.2026")
    assert blocked("Подаден АЗ", permit_date="01.01.2027")
    assert not blocked("Подаден АЗ", permit_date="13.12.2026")


# ------------------------------------------------------------------ REP-5 only ASCII digits
def test_rep_5_unicode_digits_are_refused_not_a_crash(app):
    assert mailer._check("send_hour", "²")[1]
    assert mailer._check("smtp_port", "٤٦٥")[1]
    assert mailer._check("send_hour", "7") == ("7", "")
    c = _db(app)
    assert set(mailer.save_settings(c, {"send_hour": "²", "smtp_port": "²"})) == {"send_hour", "smtp_port"}
    c.close()


def test_rep_5_settings_screen_refuses_unicode_digits(client):
    r = client.post("/settings/mail", data={"send_hour": "²"}, follow_redirects=True)
    assert r.status_code == 200 and "Не е записано" in r.get_data(as_text=True)


# ------------------------------------------------------------------ REP-6 sender with a quoted display name
@pytest.mark.parametrize("value", ['"Staff, Ltd" <office@test.invalid>', "Офис <office@test.invalid>",
                                   "office@test.invalid"])
def test_rep_6_a_single_sender_is_accepted(value):
    assert mailer._check("mail_from", value) == (value, "")


@pytest.mark.parametrize("value", ["a@test.invalid, b@test.invalid", "a@test.invalid; b@test.invalid",
                                   "office@test.invalid\nBcc: x@y.z", "office@test.invalid\x7f", "office",
                                   "Офис <office>"])
def test_rep_6_two_addresses_control_characters_or_no_address_are_refused(value):
    assert mailer._check("mail_from", value)[1]


# ------------------------------------------------------------------ REP-7 a gap leaves out one worker, not all
def _insurance_setup(app, monkeypatch):
    monkeypatch.setattr(ins, "_today", lambda: date(2026, 11, 1))
    c = _db(app)
    country = c.execute("INSERT INTO country (name) VALUES ('Тестова държава')").lastrowid
    emp = c.execute("INSERT INTO employer (name, eik, address, rep_name, rep_egn) VALUES "
                    "('Тест Фирма Бат2', '111222333', 'гр. Тестово 1', 'Иван Тестов', '7001010000')").lastrowid
    for k, v in {"smtp_host": "smtp.test.invalid", "mail_from": "office@test.invalid",
                 "insurer_to": "insurer@test.invalid"}.items():
        c.execute("INSERT INTO setting (key, value) VALUES (?,?)", (k, v))
    return c, country, emp


def test_rep_7_incomplete_worker_is_a_warning_and_the_complete_ones_are_sent(app, monkeypatch):
    c, country, emp = _insurance_setup(app, monkeypatch)
    full = c.execute("INSERT INTO candidate (name_lat, citizenship_id, birth_date, passport_no, status,"
                     " visa_interview_date, employer_id) VALUES ('BAT FULL',?,'1990-01-02','X0000001',"
                     " 'Интервю за виза','2026-11-10',?)", (country, emp)).lastrowid
    blank = c.execute("INSERT INTO candidate (name_lat, passport_no, status, visa_interview_date, employer_id)"
                      " VALUES ('', '', 'Интервю за виза', '2026-11-10', ?)", (emp,)).lastrowid
    c.commit()
    group = ins.group_for(c, emp)
    assert [r["id"] for r in group["rows"]] == [full]
    assert [r["id"] for r in group["incomplete"]] == [blank]
    assert set(group["incomplete"][0]["gaps"]) == {"име на латиница", "дата на раждане", "номер на паспорт",
                                                   "гражданство"}
    assert ins.blockers(ins.mail_settings(c), group) == []
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, *a):
            pass

        def send_message(self, msg):
            sent.append(msg)

    monkeypatch.setattr(ins.smtplib, "SMTP_SSL", FakeSMTP)
    ok, err, rows = ins.send(c, emp)
    assert ok, err
    assert [r["id"] for r in rows] == [full] and len(sent) == 1
    state = dict(c.execute("SELECT candidate_id, state FROM insurance_request").fetchall())
    assert state == {full: "sent"}
    # the incomplete worker still waits for a request
    assert [r["id"] for r in ins.group_for(c, emp)["incomplete"]] == [blank]
    c.close()


def test_rep_7_send_is_blocked_only_when_no_complete_worker_remains(app, monkeypatch, client):
    c, country, emp = _insurance_setup(app, monkeypatch)
    c.execute("INSERT INTO candidate (name_lat, passport_no, status, visa_interview_date, employer_id)"
              " VALUES ('', '', 'Интервю за виза', '2026-11-10', ?)", (emp,))
    c.commit()
    group = ins.group_for(c, emp)
    assert group["rows"] == []
    reasons = ins.blockers(ins.mail_settings(c), group)
    assert any("пълни данни" in x for x in reasons), reasons
    c.close()
    html = client.get("/insurance").get_data(as_text=True)
    assert "Тест Фирма Бат2" in html and "не влиза във файла и писмото" in html
    assert 'data-help="ins-send"' in html and "disabled>Изпрати на застрахователя" in html
