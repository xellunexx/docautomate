"""„+ Нов случай за работника“ (client, 03.12.2026): opened from a worker's page the case is for THAT worker – the
worker, employer and position come from the profile and cannot be changed on the form – and saving a new case puts
the worker back to status „Нов“. The bug: the case form's quick search selects the first match while typing, so a
case meant for № 1345 was saved for the first worker of the list (№ 1211) and the worker page showed no case."""
from pathlib import Path

from test_app import _employer, _id_from

TERMS = {"contract_months": "36", "probation_months": "6", "salary": "1100", "currency": "евро", "pay_day": "30",
         "leave_days": "20", "extra_leave_days": "0", "notice_months": "3", "doc_city": "София",
         "doc_date": "01.12.2026", "notification_email": "notify@example.bg"}
WORKER = {"gender": "F", "birth_date": "05.06.1990", "birth_place": "Bishkek", "passport_issue_date": "01.02.2020",
          "passport_expiry": "31.01.2030"}


def _db(app):
    from docautomate.db import connect
    return connect(Path(app.config["DATABASE"]))


def _setup(client, app):
    eid = _id_from(client.post("/employers/new", data=_employer("ВИКТОРИ ЕООД", eik="200000501")))
    other = _id_from(client.post("/employers/new", data=_employer("ДРУГ ЕООД", eik="200000502")))
    pid = _id_from(client.post(f"/employers/{eid}/positions/new", data={"title": "Работник кухня", "nkpd": "94120001"}))
    c = _db(app)
    kgz = c.execute("SELECT id FROM country WHERE iso3='KGZ'").fetchone()[0]
    first = _id_from(client.post("/candidates/new", data={   # a Latin first letter: first in the case form's list
        **WORKER, "name_cyr": "Ka Първи", "name_lat": "Ka Parvi", "passport_no": "PA0000001", "citizenship_id": str(kgz),
        "employer_id": str(other)}))
    cid = _id_from(client.post("/candidates/new", data={
        **WORKER, "name_cyr": "Алимбекова Тест", "name_lat": "Alymbekova Test", "passport_no": "AC0000002",
        "citizenship_id": str(kgz), "employer_id": str(eid), "position_id": str(pid), "visa_type": "3 месеца"}))
    c.execute("UPDATE candidate SET status='Работещ' WHERE id IN (?,?)", (first, cid))
    c.commit()
    ct = {r["name"]: r["id"] for r in c.execute("SELECT id, name FROM case_type")}
    return eid, other, pid, first, cid, ct


def _status(app, cid):
    return _db(app).execute("SELECT status FROM candidate WHERE id=?", (cid,)).fetchone()[0]


def test_new_case_from_the_worker_page_is_for_that_worker_and_puts_them_back_to_new(client, app):
    eid, other, pid, first, cid, ct = _setup(client, app)
    page = client.get(f"/cases/new?candidate_id={cid}").get_data(as_text=True)
    assert f'name="candidate_id" value="{cid}"' in page and 'id="f-candidate"' not in page
    assert 'id="cand-search"' not in page, "no quick search that could pick another worker"
    assert "Алимбекова Тест" in page and "ВИКТОРИ ЕООД" in page and "Работник кухня" in page
    assert 'id="f-employer"' not in page and 'id="f-position"' not in page, "employer and position: the profile's"
    assert f'value="{ct["Виза 3 месеца"]}" selected' in page, "the case type still follows the visa type"
    # what the browser sent on 03.12: another worker (and here another employer) – the profile wins
    r = client.post(f"/cases/new?candidate_id={cid}", data={**TERMS, "candidate_id": str(first), "employer_id": str(other),
                                                            "position_id": "", "case_type_id": str(ct["Виза 3 месеца"])})
    assert r.status_code == 302
    c = _db(app)
    case = c.execute('SELECT candidate_id, employer_id, position_id, case_type_id FROM "case" WHERE id=?',
                     (_id_from(r),)).fetchone()
    assert tuple(case) == (cid, eid, pid, ct["Виза 3 месеца"])
    assert c.execute('SELECT count(*) FROM "case" WHERE candidate_id=?', (first,)).fetchone()[0] == 0
    assert _status(app, cid) == "Нов" and _status(app, first) == "Работещ"
    h = c.execute("SELECT old_status, new_status FROM status_history WHERE candidate_id=? ORDER BY id DESC", (cid,)).fetchone()
    assert tuple(h) == ("Работещ", "Нов")
    a = c.execute("SELECT user_id, old_value, new_value FROM audit_log WHERE entity='candidate' AND entity_id=?"
                  " AND field='status' ORDER BY id DESC", (cid,)).fetchone()
    assert a["user_id"] is not None and (a["old_value"], a["new_value"]) == ("Работещ", "Нов"), \
        "a person's edit: the Airtable read keeps it"


