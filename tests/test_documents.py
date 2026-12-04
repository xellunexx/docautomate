"""Stage 3 of the задание: document sets by visa type and country, generation from the worker profile."""
from pathlib import Path

import docx
import pytest

from docautomate import render
from docautomate.context import sample_context
from docautomate.db import connect

from test_app import _employer, _id_from

MASTERS = Path(__file__).resolve().parent.parent / "masters"
REAL_TO_PDF = render.to_pdf   # the autouse fixture below replaces it in every test


@pytest.fixture(autouse=True)
def no_pdf(monkeypatch):
    """Word/LibreOffice conversion is slow and not what these tests check."""
    monkeypatch.setattr(render, "to_pdf", lambda files, outdir: {})


def _db(app):
    return connect(Path(app.config["DATABASE"]))


def _iso(app, iso3):
    c = _db(app)
    try:
        return c.execute("SELECT id FROM country WHERE iso3=?", (iso3,)).fetchone()[0]
    finally:
        c.close()


def _worker(client, app, eid, iso3, visa, **extra):
    data = {"name_lat": f"Worker {iso3} {visa}", "name_cyr": f"Работник {iso3}", "birth_date": "01.01.1990",
            "passport_no": f"P-{iso3}-{visa}-{len(extra)}", "citizenship_id": str(_iso(app, iso3)),
            "birth_place": "City", "passport_issue_date": "01.01.2020", "passport_expiry": "01.01.2030",
            "employer_id": str(eid), "visa_type": visa, "position_new": "Общ работник", **extra}
    r = client.post("/candidates/new", data=data)
    assert r.status_code == 302, r.data.decode()[:400]
    return _id_from(r)


def _set_names(client, app, cid):
    html = client.get(f"/candidates/{cid}").data.decode()
    sec = html[html.index('id="documents"'):html.index('id="attachments"')]
    return sec[sec.index('class="tpl-list"'):sec.index('</ul>', sec.index('class="tpl-list"'))]  # the set only


def _interview_names(client, app, cid):
    """The visa-interview documents block of the worker page ('' when the path has no interview)."""
    html = client.get(f"/candidates/{cid}").data.decode()
    if 'class="interview-docs"' not in html:
        return ""
    sec = html[html.index('class="interview-docs"'):html.index('id="attachments"')]
    return sec.split("<h3>Генерирани документи</h3>")[0]


VISA_FORM = "Заявление за виза D (RU)"   # PDF overlay master: Uzbek workers, interview set of the 3-year permit


# the housing declaration and the Invitation Letter are visa-interview documents (client, 29.11.2026): on a path
# with the interview they are made by their own button; Удължаване has no interview and keeps them in its set
@pytest.mark.parametrize("iso3,visa,present,absent,interview", [
    ("UZB", "3 години", ["Трудов договор (BG/RU)", "Заявление", "Контролен лист", "Обосновка"],
     ["BG/EN", "Invitation Letter", "Декларация за жилище"], ["Декларация за жилище", VISA_FORM]),
    ("KGZ", "Удължаване", ["Трудов договор (BG/RU)", "Декларация за жилище", "Заявление", "Обосновка"],
     ["BG/EN", "Invitation Letter", "90 дни"], None),
    ("IND", "3 години", ["Трудов договор (BG/EN)"], ["BG/RU", "по чл. 28", "Invitation Letter", "Декларация за жилище"],
     ["Invitation Letter", "Декларация за жилище"]),
    ("NPL", "3 години", ["Трудов договор (BG/EN)"], ["BG/RU", "Invitation Letter"],
     ["Invitation Letter", "Декларация за жилище"]),
    ("PHL", "3 години", ["Трудов договор (BG/EN)"], ["BG/RU", "Invitation Letter"], ["Декларация за жилище"]),
    ("IND", "Удължаване", ["Трудов договор (BG/EN)"], ["Invitation Letter", "BG/RU"], None),
    ("IND", "3 месеца", ["Трудов договор 90 дни (BG/EN)", "по чл. 28", "Условия на труд".replace("Условия на труд", "условия на труд"),
                         "Длъжностна характеристика"],
     ["Заявление", "Контролен лист", "Обосновка", "Invitation Letter", "(BG/RU)"], []),
    ("UZB", "3 месеца", ["Трудов договор 90 дни (BG/RU)", "по чл. 28"], ["BG/EN", "Заявление"], []),
])
def test_set_follows_visa_type_and_country(client, app, iso3, visa, present, absent, interview):
    eid = _id_from(client.post("/employers/new", data=_employer("ФИРМА ООД")))
    cid = _worker(client, app, eid, iso3, visa)
    sec = _set_names(client, app, cid)
    for name in present:
        assert name in sec, (iso3, visa, name)
    for name in absent:
        assert name not in sec, (iso3, visa, name)
    block = _interview_names(client, app, cid)
    if interview is None:
        assert block == "", (iso3, visa, "no interview on this path")
    else:
        for name in interview:
            assert f"<b>{name}</b>" in block, (iso3, visa, name)
        for name in {"Invitation Letter", "Декларация за жилище", VISA_FORM} - set(interview):
            assert f"<b>{name}</b>" not in block, (iso3, visa, name)


