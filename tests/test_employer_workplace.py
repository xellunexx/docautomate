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


def test_english_place_of_work_is_the_seat_english_when_the_work_is_at_the_seat():
    """Client, 03.12.2026 (Стаф Мениджмънт): the place of work became the seat. The English contract and the
    Invitation Letter then wrote the same address twice in two forms: the seat in the English the staff typed,
    the place of work as a transliteration. When the place of work IS the seat, its English is the seat's English."""
    from docautomate import grammar
    seat = 'гр. София (1113), р-н Изгрев, "Драган Цанков", 36'
    en = 'Sofia (1113), Izgrev district, "Dragan Tsankov" 36'
    ctx = _ctx(cand={"workplace_address": seat}, emp={"address": seat, "address_en": en})
    assert ctx["position"]["workplace_en"] == en == ctx["employer"]["address_en"]
    # the same address with other spaces/punctuation is still the seat
    same = 'гр.София (1113),  р-н Изгрев, „Драган Цанков“ 36'
    assert _ctx(cand={"workplace_address": same}, emp={"address": seat, "address_en": en})["position"]["workplace_en"] == en
    # no workplace anywhere: the documents use the seat, so its English too
    assert _ctx(emp={"address": seat, "address_en": en})["position"]["workplace_en"] == en
    # another place: transliterated, as before
    other = "гр. Пловдив, цех 2"
    assert _ctx(cand={"workplace_address": other}, emp={"address": seat, "address_en": en})["position"]["workplace_en"] \
        == grammar.translit_bg(other)
    # the seat without an English form: the transliteration of the seat, as before
    assert _ctx(cand={"workplace_address": seat}, emp={"address": seat})["position"]["workplace_en"] \
        == grammar.translit_bg(seat)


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


def _addr(app, cid):
    return _db(app).execute("SELECT workplace_address FROM candidate WHERE id=?", (cid,)).fetchone()[0]


def _uzb_id(app):
    return _db(app).execute("SELECT id FROM country WHERE iso3='UZB'").fetchone()[0]


def test_an_edited_employer_address_follows_into_the_workers_who_had_it(client, app):
    """Client, 03.12.2026 (Стаф Мениджмънт): the employer's address was edited to add „корпус „D““, but the
    workers who had chosen it earlier kept the old text, so their Обосновка, ДХ, Заявление and contracts went out
    without it. Now an edited address follows into every worker of THAT employer who had the old text, and the
    change is written to the history under the person who saved the employer."""
    from test_app import _employer, _id_from
    old, new = "гр. София, Обект А", "гр. София, Обект А, корпус „D“"
    eid = _id_from(client.post("/employers/new", data={**_employer("ОБЕКТИ ЕООД"), "addresses": [old, "Обект Б"]}))
    other = _id_from(client.post("/employers/new", data={**_employer("ДРУГО ЕООД", eik="200000778"),
                                                          "addresses": [old]}))
    uzb = _uzb_id(app)

    def worker(emp, addr, passport):
        return _id_from(client.post("/candidates/new", data={
            **WORKER, "passport_no": passport, "citizenship_id": str(uzb), "employer_id": str(emp),
            "workplace_address": addr}))
    a, b, c = worker(eid, old, "XX0000001"), worker(eid, "Обект Б", "XX0000002"), worker(other, old, "XX0000003")
    page = client.get(f"/employers/{eid}").get_data(as_text=True)
    assert f'name="addresses_orig" value="{old}"' in page, "each address row remembers the text it was loaded with"

    # a rejected save keeps which row was which, so the corrected save still carries the edit
    r = client.post(f"/employers/{eid}", data={**_employer("ОБЕКТИ ЕООД", email="not-an-email"),
                                                "addresses": [new, "Обект Б"], "addresses_orig": [old, "Обект Б"]})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and f'value="{new}"' in html and f'name="addresses_orig" value="{old}"' in html
    assert _addr(app, a) == old, "nothing changes while the employer form has errors"

    r = client.post(f"/employers/{eid}", data={**_employer("ОБЕКТИ ЕООД"), "addresses": [new, "Обект Б"],
                                                "addresses_orig": [old, "Обект Б"]})
    assert r.status_code == 302
    assert (_addr(app, a), _addr(app, b), _addr(app, c)) == (new, "Обект Б", old), \
        "only this employer's workers with the old text follow; the other employer's worker keeps it"
    h = _db(app).execute("SELECT user_id, old_value, new_value FROM audit_log WHERE entity='candidate' AND entity_id=?"
                         " AND field='workplace_address' ORDER BY id DESC LIMIT 1", (a,)).fetchone()
    assert (h["old_value"], h["new_value"]) == (old, new) and h["user_id"] is not None
    assert "вече не е в адресите на работодателя" not in client.get(f"/candidates/{a}").get_data(as_text=True)


