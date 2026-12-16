"""Stage 1 of the задание: База Работодатели and База Работници."""
import io
import re
import sqlite3
from pathlib import Path

from docautomate.db import connect

from test_app import _employer, _id_from, _setup_case


def _db(app):
    return connect(Path(app.config["DATABASE"]))


def _worker(eid, country, **extra):
    return {"name_lat": "Testov Test", "name_cyr": "Тестов Тест", "birth_date": "01.01.1990",
            "passport_no": "AA0000001", "citizenship_id": str(country), "birth_place": "Tashkent",
            "passport_issue_date": "01.01.2020", "passport_expiry": "01.01.2030", "employer_id": str(eid), **extra}


def _uzb(app):
    c = _db(app)
    try:
        return c.execute("SELECT id FROM country WHERE iso3='UZB'").fetchone()[0]
    finally:
        c.close()


def test_employer_needs_the_six_required_fields(client, app):
    r = client.post("/employers/new", data={"name": "НЕПЪЛНА ООД", "eik": "1"})
    html = r.data.decode()
    assert r.status_code == 200 and "Нищо не е записано" in html
    for label in ("Седалище", "МОЛ", "Телефон за контакт", "Имейл за контакт"):
        assert f"{label}" in html and "задължително поле" in html
    assert _db(app).execute("SELECT count(*) FROM employer").fetchone()[0] == 0
    r = client.post("/employers/new", data=_employer("ПЪЛНА ООД", email="not-an-email"))
    assert r.status_code == 200 and "невалиден имейл" in r.data.decode()
    r = client.post("/employers/new", data=_employer("ПЪЛНА ООД"))
    assert r.status_code == 302


def test_employer_addresses_and_unique_numbers(client, app):
    r = client.post("/employers/new", data={**_employer("АДРЕСИ ООД"),
                                            "addresses": ["гр. София, склад 1", "  ", "гр. Пловдив,  цех 2",
                                                          "гр. София, склад 1"]})
    eid = _id_from(r)
    c = _db(app)
    assert [r[0] for r in c.execute("SELECT address FROM employer_address WHERE employer_id=? ORDER BY sort_order",
                                    (eid,))] == ["гр. София, склад 1", "гр. Пловдив, цех 2"]
    first = c.execute("SELECT ref_no FROM employer WHERE id=?", (eid,)).fetchone()[0]
    assert first == 101
    r2 = client.post("/employers/new", data=_employer("ВТОРА ООД"))
    second = c.execute("SELECT ref_no FROM employer WHERE id=?", (_id_from(r2),)).fetchone()[0]
    assert second == 102
    # a number is never reused, even after the newest record is deleted
    c.execute("DELETE FROM employer WHERE ref_no=102")
    c.commit()
    r3 = client.post("/employers/new", data=_employer("ТРЕТА ООД"))
    assert c.execute("SELECT ref_no FROM employer WHERE id=?", (_id_from(r3),)).fetchone()[0] == 103
    # the address list can be edited; removing all leaves none
    client.post(f"/employers/{eid}", data={**_employer("АДРЕСИ ООД"), "addresses": ["гр. Варна"]})
    assert [r[0] for r in c.execute("SELECT address FROM employer_address WHERE employer_id=?", (eid,))] == ["гр. Варна"]
    assert "№ 101" in client.get(f"/employers/{eid}").data.decode()