def test_generate_needs_visa_type_and_then_fills_the_set(client, app):
    eid = _id_from(client.post("/employers/new", data=_employer("ФИРМА ООД")))
    cid = _worker(client, app, eid, "IND", "")
    r = client.post(f"/candidates/{cid}/generate", follow_redirects=True)
    assert "Изберете „Тип виза“" in r.data.decode()
    c = _db(app)
    assert c.execute('SELECT count(*) FROM "case"').fetchone()[0] == 0
    c.execute("UPDATE candidate SET visa_type='3 години', residence_address='гр. София, ул. Жилищна 1' WHERE id=?",
              (cid,))
    c.commit()
    r = client.post(f"/candidates/{cid}/generate", follow_redirects=True)
    html = r.data.decode()
    assert "Документите са генерирани" in html
    case = c.execute('SELECT * FROM "case" WHERE candidate_id=?', (cid,)).fetchone()
    assert case["employer_id"] == eid and case["contract_months"] == 36
    files = [f["template_name"] for f in c.execute("SELECT * FROM generated_file")]
    assert "Трудов договор (BG/EN) – чернова" in files and "Invitation Letter" not in files   # interview set
    assert not any("BG/RU" in f for f in files)
    assert "Всички Word (zip)" in html
    # a second run reuses the case (no duplicate) and adds a new set
    client.post(f"/candidates/{cid}/generate")
    assert c.execute('SELECT count(*) FROM "case"').fetchone()[0] == 1
    assert c.execute("SELECT count(*) FROM generation").fetchone()[0] == 2
    gen = c.execute("SELECT id FROM generation ORDER BY id DESC LIMIT 1").fetchone()[0]
    z = client.get(f"/generated/{gen}.zip?kind=docx")
    assert z.status_code == 200 and z.data[:2] == b"PK"


