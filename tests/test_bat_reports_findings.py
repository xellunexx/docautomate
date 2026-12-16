"""Battery wave, group `reports`: the dashboard, the reports, the report e-mails and the insurance request.

One test per finding (fid in the name). All names, numbers and addresses are synthetic test values."""
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from docautomate import insurance as ins
from docautomate import mailer, pipeline, reports
from docautomate import schedule as sched
from docautomate.db import connect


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


# ------------------------------------------------------------------ D8-01 insurance: worker data is a blocker
def test_d8_01_worker_without_passport_birth_date_name_or_citizenship_is_left_out_of_the_send(app, monkeypatch):
    monkeypatch.setattr(ins, "_today", lambda: date(2026, 11, 1))
    c = _db(app)
    country = c.execute("INSERT INTO country (name) VALUES ('Тестова държава')").lastrowid
    emp = c.execute("INSERT INTO employer (name, eik, address, rep_name, rep_egn) VALUES "
                    "('Тест Фирма Бат', '111222333', 'гр. Тестово 1', 'Иван Тестов', '7001010000')").lastrowid
    full = c.execute("INSERT INTO candidate (name_lat, citizenship_id, birth_date, passport_no, status,"
                     " visa_interview_date, employer_id) VALUES ('BAT FULL',?,'1990-01-02','X0000001',"
                     " 'Интервю за виза','2026-11-10',?)", (country, emp)).lastrowid
    blank = c.execute("INSERT INTO candidate (name_lat, passport_no, status, visa_interview_date, employer_id)"
                      " VALUES ('', '', 'Интервю за виза', '2026-11-10', ?)", (emp,)).lastrowid
    for k, v in {"smtp_host": "smtp.test.invalid", "mail_from": "office@test.invalid",
                 "insurer_to": "insurer@test.invalid"}.items():
        c.execute("INSERT INTO setting (key, value) VALUES (?,?)", (k, v))
    c.commit()
    group = ins.group_for(c, emp)
    reasons = ins.blockers(ins.mail_settings(c), group)
    gaps = {r["id"]: r["gaps"] for r in group["rows"] + group["incomplete"]}
    assert gaps[full] == [] and set(gaps[blank]) == {"име на латиница", "дата на раждане", "номер на паспорт",
                                                       "гражданство"}
    # REP-7 (operator decision): the gap is a warning, the worker is left out, the complete one can be sent
    assert [r["id"] for r in group["rows"]] == [full] and reasons == []
    # once the data is complete the worker is back in the file
    c.execute("UPDATE candidate SET name_lat='BAT TWO', birth_date='1991-02-03', passport_no='X0000002',"
              " citizenship_id=? WHERE id=?", (country, blank))
    c.commit()
    assert sorted(r["id"] for r in ins.group_for(c, emp)["rows"]) == sorted([full, blank])
    c.close()


# ------------------------------------------------------------------ D8-03 residence card leaves out ended workers
def test_d8_03_residence_card_and_mail_leave_out_fired_escaped_and_refused_workers():
    today = date(2026, 12, 14)
    rows = [_row(ref_no=1, status="Работещ", residence_until=(today + timedelta(days=10)).isoformat())]
    rows += [_row(ref_no=i + 2, status=s, residence_until=(today + timedelta(days=10)).isoformat())
             for i, s in enumerate(sched.EXTRA_STATUSES)]
    rows += [_row(ref_no=9, status="Уволнен")]
    g = reports.residence(rows, today)
    assert [x["r"]["ref_no"] for x in g["red"]] == [1]
    assert g["none"] == []


# ------------------------------------------------------------------ D8-04 / D8-05 permit card
def test_d8_04_permit_card_counts_only_permits_already_received():
    today = date(2026, 12, 14)
    rows = [_row(ref_no=1, status="Получено разрешение", permit_date="2026-12-14"),
            _row(ref_no=2, status="Получено разрешение", permit_date="2026-12-20")]   # a future date: not received
    out = reports.permits(rows, date(2026, 12, 14), date(2026, 12, 20), today)
    assert [x["r"]["ref_no"] for x in out["rows"]] == [1]
    assert all(x["days"] >= 0 for x in out["rows"])


def test_d8_05_permit_date_is_coloured_only_by_the_delay_counted_from_the_permit():
    today = date(2026, 12, 14)
    long_ago = (today - timedelta(days=60)).isoformat() + " 08:00:00"
    rows = [_row(ref_no=4, status="Подаден АЗ", status_changed_at=long_ago, permit_date="2026-12-14"),
            _row(ref_no=5, status="Получено разрешение", status_changed_at=long_ago, permit_date="2026-10-01")]
    assert sched.addition_info(rows[0], today)["delay"] == "red"     # the current status is late …
    out = {x["r"]["ref_no"]: x["delay"] for x in reports.permits(rows, date(2026, 10, 1), today, today)["rows"]}
    assert out[4] == ""                                               # … but not the permit received today
    assert out[5] == "red"                                            # still waiting after the permit: red


# ------------------------------------------------------------------ D8-07 / D8-08 mail settings
def test_d8_07_line_break_in_sender_is_refused_on_save_and_a_bad_header_is_logged_not_raised(app):
    c = _db(app)
    errors = mailer.save_settings(c, {"smtp_host": "smtp.test.invalid", "mail_from": "office@test.invalid\nBcc: x@y.z",
                                      "mail_extra": "boss@test.invalid"})
    assert errors and "mail_from" in errors
    assert mailer.settings(c).get("mail_from", "") == ""             # the bad value was not stored
    # a bad value that reached the database another way is a logged failure, not a crash
    c.execute("INSERT INTO setting (key, value) VALUES ('mail_from', 'office@test.invalid\nBcc: x@y.z')"
              " ON CONFLICT(key) DO UPDATE SET value=excluded.value")
    c.commit()
    with app.app_context():
        ok, err = mailer.deliver(c, ["boss@test.invalid"], "Тема", "<p>x</p>", "delays", "2026-12-14")
    assert not ok and err
    assert c.execute("SELECT ok FROM mail_log ORDER BY id DESC").fetchone()[0] == 0
    c.close()


