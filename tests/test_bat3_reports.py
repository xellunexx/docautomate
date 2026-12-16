"""Battery round 3, group `reports`: REPORTS-1, REPORTS-4, REPORTS-6.

One test per finding (id in the name). All names, numbers and addresses are synthetic test values."""
from datetime import date, timedelta
from pathlib import Path

from docautomate import db as dbm
from docautomate import insurance as ins
from docautomate import pipeline, reports
from docautomate import schedule as sched
from docautomate.db import connect

TODAY = date(2026, 12, 14)


def _db(app):
    return connect(Path(app.config["DATABASE"]))


# ------------------------------------------------------------------ REPORTS-1 a deleted worker's history is retired
def _old_worker_with_a_return_to_new(c, back):
    old = c.execute("INSERT INTO candidate (name_cyr, status, created_at, status_changed_at) VALUES"
                    " ('Бат3 Стар', 'Нов', '2025-01-01 08:00:00', ?)", (back,)).lastrowid
    c.execute("INSERT INTO status_history (candidate_id, old_status, new_status, changed_at) VALUES"
              " (?, 'Готови документи', 'Нов', ?)", (old, back))
    c.commit()
    return old


def test_reports_1_delete_retires_history_so_a_backdated_worker_on_the_reused_id_counts_from_creation(client, app):
    today = date.today()
    back = (today - timedelta(days=2)).isoformat() + " 08:00:00"
    c = _db(app)
    old = _old_worker_with_a_return_to_new(c, back)
    c.close()
    r = client.post(f"/candidates/{old}/delete")
    assert r.status_code in (302, 303)
    c = _db(app)
    assert c.execute("SELECT count(*) FROM candidate WHERE id=?", (old,)).fetchone()[0] == 0
    # the history row is kept for the record, but tagged as belonging to a deleted worker
    tagged = c.execute("SELECT deleted_at FROM status_history WHERE candidate_id=?", (old,)).fetchall()
    assert tagged and all(t[0] for t in tagged)
    # an Airtable pull creates the next worker on the same id with created_at moved BACK to Airtable's createdTime
    created = (today - timedelta(days=200)).isoformat() + " 08:00:00"
    new = c.execute("INSERT INTO candidate (name_cyr, status, created_at, status_changed_at) VALUES"
                    " ('Бат3 Нов', 'Нов', ?, ?)", (created, created)).lastrowid
    c.commit()
    assert new == old                                             # SQLite reused the id
    rows = {r["id"]: r for r in reports.workers(c)}
    info = sched.addition_info(rows[new], today)
    assert info["days_in_status"] == 200 and info["delay"] == "red"
    c.close()
    # the profile does not show the deleted worker's history under the new worker
    html = client.get(f"/candidates/{new}").get_data(as_text=True)
    assert "История на статуса" not in html


def test_reports_1_init_migration_tags_history_of_workers_deleted_before_the_fix(app):
    c = _db(app)
    keep = c.execute("INSERT INTO candidate (name_cyr, status, created_at) VALUES"
                     " ('Бат3 Жив', 'Нов', '2026-01-01 08:00:00')").lastrowid
    old = _old_worker_with_a_return_to_new(c, "2026-12-12 08:00:00")
    c.execute("DELETE FROM candidate WHERE id=?", (old,))          # deleted by an older version: no tag
    c.execute("INSERT INTO status_history (candidate_id, old_status, new_status, changed_at) VALUES"
              " (?, 'Работещ', 'Нов', '2026-12-01 08:00:00')", (keep,))
    c.commit()
    assert keep != old
    dbm.init_db(c)
    dbm.init_db(c)                                                 # idempotent
    tags = dict(c.execute("SELECT candidate_id, deleted_at FROM status_history").fetchall())
    assert tags[old] and tags[keep] is None
    c.close()


def test_reports_1_status_start_trusts_the_return_row_without_a_created_at_guard():
    # the stale-row protection now lives in the query (retired rows are not read), not in a date comparison
    assert sched.status_start("Нов", None, "2026-06-01 08:00:00", "2026-12-10 08:00:00") == date(2026, 12, 10)
    assert sched.status_start("Нов", None, "2026-12-13 08:00:00", None) == date(2026, 12, 13)
    assert "deleted_at IS NULL" in sched.STATUS_ENTERED_SQL


