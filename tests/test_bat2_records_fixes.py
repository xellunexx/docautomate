"""Battery round 2, group „records“ (review of the merged records fixes).

X1 / R1: the program's own default terms for a „3 месеца“ case (contract 3, probation 6) were refused by check_case.
R2: a worker profile without an employer lost its own place of work in every case document.
R3: „ул. Шипка13“ and „ул. Шипка 13“ were no longer the same address.
R4: a date with a trailing time („3/4/1990 10:00“) slipped past the ambiguous-date guard of sm_import.
R5: the help of the case form's worker search still said it picks the first match.
R6: a dd.mm.yyyy date before 1900 got the generic „очаква се дд.мм.гггг“ message."""
import re
from pathlib import Path

import pytest

from docautomate import case_pipeline, forms, grammar, help as help_mod, render, sm_import
from docautomate.context import _same_address, build_context
from docautomate.db import connect
from test_app import _employer, _id_from, _setup_case
from test_documents import _fake_to_pdf, _worker


def _db(app):
    return connect(Path(app.config["DATABASE"]))


# ---------------------------------------------------------------- X1 / R1

@pytest.mark.parametrize("visa", ["", *case_pipeline.CONTRACT_MONTHS])
def test_the_default_terms_of_every_visa_type_pass_the_case_check(visa):
    terms = case_pipeline.case_defaults(visa)
    assert forms.check_case(dict(terms)) == {}, (visa, terms)
    assert terms["probation_months"] <= terms["contract_months"]


def test_a_3_month_case_starts_with_a_probation_no_longer_than_the_contract():
    terms = case_pipeline.case_defaults("3 месеца")
    assert (terms["contract_months"], terms["probation_months"]) == (3, 1)   # КТ чл. 70 (battery 3, RECORDS-2)
    assert case_pipeline.case_defaults("3 години")["probation_months"] == 6, "longer contracts keep 6"


def test_the_new_case_form_of_a_3_month_worker_is_prefilled_with_terms_it_accepts(client, app):
    eid = _id_from(client.post("/employers/new", data=_employer("СЕЗОН ЕООД", eik="200000511")))
    cid = _worker(client, app, eid, "KGZ", "3 месеца")
    page = client.get(f"/cases/new?candidate_id={cid}").get_data(as_text=True)

    def value(name):
        m = re.search(rf'name="{name}"[^>]*value="([^"]*)"', page) or \
            re.search(rf'value="([^"]*)"[^>]*name="{name}"', page)
        return m and m.group(1)
    assert (value("contract_months"), value("probation_months")) == ("3", "1")


def test_the_workers_generate_creates_a_3_month_case_the_case_form_accepts(client, app, monkeypatch):
    monkeypatch.setattr(render, "to_pdf", _fake_to_pdf([]))
    eid = _id_from(client.post("/employers/new", data=_employer("СЕЗОН ЕООД", eik="200000511")))
    cid = _worker(client, app, eid, "KGZ", "3 месеца")
    client.post(f"/candidates/{cid}/generate")
    case = _db(app).execute('SELECT * FROM "case" WHERE candidate_id=?', (cid,)).fetchone()
    assert case is not None
    assert (case["contract_months"], case["probation_months"]) == (3, 1)
    assert forms.check_case(dict(case)) == {}


@pytest.mark.usefixtures("sm_instance")
def test_sm_import_of_a_3_month_type_creates_a_case_the_case_form_accepts(app):
    conn = _db(app)
    spec = sm_import.EmployerSpec(name="Тест Логистикс ЕООД", eik="208552561", address="гр. София, ул. Седалищна 2",
                                  rep_name="Иван Петров Георгиев", rep_egn="", rep_role="управител", rep_gender="M")
    row = {"Име": "Рана Бикас", "Статус": "Нов", "Име лат.": "Rana Bikas", "Дата на раждане": "6/25/1993",
           "Номер паспорт": "PA1000001"}
    ct = next(dict(r) for r in conn.execute("SELECT * FROM case_type WHERE pipeline_family='sm'")
              if case_pipeline.visa_type_for(dict(r)) == "3 месеца")
    sm_import.import_sm_batch(conn, [row], spec, case_type_id=ct["id"])
    case = conn.execute('SELECT * FROM "case"').fetchone()
    assert case["contract_months"] == 3
    assert forms.check_case(dict(case)) == {}, dict(case)
    conn.close()


# ---------------------------------------------------------------- R2

def test_a_worker_without_an_employer_keeps_their_own_place_of_work(client, app):
    _eid, _pid, cid, case_id = _setup_case(client, app)
    conn = _db(app)
    conn.execute("UPDATE position SET workplace=''")
    conn.execute("UPDATE candidate SET employer_id=NULL, workplace_address='гр. Пловдив, ул. Работна 7' WHERE id=?",
                 (cid,))
    conn.commit()
    assert build_context(conn, case_id)["position"]["workplace"] == "гр. Пловдив, ул. Работна 7"
    other = conn.execute("INSERT INTO employer (name, eik, address) VALUES ('ДРУГ ЕООД', '200000529', 'гр. Русе')"
                         ).lastrowid
    conn.execute("UPDATE candidate SET employer_id=? WHERE id=?", (other, cid))
    conn.commit()
    assert build_context(conn, case_id)["position"]["workplace"] != "гр. Пловдив, ул. Работна 7", \
        "under another employer the case's employer decides"
    conn.close()


# ---------------------------------------------------------------- R3

def test_a_number_glued_to_the_street_name_is_the_same_address():
    assert _same_address("гр. София, ул. Шипка13", "гр. София, ул. Шипка 13")
    assert _same_address("гр. София, бл.5, вх.А", "град София, блок 5, вход А")
    assert not _same_address("гр. София, ул. Шипка 1-3", "гр. София, ул. Шипка 13")
    assert not _same_address("гр. София, ул. Шипка 13", "гр. София, ул. Шипка 31")


# ---------------------------------------------------------------- R4

def test_a_trailing_time_does_not_hide_an_ambiguous_date():
    with pytest.raises(sm_import.BatchImportError):
        sm_import.date_order(["3/4/1990 10:00", "5/6/1991 0:00"])
    with pytest.raises(sm_import.BatchImportError):
        sm_import.date_order(["3/4/1990."])
    assert sm_import.date_order(["25/4/1990 10:00", "3/4/1990 0:00"]) is True
    assert sm_import.date_order(["3/4/1990 10:00"], "mdy") is False


# ---------------------------------------------------------------- R5

def test_the_worker_search_help_says_it_picks_only_a_single_match():
    texts = [c["text"] for p in help_mod.PAGES.values() for c in p["controls"] if c["key"] == "cand-search"]
    assert texts, "help key cand-search exists"
    assert all("първото" not in t and "само ако остане един" in t for t in texts), texts


# ---------------------------------------------------------------- R6

@pytest.mark.parametrize("text", ["01.01.0001", "31.12.1899", "01.05.0202", "1899-12-31"])
def test_a_year_before_1900_gets_its_own_message(text):
    with pytest.raises(ValueError) as exc:
        grammar.parse_date(text)
    assert "1900" in str(exc.value) and "очаква се" not in str(exc.value)


def test_1900_and_later_still_parse():
    assert grammar.parse_date("01.01.1900") == "1900-01-01"
    assert grammar.parse_date("31.12.2040") == "2040-12-31"
