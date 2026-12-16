import io
import re
from pathlib import Path

import docx

from conftest import needs_pdf
from docautomate.db import connect

import json

_MANIFEST = json.loads((Path(__file__).resolve().parent.parent / "masters" / "manifest.json").read_text("utf-8"))
N_MASTERS = len(_MANIFEST)
N_LINKS = sum(len(m["case_types"]) for m in _MANIFEST)
# the test case is a 3-year case for an Uzbek worker: every 3-year master except the English contract,
# the Invitation Letter (India and Nepal only) and the visa-interview documents (their own button)
N_3Y_UZB = sum(1 for m in _MANIFEST if "Единно разрешение – 3 години (чл. 24и)" in m["case_types"]
               and "UZB" not in m.get("exclude_countries", "") and m.get("countries", "UZB").count("UZB")
               and not m.get("for_interview"))


def _id_from(resp):
    return int(re.search(r"/(\d+)(?:/edit)?$", resp.headers["Location"]).group(1))


def _employer(name, **extra):
    """The six fields the задание makes required for an employer."""
    return {"name": name, "eik": "200000098", "address": "гр. София", "rep_name": "Иван Иванов Иванов",
            "phone": "+359111", "email": "x@example.bg", **extra}


def _setup_case(client, app):
    r = client.post("/employers/new", data={
        "name": "ТЕСТ ЕООД", "eik": "200 000 002", "address": "гр. София, ул. Тестова 1",
        "rep_name": "Мария Иванова Петрова", "rep_role": "управител", "rep_gender": "F", "rep_egn": "7501010010",
        "phone": "+359000", "email": "test@example.bg"})
    assert r.status_code == 302
    eid = _id_from(r)
    r = client.post(f"/employers/{eid}/positions/new", data={
        "title": "Общ работник", "nkpd": "96220001", "occupation_class": "неквалифицирани работници",
        "workplace": "гр. София, склад 3", "reporting_line": "Управителя",
        "obosnovka": "Първи абзац на обосновката.\nВтори абзац.", "dh_purpose": "Цел на длъжността.",
        "dh_duties": "Пренася товари\nПочиства", "dh_responsibilities": "Отговаря за реда",
        "dh_rights": "Да получава заплата", "dh_requirements": "физическа издръжливост",
        "dh_conditions": "Работа на открито."})
    assert r.status_code == 302
    pid = _id_from(r)
    conn = connect(Path(app.config["DATABASE"]))
    uzb = conn.execute("SELECT id FROM country WHERE iso3='UZB'").fetchone()[0]
    ctype = conn.execute("SELECT id FROM case_type WHERE legal_ground='24и' AND is_extension=0").fetchone()[0]
    conn.close()
    r = client.post("/candidates/new", data={
        "name_cyr": "Тестова Анна", "name_lat": "Testova Anna", "gender": "F", "birth_date": "05.06.1990",
        "birth_place": "Tashkent", "citizenship_id": str(uzb), "birth_country_id": str(uzb),
        "passport_no": "XX1234567", "passport_issue_date": "01.02.2020", "passport_expiry": "31.01.2030",
        "employer_id": str(eid), "position_id": str(pid)})
    assert r.status_code == 302, r.data.decode()[:500]
    cid = _id_from(r)
    r = client.post("/cases/new", data={
        "candidate_id": cid, "employer_id": eid, "position_id": pid, "case_type_id": ctype,
        "contract_months": "36", "probation_months": "6", "salary": "1100", "currency": "евро", "pay_day": "30",
        "leave_days": "20", "extra_leave_days": "0", "notice_months": "3", "doc_city": "София",
        "doc_date": "01.12.2026", "notification_email": "notify@example.bg"})
    assert r.status_code == 302, r.data.decode()[:500]
    return eid, pid, cid, _id_from(r)


def test_pages_render(client, app):
    _setup_case(client, app)
    for url in ("/", "/candidates", "/employers", "/cases", "/templates", "/placeholders", "/case-types",
                "/countries", "/import", "/candidates/new", "/employers/new", "/cases/new", "/cases/1",
                "/cases/1/edit", "/candidates/1", "/employers/1", "/positions/1", "/cases/new?copy=1"):
        r = client.get(url)
        assert r.status_code == 200, url
        assert "Docautomate" in r.data.decode()