def test_worker_requires_fields_and_an_existing_employer(client, app):
    uzb = _uzb(app)
    r = client.post("/candidates/new", data={"name_cyr": "Само Име"})
    html = r.data.decode()
    assert r.status_code == 200
    for label in ("Име на латиница", "Дата на раждане", "Номер на паспорт", "Страна на произход",
                  "Място на раждане", "Дата на издаване на паспорта", "Валидност на паспорта",
                  "изберете работодател"):
        assert label in html, label
    r = client.post("/candidates/new", data=_worker(9999, uzb))
    assert r.status_code == 200 and "изберете работодател от списъка" in r.data.decode()
    eid = _id_from(client.post("/employers/new", data=_employer("Р ООД")))
    r = client.post("/candidates/new", data=_worker(eid, uzb, visa_type="3 години", contact="агент Иван",
                                                    residence_address="гр. София, ж.к. Тест"))
    assert r.status_code == 302
    row = _db(app).execute("SELECT * FROM candidate WHERE id=?", (_id_from(r),)).fetchone()
    assert row["employer_id"] == eid and row["visa_type"] == "3 години" and row["ref_no"] == 1001
    assert row["residence_address"] == "гр. София, ж.к. Тест" and row["contact"] == "агент Иван"
    r = client.post("/candidates/new", data=_worker(eid, uzb, visa_type="5 години"))
    assert r.status_code == 200 and "невалиден избор" in r.data.decode()


def test_worker_position_and_workplace_come_from_the_employer(client, app):
    uzb = _uzb(app)
    eid = _id_from(client.post("/employers/new", data={**_employer("ЕДНО ООД"), "addresses": ["Обект 1"]}))
    other = _id_from(client.post("/employers/new", data={**_employer("ДРУГО ООД"), "addresses": ["Обект 2"]}))
    # a new position typed by hand is created under the chosen employer
    r = client.post("/candidates/new", data=_worker(eid, uzb, position_new="Готвач", workplace_address="Обект 1"))
    assert r.status_code == 302
    c = _db(app)
    w = c.execute("SELECT * FROM candidate WHERE id=?", (_id_from(r),)).fetchone()
    p = c.execute("SELECT * FROM position WHERE id=?", (w["position_id"],)).fetchone()
    assert p["employer_id"] == eid and p["title"] == "Готвач" and w["workplace_address"] == "Обект 1"
    # typing the same title again reuses it
    client.post("/candidates/new", data=_worker(eid, uzb, passport_no="AA2", position_new="готвач"))
    assert c.execute("SELECT count(*) FROM position WHERE employer_id=?", (eid,)).fetchone()[0] == 1
    # another employer's address or position is refused
    r = client.post("/candidates/new", data=_worker(eid, uzb, workplace_address="Обект 2"))
    assert r.status_code == 200 and "не е от адресите" in r.data.decode()
    r = client.post("/candidates/new", data=_worker(other, uzb, position_id=str(p["id"])))
    assert r.status_code == 200 and "не е на избрания работодател" in r.data.decode()
    # an invalid form creates no position
    client.post("/candidates/new", data=_worker(other, uzb, name_lat="", position_new="Призрак"))
    assert not c.execute("SELECT 1 FROM position WHERE title='Призрак'").fetchone()


def test_worker_table_filters_and_grouping(client, app):
    uzb = _uzb(app)
    c = _db(app)
    ind = c.execute("SELECT id FROM country WHERE iso3='IND'").fetchone()[0]
    a = _id_from(client.post("/employers/new", data=_employer("АЛФА ООД")))
    b = _id_from(client.post("/employers/new", data=_employer("БЕТА ООД")))
    client.post("/candidates/new", data=_worker(a, uzb, name_cyr="Първи Узбек", visa_type="3 години"))
    client.post("/candidates/new", data=_worker(b, ind, name_cyr="Втори Индиец", passport_no="B2", visa_type="3 месеца"))
    html = client.get(f"/candidates?employer={a}").data.decode()
    assert "Първи Узбек" in html and "Втори Индиец" not in html
    html = client.get(f"/candidates?country={ind}").data.decode()
    assert "Втори Индиец" in html and "Първи Узбек" not in html
    html = client.get("/candidates?visa=3+месеца").data.decode()
    assert "Втори Индиец" in html and "Първи Узбек" not in html
    html = client.get("/candidates?group=employer").data.decode()
    html = html[html.index('class="group-head"'):]  # skip the filter dropdown, which also lists employers
    assert html.index("АЛФА ООД") < html.index("Първи Узбек") < html.index("БЕТА ООД") < html.index("Втори Индиец")
    assert "1001" in client.get("/candidates?q=1001").data.decode()