# ------------------------------------------------------------------ REPORTS-4 no complete worker = no file, no mark
def _insurance_only_incomplete(app, monkeypatch):
    monkeypatch.setattr(ins, "_today", lambda: date(2026, 11, 1))
    c = _db(app)
    emp = c.execute("INSERT INTO employer (name, eik, address, rep_name, rep_egn) VALUES "
                    "('Тест Фирма Бат3', '111222334', 'гр. Тестово 3', 'Иван Тестов', '7001010000')").lastrowid
    for k, v in {"smtp_host": "smtp.test.invalid", "mail_from": "office@test.invalid",
                 "insurer_to": "insurer@test.invalid"}.items():
        c.execute("INSERT INTO setting (key, value) VALUES (?,?)", (k, v))
    c.execute("INSERT INTO candidate (name_lat, passport_no, status, visa_interview_date, employer_id)"
              " VALUES ('BAT3 NOPASS', '', 'Интервю за виза', '2026-11-10', ?)", (emp,))
    c.commit()
    c.close()
    return emp


def test_reports_4_page_disables_file_and_mark_when_only_incomplete_workers(client, app, monkeypatch):
    emp = _insurance_only_incomplete(app, monkeypatch)
    html = client.get("/insurance").get_data(as_text=True)
    assert "BAT3 NOPASS" in html
    assert f'href="/insurance/{emp}.xlsx"' not in html
    assert "disabled>Отбележи като изпратено" in html
    assert "disabled>Свали Excel" in html


def test_reports_4_xlsx_refuses_an_empty_file(client, app, monkeypatch):
    emp = _insurance_only_incomplete(app, monkeypatch)
    r = client.get(f"/insurance/{emp}.xlsx", follow_redirects=True)
    assert r.mimetype != ins.XLSX_MIME
    assert "пълни данни" in r.get_data(as_text=True)


def test_reports_4_mark_gives_the_real_reason(client, app, monkeypatch):
    emp = _insurance_only_incomplete(app, monkeypatch)
    html = client.post(f"/insurance/{emp}/mark", follow_redirects=True).get_data(as_text=True)
    assert "Няма работници с дата на интервю за отбелязване" not in html
    assert "няма работник с пълни данни" in html
    c = _db(app)
    assert c.execute("SELECT count(*) FROM insurance_request").fetchone()[0] == 0
    c.close()


# ------------------------------------------------------------------ REPORTS-6 one date parser for the whole app
def _step(status, **dates):
    w = {"status": status, "visa_type": "3 години", **dates}
    return pipeline.plan_step(w, attachments=set(), doc_plan=None, position=None, today=TODAY)


def test_reports_6_day_reads_bulgarian_dates_and_any_day_is_gone():
    assert sched._day("01.12.2026") == date(2026, 12, 1)
    assert sched._day("1.12.2026") == date(2026, 12, 1)
    assert sched._day("2026-12-01 08:00:00") == date(2026, 12, 1)
    assert sched._day("31.02.2026") is None and sched._day("не е дата") is None
    assert not hasattr(pipeline, "_any_day")


def test_rev_reports_b_day_reads_every_form_the_input_parser_accepts():
    # the date reader of Справки / pipeline reads every form grammar.parse_date accepts at input, never raising
    from docautomate import grammar
    for text in ("01.12.2026", "1.12.2026", "01/12/2026", "01-12-2026", "2026-12-01", "2026-12-01.",
                 "01.12.2026."):
        assert grammar.parse_date(text) == "2026-12-01"
        assert sched._day(text) == date(2026, 12, 1), text
    # a stored time after the day does not hide the day, in either form
    assert sched._day("1.12.2026 10:00") == date(2026, 12, 1)
    assert sched._day("2026-12-01T10:00:00") == date(2026, 12, 1)
    # what parse_date refuses with an error is None here, not an exception
    for bad in ("01.12.26", "01.12.0202", "2026-13-01", "01.12.2026xyz"):
        assert sched._day(bad) is None, bad


