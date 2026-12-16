"""PDF overlay masters: a fixed official PDF form (no form fields) filled by drawing the worker's data on
its lines and boxes, positioned by a sidecar map masters/<name>.fields.json."""
import ast
import json
import threading
import time
from pathlib import Path

import pypdfium2 as pdfium
import pytest

from docautomate import pdf_overlay, render
from docautomate.context import assemble, sample_context

ROOT = Path(__file__).resolve().parent.parent
MASTERS = ROOT / "masters"
FORM = MASTERS / "viza-d-zayavlenie-ru.pdf"


def _ctx(**cand):
    uzb = {"name": "Узбекистан", "name_official": "Република Узбекистан"}
    base = {"name_lat": "TESTOV ALIBEK RUSTAMOVICH UGLI", "gender": "M", "birth_date": "1991-02-03",
            "birth_place": "Samarkand", "passport_no": "FA7654321", "passport_issue_date": "2021-04-05",
            "passport_expiry": "2031-04-04"}
    base.update(cand)
    emp = {"name": "СИНТЕТИК ЕООД", "eik": "123456789", "phone": "+359 2 000 0000",
           "workplace": "гр. Пловдив, ул. Тестова 3"}
    return assemble(base, emp, {}, {}, {"name": "t"}, uzb, None)


def _page_text(pdf: Path, index: int) -> str:
    doc = pdfium.PdfDocument(str(pdf))
    try:
        tp = doc[index].get_textpage()
        try:
            return tp.get_text_range()
        finally:
            tp.close()
    finally:
        doc.close()


def test_name_is_split_surname_given_patronymic():
    c = _ctx()["candidate"]
    assert (c["surname_lat"], c["given_name_lat"], c["patronymic_lat"]) == ("TESTOV", "ALIBEK", "RUSTAMOVICH UGLI")
    assert c["birth_country_short"] == "Узбекистан"          # no birth country: falls back to citizenship
    two = assemble({"name_lat": "ONE TWO"}, {}, {}, {}, {"name": "t"})["candidate"]
    assert (two["surname_lat"], two["given_name_lat"]) == ("ONE", "TWO") and not two["patronymic_lat"]


def test_master_is_the_clean_five_page_form_without_author():
    data = FORM.read_bytes()
    assert data.rstrip().endswith(b"%%EOF") and b"FreeText" not in data   # Word links stay; the notes do not
    doc = pdfium.PdfDocument(str(FORM))
    try:
        assert len(doc) == 5
        assert not doc.get_metadata_dict().get("Author")
    finally:
        doc.close()
    assert b"TSANKOV" not in data


def test_overlay_fills_page_one_and_keeps_five_pages(tmp_path):
    out = tmp_path / "form.pdf"
    pdf_overlay.fill_template(FORM, _ctx(), out)
    doc = pdfium.PdfDocument(str(out))
    try:
        assert len(doc) == 5
    finally:
        doc.close()
    p1 = _page_text(out, 0)
    assert "TESTOV" in p1 and "FA7654321" in p1 and "03.02.1991" in p1 and "RUSTAMOVICH UGLI" in p1
    assert "Республика Болгария" in p1                     # the form itself is still there
    p3 = _page_text(out, 2)
    assert "123456789" in p3


def test_cyrillic_round_trip(tmp_path):
    out = tmp_path / "form.pdf"
    pdf_overlay.fill_template(FORM, _ctx(birth_place="Самарканд"), out)
    assert "Самарканд" in _page_text(out, 0) and "Узбекистан" in _page_text(out, 0)
    assert "СИНТЕТИК ЕООД" in _page_text(out, 2)


def test_empty_values_print_nothing(tmp_path):
    full, empty = tmp_path / "full.pdf", tmp_path / "empty.pdf"
    pdf_overlay.fill_template(FORM, _ctx(), full)
    ctx = assemble({}, {}, {}, {}, {"name": "t"})
    pdf_overlay.fill_template(FORM, ctx, empty)
    assert "…" not in _page_text(empty, 0) and "None" not in _page_text(empty, 0)
    # no value -> no X for the sex either; the fixed marks of the form (Q11, Q21, Q33, Q36) stay
    assert _page_text(full, 0).count("X") == _page_text(empty, 0).count("X") + 1


def test_text_shrinks_to_the_field_width():
    font = pdf_overlay.font_name()
    from reportlab.pdfbase.pdfmetrics import stringWidth
    size = pdf_overlay.fit_size("A VERY LONG PATRONYMIC NAME UGLI", font, 120, 9, 4)
    assert size < 9 and stringWidth("A VERY LONG PATRONYMIC NAME UGLI", font, size) <= 120


def test_map_uses_only_known_placeholders():
    from docautomate.context import PLACEHOLDERS
    used = pdf_overlay.used_keys(pdf_overlay.load_map(FORM))
    assert used and used <= set(PLACEHOLDERS), used - set(PLACEHOLDERS)
    assert {"candidate.surname_lat", "candidate.passport_no", "employer.eik"} <= used