def test_invalid_input_shows_errors_and_keeps_values(client):
    r = client.post("/candidates/new", data={"name_cyr": "", "birth_date": "32.13.1990", "name_lat": "Keep Me"})
    html = r.data.decode()
    assert r.status_code == 200
    assert "задължително поле" in html and "Невалидна дата" in html and "Keep Me" in html


def test_case_position_must_belong_to_employer(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    r = client.post("/employers/new", data=_employer("ДРУГА ООД"))
    other = _id_from(r)
    conn = connect(Path(app.config["DATABASE"]))
    ctype = conn.execute("SELECT id FROM case_type LIMIT 1").fetchone()[0]
    conn.close()
    r = client.post("/cases/new", data={"candidate_id": cid, "employer_id": other, "position_id": pid,
                                        "case_type_id": ctype})
    assert r.status_code == 200 and "не е на избрания работодател" in r.data.decode()


def test_duplicate_employer_is_friendly(client):
    client.post("/employers/new", data=_employer("ЕДНО ООД"))
    r = client.post("/employers/new", data=_employer("ЕДНО ООД"), follow_redirects=True)
    assert "Вече има работодател с това име" in r.data.decode()


def test_case_page_lists_missing_fields(client, app):
    *_, case_id = _setup_case(client, app)
    html = client.get(f"/cases/{case_id}").data.decode()
    assert "ЛНЧ" in html  # used by Заявление and still empty
    assert "Заявление (Приложение № 3а)" in html and "Длъжностна характеристика" in html


@needs_pdf
def test_generate_pdfs_and_keep_history(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    r = client.post(f"/cases/{case_id}/generate", follow_redirects=True)
    html = r.data.decode()
    assert "Документите са генерирани." in html, html[:2000]
    conn = connect(Path(app.config["DATABASE"]))
    files = conn.execute("SELECT * FROM generated_file").fetchall()
    assert len(files) == N_3Y_UZB and all(f["pdf_name"] and not f["error"] for f in files)
    gen = conn.execute("SELECT * FROM generation").fetchone()
    folder = Path(app.config["DATA_DIR"]) / "generated" / gen["folder"]
    for f in files:
        assert (folder / f["pdf_name"]).read_bytes()[:4] == b"%PDF"
    td = next(f for f in files if "Трудов" in f["template_name"])
    text = "\n".join(c.text for t in docx.Document(str(folder / td["docx_name"])).tables
                     for row in t.rows for cell in row.cells for c in cell.paragraphs)
    assert "гражданка на Република Узбекистан, родена на 05.06.1990" in text
    assert "гражданка Республики Узбекистан, родилась 05.06.1990" in text
    assert "Мария Иванова Петрова в качеството ѝ на управител" in text
    assert "ТЕСТ ЕООД" in text and "200000002" in text  # spaces stripped from ЕИК

    # download routes
    assert client.get(f"/generated/{gen['id']}/{td['pdf_name']}").data[:4] == b"%PDF"
    z = client.get(f"/generated/{gen['id']}.zip")
    assert z.status_code == 200 and z.data[:2] == b"PK"
    assert client.get(f"/generated/{gen['id']}/../../docautomate.db").status_code == 404

    # edit + regenerate: the first set stays untouched
    first_pdf = (folder / td["pdf_name"]).read_bytes()
    client.post(f"/cases/{case_id}/edit", data={"candidate_id": cid, "employer_id": eid, "position_id": pid,
                                                 "case_type_id": conn.execute('SELECT case_type_id FROM "case"').fetchone()[0],
                                                 "salary": "1500", "contract_months": "36"})
    client.post(f"/cases/{case_id}/generate")
    gens = conn.execute("SELECT * FROM generation ORDER BY id").fetchall()
    assert len(gens) == 2 and gens[0]["folder"] != gens[1]["folder"]
    assert (folder / td["pdf_name"]).read_bytes() == first_pdf
    assert '"case.salary": "1500.00"' in gens[1]["snapshot"]
    # a case with generated documents cannot be deleted
    r = client.post(f"/cases/{case_id}/delete", follow_redirects=True)
    assert "не се изтрива" in r.data.decode()
    conn.close()


def test_copy_case_creates_new_case(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    html = client.get(f"/cases/new?copy={case_id}").data.decode()
    assert 'value="1100"' in html
    conn = connect(Path(app.config["DATABASE"]))
    ctype = conn.execute('SELECT case_type_id FROM "case"').fetchone()[0]
    r = client.post(f"/cases/new?copy={case_id}", data={"candidate_id": cid, "employer_id": eid,
                                                        "position_id": pid, "case_type_id": ctype, "salary": "1100"})
    new_id = _id_from(r)
    assert new_id != case_id
    assert conn.execute('SELECT copied_from_id FROM "case" WHERE id=?', (new_id,)).fetchone()[0] == case_id
    conn.close()


def test_template_upload_validates(client, tmp_path):
    bad = docx.Document()
    bad.add_paragraph("{{ candidate.wrong_name }}")
    buf = io.BytesIO()
    bad.save(buf)
    r = client.post("/templates/upload", data={"file": (io.BytesIO(buf.getvalue()), "bad.docx"), "name": "Лоша"},
                    content_type="multipart/form-data")
    assert r.status_code == 422 and "candidate.wrong_name" in r.data.decode()

    good = docx.Document()
    good.add_paragraph("Нова бланка за {{ candidate.name_cyr }}")
    buf = io.BytesIO()
    good.save(buf)
    r = client.post("/templates/upload", data={"file": (io.BytesIO(buf.getvalue()), "good.docx"), "name": "Добра",
                                               "case_types": ["1"]},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "Бланката е качена" in r.data.decode() and "Добра" in r.data.decode()

    r = client.post("/templates/upload", data={"file": (io.BytesIO(b"x"), "old.doc")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "трябва да е .docx" in r.data.decode()


def test_mrz_endpoint_with_pasted_text(client):
    text = ("P<UZBIVANOV<<PETR<<<<<<<<<<<<<<<<<<<<<<<<<<<\n")
    from test_mrz import make_mrz
    r = client.post("/mrz", data={"mrz_text": make_mrz(surname="IVANOV", given="PETR")})
    j = r.get_json()
    assert r.status_code == 200 and j["valid"]
    assert j["fields"]["name_lat"] == "Ivanov Petr"
    assert j["fields"]["birth_date"] == "01.01.1985"
    assert j["fields"]["passport_issued_by"] == "Република Узбекистан"
    assert j["fields"]["citizenship_id"]
    assert text  # keep linter quiet


def test_csv_import_page(client, tmp_path):
    from test_importer import _csv
    p = _csv(tmp_path)
    r = client.post("/import", data={"file": (open(p, "rb"), "c.csv")}, content_type="multipart/form-data")
    html = r.data.decode()
    assert "3 нови" in html and "Марс" in html


def test_masters_installed_once(app, tmp_path):
    from docautomate.app import create_app
    create_app(data_dir=Path(app.config["DATA_DIR"]), testing=True)  # second start
    conn = connect(Path(app.config["DATABASE"]))
    assert conn.execute("SELECT count(*) FROM doc_template").fetchone()[0] == N_MASTERS
    # the SC links stay exactly as before; this Стаф Консултинг database holds no Стаф Мениджмънт types
    # (test_instance_case_types checks that the Стаф Мениджмънт database gets the same master set)
    sc_n = conn.execute("SELECT count(*) FROM case_type_template l JOIN case_type ct ON ct.id=l.case_type_id"
                        " WHERE ct.pipeline_family='sc'").fetchone()[0]
    sm_n = conn.execute("SELECT count(*) FROM case_type_template l JOIN case_type ct ON ct.id=l.case_type_id"
                        " WHERE ct.pipeline_family='sm'").fetchone()[0]
    assert sc_n == N_LINKS
    assert sm_n == 0
    conn.close()


def test_every_button_and_nav_link_has_a_description(client, app):
    """Each button, button-styled link and menu item carries a title (tooltip) saying what it does."""
    _setup_case(client, app)
    client.post("/cases/1/generate")
    pages = ("/", "/candidates", "/employers", "/cases", "/templates", "/placeholders", "/case-types", "/countries",
             "/import", "/candidates/new", "/candidates/1", "/employers/1", "/positions/1", "/employers/1/positions/new", "/schedule", "/schedule?group=status", "/board", "/reports", "/reports?employer_report=1", "/settings/mail", "/users", "/history", "/?view=month",
             "/cases/new", "/cases/1", "/cases/1/edit", "/cases/new?copy=1")
    tag = re.compile(r"<(button|a)\b([^>]*)>", re.S)
    for url in pages:
        html = client.get(url).data.decode()
        header = html[html.index('<header'):html.index('</header>')]
        for kind, attrs in tag.findall(header):
            assert "title=" in attrs, f"{url}: menu <{kind}{attrs[:120]}> has no title"
        for kind, attrs in tag.findall(html[html.index('</header>'):]):
            if kind == "button" or 'class="btn' in attrs:
                assert "title=" in attrs, f"{url}: <{kind}{attrs[:120]}> has no title"


def test_replaced_master_is_not_reinstalled(client, app):
    from docautomate.app import create_app
    good = docx.Document()
    good.add_paragraph("Заменена обосновка за {{ candidate.name_cyr }}")
    buf = io.BytesIO()
    good.save(buf)
    conn = connect(Path(app.config["DATABASE"]))
    tid = conn.execute("SELECT id FROM doc_template WHERE master_key='obosnovka.docx'").fetchone()[0]
    client.post("/templates/upload", data={"file": (io.BytesIO(buf.getvalue()), "o.docx"), "replace_id": str(tid)},
                content_type="multipart/form-data")
    create_app(data_dir=Path(app.config["DATA_DIR"]), testing=True)  # restart
    assert conn.execute("SELECT count(*) FROM doc_template").fetchone()[0] == N_MASTERS
    conn.close()


def test_old_database_with_renamed_replaced_master_gets_no_duplicate(client, app):
    from docautomate.app import create_app
    conn = connect(Path(app.config["DATABASE"]))
    # simulate a database from before master_key: one master replaced (new file) and renamed
    conn.execute("UPDATE doc_template SET filename='20260101-x-mine.docx', name='Моята обосновка'"
                 " WHERE master_key='obosnovka.docx'")
    conn.execute("UPDATE doc_template SET master_key=NULL")
    conn.commit()
    create_app(data_dir=Path(app.config["DATA_DIR"]), testing=True)  # restart = migration + install
    assert conn.execute("SELECT count(*) FROM doc_template").fetchone()[0] == N_MASTERS
    assert conn.execute("SELECT count(*) FROM doc_template WHERE master_key IS NOT NULL").fetchone()[0] \
        == N_MASTERS - 1
    create_app(data_dir=Path(app.config["DATA_DIR"]), testing=True)  # stays stable on later starts
    assert conn.execute("SELECT count(*) FROM doc_template").fetchone()[0] == N_MASTERS
    conn.close()


def test_same_template_names_do_not_overwrite_and_partial_pdf_kept(client, app, monkeypatch):
    from docautomate import render
    eid, pid, cid, case_id = _setup_case(client, app)
    conn = connect(Path(app.config["DATABASE"]))
    conn.execute("UPDATE doc_template SET name='Едно и също'")
    conn.commit()

    def fake_pdf(files, outdir):  # only the first file converts
        p = outdir / (files[0].stem + ".pdf")
        p.write_bytes(b"%PDF-1.4 fake")
        return {files[0]: p}
    monkeypatch.setattr(render, "to_pdf", fake_pdf)
    client.post(f"/cases/{case_id}/generate")
    rows = conn.execute("SELECT docx_name, pdf_name FROM generated_file").fetchall()
    assert len({r["docx_name"] for r in rows}) == N_3Y_UZB  # distinct files despite the same name
    assert sum(1 for r in rows if r["pdf_name"]) == 1  # the converted one is kept
    conn.close()


def test_error_pages_are_in_bulgarian(app):
    """Found in the UI-text audit: a missing page, an upload over the limit and a program error showed
    Flask's English pages."""
    from conftest import make_user

    @app.get("/boom-test")
    def boom():
        raise RuntimeError("test")
    app.config["PROPAGATE_EXCEPTIONS"] = False
    client = app.test_client()
    make_user(app, "test", "Тест", is_super=True)
    client.post("/login", data={"username": "test", "password": "parola-123"})
    r = client.get("/no-such-page")
    assert r.status_code == 404 and "Няма такава страница" in r.data.decode() and "Not Found" not in r.data.decode()
    big = b"x" * (app.config["MAX_CONTENT_LENGTH"] + 1)
    r = client.post("/import", data=big, content_type="application/octet-stream")
    assert r.status_code == 413 and "30 MB" in r.data.decode() and "Too Large" not in r.data.decode()
    r = client.get("/boom-test")
    assert r.status_code == 500 and "Нещо се обърка" in r.data.decode()


def test_files_are_uploaded_only_at_the_bottom_and_the_passport_is_read_from_there(client, app, monkeypatch):
    """Client, 29.11.2026: no upload fields above; reading the passport uses the file uploaded at the bottom."""
    import io
    from docautomate import mrz
    from test_mrz import make_mrz
    monkeypatch.setattr(mrz, "ocr_available", lambda: True)
    *_, cid, case_id = _setup_case(client, app)
    client.post(f"/attachments/worker/{cid}/passport", data={"files": [(io.BytesIO(b"x"), "pasport.jpg")]},
                content_type="multipart/form-data")
    page = client.get(f"/candidates/{cid}").get_data(as_text=True)
    top = page[:page.index('id="attachments"')]
    assert 'type="file"' not in top and "passport_scan" not in page and 'id="mrz-file"' not in page
    assert page.count('type="file"') == 7                      # one per attachment group, all at the bottom
    assert "попълни данните от този паспорт" in page
    conn = connect(Path(app.config["DATABASE"]))
    aid, stored = conn.execute("SELECT id, stored_name FROM attachment WHERE owner_id=?", (cid,)).fetchone()
    seen = []

    def fake_read(path):
        seen.append(path)
        return mrz.parse_mrz(make_mrz(surname="IVANOV", given="PETR"))
    monkeypatch.setattr(mrz, "read_mrz_from_file", fake_read)
    j = client.post("/mrz", data={"attachment_id": aid}).get_json()
    assert j["fields"]["name_lat"] == "Ivanov Petr" and seen[0].name == stored
    # a new worker: the passport is chosen once, above „Запиши работника“, and becomes an attachment
    new = client.get("/candidates/new").get_data(as_text=True)
    assert new.count('type="file"') == 1 and 'name="passport_files"' in new
    eid = conn.execute("SELECT employer_id FROM candidate WHERE id=?", (cid,)).fetchone()[0]
    uzb = conn.execute("SELECT id FROM country WHERE iso3='UZB'").fetchone()[0]
    r = client.post("/candidates/new", data={
        "name_cyr": "Нов Паспорт", "name_lat": "Nov Pasport", "gender": "M", "birth_date": "05.06.1990",
        "birth_place": "Tashkent", "citizenship_id": str(uzb), "passport_no": "XX7654321",
        "passport_issue_date": "01.02.2020", "passport_expiry": "31.01.2030", "employer_id": str(eid),
        "passport_files": [(io.BytesIO(b"p"), "pasport.pdf"), (io.BytesIO(b"s"), "svidetelstvo.pdf")]},
        content_type="multipart/form-data")
    assert r.status_code == 302, r.data.decode()[:300]
    new_id = _id_from(r)
    assert [x[0] for x in conn.execute("SELECT original_name FROM attachment WHERE owner_id=? AND category='passport'"
                                      " ORDER BY id", (new_id,))] == ["pasport.pdf", "svidetelstvo.pdf"]


def test_worker_attachment_boxes_are_in_the_clients_order(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    html = client.get(f"/candidates/{cid}").data.decode()
    order = ["Паспорт и свидетелство за съдимост", "Invitation Letter", "Документи", "Разрешение Миграция",
             "Медицинска застраховка", "Документи интервю виза", "НАП"]
    pos = [html.index(f"<h3>{t}</h3>") for t in order]
    assert pos == sorted(pos)