def test_copy_from_the_worker_page_is_locked_and_editing_a_case_keeps_the_status(client, app):
    eid, other, pid, first, cid, ct = _setup(client, app)
    case_id = _id_from(client.post(f"/cases/new?candidate_id={cid}", data={**TERMS, "case_type_id": str(ct["Виза 3 месеца"])}))
    c = _db(app)
    c.execute("UPDATE candidate SET status='Подаден Миграция' WHERE id=?", (cid,))
    c.commit()
    page = client.get(f"/cases/new?copy={case_id}&candidate_id={cid}").get_data(as_text=True)
    assert f'name="candidate_id" value="{cid}"' in page and 'id="cand-search"' not in page
    r = client.post(f"/cases/{case_id}/edit", data={**TERMS, "candidate_id": str(cid), "employer_id": str(eid),
                                                   "position_id": str(pid), "case_type_id": str(ct["Виза 3 месеца"]),
                                                   "salary": "1200"})
    assert r.status_code == 302 and _status(app, cid) == "Подаден Миграция", "editing a case is not a new case"


def test_new_case_from_the_cases_menu_still_chooses_the_worker(client, app):
    eid, other, pid, first, cid, ct = _setup(client, app)
    page = client.get("/cases/new").get_data(as_text=True)
    assert 'id="f-candidate"' in page and 'id="cand-search"' in page and 'id="f-employer"' in page
    r = client.post("/cases/new", data={**TERMS, "candidate_id": str(first), "employer_id": str(other),
                                        "case_type_id": str(ct["Единно разрешение – 3 години (чл. 24и)"])})
    assert r.status_code == 302 and _status(app, first) == "Нов", "any new case starts the worker at „Нов“"
    sm = next(i for n, i in ct.items() if n.startswith("Стаф Мениджмънт") and "3 години" in n)
    r = client.post("/cases/new", data={**TERMS, "candidate_id": str(cid), "employer_id": str(eid), "case_type_id": str(sm)})
    assert r.status_code == 302 and _status(app, cid) == "Работещ", "Стаф Мениджмънт: the stage lives in the case"


def test_a_worker_without_an_employer_is_told_to_choose_it_in_the_profile(client, app):
    eid, other, pid, first, cid, ct = _setup(client, app)
    c = _db(app)
    c.execute("UPDATE candidate SET employer_id=NULL, position_id=NULL WHERE id=?", (cid,))
    c.commit()
    page = client.get(f"/cases/new?candidate_id={cid}").get_data(as_text=True)
    assert "изберете работодател в профила" in page
    r = client.post(f"/cases/new?candidate_id={cid}", data={**TERMS, "employer_id": str(eid),
                                                            "case_type_id": str(ct["Виза 3 месеца"])})
    assert r.status_code == 200 and "изберете работодател в профила" in r.get_data(as_text=True)
    assert c.execute('SELECT count(*) FROM "case" WHERE candidate_id=?', (cid,)).fetchone()[0] == 0
    assert _status(app, cid) == "Работещ"