def test_attachments_upload_open_delete(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    r = client.post(f"/attachments/worker/{cid}/passport",
                    data={"files": [(io.BytesIO(b"PDF1"), "pasport.pdf"), (io.BytesIO(b"JPG"), "sud.jpg")]},
                    content_type="multipart/form-data")
    assert r.status_code == 302
    html = client.get(f"/candidates/{cid}").data.decode()
    assert "pasport.pdf" in html and "sud.jpg" in html and "Медицинска застраховка" in html
    aid = int(re.search(r'/attachments/(\d+)"', html).group(1))
    assert client.get(f"/attachments/{aid}").data == b"PDF1"
    assert client.post(f"/attachments/worker/{cid}/unknown", data={}).status_code == 404
    assert client.post("/attachments/worker/9999/passport", data={}).status_code == 404
    client.post(f"/attachments/employer/{eid}/company", data={"files": [(io.BytesIO(b"X"), "dogovor.docx")]},
                content_type="multipart/form-data")
    assert "dogovor.docx" in client.get(f"/employers/{eid}").data.decode()
    stored = _db(app).execute("SELECT stored_name FROM attachment WHERE id=?", (aid,)).fetchone()[0]
    path = Path(app.config["DATA_DIR"]) / "attachments" / stored
    assert path.exists()
    client.post(f"/attachments/{aid}/delete")
    assert not path.exists() and client.get(f"/attachments/{aid}").status_code == 404


def test_new_case_takes_employer_position_and_visa_from_worker(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    c = _db(app)
    c.execute("UPDATE candidate SET visa_type='Удължаване' WHERE id=?", (cid,))
    c.commit()
    ext = c.execute("SELECT id FROM case_type WHERE is_extension=1").fetchone()[0]
    html = client.get(f"/cases/new?candidate_id={cid}").data.decode()
    # opened from the worker's page the employer and position are the profile's, fixed (client, 03.12.2026)
    assert f'name="employer_id" value="{eid}"' in html and f'name="position_id" value="{pid}"' in html
    assert re.search(rf'<option value="{ext}"\s+selected', html), "the case type still follows the visa type"


def test_old_database_is_migrated(tmp_path):
    """A v1 database (no worker employer, no numbers) gets the new columns and keeps its data."""
    from docautomate import db as dbm
    from docautomate.app import create_app
    data = tmp_path / "data"
    data.mkdir()
    conn = sqlite3.connect(data / "docautomate.db")
    conn.executescript(dbm.SCHEMA)
    conn.execute("INSERT INTO case_type (id, name, residence_period, is_extension) VALUES (1, 'Виза 3 месеца', '3 месеца', 0)")
    conn.execute("INSERT INTO employer (id, name) VALUES (5, 'СТАРА ООД')")
    conn.execute("INSERT INTO position (id, employer_id, title, workplace) VALUES (7, 5, 'Работник', 'с. Старо')")
    conn.execute("INSERT INTO candidate (id, name_cyr) VALUES (3, 'Стар Работник'), (4, 'Без Случай')")
    conn.execute('INSERT INTO "case" (candidate_id, employer_id, position_id, case_type_id) VALUES (3, 5, 7, 1)')
    conn.commit()
    conn.close()
    create_app(data_dir=data, testing=True)
    c = connect(data / "docautomate.db")
    w = c.execute("SELECT * FROM candidate WHERE id=3").fetchone()
    assert (w["employer_id"], w["position_id"], w["visa_type"], w["workplace_address"]) == (5, 7, "3 месеца", "с. Старо")
    assert [r[0] for r in c.execute("SELECT ref_no FROM candidate ORDER BY id")] == [1001, 1002]
    assert c.execute("SELECT ref_no FROM employer").fetchone()[0] == 101
    assert c.execute("SELECT address FROM employer_address WHERE employer_id=5").fetchone()[0] == "с. Старо"
    # running the migration again changes nothing
    create_app(data_dir=data, testing=True)
    assert c.execute("SELECT count(*) FROM employer_address").fetchone()[0] == 1
    assert [r[0] for r in c.execute("SELECT ref_no FROM candidate ORDER BY id")] == [1001, 1002]


def test_worker_gets_the_employers_only_position_and_new_position_box_is_folded(client, app):
    uzb = _uzb(app)
    eid = _id_from(client.post("/employers/new", data=_employer("САМО ЕДНА ООД")))
    c = _db(app)
    pid = c.execute("INSERT INTO position (employer_id, title) VALUES (?, 'Общ работник')", (eid,)).lastrowid
    c.commit()
    r = client.post("/candidates/new", data=_worker(eid, uzb, passport_no="ONE1"))   # no position chosen
    assert r.status_code == 302
    assert c.execute("SELECT position_id FROM candidate WHERE id=?", (_id_from(r),)).fetchone()[0] == pid
    # two positions: nothing is guessed
    c.execute("INSERT INTO position (employer_id, title) VALUES (?, 'Готвач')", (eid,)); c.commit()
    r = client.post("/candidates/new", data=_worker(eid, uzb, passport_no="ONE2"))
    assert c.execute("SELECT position_id FROM candidate WHERE id=?", (_id_from(r),)).fetchone()[0] is None
    # the "new position" box is hidden behind "+ нова длъжност" until needed
    page = client.get("/candidates/new").get_data(as_text=True)
    assert 'id="pos-new-toggle"' in page and re.search(r'id="f-position_new"[^>]*hidden', page)
    assert re.search(r'id="f-position_new_nkpd"[^>]*hidden', page)
    assert re.search(r'id="f-position_new_salary"[^>]*hidden', page)


def test_inline_new_position_saves_nkpd_and_salary_and_feeds_documents(client, app):
    from docautomate.context import build_context
    c = _db(app)
    uzb = c.execute("SELECT id FROM country WHERE iso3='UZB'").fetchone()[0]
    r = client.post("/employers/new", data=_employer("Уран Тест ЕООД"))
    eid = _id_from(r)

    # Inline "+ нова длъжност" stores NKPD and default position salary in one step
    r = client.post("/candidates/new", data={
        **_worker(eid, uzb, passport_no="NKPD1", visa_type="3 години"),
        "position_new": "Общ работник",
        "position_new_nkpd": "9622 0001",
        "position_new_salary": "750",
    })
    assert r.status_code == 302
    cid = _id_from(r)
    pos = c.execute("SELECT * FROM position WHERE employer_id=? AND title='Общ работник'", (eid,)).fetchone()
    assert pos is not None and pos["nkpd"] == "96220001" and pos["salary"] == "750"

    # Position page shows NKPD and salary fields BEFORE the AI panel
    pos_html = client.get(f"/positions/{pos['id']}").get_data(as_text=True)
    assert pos_html.index('name="nkpd"') < pos_html.index('id="ai-panel"')
    assert pos_html.index('name="salary"') < pos_html.index('id="ai-panel"')

    # Employer page lists NKPD and salary columns
    emp_html = client.get(f"/employers/{eid}").get_data(as_text=True)
    assert "96220001" in emp_html and "750" in emp_html

    # Worker page surfaces NKPD and position-level salary
    cand_html = client.get(f"/candidates/{cid}").get_data(as_text=True)
    assert "Код по НКПД:" in cand_html and "96220001" in cand_html
    assert "750.00" in cand_html and "въведена при длъжността" in cand_html

    # Case context inherits NKPD and salary from position; worker and case salaries override in order
    ct_id = c.execute("SELECT id FROM case_type WHERE residence_period='3 години' ORDER BY id LIMIT 1").fetchone()[0]
    case_id = c.execute(
        'INSERT INTO "case" (candidate_id, employer_id, position_id, case_type_id, currency) VALUES (?,?,?,?,?)',
        (cid, eid, pos["id"], ct_id, "евро"),
    ).lastrowid
    c.commit()
    ctx = build_context(c, case_id)
    assert ctx["position"]["nkpd"] == "96220001"
    assert ctx["case"]["salary"] == "750.00" and ctx["case"]["salary_source"] == "въведена при длъжността"

    # Case view displays both NKPD and resolved salary
    cv_html = client.get(f"/cases/{case_id}").get_data(as_text=True)
    assert "96220001" in cv_html and "750.00 евро" in cv_html

    # Worker salary overrides position salary
    c.execute("UPDATE candidate SET salary='820' WHERE id=?", (cid,)); c.commit()
    ctx2 = build_context(c, case_id)
    assert ctx2["case"]["salary"] == "820.00" and ctx2["case"]["salary_source"] == "въведена при работника"

    # Case salary overrides worker and position salary
    c.execute('UPDATE "case" SET salary=? WHERE id=?', ("910", case_id)); c.commit()
    ctx3 = build_context(c, case_id)
    assert ctx3["case"]["salary"] == "910.00" and ctx3["case"]["salary_source"] == "въведена в случая"

    # Clearing position/worker/case salaries falls back to Консултант min_wage
    c.execute("UPDATE position SET salary='' WHERE id=?", (pos["id"],))
    c.execute("UPDATE candidate SET salary='' WHERE id=?", (cid,))
    c.execute('UPDATE "case" SET salary="" WHERE id=?', (case_id,))
    c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('agency.min_wage', '700'), ('agency.min_wage_currency', 'евро')")
    c.commit()
    ctx4 = build_context(c, case_id)
    assert ctx4["case"]["salary"] == "700.00" and ctx4["case"]["salary_source"] == "минимална"


def test_worker_form_position_nkpd_class_autofill_and_visa_order(client, app):
    c = _db(app)
    npl = c.execute("SELECT id FROM country WHERE iso3='NPL'").fetchone()[0]
    eid = _id_from(client.post("/employers/new", data=_employer("Поръчка ЕООД")))
    pid = c.execute("INSERT INTO position (employer_id, title) VALUES (?, 'Общ работник')", (eid,)).lastrowid
    c.commit()

    # Worker form layout: NKPD & class beside position, visa_type before residence_address, contact folded in extra
    page = client.get("/candidates/new").get_data(as_text=True)
    assert page.index('id="f-position_id"') < page.index('id="f-position_nkpd"') < page.index('id="f-position_class"')
    assert page.index('name="visa_type"') < page.index('name="residence_address"')
    extra_block = page[page.index('class="field wide extra-fields"'):]
    assert 'name="contact"' in extra_block

    # Saving worker fills NKPD and occupation_class onto the selected position once
    r = client.post("/candidates/new", data={
        **_worker(eid, npl, passport_no="CLS1", visa_type="3 години"),
        "position_id": str(pid),
        "position_nkpd": "9622 0001",
        "position_class": "неквалифицирани работници",
    })
    assert r.status_code == 302
    pos = c.execute("SELECT nkpd, occupation_class FROM position WHERE id=?", (pid,)).fetchone()
    assert (pos["nkpd"], pos["occupation_class"]) == ("96220001", "неквалифицирани работници")

    # Next worker form exposes data-nkpd and data-class on the position option for auto-fill
    page2 = client.get("/candidates/new").get_data(as_text=True)
    assert 'data-nkpd="96220001"' in page2 and 'data-class="неквалифицирани работници"' in page2

    # Position page keeps title & nkpd prominent, folds secondary fields & AI/text blocks
    pos_html = client.get(f"/positions/{pid}").get_data(as_text=True)
    assert pos_html.index('name="title"') < pos_html.index('name="nkpd"') < pos_html.index('id="pos-extra"')
    assert pos_html.index('id="pos-extra"') < pos_html.index('name="salary"') < pos_html.index('id="pos-texts"')
    assert pos_html.index('id="pos-texts"') < pos_html.index('id="ai-panel"')
