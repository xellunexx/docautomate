"""Battery round 3, group „records“.

RECORDS-1: the Airtable importer opened every case with 36/6/3, whatever the visa type.
RECORDS-2: the probation of a fixed-term contract shorter than a year is at most 1 month (КТ, чл. 70, ал. 1).
RECORDS-3: /cases/new without a worker kept the generic 36/6/3 for a „3 месеца“ case type.
RECORDS-4: the Airtable importer guessed day-first for a batch whose dates can be read both ways.
RECORDS-5: generation never re-checked the stored contract terms; scripts/fix_probation.py corrects old rows.
RECORDS-6: the duplicate-passport refusal ignored the issuing country.
RECORDS-7: „ЕГН на МОЛ“ refused a foreign manager's ЛНЧ.
RECORDS-8: the duplicate-passport check and the insert were not one step (double submit = two records)."""
import importlib.util
import threading
from pathlib import Path

import pytest

from docautomate import case_pipeline, forms, importer, sm_import
from docautomate.db import connect
from test_app import _employer, _id_from, _setup_case
from test_importer import HEADER, _csv, _db as _import_db

ROOT = Path(__file__).resolve().parent.parent


def _db(app):
    return connect(Path(app.config["DATABASE"]))


def _visa_case_type(app, visa, family=None):
    conn = _db(app)
    rows = [dict(r) for r in conn.execute("SELECT * FROM case_type ORDER BY id")]
    conn.close()
    return next(r for r in rows if case_pipeline.visa_type_for(r) == visa
                and (family is None or (r.get("pipeline_family") or "") == family))


# ---------------------------------------------------------------- RECORDS-2

@pytest.mark.parametrize("months,limit", [(1, 1), (3, 1), (11, 1), (12, 6), (36, 6), (0, 6), (None, 6)])
def test_max_probation_follows_article_70(months, limit):
    assert forms.max_probation(months) == limit


def test_a_3_month_case_starts_with_one_month_probation():
    terms = case_pipeline.case_defaults("3 месеца")
    assert (terms["contract_months"], terms["probation_months"]) == (3, 1)
    assert case_pipeline.case_defaults("1 година")["probation_months"] == 6
    assert case_pipeline.case_defaults("3 години")["probation_months"] == 6


def test_check_case_refuses_more_than_one_month_on_a_contract_under_a_year_and_cites_article_70():
    err = forms.check_case({"contract_months": 3, "probation_months": 2})["probation_months"]
    assert "чл. 70" in err and "1 месец" in err
    assert "probation_months" in forms.check_case({"contract_months": 11, "probation_months": 3})
    assert forms.check_case({"contract_months": 3, "probation_months": 1}) == {}
    assert forms.check_case({"contract_months": 12, "probation_months": 6}) == {}
    assert "probation_months" in forms.check_case({"contract_months": 36, "probation_months": 7})


# ---------------------------------------------------------------- RECORDS-1

def test_the_airtable_importer_opens_a_3_month_case_with_the_terms_of_its_visa(tmp_path):
    conn = _import_db(tmp_path)
    recs = [{"_id": "recQ", "Име": "Сезонен Тест", "Номер паспорт": "XX0000901", "Фирма": "ТЕСТ ЕООД",
             "Позиция": "Общ работник", "Тип виза": "3 месеца"}]
    importer.import_records(conn, recs)
    case = conn.execute('SELECT * FROM "case"').fetchone()
    assert (case["contract_months"], case["probation_months"]) == (3, 1)
    assert forms.check_case(dict(case)) == {}


@pytest.mark.parametrize("visa", list(case_pipeline.CONTRACT_MONTHS))
def test_every_importer_case_passes_the_case_check_and_has_its_visas_contract_length(tmp_path, visa):
    conn = _import_db(tmp_path)
    recs = [{"_id": "recV", "Име": "Тест Виза", "Номер паспорт": "XX0000902", "Фирма": "ТЕСТ ЕООД",
             "Позиция": "Общ работник", "Тип виза": visa}]
    importer.import_records(conn, recs)
    case = conn.execute('SELECT c.*, ct.name AS ct_name FROM "case" c JOIN case_type ct ON ct.id=c.case_type_id'
                        ).fetchone()
    ct = conn.execute("SELECT * FROM case_type WHERE id=?", (case["case_type_id"],)).fetchone()
    expected = case_pipeline.case_defaults(case_pipeline.visa_type_for(ct))
    assert case["contract_months"] == expected["contract_months"]
    assert forms.check_case(dict(case)) == {}