def test_generated_documents_carry_the_worker_data(client, app):
    eid = _id_from(client.post("/employers/new", data={**_employer("ДАННИ ООД"), "addresses": ["гр. Варна, обект 7"]}))
    cid = _worker(client, app, eid, "NPL", "3 години", workplace_address="гр. Варна, обект 7",
                  residence_address="гр. Варна, ж.к. Тест, бл. 2", gender="F")
    client.post(f"/candidates/{cid}/generate")
    client.post(f"/candidates/{cid}/interview-docs")       # Invitation Letter and housing declaration
    c = _db(app)
    texts, skipped = {}, {}
    files = c.execute("SELECT f.*, g.folder FROM generated_file f JOIN generation g ON g.id=f.generation_id"
                      " ORDER BY f.id").fetchall()
    for f in files:
        folder = Path(app.config["DATA_DIR"]) / "generated" / f["folder"]
        if not f["docx_name"]:            # not generated (e.g. Обосновка/ДХ without text at the position)
            skipped[f["template_name"]] = f["error"]
            continue
        d = docx.Document(folder / f["docx_name"])
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                for cell in row.cells:
                    parts += [p.text for p in cell.paragraphs]
        texts[f["template_name"]] = "\n".join(parts)
    # the interview documents are also attached to the worker, in „Интервю виза“
    att = [r[0].split(" - ")[0] for r in c.execute(
        "SELECT original_name FROM attachment WHERE owner_id=? AND category='visa_interview'", (cid,))]
    assert sorted(att) == ["Invitation Letter", "Декларация за жилище"]
    inv = texts["Invitation Letter"]
    assert "Republic of Nepal" in inv and "Federal Democratic" not in inv and "New Delhi, India" in inv
    assert "Ms Worker NPL" in inv and "enabling her" in inv
    assert "gr. Varna, obekt 7" in inv and "гр. Варна" not in inv          # English letter: Latin, not Cyrillic
    assert "DANNI OOD" in inv                                              # company name transliterated
    en = texts["Трудов договор (BG/EN) – чернова"]
    assert "citizen of the Republic of Nepal" in en and "36 months" in en
    assert "гражданка на Република Непал" in en and "Федерална демократична" not in en  # the Bulgarian half
    assert "ДАННИ ООД" in en and "DANNI OOD" in en                        # both halves, each in its language
    assert "гр. Варна, ж.к. Тест, бл. 2" in texts["Декларация за жилище"]
    # the position has no free text: Обосновка and ДХ are not printed empty, the reason is recorded
    assert set(skipped) == {"Обосновка", "Длъжностна характеристика"}
    assert all("няма текст" in e for e in skipped.values())


def _fake_to_pdf(calls):
    """Stands in for Word->PDF: records which files were converted and writes a small PDF for each."""
    def to_pdf(files, outdir):
        calls.extend(Path(f).name for f in files)
        out = {}
        for f in files:
            p = Path(outdir) / (Path(f).stem + ".pdf")
            p.write_bytes(b"%PDF-1.4 converted")
            out[f] = p
        return out
    return to_pdf


def _interview_rows(client, app, cid):
    r = client.post(f"/candidates/{cid}/interview-docs", follow_redirects=True)
    c = _db(app)
    rows = {f["template_name"]: f for f in c.execute(
        "SELECT f.*, g.folder FROM generated_file f JOIN generation g ON g.id=f.generation_id ORDER BY f.id")}
    att = [a[0] for a in c.execute(
        "SELECT original_name FROM attachment WHERE owner_id=? AND category='visa_interview'", (cid,))]
    c.close()
    return r.data.decode(), rows, att


def test_uzbek_interview_fills_the_visa_form_without_word(client, app, monkeypatch):
    """„Генерирай документи интервю за виза“ for an Uzbek worker on the 3-year permit: the PDF form is filled
    straight into the generation folder (no Word file, no Word->PDF) and attached under „Интервю виза“."""
    calls = []
    monkeypatch.setattr(render, "to_pdf", _fake_to_pdf(calls))
    eid = _id_from(client.post("/employers/new", data=_employer("ВИЗА ООД")))
    cid = _worker(client, app, eid, "UZB", "3 години", name_cyr="Тестов Алибек",
                  residence_address="гр. София, ул. Жилищна 1")
    html, rows, att = _interview_rows(client, app, cid)
    form = rows[VISA_FORM]
    assert form["pdf_name"] == f"{VISA_FORM} - Тестов Алибек.pdf" and form["docx_name"] == "", dict(form)
    assert form["error"] == "", form["error"]
    path = Path(app.config["DATA_DIR"]) / "generated" / form["folder"] / form["pdf_name"]
    assert path.read_bytes()[:5] == b"%PDF-"
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(str(path))
    try:
        assert len(doc) == 5
        assert "P-UZB-3 години-2" in doc[0].get_textpage().get_text_range()     # the passport number, Q12
    finally:
        doc.close()
    assert calls and not any(VISA_FORM in n for n in calls), calls      # Word->PDF only for the Word templates
    assert rows["Декларация за жилище"]["docx_name"] and not rows["Декларация за жилище"]["error"]
    assert form["pdf_name"] in att and any(a.startswith("Декларация за жилище") for a in att), att
    assert "прикачени в „Интервю виза“ (2)" in html


