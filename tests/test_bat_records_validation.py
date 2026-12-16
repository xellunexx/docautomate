"""Battery group „records“: dates, contract terms, duplicate passports and the case form's worker.

D6-05 / D7-05 / S8-F3: impossible worker dates were saved (a two-digit year became a future birth date, ISO input was
cut, a passport expired before it was issued). S7-02: a second worker with the same passport could be created.
D6-06 / D7-04 / S8-F2: contract terms that cannot be in a contract were saved. D7-09: an existing case's worker could
be switched on the edit form. D7-01 / D7-03: SM stages were not checked and left no change history.
D6-08 / S8-F8 / D6-04: name script and gender problems were never mentioned."""
from datetime import date
from pathlib import Path

import pytest

from docautomate import case_pipeline, forms, grammar, pipeline
from docautomate.db import connect
from test_app import _employer, _id_from

WORKER = {"gender": "F", "birth_date": "05.06.1990", "birth_place": "Bishkek", "passport_issue_date": "01.02.2020",
          "passport_expiry": "31.01.2030"}
TERMS = {"contract_months": "36", "probation_months": "6", "salary": "1100", "currency": "евро", "pay_day": "30",
         "leave_days": "20", "extra_leave_days": "0", "notice_months": "3", "doc_city": "София"}


def _db(app):
    return connect(Path(app.config["DATABASE"]))


def _country(app):
    c = _db(app)
    try:
        return str(c.execute("SELECT id FROM country WHERE iso3='KGZ'").fetchone()[0])
    finally:
        c.close()


def _any_employer(client, app):
    c = _db(app)
    row = c.execute("SELECT id FROM employer ORDER BY id LIMIT 1").fetchone()
    c.close()
    if row:
        return str(row[0])
    return str(_id_from(client.post("/employers/new", data=_employer("ПЪРВИ ЕООД", eik="200000504"))))


def _worker(client, app, follow_redirects=False, **extra):
    data = {**WORKER, "name_cyr": "Тестова Анна", "name_lat": "Testova Anna", "passport_no": "AC0000002",
            "citizenship_id": _country(app), **extra}
    data.setdefault("employer_id", _any_employer(client, app))
    return client.post("/candidates/new", data=data, follow_redirects=follow_redirects)


# ---------------------------------------------------------------- dates


@pytest.mark.parametrize("text", ["01.01.60", "15.03.65", "2026-01-0199", "0001-01-01", "01.01.1899"])
def test_parse_date_refuses_two_digit_years_trailing_junk_and_impossible_years(text):
    with pytest.raises(ValueError):
        grammar.parse_date(text)


def test_parse_date_still_reads_the_normal_forms():
    assert grammar.parse_date("15.03.1965") == "1965-03-15"
    assert grammar.parse_date("15/03/1965") == "1965-03-15"
    assert grammar.parse_date("2026-12-01") == "2026-12-01"
    assert grammar.parse_date("02.09.1982.") == "1982-09-02"


def test_check_candidate_names_each_impossible_date():
    today = date(2026, 12, 14)
    assert forms.check_candidate({"birth_date": "2031-03-15"}, today) == {
        "birth_date": "Дата на раждане: датата е в бъдещето. Проверете годината"}
    assert "под 18" in forms.check_candidate({"birth_date": "2022-03-15"}, today)["birth_date"]
    errs = forms.check_candidate({"birth_date": "1990-01-01", "passport_issue_date": "2030-01-01",
                                  "passport_expiry": "2020-01-01"}, today)
    assert set(errs) == {"passport_issue_date", "passport_expiry"}
    assert forms.check_candidate({"birth_date": "1990-01-01", "passport_issue_date": "2020-01-01",
                                  "passport_expiry": "2030-01-01"}, today) == {}


def test_the_worker_form_refuses_impossible_dates_and_saves_nothing(client, app):
    future = f"15.03.{date.today().year + 5}"
    r = _worker(client, app, birth_date=future)
    assert r.status_code == 200 and "датата е в бъдещето" in r.get_data(as_text=True)
    r = _worker(client, app, passport_issue_date="10.05.2025", passport_expiry="09.05.2025")
    assert r.status_code == 200 and "трябва да е след датата на издаване" in r.get_data(as_text=True)
    r = _worker(client, app, birth_date="01.01.60")
    assert r.status_code == 200 and "4 цифри" in r.get_data(as_text=True)
    assert _db(app).execute("SELECT count(*) FROM candidate").fetchone()[0] == 0
    assert _worker(client, app).status_code == 302


# ---------------------------------------------------------------- duplicate passport (S7-02)