# ---------------------------------------------------------------- RECORDS-4

AMBIGUOUS = [["Неясна Дата", "", "3/4/1990", "XX0000903", "", "", "", "", "", "", "", ""]]


def test_the_airtable_importer_refuses_a_batch_whose_dates_can_be_read_both_ways(tmp_path):
    conn = _import_db(tmp_path)
    with pytest.raises(importer.AmbiguousDates) as err:
        importer.import_records(conn, importer.read_csv(_csv(tmp_path, AMBIGUOUS)))
    assert "3/4/1990" in str(err.value)
    assert conn.execute("SELECT count(*) FROM candidate").fetchone()[0] == 0


def test_the_airtable_importer_reads_the_dates_in_the_order_it_is_told(tmp_path):
    conn = _import_db(tmp_path)
    importer.import_records(conn, importer.read_csv(_csv(tmp_path, AMBIGUOUS)), date_format="mdy")
    assert conn.execute("SELECT birth_date FROM candidate").fetchone()[0] == "1990-03-04"


def test_sm_import_and_the_airtable_importer_share_one_date_rule():
    for values in (["3/4/1990"], ["3/4/1990 10:00"]):
        with pytest.raises(importer.AmbiguousDates):
            importer.date_order(values)
        with pytest.raises(sm_import.BatchImportError):
            sm_import.date_order(values)
    assert importer.date_order(["3/4/1990", "25/12/1990"]) is True
    assert importer.date_order(["3/4/1990", "12/25/1990"]) is False
    assert importer.date_order(["5/5/2026", "1990-04-03", ""]) is True


def test_the_import_page_refuses_an_ambiguous_csv_and_takes_the_chosen_order(client, app, tmp_path):
    p = _csv(tmp_path, AMBIGUOUS)
    r = client.post("/import", data={"file": (open(p, "rb"), "a.csv")}, content_type="multipart/form-data",
                    follow_redirects=True)
    assert "3/4/1990" in r.get_data(as_text=True)
    assert _db(app).execute("SELECT count(*) FROM candidate WHERE passport_no='XX0000903'").fetchone()[0] == 0
    r = client.post("/import", data={"file": (open(p, "rb"), "a.csv"), "date_format": "dmy"},
                    content_type="multipart/form-data", follow_redirects=True)
    assert r.status_code == 200
    row = _db(app).execute("SELECT birth_date FROM candidate WHERE passport_no='XX0000903'").fetchone()
    assert row and row[0] == "1990-04-03"


def test_the_importer_cli_stops_on_ambiguous_dates(tmp_path):
    data = tmp_path / "d"
    assert importer.main(["--csv", str(_csv(tmp_path, AMBIGUOUS)), "--data-dir", str(data)]) == 4
    assert importer.main(["--csv", str(_csv(tmp_path, AMBIGUOUS)), "--data-dir", str(data),
                          "--date-format", "dmy"]) == 0


# ---------------------------------------------------------------- RECORDS-3

def _new_case_form(client, app, ct_id, **terms):
    eid = _id_from(client.post("/employers/new", data=_employer("ФОРМА ЕООД", eik="200000511")))
    uzb = _db(app).execute("SELECT id FROM country WHERE iso3='UZB'").fetchone()[0]
    r = client.post("/candidates/new", data={
        "name_cyr": "Сезонна Анна", "name_lat": "Sezonna Anna", "gender": "F", "birth_date": "05.06.1990",
        "birth_place": "Tashkent", "citizenship_id": str(uzb), "birth_country_id": str(uzb),
        "passport_no": "XX7000001", "passport_issue_date": "01.02.2020", "passport_expiry": "31.01.2030",
        "employer_id": str(eid), "position_new": "Общ работник"})
    assert r.status_code == 302, r.get_data(as_text=True)[:400]
    cid = _id_from(r)
    data = {"candidate_id": cid, "employer_id": eid, "case_type_id": ct_id, "contract_months": "36",
            "probation_months": "6", "notice_months": "3", "salary": "1100", "currency": "евро", "pay_day": "30",
            "leave_days": "20", "extra_leave_days": "0", "doc_city": "София", **terms}
    return client.post("/cases/new", data=data)


