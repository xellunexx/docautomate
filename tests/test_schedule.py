"""Stage 2 of the задание: Справки (График), statuses, delay thresholds, Addition info."""
from datetime import date, timedelta
from pathlib import Path

from docautomate import schedule as sched
from docautomate.db import connect

from test_app import _employer, _id_from, _setup_case


def _db(app):
    return connect(Path(app.config["DATABASE"]))


def test_thresholds_follow_the_example_in_the_spec():
    # „Подаден Миграция“: day 40 nothing, 41 orange, 60 still orange, 61 red
    assert sched.delay("Подаден Миграция", 40) == ""
    assert sched.delay("Подаден Миграция", 41) == "orange"
    assert sched.delay("Подаден Миграция", 60) == "orange"
    assert sched.delay("Подаден Миграция", 61) == "red"
    assert sched.delay("Нов", 15) == "orange" and sched.delay("Нов", 22) == "red"
    assert sched.delay("Работещ", 999) == ""          # not in the table: no colour
    assert sched.delay("Отказ", 999) == ""
    assert sched.days_over("Подаден Миграция", 65, "red") == 5


def test_residence_bands_each_record_in_one_band():
    assert sched.residence_band(120) == "yellow" and sched.residence_band(91) == "yellow"
    assert sched.residence_band(90) == "orange" and sched.residence_band(61) == "orange"
    assert sched.residence_band(60) == "red" and sched.residence_band(0) == "red"
    assert sched.residence_band(-1) == "expired" and sched.residence_band(None) == "none"
    assert sched.residence_band(121) == ""


def test_new_counts_from_creation_others_from_the_manual_change():
    today = date(2026, 12, 31)
    row = {"status": "Нов", "status_changed_at": "2026-12-30 10:00:00", "created_at": "2026-12-01 09:00:00",
           "residence_until": "2027-02-14"}
    info = sched.addition_info(row, today)
    assert info["days_in_status"] == 30 and info["delay"] == "red" and info["residence_days"] == 45
    row["status"] = "Готови документи"
    assert sched.addition_info(row, today)["days_in_status"] == 1


def test_new_worker_starts_as_new(client, app):
    *_, cid, case_id = _setup_case(client, app)
    w = _db(app).execute("SELECT status, status_changed_at, created_at FROM candidate WHERE id=?", (cid,)).fetchone()
    assert w["status"] == "Нов" and w["status_changed_at"] == w["created_at"]


def test_dates_save_inline_and_never_change_status(client, app):
    *_, cid, case_id = _setup_case(client, app)
    r = client.post(f"/schedule/{cid}", json={"filed_date": "05.11.2026", "in_no": "ВХ-1"})
    assert r.status_code == 200 and r.json["ok"] and r.json["values"]["filed_date"] == "05.11.2026"
    c = _db(app)
    w = c.execute("SELECT * FROM candidate WHERE id=?", (cid,)).fetchone()
    assert (w["filed_date"], w["in_no"], w["status"]) == ("2026-11-05", "ВХ-1", "Нов")
    assert c.execute("SELECT count(*) FROM status_history").fetchone()[0] == 0
    r = client.post(f"/schedule/{cid}", json={"permit_date": "32.13.2026"})
    assert r.status_code == 422 and "Невалидна дата" in r.json["errors"]["permit_date"]
    # unknown fields are ignored, never written
    client.post(f"/schedule/{cid}", json={"name_cyr": "Хакер"})
    assert c.execute("SELECT name_cyr FROM candidate WHERE id=?", (cid,)).fetchone()[0] == "Тестова Анна"


def test_manual_status_change_writes_history(client, app):
    *_, cid, case_id = _setup_case(client, app)
    r = client.post(f"/schedule/{cid}", json={"status": "Подаден Миграция"})
    assert r.json["ok"] and r.json["status"] == "Подаден Миграция" and r.json["days_in_status"] == 0
    c = _db(app)
    h = c.execute("SELECT * FROM status_history WHERE candidate_id=?", (cid,)).fetchall()
    assert [(x["old_status"], x["new_status"]) for x in h] == [("Нов", "Подаден Миграция")]
    # same status again: no new history row
    client.post(f"/schedule/{cid}", json={"status": "Подаден Миграция"})
    assert c.execute("SELECT count(*) FROM status_history").fetchone()[0] == 1
    r = client.post(f"/schedule/{cid}", json={"status": "Измислен"})
    assert r.status_code == 422
    # the profile form does the same
    r = client.post(f"/schedule/{cid}", data={"status": "Получено разрешение", "arrival_date": "01.01.2027"})
    assert r.status_code == 302
    w = c.execute("SELECT status, arrival_date FROM candidate WHERE id=?", (cid,)).fetchone()
    assert tuple(w) == ("Получено разрешение", "2027-01-01")
    assert "История на статуса" in client.get(f"/candidates/{cid}").data.decode()