def test_r4_reports_b_day_reads_only_a_day_and_an_optional_time():
    # R4-REPORTS-B: the ISO path is held to the same rules as parse_date: the whole text is the day plus an
    # optional time ([T ]HH:MM[:SS[.ffffff]][zone]); anything else after the day is refused, never cut off
    good = ("2026-12-01", "2026-12-01 08:00", "2026-12-01T08:00", "2026-12-01 08:00:59",
            "2026-12-01T08:00:59.123456", "2026-12-01T08:00:59.5", "2026-12-01T08:00:59Z",
            "2026-12-01T08:00:59+02:00", "2026-12-01 08:00:59.123456-0530", "  2026-12-01 08:00  ",
            "01.12.2026 08:00", "01.12.2026 08:00:59", "01/12/2026 23:59")
    for text in good:
        assert sched._day(text) == date(2026, 12, 1), text
    bad = ("2026-12-01T08:00:00garbage", "2026-12-01 08:00:00 garbage", "2026-12-01garbage",
           "2026-12-01 garbage", "2026-12-01T", "2026-12-01 8", "2026-12-01 25:00", "2026-12-01 08:60",
           "2026-12-01 08:00:61", "2026-12-01T08:00:00.1234567", "01.12.2026 junk", "01.12.2026 08:00 junk",
           "1899-12-31", "1899-12-31 08:00:00", "1899-12-31T08:00:00", "31.12.1899", "0202-12-01")
    for text in bad:
        assert sched._day(text) is None, text
    # the first allowed year is read, timestamps included
    assert sched._day("1900-01-01T00:00:00") == date(1900, 1, 1)


def test_r5_reports_day_dot_tail_matches_parse_date():
    # R4RB-1: parse_date strips a trailing dot after spaces ('01.12.2026 .'); _day reads the same tail
    from docautomate import grammar
    for text in ("01.12.2026 .", "2026-12-01 .", "01.12.2026  ..", "1.12.2026\t.", "01.12.2026  ."):
        assert grammar.parse_date(text) == "2026-12-01", text
        assert sched._day(text) == date(2026, 12, 1), text
    # what parse_date refuses stays refused: dots split by spaces, a dot tail and then a time
    for text in ("01.12.2026 . .", "01.12.2026 . 08:00", "2026-12-01 . x"):
        assert sched._day(text) is None, text


def test_r5_reports_day_t_separator_only_after_an_iso_day():
    # R4RB-2: 'T' joins a time only to a yyyy-mm-dd day; other day forms take a space before the time
    assert sched._day("2026-12-01T08:00") == date(2026, 12, 1)
    for text in ("01.12.2026T08:00", "1.2.2026T08:00", "2026-12-01.T08:00", "01/12/2026T08:00",
                 "2026-1-01T08:00"):
        assert sched._day(text) is None, text
    assert sched._day("01.12.2026 08:00") == date(2026, 12, 1)
    assert sched._day("2026-12-01. 08:00") == date(2026, 12, 1)


def test_r5_reports_day_time_takes_only_ascii_digits():
    # R4RB-3: the time is HH:MM in ASCII digits; other Unicode digits (Arabic-Indic here) are refused
    for text in ("2026-12-01 ٠٨:٠٠", "2026-12-01T08:٠٠",
                 "2026-12-01 08:00:٥٩", "2026-12-01T08:00+٠٢:00"):
        assert sched._day(text) is None, text


def test_rev_reports_a_xlsx_help_says_when_the_button_is_grey():
    from docautomate import help as hp
    text = next(c["text"] for c in hp.for_user("insurance", True)["controls"] if c["key"] == "ins-xlsx")
    assert "Работи винаги" not in text
    assert "Сив е" in text and "пълни данни" in text


def test_reports_6_past_bulgarian_interview_date_lets_the_process_run():
    step = _step("Интервю за виза", visa_interview_date="01.12.2026")
    assert step.run_blockers == []
    assert _step("Интервю за виза", visa_interview_date="20.12.2026").run_blockers


def test_reports_6_delay_clock_reads_a_bulgarian_permit_date():
    row = {"status": "Получено разрешение", "visa_type": "3 години", "permit_date": "01.12.2026",
           "status_changed_at": "2026-12-13 08:00:00", "created_at": "2026-01-01 08:00:00"}
    assert sched.clock_start(row, TODAY) == (date(2026, 12, 1), "permit_date")


def test_reports_6_an_unreadable_date_is_not_proof():
    step = _step("Преминал интервю", visa_date="15.01.27")
    assert step.blocked
    assert any("прочете" in ch.miss for ch in step.checks if not ch.ok)