def test_a_new_case_with_the_generic_terms_takes_the_terms_of_its_case_type(client, app):
    ct = _visa_case_type(app, "3 месеца")
    r = _new_case_form(client, app, ct["id"])
    assert r.status_code == 302, r.get_data(as_text=True)[:400]
    case = _db(app).execute('SELECT * FROM "case" WHERE id=?', (_id_from(r),)).fetchone()
    assert (case["contract_months"], case["probation_months"], case["notice_months"]) == (3, 1, 3)


def test_terms_the_person_typed_are_kept(client, app):
    ct = _visa_case_type(app, "3 месеца")
    r = _new_case_form(client, app, ct["id"], contract_months="2", probation_months="1", notice_months="1")
    assert r.status_code == 302
    case = _db(app).execute('SELECT * FROM "case" WHERE id=?', (_id_from(r),)).fetchone()
    assert (case["contract_months"], case["probation_months"]) == (2, 1)


def test_the_new_case_form_carries_the_terms_of_each_case_type(client, app):
    page = client.get("/cases/new").get_data(as_text=True)
    assert "data-terms=" in page and "&#34;probation_months&#34;: 1" in page


# ---------------------------------------------------------------- RECORDS-5

def _bad_case(client, app):
    _eid, _pid, _cid, case_id = _setup_case(client, app)
    conn = _db(app)
    conn.execute('UPDATE "case" SET contract_months=3, probation_months=6 WHERE id=?', (case_id,))
    conn.commit()
    conn.close()
    return case_id


def test_generation_refuses_a_case_whose_stored_probation_breaks_the_law(client, app):
    case_id = _bad_case(client, app)
    r = client.post(f"/cases/{case_id}/generate", follow_redirects=True)
    page = r.get_data(as_text=True)
    assert f"Случай № {case_id}" in page and "чл. 70" in page and "Редактирай случая" in page
    assert _db(app).execute("SELECT count(*) FROM generation WHERE case_id=?", (case_id,)).fetchone()[0] == 0


def test_the_workers_generate_refuses_the_same_case(client, app):
    case_id = _bad_case(client, app)
    conn = _db(app)
    cid, ct = conn.execute('SELECT candidate_id, case_type_id FROM "case" WHERE id=?', (case_id,)).fetchone()
    ct_row = conn.execute("SELECT * FROM case_type WHERE id=?", (ct,)).fetchone()
    conn.execute("UPDATE candidate SET visa_type=? WHERE id=?", (case_pipeline.visa_type_for(ct_row), cid))
    conn.commit()
    r = client.post(f"/candidates/{cid}/generate", follow_redirects=True)
    assert "чл. 70" in r.get_data(as_text=True)
    assert conn.execute("SELECT count(*) FROM generation").fetchone()[0] == 0