def test_a_second_worker_with_the_same_passport_is_refused_with_a_link_to_the_first(client, app):
    first = _id_from(_worker(client, app, passport_no="PA1234567"))
    # the same number typed with a Cyrillic Р and А and a space: the lookalike key of sm_import finds it
    r = _worker(client, app, name_cyr="Друга Анна", passport_no="РА 1234567")
    page = r.get_data(as_text=True)
    assert r.status_code == 200 and "вече има работник с този паспорт" in page
    assert f'href="/candidates/{first}"' in page and 'data-help="edit-worker"' in page
    assert _db(app).execute("SELECT count(*) FROM candidate").fetchone()[0] == 1
    # editing the first worker (same passport) still works
    assert client.post(f"/candidates/{first}", data={**WORKER, "name_cyr": "Тестова Анна", "name_lat": "Testova Anna",
                                                     "passport_no": "PA1234567", "citizenship_id": _country(app),
                                                     "employer_id": _any_employer(client, app)}).status_code == 302


# ---------------------------------------------------------------- warnings that do not block


def test_name_script_and_gender_problems_are_shown_after_saving(client, app):
    # „ALISHЕR“ holds a Cyrillic Е; UGLI means a son while the gender says woman
    r = _worker(client, app, name_lat="KARIMOV ALISHЕR BAKHTIYOR UGLI", gender="F", follow_redirects=False)
    assert r.status_code == 302
    page = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "кирилски букви" in page and "не съвпада с бащиното име" in page
    assert forms.candidate_warnings({"name_lat": "Ivanov Petr", "name_cyr": "Иванов Петър", "gender": "M"}) == []
    assert any("Полът не е попълнен" in w for w in forms.candidate_warnings({"gender": ""}))


# ---------------------------------------------------------------- contract terms


def _case_setup(client, app):
    eid = _id_from(client.post("/employers/new", data=_employer("ВИКТОРИ ЕООД", eik="200000511")))
    pid = _id_from(client.post(f"/employers/{eid}/positions/new", data={"title": "Работник кухня", "nkpd": "94120001"}))
    cid = _id_from(_worker(client, app, employer_id=str(eid), position_id=str(pid)))
    c = _db(app)
    ct = c.execute("SELECT id FROM case_type WHERE pipeline_family<>'sm' AND residence_period='3 години'"
                   " AND is_extension=0 ORDER BY sort_order LIMIT 1").fetchone()[0]
    return eid, pid, cid, ct


def test_impossible_contract_terms_are_refused_field_by_field(client, app):
    eid, pid, cid, ct = _case_setup(client, app)
    bad = {**TERMS, "contract_months": "12", "probation_months": "18", "salary": "по договаряне", "pay_day": "45",
           "leave_days": "5", "notice_months": "-3", "staff_count": "3", "foreign_staff_count": "50",
           "contract_date": "10.12.2026", "start_date": "01.12.2026"}
    r = client.post("/cases/new", data={**bad, "candidate_id": cid, "employer_id": eid, "position_id": pid,
                                        "case_type_id": ct})
    page = r.get_data(as_text=True)
    assert r.status_code == 200
    for text in ("Изпитателен срок: от 0 до 6", "само сума по-голяма от 0", "число от 1 до 31", "поне 20 дни",
                 "Предизвестие: от 0 до 12", "повече от всички наети", "преди датата на трудовия договор"):
        assert text in page, text
    assert _db(app).execute('SELECT count(*) FROM "case"').fetchone()[0] == 0
    errs = forms.check_case({"contract_months": 3, "probation_months": 6})
    assert "чл. 70" in errs["probation_months"]   # battery 3: under a year the limit is 1 month
    assert forms.check_case({"contract_months": -5})["contract_months"]
    good = {"salary": "1 077", "pay_day": "30", "contract_months": 36, "probation_months": 6}
    assert forms.check_case(good) == {} and good["salary"] == "1077"
    r = client.post("/cases/new", data={**TERMS, "candidate_id": cid, "employer_id": eid, "position_id": pid,
                                        "case_type_id": ct})
    assert r.status_code == 302


# ---------------------------------------------------------------- the worker of an existing case (D7-09)