def test_every_pdfium_caller_holds_the_shared_lock():
    """pdfium is not thread-safe: every module that imports pypdfium2 does it under the one lock - except the
    decode child's page render (mrz._render_pdf_page), which runs in its own process (round 6)."""
    pkg = ROOT / "docautomate"
    callers = []
    for f in pkg.glob("*.py"):
        src = f.read_text(encoding="utf-8")
        if "pypdfium2" not in src:
            continue
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and "pdfium" in ast.unparse(node) and node.name != "_objects":
                body = ast.unparse(node)
                if "PdfDocument" in body or "raw.FPDF" in body:
                    callers.append(f"{f.name}:{node.name}")
                    if f"{f.name}:{node.name}" == "mrz.py:_render_pdf_page":
                        continue
                    assert "PDFIUM_LOCK" in body, f"{f.name}:{node.name} uses pdfium without PDFIUM_LOCK"
    assert {"render.py:trim_trailing_blank_pages", "mrz.py:_render_pdf_page"} <= set(callers), callers
    assert "app.py:attachment_thumb" not in callers and "mrz.py:_image_from_file" not in callers, callers
    assert any(c.startswith("pdf_overlay.py") for c in callers)


def test_trim_waits_for_the_lock(tmp_path):
    out = tmp_path / "form.pdf"
    pdf_overlay.fill_template(FORM, _ctx(), out)
    done = []
    with pdf_overlay.PDFIUM_LOCK:
        t = threading.Thread(target=lambda: done.append(render.trim_trailing_blank_pages(out)))
        t.start()
        time.sleep(0.3)
        assert not done                     # blocked while another pdfium user holds the lock
    t.join(10)
    assert done == [0]


def test_install_places_the_map_and_lists_the_placeholders(app):
    from docautomate.db import connect
    data = Path(app.config["DATA_DIR"])
    assert (data / "templates" / "viza-d-zayavlenie-ru.pdf").exists()
    assert (data / "templates" / "viza-d-zayavlenie-ru.fields.json").exists()
    c = connect(Path(app.config["DATABASE"]))
    try:
        t = c.execute("SELECT * FROM doc_template WHERE master_key='viza-d-zayavlenie-ru.pdf'").fetchone()
        assert t["for_interview"] == 1 and t["countries"] == "UZB"
        assert "candidate.passport_no" in t["placeholders"].split(",")
    finally:
        c.close()


def test_templates_page_downloads_the_pdf_and_refuses_a_docx_replacement(client, app):
    from docautomate.db import connect
    c = connect(Path(app.config["DATABASE"]))
    tid = c.execute("SELECT id FROM doc_template WHERE master_key='viza-d-zayavlenie-ru.pdf'").fetchone()[0]
    c.close()
    r = client.get(f"/templates/{tid}/download")
    assert r.status_code == 200 and r.mimetype == "application/pdf" and r.data[:5] == b"%PDF-"
    assert ".pdf" in r.headers["Content-Disposition"]
    html = client.get("/templates").data.decode()
    assert f'<option value="{tid}">' not in html            # a PDF form cannot be replaced by a Word file
    import io
    r = client.post("/templates/upload", data={"replace_id": str(tid), "file": (io.BytesIO(b"x"), "a.docx")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "Не може да се замени с Word файл" in r.data.decode()
    c = connect(Path(app.config["DATABASE"]))
    assert c.execute("SELECT filename FROM doc_template WHERE id=?", (tid,)).fetchone()[0] == "viza-d-zayavlenie-ru.pdf"
    c.close()


LONG_PATRONYMIC = "SAIDABDURAKHMONOVICH UGLI"      # 25 characters: does not fit the room of question 2


def test_text_that_does_not_fit_is_reported(tmp_path):
    assert len(LONG_PATRONYMIC) >= 25
    _, warnings = pdf_overlay.fill_template(FORM, _ctx(name_lat=f"TESTOV ALIBEK {LONG_PATRONYMIC}"),
                                            tmp_path / "long.pdf")
    assert len(warnings) == 1 and warnings[0].startswith("„2") and "не се побира" in warnings[0], warnings
    _, ok = pdf_overlay.fill_template(FORM, _ctx(), tmp_path / "ok.pdf")
    assert ok == []                                    # a usual name fits: no warning


def test_layout_flags_wrapped_text_still_too_long():
    font = pdf_overlay.font_name()
    field = {"width": 40, "lines": 2, "size": 9, "min_size": 8}
    assert pdf_overlay.layout("SHORT", field, font)[2] is True
    assert pdf_overlay.layout("ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE", field, font)[2] is False
    assert pdf_overlay.layout("ANY TEXT", {"size": 9}, font)[2] is True          # no width: nothing to fit


def test_a_missing_map_is_a_bulgarian_error(tmp_path):
    lonely = tmp_path / "form.pdf"
    lonely.write_bytes(FORM.read_bytes())
    with pytest.raises(RuntimeError, match="картата на полетата"):
        pdf_overlay.fill_template(lonely, _ctx(), tmp_path / "out.pdf")