def test_schedule_page_colours_filters_groups_and_sorts(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    c = _db(app)
    old = (date.today() - timedelta(days=61)).isoformat() + " 08:00:00"
    c.execute("UPDATE candidate SET status='Подаден Миграция', status_changed_at=?, visa_type='3 години',"
              " filed_date='2026-01-10', residence_until=? WHERE id=?",
              (old, (date.today() + timedelta(days=50)).isoformat(), cid))
    c.commit()
    other = _id_from(client.post("/employers/new", data=_employer("ВТОРА ООД")))
    c.execute("INSERT INTO candidate (name_cyr, name_lat, employer_id, visa_type, filed_date) VALUES"
              " ('Втори Работник', 'Second Worker', ?, '3 месеца', '2026-03-01')", (other,))
    c.commit()
    html = client.get("/schedule").data.decode()
    assert "delay-red" in html and "Addition info" in html and "res-red" in html
    html = client.get(f"/schedule?employer={eid}").data.decode()
    assert "Testova Anna" in html and "Second Worker" not in html
    html = client.get(f"/schedule?employer={eid}&employer={other}").data.decode()
    assert "Testova Anna" in html and "Second Worker" in html
    html = client.get("/schedule?delay=red").data.decode()
    assert "Testova Anna" in html and "Second Worker" not in html
    html = client.get("/schedule?status=Нов").data.decode()
    assert "Second Worker" in html and "Testova Anna" not in html
    html = client.get("/schedule?sort=filed_date&dir=desc&group=none").data.decode()
    assert html.index("Second Worker") < html.index("Testova Anna")
    html = client.get("/schedule?sort=filed_date&dir=asc&group=none").data.decode()
    assert html.index("Testova Anna") < html.index("Second Worker")
    html = client.get("/schedule?group=status").data.decode()
    body = html[html.index('class="grp-head"'):]
    assert body.index("Нов") < body.index("Подаден Миграция")
    assert client.get("/schedule?group=contact").status_code == 200


def test_old_free_text_status_is_kept_in_notes(tmp_path):
    import sqlite3

    from docautomate import db as dbm
    from docautomate.app import create_app
    data = tmp_path / "data"
    data.mkdir()
    conn = sqlite3.connect(data / "docautomate.db")
    conn.executescript(dbm.SCHEMA)
    conn.execute("INSERT INTO candidate (name_cyr, status) VALUES ('А', 'Работещ'), ('Б', 'чака документи'), ('В', '')")
    conn.commit()
    conn.close()
    create_app(data_dir=data, testing=True)
    c = connect(data / "docautomate.db")
    rows = c.execute("SELECT name_cyr, status, notes, status_changed_at FROM candidate ORDER BY id").fetchall()
    assert [r["status"] for r in rows] == ["Работещ", "Нов", "Нов"]
    assert "Стар статус: чака документи" in rows[1]["notes"]
    assert all(r["status_changed_at"] for r in rows)


def test_excel_export_has_real_dates(client, app):
    import io
    import zipfile
    from docautomate.db import connect
    from pathlib import Path
    c = connect(Path(app.config["DATABASE"]))
    c.execute("INSERT INTO candidate (name_cyr, name_lat, filed_date) VALUES ('Дата Тест', 'Data Test', '2026-10-28')")
    c.commit()
    r = client.get("/schedule.xlsx")
    assert r.status_code == 200
    sheet = zipfile.ZipFile(io.BytesIO(r.data)).read("xl/worksheets/sheet1.xml").decode()
    assert ">46323<" in sheet          # 28.10.2026 stored as an Excel date number, not as text


def test_grid_is_grouped_by_status_by_default_with_chips_and_a_record_card(client, app):
    import io
    from docautomate.db import connect
    from pathlib import Path
    from PIL import Image
    c = connect(Path(app.config["DATABASE"]))
    cid = c.execute("INSERT INTO candidate (name_cyr, name_lat, status) VALUES ('Карта Тест', 'Karta Test', 'Нов')").lastrowid
    c.commit()
    html = client.get("/schedule").get_data(as_text=True)
    assert 'class="grp-head"' in html and 'class="pill"' in html and 'data-card="%d"' % cid in html
    assert "background:#ffeab6" in html                               # „Нов“ in her Airtable colour
    assert 'class="grp-head"' not in client.get("/schedule?group=none").get_data(as_text=True)
    # a passport photo uploaded for the worker appears as a thumbnail on the card
    buf = io.BytesIO(); Image.new("RGB", (800, 1000), "white").save(buf, "JPEG"); buf.seek(0)
    client.post(f"/attachments/worker/{cid}/passport", data={"files": [(buf, "pasport.jpg")]},
                content_type="multipart/form-data")
    card = client.get(f"/schedule/{cid}/card").get_data(as_text=True)
    aid = c.execute("SELECT id FROM attachment WHERE owner_id=?", (cid,)).fetchone()[0]
    assert "Карта Тест" in card and f"/attachments/{aid}/thumb" in card
    t = client.get(f"/attachments/{aid}/thumb")
    assert t.status_code == 200 and t.mimetype == "image/jpeg"
    assert max(Image.open(io.BytesIO(t.data)).size) <= 480
    assert t.headers["Cache-Control"] == "no-store"              # a passport preview is never cached


def test_uploaded_html_is_downloaded_not_opened(client, app):
    import io
    from docautomate.db import connect
    from pathlib import Path
    c = connect(Path(app.config["DATABASE"]))
    cid = c.execute("INSERT INTO candidate (name_cyr, name_lat) VALUES ('Файл Тест', 'File Test')").lastrowid
    c.commit()
    client.post(f"/attachments/worker/{cid}/documents", data={"files": [(io.BytesIO(b"<script>x</script>"), "x.html")]},
                content_type="multipart/form-data")
    aid = c.execute("SELECT id FROM attachment WHERE owner_id=?", (cid,)).fetchone()[0]
    r = client.get(f"/attachments/{aid}")
    assert r.headers["Content-Disposition"].startswith("attachment") and r.headers["X-Content-Type-Options"] == "nosniff"


def test_exports_keep_text_as_text_and_every_chosen_employer(client, app):
    import io
    import zipfile
    from docautomate.db import connect
    from pathlib import Path
    c = connect(Path(app.config["DATABASE"]))
    a = c.execute("INSERT INTO employer (name) VALUES ('Експорт А')").lastrowid
    b = c.execute("INSERT INTO employer (name) VALUES ('Експорт Б')").lastrowid
    c.execute("INSERT INTO candidate (name_cyr, name_lat, contact, employer_id) VALUES"
              " ('=1+1', '{=SUM(A1)}', '<img src=\"http://127.0.0.1:9/x.png\"/>', ?)", (a,))
    c.commit()
    book = zipfile.ZipFile(io.BytesIO(client.get("/schedule.xlsx").data))
    sheet = book.read("xl/worksheets/sheet1.xml").decode()
    assert "<f>" not in sheet                                     # no cell became a formula
    assert "=1+1" in book.read("xl/sharedStrings.xml").decode()
    r = client.get("/schedule.pdf")                               # markup in a field is printed, not run
    assert r.status_code == 200 and r.data.startswith(b"%PDF")
    html = client.get(f"/schedule?employer={a}&employer={b}").get_data(as_text=True)
    for name in ("schedule.xlsx", "schedule.pdf"):
        assert f"/{name}?employer={a}&amp;employer={b}" in html


def test_filters_keep_the_chosen_grouping(client):
    """Bug found in the UI-text audit: „Покажи“ in Филтри reset „Без групиране“ back to grouping by status."""
    html = client.get("/schedule?group=none").data.decode()
    form = html[html.index('aria-label="Филтри"'):]
    form = form[:form.index("</form>")]
    assert 'name="group" value="none"' in form


# ---------------------------------------------------------------- clock from the date columns (client, 29.11.2026)
def _w(status, **dates):
    row = {"status": status, "visa_type": "3 години", "status_changed_at": "2026-11-29 01:29:09",
           "created_at": "2026-11-29 01:29:09", "residence_until": None, "filed_date": None,
           "permit_date": None, "visa_interview_date": None}
    row.update(dates)
    return row


def test_imported_worker_counts_from_the_filing_date_not_from_the_import():
    # the client's example: „Подаден Миграция“, filed on 25.06.2026, imported on 29.11.2026 -> red
    info = sched.addition_info(_w("Подаден Миграция", filed_date="2026-06-25"), date(2026, 11, 29))
    assert info["days_in_status"] == 157 and info["delay"] == "red"
    assert info["status_start"] == date(2026, 6, 25) and info["clock"] == "filed_date"


def test_permit_and_interview_count_from_their_own_date():
    today = date(2026, 11, 29)
    # permit received on 20.10.2026: 40 days, the table says red after 21
    assert sched.addition_info(_w("Получено разрешение", permit_date="2026-10-20"), today)["delay"] == "red"
    assert sched.addition_info(_w("Получено разрешение", permit_date="2026-11-12"), today)["delay"] == "orange"
    info = sched.addition_info(_w("Преминал интервю", visa_interview_date="2026-09-15"), today)
    assert info["days_in_status"] == 75 and info["delay"] == "orange"


def test_second_filing_has_no_date_column_and_counts_from_the_status_change():
    today = date(2026, 11, 29)
    # 3 години: the filing date belongs to Миграция; „Подаден АЗ“ counts from the change in the program
    info = sched.addition_info(_w("Подаден АЗ", filed_date="2026-06-25"), today)
    assert info["days_in_status"] == 0 and info["clock"] == ""
    # 3 месеца has no Миграция: АЗ is the first filing, so the filing date is its date
    info = sched.addition_info(_w("Подаден АЗ", visa_type="3 месеца", filed_date="2026-11-01"), today)
    assert info["days_in_status"] == 28 and info["delay"] == "red" and info["clock"] == "filed_date"


def test_empty_or_future_date_and_other_statuses_use_the_status_change():
    today = date(2026, 11, 29)
    assert sched.addition_info(_w("Подаден Миграция"), today)["days_in_status"] == 0
    assert sched.addition_info(_w("Получено разрешение", permit_date="2026-12-05"), today)["days_in_status"] == 0
    # „Готови документи“ is not a date status: a filing date already typed in changes nothing
    assert sched.addition_info(_w("Готови документи", filed_date="2026-06-25"), today)["days_in_status"] == 0


def test_no_movement_warning_still_counts_from_the_change_in_the_program():
    from docautomate import pipeline
    w = _w("Подаден Миграция", filed_date="2026-06-25", status_changed_at="2026-11-28 10:00:00")
    assert pipeline.stalled_days(w, date(2026, 11, 29)) is None          # moved yesterday
    assert sched.addition_info(w, date(2026, 11, 29))["delay"] == "red"  # but waiting since June


def test_typing_the_filing_date_in_the_grid_recolours_the_row(client, app):
    *_, cid, case_id = _setup_case(client, app)
    client.post(f"/schedule/{cid}", json={"status": "Подаден Миграция"})
    old = (date.today() - timedelta(days=70)).strftime("%d.%m.%Y")
    r = client.post(f"/schedule/{cid}", json={"filed_date": old})
    assert r.json["ok"] and r.json["days_in_status"] == 70 and r.json["delay"] == "red"


# ---------------------------------------------------------------- client, 29.11.2026: columns, hiding, interview documents
def test_grid_columns_follow_the_clients_order(client, app):
    import re
    c = _db(app)
    c.execute("INSERT INTO candidate (name_cyr, name_lat) VALUES ('Ред Тест', 'Red Test')")
    c.commit()
    html = client.get("/schedule?group=none").get_data(as_text=True)
    heads = re.findall(r'<th data-col="([^"]+)"', html)
    assert heads == ["ref"] + [k for k, *_ in sched.GRID_COLUMNS]
    assert heads[1:11] == ["name_cyr", "employer", "citizenship", "position", "status", "visa_type", "contact",
                           "days", "delay", "res"]
    for gone in ("att_appform", "ai_summary", "ai_title", "ai_structure", "Формуляр", "Резюме"):
        assert gone not in html
    # every column can be hidden from its header, except Име (and №, which is not in the list)
    assert html.count('class="col-hide"') == len(sched.GRID_COLUMNS) - 1
    assert 'id="col-all"' in html and 'id="col-hidden-n"' in html and html.count("data-export=") == 2


def _shared_strings(data):
    import io
    import re
    import zipfile
    xml = zipfile.ZipFile(io.BytesIO(data)).read("xl/sharedStrings.xml").decode()
    return re.findall(r"<t[^>]*>([^<]*)</t>", xml)


def test_exports_follow_the_grid_order_and_leave_hidden_columns_out(client, app):
    c = _db(app)
    c.execute("INSERT INTO candidate (name_cyr, name_lat, status, filed_date) VALUES"
              " ('Износ Тест', 'Iznos Test', 'Подаден Миграция', '2026-01-05')")
    c.commit()
    labels = ["№"] + [label for _, label, *_ in sched.GRID_COLUMNS]
    strings = _shared_strings(client.get("/schedule.xlsx").data)
    assert strings[:len(labels)] == labels                     # headers are written first, in the grid order
    assert "червено" in strings                                # the computed delay is exported too
    strings = _shared_strings(client.get("/schedule.xlsx?hide=employer&hide=att_nap&hide=name_cyr").data)
    assert "Фирма" not in strings and "НАП" not in strings and strings[:2] == ["№", "Име"]   # Име always stays
    r = client.get("/schedule.pdf?hide=employer")
    assert r.status_code == 200 and r.data.startswith(b"%PDF")
    assert client.get("/schedule.pdf").status_code == 200      # all 32 columns fit the page


def _fake_pdf(monkeypatch):
    from docautomate import render

    def fake(files, folder):
        out = {}
        for f in files:
            p = folder / (f.stem + ".pdf")
            p.write_bytes(b"%PDF-1.4 fake")
            out[f] = p
        return out
    monkeypatch.setattr(render, "to_pdf", fake)


def _names(c, cid, category):
    return [r[0] for r in c.execute("SELECT original_name FROM attachment WHERE owner_type='worker' AND owner_id=?"
                                    " AND category=? ORDER BY id", (cid, category))]


def test_interview_documents_have_their_own_button_and_land_in_the_interview_column(client, app, monkeypatch):
    _fake_pdf(monkeypatch)
    *_, cid, case_id = _setup_case(client, app)               # an Uzbek worker
    client.post(f"/schedule/{cid}", json={"visa_type": "3 години"})
    c = _db(app)
    page = client.get(f"/candidates/{cid}").get_data(as_text=True)
    assert "Генерирай документи интервю за виза (2)" in page   # Декларация за жилище + the UZB visa form D (04.12.2026)
    # back to the same view of the График
    r = client.post(f"/candidates/{cid}/interview-docs", data={"next": "/schedule?group=none"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/schedule?group=none")
    first = sorted(n.split(" - ")[0] for n in _names(c, cid, "visa_interview"))
    assert first == ["Декларация за жилище", "Заявление за виза D (RU)"]
    grid = client.get("/schedule?group=none").get_data(as_text=True)
    assert "Декларация за жилище - Тестова Анна.pdf" in grid    # shown in the „Интервю виза“ column
    # an Indian worker also gets the Invitation Letter
    ind = c.execute("SELECT id FROM country WHERE iso3='IND'").fetchone()[0]
    c.execute("UPDATE candidate SET citizenship_id=? WHERE id=?", (ind, cid))
    c.commit()
    r = client.post(f"/candidates/{cid}/interview-docs", data={"next": "https://example.com/x"})
    assert r.headers["Location"].endswith(f"/candidates/{cid}#attachments")    # never sent to another site
    assert sorted(n.split(" - ")[0] for n in _names(c, cid, "visa_interview")[len(first):]) == [
        "Invitation Letter", "Декларация за жилище"]                     # the Uzbek visa form is not for India
    # the main set no longer makes them
    client.post(f"/candidates/{cid}/generate")
    gen = c.execute("SELECT max(id) FROM generation").fetchone()[0]
    made = {r[0] for r in c.execute("SELECT template_name FROM generated_file WHERE generation_id=?", (gen,))}
    assert made and "Декларация за жилище" not in made and "Invitation Letter" not in made
    assert "Заявление за виза D (RU)" not in made


def test_extension_has_no_interview_and_keeps_the_housing_declaration_in_its_set(client, app, monkeypatch):
    _fake_pdf(monkeypatch)
    *_, cid, case_id = _setup_case(client, app)
    client.post(f"/schedule/{cid}", json={"visa_type": "Удължаване"})
    c = _db(app)
    page = client.get(f"/candidates/{cid}").get_data(as_text=True)
    assert "Генерирай документи интервю за виза" not in page
    client.post(f"/candidates/{cid}/interview-docs")
    assert _names(c, cid, "visa_interview") == []
    client.post(f"/candidates/{cid}/generate")
    gen = c.execute("SELECT max(id) FROM generation").fetchone()[0]
    made = {r[0] for r in c.execute("SELECT template_name FROM generated_file WHERE generation_id=?", (gen,))}
    assert "Декларация за жилище" in made


def test_the_interview_mark_is_set_in_blanki(client, app):
    c = _db(app)
    t = c.execute("SELECT * FROM doc_template WHERE master_key='deklaracia-zhilishte.docx'").fetchone()
    assert t["for_interview"] == 1
    assert c.execute("SELECT for_interview FROM doc_template WHERE master_key='obosnovka.docx'").fetchone()[0] == 0
    html = client.get("/templates").get_data(as_text=True)
    assert 'name="for_interview"' in html
    links = [str(r[0]) for r in c.execute("SELECT case_type_id FROM case_type_template WHERE template_id=?", (t["id"],))]
    client.post(f"/templates/{t['id']}/settings", data={"name": t["name"], "is_active": "1", "sort_order": "100",
                                                       "case_types": links})
    assert c.execute("SELECT for_interview FROM doc_template WHERE id=?", (t["id"],)).fetchone()[0] == 0


def test_list_pages_follow_the_clients_column_order(client, app):
    import re
    eid, pid, cid, case_id = _setup_case(client, app)
    heads = lambda html: re.findall(r"<th[^>]*>([^<]+)</th>", html)   # noqa: E731
    w = heads(client.get("/candidates").get_data(as_text=True))
    assert w == ["№", "Име на кирилица", "Работодател", "Статус", "Страна на произход", "Длъжност", "Тип виза",
                 "Контакт", "Име на латиница", "Дата на раждане", "Паспорт №"]
    e = heads(client.get("/employers").get_data(as_text=True))
    assert e == ["№", "Име", "Брой работници", "МОЛ", "Телефон", "Имейл", "ЕИК", "Седалище", "Адреси"]


def test_employer_filter_has_its_own_button_in_the_grid_bar(client, app):
    c = _db(app)
    a = c.execute("INSERT INTO employer (name) VALUES ('Бутон А')").lastrowid
    b = c.execute("INSERT INTO employer (name) VALUES ('Бутон Б')").lastrowid
    c.execute("INSERT INTO candidate (name_cyr, name_lat, employer_id) VALUES ('При А', 'Pri A', ?)", (a,))
    c.execute("INSERT INTO candidate (name_cyr, name_lat, employer_id) VALUES ('При Б', 'Pri B', ?)", (b,))
    c.commit()
    html = client.get(f"/schedule?employer={a}&visa=3+години&group=none").get_data(as_text=True)
    pop = html[html.index('id="emp-pop"'):html.index("</details>", html.index('id="emp-pop"'))]
    assert "Работодатели: 1" in pop and f'value="{a}" data-help="f-employer-pick"' in pop
    assert 'name="visa" value="3 години"' in pop                          # the other filters stay
    import re
    link = re.search(r'href="([^"]+)" data-help="f-employer-all"', pop).group(1)
    assert "employer=" not in link and "visa=" in link                     # „Всички работодатели“ keeps the rest
    filt = html[html.index('data-help="filters"'):]
    assert f'<input type="hidden" name="employer" value="{a}">' in filt[:filt.index("</form>")]   # Филтри keeps it
    assert 'class="multi-pick"' not in html                                 # one place for the employers
    rows = client.get(f"/schedule?employer={a}&group=none").get_data(as_text=True)
    assert "При А" in rows and "При Б" not in rows


def test_inline_status_response_carries_values_for_regroup_and_revert(client, app):
    *_, cid, _case_id = _setup_case(client, app)
    ok = client.post(f"/schedule/{cid}", json={"status": "Готови документи"})
    assert ok.status_code == 200 and ok.json["ok"] is True
    assert ok.json["status"] == "Готови документи" and ok.json["values"]["status"] == "Готови документи"
    bad = client.post(f"/schedule/{cid}", json={"status": "Несъществуващ статус"})
    assert bad.status_code == 422 and bad.json["ok"] is False
    assert bad.json["status"] == "Готови документи" and bad.json["values"]["status"] == "Готови документи"


def test_mobile_viewport_and_responsive_rules_present(client, app):
    c = _db(app)
    c.execute("INSERT INTO candidate (ref_no, name_cyr, name_lat, status) VALUES (1, 'Моб Тест', 'Mob Test', 'Нов')")
    c.commit()
    html = client.get("/").get_data(as_text=True)
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in html
    assert 'class="top has-nav"' in html and 'id="nav-toggle"' in html and 'id="main-nav"' in html
    sched_html = client.get("/schedule").get_data(as_text=True)
    assert 'class="mobile-scroll-hint' in sched_html and 'class="grp-head-in"' in sched_html
    css = client.get("/static/style.css").get_data(as_text=True)
    assert "@media (max-width: 768px)" in css
    assert "min-height: 44px" in css and "-webkit-overflow-scrolling: touch" in css
    assert ".nav-toggle { display: none; }" in css and "header.top.has-nav:not(.nav-open)" in css


def test_excel_and_pdf_exports_preserve_grouped_and_explicit_person_order(client, app):
    import io
    import re
    import xml.etree.ElementTree as ET
    import zipfile

    c = _db(app)
    # Create workers in ref_no order 1001, 1002, 1003 with statuses that group as: 1002 (Нов), 1003 (Подаден Миграция), 1001 (Работещ)
    id1 = c.execute("INSERT INTO candidate (ref_no, name_cyr, name_lat, status) VALUES (1001, 'Първи Работещ', 'First', 'Работещ')").lastrowid
    id2 = c.execute("INSERT INTO candidate (ref_no, name_cyr, name_lat, status) VALUES (1002, 'Втори Нов', 'Second', 'Нов')").lastrowid
    id3 = c.execute("INSERT INTO candidate (ref_no, name_cyr, name_lat, status) VALUES (1003, 'Трети Подаден', 'Third', 'Подаден Миграция')").lastrowid
    c.commit()

    def xlsx_names(resp_bytes):
        zf = zipfile.ZipFile(io.BytesIO(resp_bytes))
        ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
        ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        strings = ["".join(t.text or "" for t in si.findall(".//s:t", ns)) for si in ss_root.findall("s:si", ns)]
        sheet_root = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        rows = []
        for row in sheet_root.findall(".//s:sheetData/s:row", ns)[1:]:
            cells = row.findall("s:c", ns)
            # col B (index 1) is „Име“
            c1 = cells[1]
            val = strings[int(c1.find("s:v", ns).text)] if c1.attrib.get("t") == "s" else ""
            rows.append(val)
        return rows

    # Default grouped order (group=status) is preserved in Excel
    names_grouped = xlsx_names(client.get("/schedule.xlsx").data)
    assert names_grouped == ["Втори Нов", "Трети Подаден", "Първи Работещ"]

    # Explicit ?ids= sequence (matching live grid DOM order) is preserved in both Excel and PDF
    names_explicit = xlsx_names(client.get(f"/schedule.xlsx?ids={id3},{id1}").data)
    assert names_explicit == ["Трети Подаден", "Първи Работещ"]

    pdf_resp = client.get(f"/schedule.pdf?ids={id3},{id1}")
    assert pdf_resp.status_code == 200 and pdf_resp.data.startswith(b"%PDF")
    # Flat group=none preserves ref_no ascending order
    names_flat = xlsx_names(client.get("/schedule.xlsx?group=none").data)
    assert names_flat == ["Първи Работещ", "Втори Нов", "Трети Подаден"]


# ---------------------------------------------------------------- light grid (04.12.2026): Safari typed 0.6–1.4 s late
GRID_STATUSES = ("Нов", "Подаден Миграция", "Готови документи", "Получено разрешение")


def _seed_grid(app, n):
    """n workers for the grid tests: statuses, visa types, dates, contacts, an active and an inactive Отговорник
    (the inactive one still assigned to „Работник 03“), „Работник 05“ with an old status that is not in the
    list and „Работник 04“ with a contact on two lines (Airtable keeps line breaks). Returns the ids the tests
    need."""
    from werkzeug.security import generate_password_hash
    c = _db(app)
    pw = generate_password_hash("parola-123")
    maria = c.execute("INSERT INTO app_user (username, full_name, password_hash, is_active)"
                      " VALUES ('maria', 'Мария Активна', ?, 1)", (pw,)).lastrowid
    petar = c.execute("INSERT INTO app_user (username, full_name, password_hash, is_active)"
                      " VALUES ('petar', 'Петър Неактивен', ?, 0)", (pw,)).lastrowid
    emp = c.execute("INSERT INTO employer (name) VALUES ('Сийд ООД')").lastrowid
    for i in range(1, n + 1):
        c.execute("INSERT INTO candidate (ref_no, name_cyr, name_lat, status, visa_type, contact, filed_date,"
                  " employer_id, assigned_user_id) VALUES (?,?,?,?,?,?,?,?,?)",
                  (i, f"Работник {i:02d}", f"Worker {i:02d}", "Стар статус" if i == 5 else GRID_STATUSES[i % 4],
                   ("3 години", "3 месеца", "")[i % 3],
                   "Посредник Иван\n+359 888 000 111" if i == 4 else (f"Контакт {i:02d}" if i % 2 else ""),
                   f"2026-10-{i % 28 + 1:02d}" if i % 3 == 0 else None, emp,
                   petar if i == 3 else (maria if i % 2 == 0 else None)))
    c.commit()
    return {"maria": maria, "petar": petar, "odd": "Работник 05"}


class _GridTags:
    """Counts the tags inside <table class="agrid">."""

    def __init__(self, html):
        from html.parser import HTMLParser
        self.inside, self.counts = 0, {}
        outer = self

        class P(HTMLParser):
            def handle_starttag(self, tag, attrs):
                if tag == "table":
                    if outer.inside or "agrid" in (dict(attrs).get("class") or ""):
                        outer.inside += 1
                elif outer.inside:
                    outer.counts[tag] = outer.counts.get(tag, 0) + 1

            def handle_endtag(self, tag):
                if tag == "table" and outer.inside:
                    outer.inside -= 1
        P().feed(html)


def test_grid_table_holds_no_form_controls(client, app):
    """The live Справки (358 workers) had 4,701 <input>, 1,079 <select> (8,273 <option>) and a <form> per row in
    one table, and Safari showed each typed character 0.6–1.4 s late. The cells are plain text now and one shared
    editor opens over the clicked cell: the table holds no form controls, whatever the number of workers."""
    _seed_grid(app, 60)
    for url in ("/schedule", "/schedule?group=none"):
        html = client.get(url).get_data(as_text=True)
        tags = _GridTags(html).counts
        assert tags.get("tr", 0) >= 60 and html.count('<tr data-id="') == 60, url
        assert {t: tags.get(t, 0) for t in ("input", "select", "textarea", "form", "option")} == \
            {"input": 0, "select": 0, "textarea": 0, "form": 0, "option": 0}, url
        # the option lists are on the page once, not once per row: only the filters and the shared editor
        assert html.count("<option") < 60, url
        # the cells still carry what the readers need: field, kind, raw value, help and hover text
        assert 'data-field="status" data-kind="status" data-value="Получено разрешение"' in html
        assert 'data-field="filed_date" data-kind="date" data-value="04.10.2026"' in html
        assert 'data-help="g-status"' in html and 'data-help="s:filed_date"' in html
        # the „Генерирай“ of „Интервю виза“ is a button per row driving ONE form outside the table
        assert html.count('id="interview-form"') == 1 and html.count("data-cid=") == 60


def test_a_cell_taller_than_the_page_still_gives_the_pdf(client, app):
    """Found on the live data copy (battery release check, 14.12.2026): /schedule.pdf answered 500 with reportlab's
    LayoutError, because one worker's text cell was taller than a whole A3 page and a table row could not be split.
    A long cell now continues on the next page instead of breaking the export."""
    c = _db(app)
    c.execute("INSERT INTO candidate (name_cyr, name_lat, contact) VALUES ('Дълъг Текст', 'Long Text', ?)",
              ("\n".join(f"ред {i} – бележка за контакт" for i in range(400)),))
    c.commit()
    r = client.get("/schedule.pdf")
    assert r.status_code == 200 and r.data.startswith(b"%PDF")