def test_a_broken_visa_form_is_recorded_for_that_template_only(client, app, monkeypatch):
    monkeypatch.setattr(render, "to_pdf", _fake_to_pdf([]))
    (Path(app.config["DATA_DIR"]) / "templates" / "viza-d-zayavlenie-ru.fields.json").unlink()
    eid = _id_from(client.post("/employers/new", data=_employer("ВИЗА ООД")))
    cid = _worker(client, app, eid, "UZB", "3 години", residence_address="гр. София, ул. Жилищна 1")
    html, rows, att = _interview_rows(client, app, cid)
    form = rows[VISA_FORM]
    assert not form["pdf_name"] and "картата на полетата" in form["error"], dict(form)
    decl = rows["Декларация за жилище"]
    assert decl["pdf_name"] and not decl["error"]                       # the other document is still made
    assert [a.split(" - ")[0] for a in att] == ["Декларация за жилище"]
    assert "картата на полетата" in html                                  # and the operator is told


def test_visa_form_text_that_does_not_fit_is_flagged(client, app, monkeypatch):
    monkeypatch.setattr(render, "to_pdf", _fake_to_pdf([]))
    eid = _id_from(client.post("/employers/new", data=_employer("ВИЗА ООД")))
    cid = _worker(client, app, eid, "UZB", "3 години", name_lat="TESTOV ALIBEK SAIDABDURAKHMONOVICH UGLI",
                  residence_address="гр. София, ул. Жилищна 1")
    html, rows, att = _interview_rows(client, app, cid)
    form = rows[VISA_FORM]
    assert form["pdf_name"] and "не се побира" in form["error"], dict(form)   # made, but flagged
    assert form["pdf_name"] in att
    assert "не се побира – проверете на ръка" in html


def test_seasonal_housing_lists_workers_at_the_same_address(client, app):
    eid = _id_from(client.post("/employers/new", data=_employer("СЕЗОН ООД")))
    a = _worker(client, app, eid, "IND", "3 месеца", residence_address="с. Поле 1", name_cyr="Първи Сезонен")
    _worker(client, app, eid, "IND", "3 месеца", residence_address="с. Поле 1", name_cyr="Втори Сезонен",
            passport_no="S2")
    _worker(client, app, eid, "IND", "3 месеца", residence_address="друг адрес", name_cyr="Трети Другаде",
            passport_no="S3")
    client.post(f"/candidates/{a}/generate")
    c = _db(app)
    f = c.execute("SELECT g.folder, f.docx_name FROM generated_file f JOIN generation g ON g.id=f.generation_id"
                  " WHERE f.template_name LIKE '%чл. 28%'").fetchone()
    text = "\n".join(p.text for p in docx.Document(Path(app.config["DATA_DIR"]) / "generated" / f[0] / f[1]).paragraphs)
    assert "- Първи Сезонен" in text and "- Втори Сезонен" in text and "Трети Другаде" not in text


def test_extension_uses_the_extension_justification(client, app):
    from docautomate.context import assemble
    pos = {"obosnovka": "Първоначален текст.", "obosnovka_ext": "Текст за удължаване."}
    ctx = assemble({}, {}, pos, {}, {"is_extension": 1})
    assert ctx["position"]["obosnovka_paragraphs"] == ["Текст за удължаване."]
    ctx = assemble({}, {}, pos, {}, {"is_extension": 0})
    assert ctx["position"]["obosnovka_paragraphs"] == ["Първоначален текст."]
    ctx = assemble({}, {}, {"obosnovka": "Само първоначален."}, {}, {"is_extension": 1})
    assert ctx["position"]["obosnovka_paragraphs"] == ["Само първоначален."]