def test_d8_08_send_hour_port_and_security_are_checked_on_save(app):
    c = _db(app)
    errors = mailer.save_settings(c, {"send_hour": "25", "smtp_port": "abc", "smtp_security": "tls"})
    assert set(errors) == {"send_hour", "smtp_port", "smtp_security"}
    s = mailer.settings(c)
    assert (s["send_hour"], s["smtp_port"], s["smtp_security"]) == ("8", "465", "ssl")   # defaults kept
    assert mailer.save_settings(c, {"send_hour": "23", "smtp_port": "587", "smtp_security": "STARTTLS"}) == {}
    s = mailer.settings(c)
    assert (s["send_hour"], s["smtp_port"], s["smtp_security"]) == ("23", "587", "starttls")
    # an out-of-range hour that came from elsewhere (.env) falls back to 8 instead of never sending
    c.execute("UPDATE setting SET value='24' WHERE key='send_hour'")
    c.commit()
    assert ("delays", "2027-02-09") in mailer.due(c, datetime(2027, 2, 9, 9, 0))   # weekly/monthly catch up (D8-02)
    c.close()


def test_d8_07_settings_screen_flashes_the_refused_fields(client, app):
    r = client.post("/settings/mail", data={"send_hour": "99"}, follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "Час на изпращане" in html and "Не е записано" in html


# ------------------------------------------------------------------ D8-09 Без движение uses the instance's path
def test_d8_09_stalled_list_uses_the_family_of_the_running_instance(monkeypatch):
    today = date(2026, 12, 14)
    r = _row(status=sched.APOSTILLE_STATUS, status_changed_at="2026-11-01 08:00:00")
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", sched.SM_INSTANCE)
    out = pipeline.stalled([r], today)
    assert [x["days"] for x in out] == [43] and out[0]["next"] == "Готови документи"
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "docautomate")
    assert pipeline.stalled([r], today) == []


# ------------------------------------------------------------------ D7-02 a return to „Нов“ restarts the clock
def test_d7_02_return_to_new_counts_from_the_return_not_from_creation(app):
    c = _db(app)
    cid = c.execute("INSERT INTO candidate (name_cyr, status, created_at, status_changed_at) VALUES"
                    " ('Бат Връщане', 'Нов', '2025-11-01 08:00:00', '2026-12-13 08:00:00')").lastrowid
    c.execute("INSERT INTO status_history (candidate_id, old_status, new_status, changed_at) VALUES"
              " (?, 'Работещ', 'Нов', '2026-12-13 08:00:00')", (cid,))
    # an imported worker: created in Airtable long ago, status set on the import day, no return
    imp = c.execute("INSERT INTO candidate (name_cyr, status, created_at, status_changed_at) VALUES"
                    " ('Бат Внос', 'Нов', '2026-11-01 08:00:00', '2026-12-10 08:00:00')").lastrowid
    c.execute("INSERT INTO status_history (candidate_id, old_status, new_status, changed_at) VALUES"
              " (?, '', 'Нов', '2026-12-10 08:00:00')", (imp,))
    c.commit()
    rows = {r["id"]: r for r in reports.workers(c)}
    today = date(2026, 12, 14)
    assert sched.addition_info(rows[cid], today)["days_in_status"] == 1
    assert sched.addition_info(rows[imp], today)["days_in_status"] == 43    # unchanged: from Airtable creation
    assert pipeline.stalled_days(dict(rows[cid]), today) is None
    c.close()


# ------------------------------------------------------------------ D7-06 a future date is not proof
def test_d7_06_future_dates_do_not_unblock_past_event_steps():
    today = date(2026, 12, 14)

    def blocked(status, **dates):
        w = {"status": status, "visa_type": "3 години", **dates}
        return pipeline.plan_step(w, attachments=set(), doc_plan=None, position=None, today=today).blocked

    assert blocked("Получена виза", arrival_date="2031-01-01")
    assert not blocked("Получена виза", arrival_date="2026-12-14")
    assert blocked("Преминал интервю", visa_date="2030-06-01")
    assert not blocked("Преминал интервю", visa_date="2026-12-01")
    assert blocked("Подаден АЗ", permit_date="2027-01-01")
    assert not blocked("Подаден АЗ", permit_date="2026-12-13")


# ------------------------------------------------------------------ D8-12 the median is a whole number of days
def test_d8_12_stage_median_is_a_whole_number():
    st = reports.stage_times([_row(filed_date="2026-01-01", permit_date="2026-01-11"),
                              _row(filed_date="2026-01-01", permit_date="2026-01-12")])
    assert st["permit"]["median"] == 11 and isinstance(st["permit"]["median"], int)


# ------------------------------------------------------------------ D9-07 the 3-day boundary and the order
def test_d9_07_stall_warns_at_exactly_three_days_not_two_and_lists_longest_first():
    today = date(2026, 12, 14)

    def w(days, ref):
        return _row(ref_no=ref, status="Готови документи",
                    status_changed_at=(today - timedelta(days=days)).isoformat() + " 08:00:00")
    assert pipeline.STALL_DAYS == 3
    assert pipeline.stalled_days(w(3, 1), today) == 3
    assert pipeline.stalled_days(w(2, 1), today) is None
    out = pipeline.stalled([w(4, 1), w(6, 2), w(2, 3)], today)
    assert [x["r"]["ref_no"] for x in out] == [2, 1]
