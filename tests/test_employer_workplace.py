"""Workplace address of the employer (different from the registered seat) and the company documents panel."""
from docautomate.context import assemble

EMP = {"name": "ТЕСТ ЕООД", "eik": "200000000", "address": "гр. София, ул. Седалище 1", "rep_name": "Тест Тестов"}


def _ctx(cand=None, emp=None, pos=None):
    return assemble({"gender": "M", **(cand or {})}, {**EMP, **(emp or {})}, pos or {}, {}, {})


def test_workplace_falls_back_from_worker_to_position_to_employer_to_seat():
    assert _ctx(cand={"workplace_address": "Обект на работника"}, pos={"workplace": "Обект на длъжността"},
                emp={"workplace": "Обект на фирмата"})["position"]["workplace"] == "Обект на работника"
    assert _ctx(pos={"workplace": "Обект на длъжността"}, emp={"workplace": "Обект на фирмата"})["position"]["workplace"] \
        == "Обект на длъжността"
    assert _ctx(emp={"workplace": "Обект на фирмата"})["position"]["workplace"] == "Обект на фирмата"
    assert _ctx()["position"]["workplace"] == "гр. София, ул. Седалище 1", "no workplace anywhere: the seat"


def test_employer_workplace_placeholder():
    assert _ctx(emp={"workplace": "гр. Пловдив, цех 2"})["employer"]["workplace"] == "гр. Пловдив, цех 2"
    assert _ctx()["employer"]["workplace"] == "гр. София, ул. Седалище 1"
    assert _ctx()["employer"]["address"] == "гр. София, ул. Седалище 1", "the seat itself does not change"


def test_the_employer_page_shows_the_workplace_next_to_the_seat_and_the_company_documents(client, app):
    from test_app import _employer, _id_from
    r = client.post("/employers/new", data={**_employer("АДРЕС ЕООД"), "addresses": ["гр. Пловдив, цех 2", ""]})
    eid = _id_from(r)
    page = client.get(f"/employers/{eid}").get_data(as_text=True)
    seat, workplace = page.index("Седалище"), page.index("Адрес на месторабота (ако е различен от седалището)")
    assert seat < workplace < page.index("МОЛ – три имена"), "the workplace sits right under the seat"
    assert 'value="гр. Пловдив, цех 2"' in page
    assert "<h3>Фирмени документи</h3>" in page and f"/attachments/employer/{eid}/company" in page
    assert "<h3>Заявки</h3>" in page and f"/attachments/employer/{eid}/requests" in page   # request files


def test_a_case_document_gets_the_employer_workplace(client, app):
    """Integration: the employer's first workplace address reaches the document context through the database."""
    from pathlib import Path
    from test_app import _setup_case
    from docautomate.context import build_context
    from docautomate.db import connect
    _eid, _pid, _cid, case_id = _setup_case(client, app)
    conn = connect(Path(app.config["DATABASE"]))
    eid = conn.execute('SELECT employer_id FROM "case" WHERE id=?', (case_id,)).fetchone()[0]
    conn.execute("UPDATE position SET workplace=''")
    conn.execute("UPDATE candidate SET workplace_address=''")
    conn.commit()
    assert build_context(conn, case_id)["position"]["workplace"] == "гр. София, ул. Тестова 1", "the seat"
    conn.execute("INSERT INTO employer_address (employer_id, address, sort_order) VALUES (?, 'гр. Варна, обект 3', 0)",
                 (eid,))
    conn.commit()
    ctx = build_context(conn, case_id)
    assert ctx["position"]["workplace"] == ctx["employer"]["workplace"] == "гр. Варна, обект 3"
    assert ctx["employer"]["address"] == "гр. София, ул. Тестова 1"
    conn.close()


WORKER = {"name_cyr": "Тестова Анна", "name_lat": "Testova Anna", "gender": "F", "birth_date": "05.06.1990",
          "birth_place": "Tashkent", "passport_no": "XX1234567", "passport_issue_date": "01.02.2020",
          "passport_expiry": "31.01.2030"}


def _db(app):
    from pathlib import Path
    from docautomate.db import connect
    return connect(Path(app.config["DATABASE"]))


def test_an_address_removed_at_the_employer_stays_with_the_worker_until_changed(client, app):
    """Bug found in the UI-text audit: after „махни“ at the employer, the worker's list had no such option,
    so the next „Запиши работника“ silently emptied the address."""
    from test_app import _employer, _id_from
    eid = _id_from(client.post("/employers/new", data={**_employer("ОБЕКТИ ЕООД"), "addresses": ["Обект А", "Обект Б"]}))
    uzb = _db(app).execute("SELECT id FROM country WHERE iso3='UZB'").fetchone()[0]
    worker = {**WORKER, "citizenship_id": str(uzb), "employer_id": str(eid), "workplace_address": "Обект А"}
    cid = _id_from(client.post("/candidates/new", data=worker))
    client.post(f"/employers/{eid}", data={**_employer("ОБЕКТИ ЕООД"), "addresses": ["Обект Б"]})
    page = client.get(f"/candidates/{cid}").get_data(as_text=True)
    assert "Обект А (вече не е в адресите на работодателя)" in page
    assert client.post(f"/candidates/{cid}", data=worker).status_code == 302          # saved unchanged
    assert _db(app).execute("SELECT workplace_address FROM candidate WHERE id=?", (cid,)).fetchone()[0] == "Обект А"
    r = client.post(f"/candidates/{cid}", data={**worker, "workplace_address": "Обект В"})
    assert "не е от адресите на избрания работодател" in r.get_data(as_text=True)    # a new foreign address: no


def test_an_inactive_responsible_user_stays_until_changed(client, app):
    """Bug found in the UI-text audit: a deactivated user was missing from the list, so saving the
    profile's График cleared the worker's Отговорник."""
    from conftest import make_user
    from test_app import _setup_case
    eid, pid, cid, case_id = _setup_case(client, app)
    make_user(app, "ivana", "Ивана Колева")
    make_user(app, "petar", "Петър Петров")
    conn = _db(app)
    ivana, petar = (conn.execute("SELECT id FROM app_user WHERE username=?", (u,)).fetchone()[0] for u in ("ivana", "petar"))
    assert client.post(f"/schedule/{cid}", json={"assigned_user_id": ivana}).json["ok"]
    conn.execute("UPDATE app_user SET is_active=0 WHERE id IN (?,?)", (ivana, petar))
    conn.commit()
    page = client.get(f"/candidates/{cid}").get_data(as_text=True)
    assert "Ивана Колева (неактивен)" in page
    r = client.post(f"/schedule/{cid}", data={"assigned_user_id": str(ivana), "status": "Нов"})
    assert r.status_code in (200, 302)
    assert conn.execute("SELECT assigned_user_id FROM candidate WHERE id=?", (cid,)).fetchone()[0] == ivana
    assert not client.post(f"/schedule/{cid}", json={"assigned_user_id": petar}).json["ok"]   # newly chosen: no