def test_country_rule_on_templates_page_is_editable(client, app):
    c = _db(app)
    tid = c.execute("SELECT id FROM doc_template WHERE master_key='trudov-dogovor-bg-ru.docx'").fetchone()[0]
    types = [r[0] for r in c.execute("SELECT case_type_id FROM case_type_template WHERE template_id=?", (tid,))]
    client.post(f"/templates/{tid}/settings", data={"name": "Трудов договор (BG/RU)", "is_active": "1",
                                                    "sort_order": "30", "countries": "kgz; uzb, tjk",
                                                    "case_types": [str(t) for t in types]})
    assert c.execute("SELECT countries FROM doc_template WHERE id=?", (tid,)).fetchone()[0] == "KGZ,TJK,UZB"


@pytest.mark.parametrize("name", ["trudov-dogovor-bg-en.docx", "trudov-dogovor-90-bg-ru.docx",
                                  "trudov-dogovor-90-bg-en.docx", "deklaracia-zhilishte.docx",
                                  "deklaracia-zhilishte-chl28.docx", "invitation-letter.docx"])
def test_new_masters_fill_without_leftover_tags(tmp_path, name):
    out = render.fill_docx(MASTERS / name, sample_context(), tmp_path / "out.docx")
    d = docx.Document(out)
    text = "\n".join(p.text for p in d.paragraphs)
    for t in d.tables:
        for row in t.rows:
            for cell in row.cells:
                text += "\n".join(p.text for p in cell.paragraphs)
    assert "{{" not in text and "{%" not in text
    # the Invitation Letter is English only: the company is in Latin there; the others carry the Bulgarian name
    assert ("PRIMER EOOD" if name == "invitation-letter.docx" else "ПРИМЕР ЕООД") in text


def test_bg_en_contract_english_half_has_no_cyrillic_data(tmp_path):
    out = render.fill_docx(MASTERS / "trudov-dogovor-bg-en.docx", sample_context(), tmp_path / "en.docx")
    right = docx.Document(out).tables[0].rows[0].cells[1]
    en = "\n".join(p.text for p in right.paragraphs)
    for latin in ("PRIMER EOOD", "gr. Sofia, ul. Primerna 10", "Georgi Ivanov Petrov", "Manager",
                  "General worker", "gr. Sofia, ul. Rabotna 5", "1077.00 euro"):
        assert latin in en, latin
    for cyr in ("ПРИМЕР ЕООД", "Георги Иванов Петров", "Общ работник", "евро"):
        assert cyr not in en, cyr


def test_salary_falls_back_to_the_minimum_wage_and_a_worker_amount_wins():
    from docautomate.context import assemble
    agency = {"min_wage": "620.20", "min_wage_currency": "евро"}
    base = dict(cand={"name_cyr": "А"}, emp={"name": "Ф"}, pos={}, case={"currency": "евро"}, ctype={})
    ctx = assemble(base["cand"], base["emp"], base["pos"], base["case"], base["ctype"], agency=agency)
    assert (str(ctx["case"]["salary"]), str(ctx["case"]["salary_source"]), str(ctx["case"]["currency_en"])) == \
        ("620.20", "минимална", "euro")
    ctx = assemble({"name_cyr": "А", "salary": "900"}, base["emp"], base["pos"], base["case"], base["ctype"], agency=agency)
    assert (str(ctx["case"]["salary"]), str(ctx["case"]["salary_source"])) == ("900.00", "въведена при работника")
    ctx = assemble(base["cand"], base["emp"], base["pos"], base["case"], base["ctype"], agency={})
    assert not str(ctx["case"]["salary"]).strip(".… ")   # nothing set anywhere: a blank line, never a guessed amount


def test_bg_en_contract_names_english_in_both_halves(tmp_path):
    out = render.fill_docx(MASTERS / "trudov-dogovor-bg-en.docx", sample_context(), tmp_path / "en.docx")
    left, right = docx.Document(out).tables[0].rows[0].cells
    bg, en = "\n".join(p.text for p in left.paragraphs), "\n".join(p.text for p in right.paragraphs)
    assert "на български и английски език" in bg and "руски" not in bg
    assert "Bulgarian and English" in en and "Republic of Uzbekistan" in en


