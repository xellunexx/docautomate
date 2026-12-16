"""Each program works only with its own case types (client, 16.12.2026: „двете бази нямат нищо общо – Мениджмънт не
може да пише в Консулт и обратното“). The Стаф Мениджмънт instance chose the Стаф Консултинг type „Единно разрешение –
3 години“ for „Генерирай документи“ (the first type with that residence period) and opened a second case on it."""
from pathlib import Path

import pytest

from conftest import make_user
from docautomate import pipeline
from docautomate.app import create_app
from docautomate.db import connect, init_db


def _db(app):
    return connect(Path(app.config["DATABASE"]))


@pytest.fixture
def sm_app(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")
    return create_app(data_dir=tmp_path / "data-stafconsult", testing=True)


def _login(app):
    make_user(app, "smuser", "Ива Николова", is_super=True)
    c = app.test_client()
    assert c.post("/login", data={"username": "smuser", "password": "parola-123"}).status_code == 302
    return c


def _families(app):
    return {r[0] for r in _db(app).execute("SELECT pipeline_family FROM case_type")}


def test_each_new_database_holds_only_its_own_case_types(app, sm_app):
    assert _families(app) == {pipeline.FAMILY_SC}
    assert _families(sm_app) == {pipeline.FAMILY_SM}


def test_an_unused_case_type_of_the_other_program_is_removed_and_one_with_cases_is_kept(sm_app, monkeypatch):
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")
    d = _db(sm_app)
    unused = d.execute("INSERT INTO case_type (name, residence_period, pipeline_family) VALUES ('Чужд празен', '3 години',"
                       " 'sc')").lastrowid
    used = d.execute("INSERT INTO case_type (name, residence_period, pipeline_family) VALUES ('Чужд със случай',"
                     " '3 години', 'sc')").lastrowid
    emp = d.execute("INSERT INTO employer (name) VALUES ('Фирма')").lastrowid
    cid = d.execute("INSERT INTO candidate (name_lat, name_cyr) VALUES ('A B', 'А Б')").lastrowid
    d.execute('INSERT INTO "case" (candidate_id, employer_id, case_type_id) VALUES (?,?,?)', (cid, emp, used))
    d.commit()
    init_db(d)   # what every start does
    left = {r[0] for r in d.execute("SELECT id FROM case_type")}
    assert unused not in left and used in left


def test_sm_profile_generate_opens_the_case_on_the_sm_type(sm_app):
    c = _login(sm_app)
    d = _db(sm_app)
    emp = d.execute("INSERT INTO employer (name, eik) VALUES ('Уран', '208552561')").lastrowid
    cid = d.execute("INSERT INTO candidate (name_lat, name_cyr, visa_type, employer_id) VALUES"
                    " ('Nalbo Roja', 'Налбо Рожа', '3 години', ?)", (emp,)).lastrowid
    d.commit()
    page = c.get(f"/candidates/{cid}").get_data(as_text=True)
    assert "Стаф Мениджмънт – Единно разрешение – 3 години" in page
    c.post(f"/candidates/{cid}/generate")
    fams = [r[0] for r in _db(sm_app).execute(
        'SELECT ct.pipeline_family FROM "case" k JOIN case_type ct ON ct.id=k.case_type_id WHERE k.candidate_id=?',
        (cid,))]
    assert fams == [pipeline.FAMILY_SM]


def test_the_case_form_lists_and_accepts_only_this_programs_types(sm_app):
    c = _login(sm_app)
    d = _db(sm_app)
    foreign = d.execute("INSERT INTO case_type (name, residence_period, pipeline_family) VALUES"
                        " ('Чужд вид Консултинг', '3 години', 'sc')").lastrowid
    emp = d.execute("INSERT INTO employer (name) VALUES ('Уран')").lastrowid
    cid = d.execute("INSERT INTO candidate (name_lat, name_cyr, employer_id) VALUES ('A B', 'А Б', ?)",
                    (emp,)).lastrowid
    d.commit()
    form = c.get("/cases/new").get_data(as_text=True)
    assert "Чужд вид Консултинг" not in form
    assert "Чужд вид Консултинг" not in c.get("/case-types").get_data(as_text=True)
    assert "Чужд вид Консултинг" not in c.get("/templates").get_data(as_text=True)
    c.post("/cases/new", data={"candidate_id": cid, "employer_id": emp, "case_type_id": foreign})
    assert _db(sm_app).execute('SELECT count(*) FROM "case" WHERE case_type_id=?', (foreign,)).fetchone()[0] == 0
    assert c.post(f"/case-types/{foreign}", data={"name": "x"}).status_code == 404


def test_a_new_case_type_belongs_to_the_sm_program_whatever_the_form_says(sm_app):
    c = _login(sm_app)
    c.post("/case-types", data={"name": "Нов СМ вид", "pipeline_family": pipeline.FAMILY_SC})
    assert _db(sm_app).execute("SELECT pipeline_family FROM case_type WHERE name='Нов СМ вид'").fetchone()[0] == "sm"


def test_a_new_case_type_belongs_to_the_sc_program_whatever_the_form_says(client, app):
    client.post("/case-types", data={"name": "Нов СК вид", "pipeline_family": pipeline.FAMILY_SM})
    assert _db(app).execute("SELECT pipeline_family FROM case_type WHERE name='Нов СК вид'").fetchone()[0] == "sc"


def test_the_sm_database_types_get_the_full_master_set(sm_app):
    from test_app import N_LINKS
    n = _db(sm_app).execute("SELECT count(*) FROM case_type_template l JOIN case_type ct ON ct.id=l.case_type_id"
                            " WHERE ct.pipeline_family='sm'").fetchone()[0]
    assert n == N_LINKS


def test_a_new_sm_case_from_the_case_form_keeps_the_stage_in_the_case(sm_app):
    c = _login(sm_app)
    d = _db(sm_app)
    emp = d.execute("INSERT INTO employer (name) VALUES ('Уран')").lastrowid
    cid = d.execute("INSERT INTO candidate (name_lat, name_cyr, employer_id, status) VALUES ('A B', 'А Б', ?, 'Работещ')",
                    (emp,)).lastrowid
    sm = d.execute("SELECT id FROM case_type WHERE pipeline_family='sm' AND is_extension=0 AND"
                   " residence_period='3 години'").fetchone()[0]
    d.commit()
    r = c.post("/cases/new", data={"candidate_id": cid, "employer_id": emp, "case_type_id": sm, "contract_months": "36",
                                   "probation_months": "6", "notice_days": "30", "annual_leave_days": "20",
                                   "salary": "1200"})
    assert r.status_code == 302
    d = _db(sm_app)
    assert d.execute("SELECT status FROM candidate WHERE id=?", (cid,)).fetchone()[0] == "Работещ"
    assert d.execute('SELECT count(*) FROM a1_case_progress p JOIN "case" k ON k.id=p.case_id WHERE k.candidate_id=?',
                     (cid,)).fetchone()[0] == 1


def test_the_repair_script_merges_or_retypes_cases_on_the_other_programs_types(sm_app):
    import importlib.util
    spec = importlib.util.spec_from_file_location("fix_fct", Path(__file__).parent.parent / "scripts" /
                                                  "fix_foreign_case_types.py")
    fix = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fix)
    db_path = Path(sm_app.config["DATABASE"])
    d = connect(db_path)
    foreign = d.execute("INSERT INTO case_type (name, residence_period, pipeline_family) VALUES"
                        " ('Единно разрешение – 3 години (чл. 24и)', '3 години', 'sc')").lastrowid
    sm3 = d.execute("SELECT id FROM case_type WHERE pipeline_family='sm' AND is_extension=0 AND"
                    " residence_period='3 години'").fetchone()[0]
    emp = d.execute("INSERT INTO employer (name) VALUES ('Уран')").lastrowid
    a = d.execute("INSERT INTO candidate (name_lat, name_cyr, status) VALUES ('A A', 'А А', 'Нов')").lastrowid
    b = d.execute("INSERT INTO candidate (name_lat, name_cyr, status) VALUES ('B B', 'Б Б', 'Подаден Миграция')").lastrowid
    own = d.execute('INSERT INTO "case" (candidate_id, employer_id, case_type_id, contract_months, doc_city)'
                    " VALUES (?,?,?,36,'Пловдив')", (a, emp, sm3)).lastrowid
    wrong_a = d.execute('INSERT INTO "case" (candidate_id, employer_id, case_type_id, contract_months, probation_months,'
                        " doc_city) VALUES (?,?,?,12,6,'София')", (a, emp, foreign)).lastrowid
    gen = d.execute("INSERT INTO generation (case_id, folder) VALUES (?, ?)", (wrong_a, f"{wrong_a}/x")).lastrowid
    wrong_b = d.execute('INSERT INTO "case" (candidate_id, employer_id, case_type_id) VALUES (?,?,?)',
                        (b, emp, foreign)).lastrowid
    d.commit()
    d.close()
    assert fix.main(["--program", "sm", "--database", str(db_path)]) == 0          # dry run
    d = connect(db_path)
    assert d.execute('SELECT count(*) FROM "case"').fetchone()[0] == 3
    d.close()
    assert fix.main(["--program", "sm", "--database", str(db_path), "--apply"]) == 0
    d = connect(db_path)
    assert d.execute('SELECT id FROM "case" WHERE id=?', (wrong_a,)).fetchone() is None
    assert tuple(d.execute("SELECT case_id, folder FROM generation WHERE id=?", (gen,)).fetchone()) == (own, f"{wrong_a}/x")
    row = d.execute('SELECT contract_months, probation_months, doc_city FROM "case" WHERE id=?', (own,)).fetchone()
    assert tuple(row) == (36, 6, "Пловдив"), "only empty fields are filled; filled ones stay"
    assert d.execute('SELECT case_type_id FROM "case" WHERE id=?', (wrong_b,)).fetchone()[0] == sm3
    assert d.execute("SELECT status FROM a1_case_progress WHERE case_id=?", (wrong_b,)).fetchone()[0] == \
        "Подаден Миграция"
    assert d.execute("SELECT count(*) FROM case_type WHERE pipeline_family<>'sm'").fetchone()[0] == 0
    assert d.execute("SELECT count(*) FROM audit_log WHERE username=?", (fix.BY,)).fetchone()[0] >= 5
    d.close()
    assert fix.main(["--program", "sm", "--database", str(db_path), "--apply"]) == 0   # a second run: nothing to do