def _fix_tool():
    spec = importlib.util.spec_from_file_location("fix_probation", ROOT / "scripts" / "fix_probation.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_fix_probation_is_a_dry_run_by_default_and_applies_with_one_audit_row_per_case(client, app, capsys):
    case_id = _bad_case(client, app)
    tool = _fix_tool()
    data_dir = str(Path(app.config["DATABASE"]).parent)
    assert tool.main(["--data-dir", data_dir]) == 0
    assert "за поправка 1" in capsys.readouterr().out
    assert _db(app).execute('SELECT probation_months FROM "case" WHERE id=?', (case_id,)).fetchone()[0] == 6
    assert tool.main(["--data-dir", data_dir, "--apply"]) == 0
    assert "Поправени случаи: 1" in capsys.readouterr().out
    conn = _db(app)
    assert conn.execute('SELECT probation_months FROM "case" WHERE id=?', (case_id,)).fetchone()[0] == 1
    audit = conn.execute("SELECT * FROM audit_log WHERE entity='case' AND entity_id=? AND field='probation_months'",
                         (case_id,)).fetchall()
    assert len(audit) == 1 and audit[0]["username"] == "Система (поправка)"
    assert (audit[0]["old_value"], audit[0]["new_value"]) == ("6", "1")
    assert tool.main(["--data-dir", data_dir, "--apply"]) == 0
    assert "Поправени случаи: 0" in capsys.readouterr().out


# ---------------------------------------------------------------- RECORDS-6 / RECORDS-8

def _country_id(app, iso3):
    return _db(app).execute("SELECT id FROM country WHERE iso3=?", (iso3,)).fetchone()[0]


def _post_worker(c, app, eid, name, iso3, passport, **extra):
    cid = _country_id(app, iso3) if iso3 else ""
    return c.post("/candidates/new", data={
        "name_cyr": name, "name_lat": "Latin " + name, "gender": "M", "birth_date": "05.06.1990",
        "birth_place": "City", "citizenship_id": str(cid), "birth_country_id": str(cid),
        "passport_no": passport, "passport_issue_date": "01.02.2020", "passport_expiry": "31.01.2030",
        "employer_id": str(eid), **extra})


def _eid(client):
    return _id_from(client.post("/employers/new", data=_employer("ПАСПОРТ ЕООД", eik="200000511")))


def test_the_same_passport_number_from_another_country_is_saved_after_confirmation(client, app):
    eid = _eid(client)
    assert _post_worker(client, app, eid, "Първи", "NPL", "P1234567").status_code == 302
    r = _post_worker(client, app, eid, "Втори", "IND", "P1234567")
    assert r.status_code == 200 and 'name="passport_dup_ok"' in r.get_data(as_text=True)
    r = _post_worker(client, app, eid, "Втори", "IND", "P1234567", passport_dup_ok="1")
    assert r.status_code == 302
    assert _db(app).execute("SELECT count(*) FROM candidate WHERE passport_no='P1234567'").fetchone()[0] == 2


def test_the_same_passport_number_and_country_is_still_refused_even_with_the_box(client, app):
    eid = _eid(client)
    assert _post_worker(client, app, eid, "Първи", "NPL", "P7654321").status_code == 302
    r = _post_worker(client, app, eid, "Втори", "NPL", "P7654321", passport_dup_ok="1")
    assert r.status_code == 200 and "вече има работник с този паспорт" in r.get_data(as_text=True)
    assert 'name="passport_dup_ok"' not in r.get_data(as_text=True)


def test_a_double_submit_of_the_same_new_worker_makes_one_record(client, app, monkeypatch):
    eid = _eid(client)
    second = app.test_client()
    assert second.post("/login", data={"username": "test", "password": "parola-123"}).status_code == 302
    real = sm_import.norm_passport
    both_checking = threading.Barrier(2, timeout=0.5)

    def meet(value):
        # forced interleaving: both submits wait here, inside the duplicate check, for each other. Without the
        # write lock both meet and both insert; with it the second cannot enter the check until the first has
        # saved, the barrier times out for the first, and the second then sees the saved worker
        if value == "R7777777" and threading.current_thread() is not threading.main_thread():
            try:
                both_checking.wait()
            except threading.BrokenBarrierError:
                pass
        return real(value)
    monkeypatch.setattr(sm_import, "norm_passport", meet)
    codes = []

    def submit(c):
        codes.append(_post_worker(c, app, eid, "Двоен", "NPL", "R7777777").status_code)
    threads = [threading.Thread(target=submit, args=(c,)) for c in (client, second)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(codes) == [200, 302], codes
    assert _db(app).execute("SELECT count(*) FROM candidate WHERE passport_no='R7777777'").fetchone()[0] == 1


# ---------------------------------------------------------------- RECORDS-7

def test_lnch_check_digit():
    assert sm_import.lnch_valid("1000000001")
    assert not sm_import.lnch_valid("1000000002")
    assert not sm_import.lnch_valid("100000000")


def test_the_employer_form_accepts_a_foreign_managers_lnch_and_still_refuses_a_wrong_number():
    errors, warnings = forms.check_employer({"eik": "", "rep_egn": "1000000001", "rep_gender": "F"})
    assert errors == {} and not any("Полът" in w for w in warnings)    # an ЛНЧ codes no gender
    errors, _ = forms.check_employer({"eik": "", "rep_egn": "7501010011"})
    assert "ЛНЧ" in errors["rep_egn"]


def test_sm_import_does_not_call_a_valid_lnch_invalid():
    """A valid ЛНЧ is not reported as invalid (nor its gender checked); since R4REC-B the import only says, like the
    employer form, that the number was taken as an ЛНЧ, so a mistyped ЕГН that passes as one is seen."""
    spec = sm_import.EmployerSpec(name="Т ЕООД", eik="", address="", rep_name="X", rep_egn="1000000001",
                                  rep_role="управител", rep_gender="M")
    assert [w for w in spec.warnings() if "ЕГН" in w] == ["Работодател: ЕГН на управителя: " + sm_import.LNCH_ACCEPTED]


# ---------------------------------------------------------------- review of round 3 (REV-RECORDS-*)

def test_a_worker_from_the_same_country_as_one_of_two_holders_of_a_number_is_refused(client, app):
    """REV-RECORDS-6a: two workers already share a number (NPL, then IND after confirmation). A third from IND is
    the same passport as the IND one: refused with the box ticked, no box offered, the IND worker named."""
    eid = _eid(client)
    assert _post_worker(client, app, eid, "Първи", "NPL", "Q1111111").status_code == 302
    assert _post_worker(client, app, eid, "Втори", "IND", "Q1111111", passport_dup_ok="1").status_code == 302
    r = _post_worker(client, app, eid, "Трети", "IND", "Q1111111", passport_dup_ok="1")
    page = r.get_data(as_text=True)
    assert r.status_code == 200 and "вече има работник с този паспорт" in page and "Втори" in page
    assert 'name="passport_dup_ok"' not in page
    assert _db(app).execute("SELECT count(*) FROM candidate WHERE passport_no='Q1111111'").fetchone()[0] == 2
    # a third country is still only another person: the box is offered, and with it the worker is saved
    r = _post_worker(client, app, eid, "Четвърти", "UZB", "Q1111111")
    assert r.status_code == 200 and 'name="passport_dup_ok"' in r.get_data(as_text=True)
    assert _post_worker(client, app, eid, "Четвърти", "UZB", "Q1111111", passport_dup_ok="1").status_code == 302


def test_passport_clash_takes_every_holder_of_the_number():
    from docautomate.app import passport_clash
    npl, ind, none = ({"id": 1, "citizenship_id": 10}, {"id": 2, "citizenship_id": 20},
                      {"id": 3, "citizenship_id": None})
    assert passport_clash([], 20) == (None, None)
    assert passport_clash([npl, ind], 20) == ("same", ind)
    assert passport_clash([npl, ind], 30) == ("other", npl)
    assert passport_clash([npl, none], 30) == ("same", none)    # no country to tell them apart
    assert passport_clash([npl], None) == ("same", npl)


def test_a_holder_from_another_country_saved_meanwhile_gets_the_same_confirmation(client, app, monkeypatch):
    """REV-RECORDS-8a: the re-check after a new position was saved (lock taken again) applies the same rule as the
    first check: another country's worker saved meanwhile offers the box instead of a hard refusal."""
    import docautomate.app as app_mod
    eid = _eid(client)
    assert _post_worker(client, app, eid, "Първи", "NPL", "S2222222").status_code == 302
    real = app_mod.passport_clash

    def first_check_sees_nothing(rows, citizenship_id):
        # the first call stands for the check that ran before the other worker was saved
        calls.append(1)
        return (None, None) if len(calls) == 1 else real(rows, citizenship_id)
    monkeypatch.setattr(app_mod, "passport_clash", first_check_sees_nothing)
    calls = []
    r = _post_worker(client, app, eid, "Втори", "IND", "S2222222", position_new="Нова длъжност А")
    page = r.get_data(as_text=True)
    assert len(calls) == 2, "the late re-check did not run"
    assert r.status_code == 200 and 'name="passport_dup_ok"' in page and "от друга държава" in page
    calls = []
    r = _post_worker(client, app, eid, "Втори", "IND", "S2222222", position_new="Нова длъжност Б",
                     passport_dup_ok="1")
    assert len(calls) == 2 and r.status_code == 302
    calls = []
    r = _post_worker(client, app, eid, "Трети", "NPL", "S2222222", position_new="Нова длъжност В",
                     passport_dup_ok="1")
    assert len(calls) == 2 and r.status_code == 200
    assert "вече има работник с този паспорт" in r.get_data(as_text=True)
    assert _db(app).execute("SELECT count(*) FROM candidate WHERE passport_no='S2222222'").fetchone()[0] == 2


def test_the_probation_message_for_a_one_month_contract_says_месец():
    """REV-RECORDS-2a: the unit follows the number (grammar.months_bg), as in the contract itself."""
    msg = forms.check_case({"contract_months": 1, "probation_months": 2})["probation_months"]
    assert "срок на договора 1 месец " in msg and "1 месеца" not in msg
    msg = forms.check_case({"contract_months": 3, "probation_months": 2})["probation_months"]
    assert "срок на договора 3 месеца " in msg


def test_the_fix_probation_dry_run_opens_the_database_read_only(client, app, capsys):
    """REV-RECORDS-5b: without --apply the file is not touched, not even to add the change-history table."""
    import hashlib
    case_id = _bad_case(client, app)
    conn = _db(app)
    conn.execute("DROP TABLE audit_log")
    conn.commit()
    conn.close()
    db_file = Path(app.config["DATABASE"])
    before = hashlib.sha256(db_file.read_bytes()).hexdigest()
    assert _fix_tool().main(["--data-dir", str(db_file.parent)]) == 0
    assert f"Случай № {case_id}" in capsys.readouterr().out
    assert hashlib.sha256(db_file.read_bytes()).hexdigest() == before
    conn = _db(app)
    assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='audit_log'").fetchone()


def test_a_managers_number_accepted_only_as_an_lnch_is_flagged(client):
    """REV-RECORDS-7a: a number that is no valid ЕГН but a valid ЛНЧ is saved with a warning that says so."""
    errors, warnings = forms.check_employer({"eik": "", "rep_egn": "1000000001", "rep_gender": "F"})
    assert errors == {} and any("прието като ЛНЧ" in w for w in warnings)
    errors, warnings = forms.check_employer({"eik": "", "rep_egn": "7501010010", "rep_gender": "M"})
    assert not any("ЛНЧ" in w for w in warnings)
    r = client.post("/employers/new", data={**_employer("ЛНЧ ЕООД", eik="200000511"), "rep_egn": "1000000001"},
                    follow_redirects=True)
    assert "прието като ЛНЧ" in r.get_data(as_text=True)


def _interview_worker(client, app):
    from test_bat_lifecycle_generation import _new_worker
    return _new_worker(client, app, iso3="UZB")


def _generations(app):
    return _db(app).execute("SELECT count(*) FROM generation").fetchone()[0]


def test_the_interview_set_is_not_held_back_by_contract_terms_it_does_not_print(client, app, monkeypatch):
    """REV-RECORDS-5a: the shipped interview masters print no contract term, so an unlawful probation stops the
    contract set only. An interview template that does print a term is still checked."""
    from docautomate import render
    from test_documents import _fake_to_pdf
    monkeypatch.setattr(render, "to_pdf", _fake_to_pdf([]))
    cid = _interview_worker(client, app)
    client.post(f"/candidates/{cid}/interview-docs")
    assert _generations(app) == 1
    conn = _db(app)
    conn.execute('UPDATE "case" SET contract_months=3, probation_months=6 WHERE candidate_id=?', (cid,))
    conn.commit()
    client.post(f"/candidates/{cid}/interview-docs")
    assert _generations(app) == 2
    conn.execute("UPDATE doc_template SET placeholders=coalesce(placeholders,'') || ',case.probation_months'"
                 " WHERE for_interview=1")
    conn.commit()
    r = client.post(f"/candidates/{cid}/interview-docs", follow_redirects=True)
    assert "чл. 70" in r.get_data(as_text=True) and _generations(app) == 2


def test_the_shipped_interview_masters_print_no_contract_term():
    """The fact REV-RECORDS-5a rests on, measured on the masters themselves."""
    import json
    from docautomate import app as app_mod
    items = json.loads((ROOT / "masters" / "manifest.json").read_text(encoding="utf-8"))
    items = items if isinstance(items, list) else items.get("templates", items.get("items"))
    interview = [i for i in items if i.get("for_interview")]
    assert interview
    for i in interview:
        path = ROOT / "masters" / i["file"]
        used = (app_mod.pdf_overlay.used_keys(app_mod.pdf_overlay.load_map(path)) if path.suffix == ".pdf"
                else render_used(path))
        assert not app_mod.uses_contract_terms(used), (i["file"], used)


def render_used(path):
    from docautomate import render
    return render.check_template(path).used