def test_an_existing_case_keeps_its_worker_and_the_form_has_no_picker(client, app):
    eid, pid, cid, ct = _case_setup(client, app)
    other = _id_from(_worker(client, app, name_cyr="Друг Работник", passport_no="ZZ0000009"))
    case_id = _id_from(client.post("/cases/new", data={**TERMS, "candidate_id": cid, "employer_id": eid,
                                                       "position_id": pid, "case_type_id": ct}))
    page = client.get(f"/cases/{case_id}/edit").get_data(as_text=True)
    assert 'id="cand-search"' not in page and 'name="candidate_id" value="%d"' % cid in page
    r = client.post(f"/cases/{case_id}/edit", data={**TERMS, "candidate_id": other, "employer_id": eid,
                                                    "position_id": pid, "case_type_id": ct})
    assert r.status_code == 302
    assert _db(app).execute('SELECT candidate_id FROM "case" WHERE id=?', (case_id,)).fetchone()[0] == cid
    # a new case from the Cases menu: the search narrows the list and picks a worker only when one is left, never
    # the first of several (tests/js/select_filter.mjs drives the list itself)
    new_page = client.get("/cases/new").get_data(as_text=True)
    assert 'id="cand-search"' in new_page and "shown.length ? shown[0].value" not in new_page
    assert "if (q && shown.length === 1) sel.value = shown[0].value;" in new_page


# ---------------------------------------------------------------- SM stage (D7-01) and its history (D7-03)


def _sm_types(app):
    c = _db(app)
    rows = c.execute("SELECT * FROM case_type WHERE pipeline_family='sm' ORDER BY id").fetchall()
    c.close()
    for a in rows:
        pa = pipeline.path_for(case_pipeline.visa_type_for(a), pipeline.FAMILY_SM)
        for b in rows:
            pb = pipeline.path_for(case_pipeline.visa_type_for(b), pipeline.FAMILY_SM)
            only_a = [s for s in pa if s not in pb]
            if a["id"] != b["id"] and only_a:
                return a["id"], b["id"], only_a[0]
    pytest.skip("no two SM case types with different paths")


def test_sm_stage_is_checked_on_type_change_and_set_status_and_every_change_is_audited(client, app):
    eid, pid, cid, _ct = _case_setup(client, app)
    a, b, stage = _sm_types(app)
    case_id = _id_from(client.post("/cases/new", data={**TERMS, "candidate_id": cid, "employer_id": eid,
                                                       "position_id": pid, "case_type_id": a}))
    c = _db(app)
    case_pipeline.set_status(c, case_id, stage, by="тест")
    c.commit()
    with pytest.raises(ValueError):
        case_pipeline.set_status(c, case_id, "Няма такъв етап", by="тест")
    c.rollback()
    audit = c.execute("SELECT field, old_value, new_value, username FROM audit_log WHERE entity='case'"
                      " AND entity_id=? AND field='stage'", (case_id,)).fetchall()
    assert [tuple(r) for r in audit] == [("stage", "Нов", stage, "тест")]
    assert forms.column_labels()["stage"].startswith("Етап на случая")
    c.close()
    # changing the type to one whose path has no such stage is refused; the type stays
    r = client.post(f"/cases/{case_id}/edit", data={**TERMS, "candidate_id": cid, "employer_id": eid,
                                                    "position_id": pid, "case_type_id": b})
    assert r.status_code == 200 and "такъв етап няма" in r.get_data(as_text=True)
    assert _db(app).execute('SELECT case_type_id FROM "case" WHERE id=?', (case_id,)).fetchone()[0] == a
    # the schedule of the case: each changed field is one history row under the signed-in user
    r = client.post(f"/cases/{case_id}/progress", data={"in_no": "СМ-1", "filed_date": "20.11.2026"})
    assert r.status_code == 302
    rows = _db(app).execute("SELECT field, new_value, username FROM audit_log WHERE entity='case' AND entity_id=?"
                            " AND field IN ('in_no','filed_date') ORDER BY field", (case_id,)).fetchall()
    who = _db(app).execute("SELECT username FROM audit_log WHERE entity='case' AND entity_id=? AND action='create'",
                           (case_id,)).fetchone()[0]
    assert who and [tuple(x) for x in rows] == [("filed_date", "2026-11-20", who), ("in_no", "СМ-1", who)]


def test_saving_a_case_warns_when_the_profile_says_another_employer_or_visa_or_term(client, app):
    eid, pid, cid, ct = _case_setup(client, app)
    other = _id_from(client.post("/employers/new", data=_employer("ДРУГ ЕООД", eik="200000529")))
    c = _db(app)
    c.execute("UPDATE candidate SET visa_type='3 месеца' WHERE id=?", (cid,))
    c.commit()
    r = client.post("/cases/new", data={**TERMS, "contract_months": "12", "candidate_id": cid, "employer_id": other,
                                        "case_type_id": ct}, follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "друг работодател" in page and "типът виза в профила" in page and "срокът на договора е 12" in page