def _pdf(path, pages):
    """pages: list of 'text' | 'blank' | 'line' (a drawn line, no text)."""
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path))
    for kind in pages:
        if kind == "text":
            c.drawString(72, 720, "Page with text")
        elif kind == "line":
            c.line(72, 700, 300, 700)
        elif kind == "number":                # only a page number in the footer
            c.drawString(290, 30, str(c.getPageNumber()))
        elif kind == "low":                   # one last body line inside the bottom margin band
            c.drawString(72, 40, "Last line of the contract")
        elif kind == "high":                  # one body line inside the top band
            c.drawString(72, 800, "Signature: ________")
        elif kind == "year":                  # a number in the body is content, not a page number
            c.drawString(72, 400, "2026")
        elif kind == "footer-year":           # body text that only looks like a page number
            c.drawString(290, 30, "2026")
        elif kind == "text+box":              # a filled box in the footer of a text page...
            c.drawString(72, 720, "Page with text")
            c.rect(72, 40, 128, 10, stroke=0, fill=1)
        elif kind == "img-box":               # ...and an image at the same place on the last page (not the same)
            from reportlab.lib.utils import ImageReader
            from PIL import Image
            c.drawImage(ImageReader(Image.new("RGB", (8, 8), "black")), 72, 40, 128, 10)
        elif kind == "stamp":                 # a drawing in the footer band on this page only (a signature)
            c.line(72, 40, 200, 40)
        elif kind in ("text+rule", "rule"):   # a footer rule on every page (letterhead furniture)
            c.line(72, 50, 520, 50)
            if kind == "text+rule":
                c.drawString(72, 720, "Page with text")
        c.showPage()
    c.save()
    return path


def test_blank_pages_at_the_end_are_removed_but_not_inside(tmp_path):
    import pypdfium2 as pdfium
    end = _pdf(tmp_path / "end.pdf", ["text", "text", "blank", "blank"])
    assert render.trim_trailing_blank_pages(end) == 2 and len(pdfium.PdfDocument(str(end))) == 2
    inside = _pdf(tmp_path / "inside.pdf", ["text", "blank", "text"])
    assert render.trim_trailing_blank_pages(inside) == 0 and len(pdfium.PdfDocument(str(inside))) == 3
    drawn = _pdf(tmp_path / "drawn.pdf", ["text", "line"])          # a page with only a drawing is not blank
    assert render.trim_trailing_blank_pages(drawn) == 0 and len(pdfium.PdfDocument(str(drawn))) == 2
    numbered = _pdf(tmp_path / "numbered.pdf", ["text", "number"])   # empty except its footer page number
    assert render.trim_trailing_blank_pages(numbered) == 1 and len(pdfium.PdfDocument(str(numbered))) == 1
    for kind in ("low", "high"):                                     # text other than a page number stays
        edge = _pdf(tmp_path / f"{kind}.pdf", ["text", kind])
        assert render.trim_trailing_blank_pages(edge) == 0 and len(pdfium.PdfDocument(str(edge))) == 2
    for kind in ("year", "stamp"):                                  # not positively furniture: kept
        kept = _pdf(tmp_path / f"{kind}.pdf", ["text", kind])
        assert render.trim_trailing_blank_pages(kept) == 0 and len(pdfium.PdfDocument(str(kept))) == 2
    for pages in (["text", "footer-year"], ["text+box", "img-box"]):
        kept = _pdf(tmp_path / f"{pages[1]}.pdf", pages)
        assert render.trim_trailing_blank_pages(kept) == 0 and len(pdfium.PdfDocument(str(kept))) == 2
    ruled = _pdf(tmp_path / "ruled.pdf", ["text+rule", "rule"])     # only the repeated footer rule: removed
    assert render.trim_trailing_blank_pages(ruled) == 1 and len(pdfium.PdfDocument(str(ruled))) == 1
    only = _pdf(tmp_path / "only.pdf", ["blank"])                    # the first page is never removed
    assert render.trim_trailing_blank_pages(only) == 0 and len(pdfium.PdfDocument(str(only))) == 1