STALE = "вече не е в адресите на работодателя, а излиза в документите"


def test_a_worker_address_the_employer_no_longer_has_is_flagged_before_generating(client, app):
    """A removed address stays with the worker (see the test above it), but it must not go into the documents
    unnoticed: the documents panel of the worker and of the case say so before „Генерирай документи“."""
    from test_app import _employer, _id_from
    from test_documents import _worker as doc_worker
    eid = _id_from(client.post("/employers/new", data={**_employer("ОБЕКТИ ЕООД"), "addresses": ["Обект А", "Обект Б"]}))
    cid = doc_worker(client, app, eid, "UZB", "3 години", workplace_address="Обект А")

    def docs(url):
        html = client.get(url).get_data(as_text=True)
        return html[html.index("Документи за"):]
    assert STALE not in docs(f"/candidates/{cid}")
    client.post(f"/employers/{eid}", data={**_employer("ОБЕКТИ ЕООД"), "addresses": ["Обект Б"],
                                           "addresses_orig": ["Обект Б"]})          # row „Обект А“ removed
    assert _addr(app, cid) == "Обект А", "a removed address is not taken away from the worker"
    sec = docs(f"/candidates/{cid}")
    assert STALE in sec and "„Обект А“" in sec
    client.post(f"/candidates/{cid}/generate")
    case_id = _db(app).execute('SELECT id FROM "case" WHERE candidate_id=?', (cid,)).fetchone()[0]
    assert STALE in docs(f"/cases/{case_id}")


def test_the_set_workplace_tool_gives_every_worker_of_one_employer_one_address(client, app, capsys):
    """`python -m docautomate.set_workplace`: one address for all workers of one employer (by ЕИК), put first in
    the employer's address list (the old addresses stay as options), written to the history; dry run writes
    nothing; a second run changes nothing."""
    from test_app import _employer, _id_from
    from docautomate import set_workplace
    target = 'гр. София (1113), р-н Изгрев, "Драган Цанков", 36'
    eid = _id_from(client.post("/employers/new", data={**_employer("УРАН ЕООД", eik="208000004"),
                                                        "addresses": ["Склад, корпус „D“"]}))
    other = _id_from(client.post("/employers/new", data={**_employer("ДРУГО ЕООД", eik="208000011"),
                                                          "addresses": ["Склад"]}))
    uzb = _uzb_id(app)
    ids = []
    for n, (emp, addr) in enumerate([(eid, "Склад, корпус „D“"), (eid, ""), (other, "Склад")]):
        ids.append(_id_from(client.post("/candidates/new", data={
            **WORKER, "passport_no": f"XX000010{n}", "citizenship_id": str(uzb), "employer_id": str(emp),
            "workplace_address": addr})))
    conn = _db(app)
    conn.execute("UPDATE candidate SET workplace_address='Склад' WHERE id=?", (ids[1],))   # a stale copy
    conn.commit()
    db = app.config["DATABASE"]
    args = ["--database", str(db), "--eik", "208000004", "--address", target]

    assert set_workplace.main([*args, "--dry-run"]) == 0
    assert [_addr(app, i) for i in ids] == ["Склад, корпус „D“", "Склад", "Склад"], "dry run writes nothing"
    assert "2 работници" in capsys.readouterr().out

    assert set_workplace.main([*args, "--seat", target]) == 0
    assert [_addr(app, i) for i in ids] == [target, target, "Склад"], "the other employer is not touched"
    conn = _db(app)
    assert [r[0] for r in conn.execute("SELECT address FROM employer_address WHERE employer_id=?"
                                       " ORDER BY sort_order, id", (eid,))] == [target, "Склад, корпус „D“"]
    assert conn.execute("SELECT address FROM employer WHERE id=?", (eid,)).fetchone()[0] == target
    h = conn.execute("SELECT user_id, username, old_value, new_value FROM audit_log WHERE entity='candidate'"
                     " AND entity_id=? AND field='workplace_address' ORDER BY id DESC LIMIT 1", (ids[1],)).fetchone()
    assert h["user_id"] is None and h["username"] == set_workplace.TOOL_USER and (h["old_value"], h["new_value"]) \
        == ("Склад", target)
    capsys.readouterr()
    assert set_workplace.main(args) == 0 and "0 работници" in capsys.readouterr().out, "a second run changes nothing"
    assert set_workplace.main(["--database", str(db), "--eik", "999", "--address", target]) == 2   # unknown ЕИК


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