def test_page_number_pattern():
    for t in ("6", " - 6 - ", "6/7", "Стр. 6 от 7", "Page 2 of 3"):
        assert render.PAGE_NUMBER_ONLY.match(t), t
    for t in ("Подпис", "6 юни", "ЕИК 123"):
        assert not render.PAGE_NUMBER_ONLY.match(t), t


def test_failed_trim_keeps_the_pdf(tmp_path, monkeypatch):
    pdf = _pdf(tmp_path / "a.pdf", ["text", "blank"])
    monkeypatch.setattr(render, "_convert", lambda files, out: {files[0]: pdf})
    def boom(_p):
        raise OSError("disk full")
    monkeypatch.setattr(render, "trim_trailing_blank_pages", boom)
    assert REAL_TO_PDF([tmp_path / "a.docx"], tmp_path) == {tmp_path / "a.docx": pdf} and pdf.exists()


def test_failed_cleanup_after_failed_trim_keeps_every_pdf(tmp_path, monkeypatch):
    a, b = _pdf(tmp_path / "a.pdf", ["text"]), _pdf(tmp_path / "b.pdf", ["text"])
    monkeypatch.setattr(render, "_convert", lambda files, out: {files[0]: a, files[1]: b})
    def boom(_p):
        raise OSError("locked")
    monkeypatch.setattr(render, "trim_trailing_blank_pages", boom)
    monkeypatch.setattr(render.Path, "unlink", lambda self, missing_ok=False: boom(self))
    docs = [tmp_path / "a.docx", tmp_path / "b.docx"]
    assert REAL_TO_PDF(docs, tmp_path) == {docs[0]: a, docs[1]: b}


def test_nothing_generated_is_not_reported_as_success(client, app):
    eid = _id_from(client.post("/employers/new", data=_employer("ПРАЗНО ООД")))
    cid = _worker(client, app, eid, "NPL", "3 години")
    c = _db(app)
    # only the Обосновка stays switched on, and the position has no text for it
    c.execute("UPDATE doc_template SET is_active=CASE WHEN name='Обосновка' THEN 1 ELSE 0 END")
    c.commit()
    r = client.post(f"/candidates/{cid}/generate", follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "няма генериран документ" in page and "Документите са генерирани" not in page
    c.execute("UPDATE doc_template SET is_active=0")
    c.commit()
    case_id = c.execute('SELECT id FROM "case" WHERE candidate_id=?', (cid,)).fetchone()[0]
    with app.test_request_context():
        gen_id, errors, skipped = app.generate_case(case_id)    # no template at all: three values, no crash
    assert gen_id is None and errors and skipped == []


def test_nepal_name_agency_defaults_and_sm_official_templates(tmp_path, monkeypatch):
    from docautomate import context
    from docautomate.app import create_app

    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")
    monkeypatch.setenv("DOCAUTOMATE_NO_AIRTABLE", "1")
    monkeypatch.setenv("DOCAUTOMATE_NO_MAILER", "1")
    monkeypatch.setattr(render, "to_pdf", lambda files, outdir: {})

    sm_app = create_app(data_dir=tmp_path / "data-sm", testing=True)
    c = connect(Path(sm_app.config["DATABASE"]))

    # Nepal short official name and default agency contact details
    npl = c.execute("SELECT * FROM country WHERE iso3='NPL'").fetchone()
    assert npl["name_official"] == "Република Непал" and npl["name_en"] == "Republic of Nepal"
    agency = context.agency_settings(c)
    assert agency["phone"] == "0877018860"
    assert agency["email"] == "staffconsulting.uz@gmail.com"
    assert agency["notification_email"] == "staffconsulting.uz@gmail.com"

    # Official SM templates were installed and do NOT require free position text
    for fname in ("trudov-dogovor-bg-en.docx", "dlazhnostna-harakteristika.docx", "obosnovka.docx"):
        tpl_path = Path(sm_app.config["DATA_DIR"]) / "templates" / fname
        assert tpl_path.exists()
        chk = render.check_template(tpl_path)
        assert not chk.errors and not chk.unknown
        assert not (chk.used & context.BODY_FIELDS)

    # Create employer + position with EMPTY obosnovka/dh_duties + Nepali worker with empty birth_country_id
    eid = c.execute(
        "INSERT INTO employer (name, eik, address, rep_name, rep_role, rep_gender, rep_egn, phone, email)"
        " VALUES ('Тест Логистикс ЕООД', '209000001', 'гр. София, ул. Тест 1', 'Иван Тестов', 'управител', 'M', '9001010000', '0888', 't@e.bg')"
    ).lastrowid
    pid = c.execute(
        "INSERT INTO position (employer_id, title, title_en, nkpd, occupation_class, workplace, salary)"
        " VALUES (?, 'Общ работник', 'General Worker', '96220001', 'неквалифицирани работници', 'гр. София, склад 1', '700')",
        (eid,),
    ).lastrowid
    cid = c.execute(
        "INSERT INTO candidate (name_cyr, name_lat, gender, birth_date, birth_place, citizenship_id,"
        " passport_no, passport_issue_date, passport_expiry, employer_id, position_id, visa_type)"
        " VALUES ('Тест Непал', 'Test Nepal', 'M', '2000-08-23', 'Kanchanpur', ?, 'P9999999', '2020-01-01', '2030-01-01', ?, ?, '3 години')",
        (npl["id"], eid, pid),
    ).lastrowid
    c.commit()

    # Log in via setup & generate documents for the worker
    cl = sm_app.test_client()
    cl.post("/setup", data={"username": "admin", "full_name": "Админ", "password": "Password123!", "password2": "Password123!"})
    r = cl.post(f"/candidates/{cid}/generate")
    assert r.status_code == 302

    files = c.execute(
        "SELECT g.folder, f.template_name, f.docx_name, f.error FROM generated_file f"
        " JOIN generation g ON g.id=f.generation_id ORDER BY f.id"
    ).fetchall()
    by_name = {f["template_name"]: f for f in files}
    for req in ("Заявление (Приложение № 3а)", "Трудов договор (BG/EN) – чернова", "Обосновка", "Длъжностна характеристика"):
        assert req in by_name and by_name[req]["docx_name"], f"missing or failed: {req} -> {by_name.get(req)}"

    def full_text(f):
        doc = docx.Document(Path(sm_app.config["DATA_DIR"]) / "generated" / f["folder"] / f["docx_name"])
        parts = [p.text for p in doc.paragraphs]
        for s in doc.sections:
            parts += [p.text for p in s.header.paragraphs]
        for t in doc.tables:
            for row in t.rows:
                for cell in row.cells:
                    parts += [p.text for p in cell.paragraphs]
        return "\n".join(parts)

    zay = full_text(by_name["Заявление (Приложение № 3а)"])
    assert "държава/country Република Непал" in zay
    assert "Федерална демократична" not in zay
    assert "0877018860" in zay and "staffconsulting.uz@gmail.com" in zay
    assert "96220001" in zay and "неквалифицирани работници" in zay

    td = full_text(by_name["Трудов договор (BG/EN) – чернова"])
    assert "Тест Логистикс ЕООД" in td and "700.00 евро" in td and "700.00 euro" in td
    assert "96220001" in td and "Република Непал" in td and "Republic of Nepal" in td
    assert "{{" not in td and "Жоши" not in td and "Уран Логистикс" not in td

    dh = full_text(by_name["Длъжностна характеристика"])
    assert "Тест Логистикс ЕООД" in dh and "96220001" in dh and "Тест Непал" in dh and "Управителя" in dh
    assert "{{" not in dh and "Жоши" not in dh

    ob = full_text(by_name["Обосновка"])
    assert "Тест Логистикс ЕООД" in ob and "96220001" in ob and "Тест Непал" in ob and "Република Непал" in ob
    assert "{{" not in ob and "Жоши" not in ob
