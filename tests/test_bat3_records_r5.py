"""Battery 3, records group, round 5.

R4REC-A: the Word masters printed a count before a hard-coded unit („{{ case.extra_leave_days }} дни“ -> „1 дни“,
„{{ case.leave_days }} дней“ -> „21 дней“, „/{{ case.extra_leave_words_en }}/ days“ -> „/one/ days“). The unit is a
placeholder now (case.leave_unit / _ru / _en, case.extra_leave_unit / _ru / _en); a scan of the masters' text keeps
new ones out; an installed copy that is still an earlier shipped master is refreshed on start.
R4REC-B: the Staff Management import reports „прието като ЛНЧ“ with the same helper as the employer form.
R4REC-C: lease_ops.count_word is grammar's count rule, not a second copy of it.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from unittest import mock

import pytest
from docx import Document

from docautomate import context, forms, grammar, lease_ops, render, sm_import
from test_bat3_records import _db

ROOT = Path(__file__).resolve().parent.parent
MASTERS = ROOT / "masters"
CONTRACTS = ("trudov-dogovor-bg-en.docx", "trudov-dogovor-bg-ru.docx", "sm/trudov-dogovor-bg-en.docx")


def _ctx(**case_over) -> dict:
    """The invented sample case of context.sample_context with some case fields changed."""
    orig = context.assemble

    def wrapped(cand, emp, pos, case, *a, **k):
        return orig(cand, emp, pos, {**case, **case_over}, *a, **k)

    with mock.patch.object(context, "assemble", wrapped):
        return context.sample_context()


def _paragraphs(doc):
    def walk(container):
        for p in container.paragraphs:
            yield p.text
        for t in container.tables:
            for row in t.rows:
                for cell in row.cells:
                    yield from walk(cell)
    yield from walk(doc)
    for s in doc.sections:
        for part in (s.header, s.footer, s.first_page_header, s.first_page_footer):
            yield from walk(part)


def _text(path: Path) -> str:
    return "\n".join(dict.fromkeys(_paragraphs(Document(str(path)))))


# ---------------------------------------------------------------- A: the unit placeholders

def test_leave_units_follow_the_count():
    case = _ctx(leave_days=21, extra_leave_days=1)["case"]
    assert (case["leave_unit"], case["leave_unit_ru"], case["leave_unit_en"]) == ("дни", "день", "days")
    assert (case["extra_leave_unit"], case["extra_leave_unit_ru"], case["extra_leave_unit_en"]) == ("ден", "день", "day")
    case = _ctx(leave_days=22, extra_leave_days=0)["case"]
    assert (case["leave_unit"], case["leave_unit_ru"], case["leave_unit_en"]) == ("дни", "дня", "days")
    assert (case["extra_leave_unit"], case["extra_leave_unit_ru"], case["extra_leave_unit_en"]) == ("дни", "дней", "days")
    ctx = _ctx(leave_days=None, extra_leave_days="")       # an empty count: its unit is missing too, not guessed
    assert context.missing_fields(ctx, {"case.leave_unit", "case.extra_leave_unit_ru", "case.leave_unit_en"}) == \
        ["case.extra_leave_unit_ru", "case.leave_unit", "case.leave_unit_en"]


def test_the_unit_placeholders_are_registered():
    for key in ("leave_unit", "leave_unit_ru", "leave_unit_en",
                "extra_leave_unit", "extra_leave_unit_ru", "extra_leave_unit_en"):
        assert f"case.{key}" in context.PLACEHOLDERS


@pytest.mark.parametrize("master", CONTRACTS)
def test_the_contracts_agree_with_1_and_21_days(master, tmp_path):
    out = render.fill_docx(MASTERS / master, _ctx(leave_days=21, extra_leave_days=1), tmp_path / "out.docx")
    text = _text(out)
    assert "платен годишен отпуск е 21 дни." in text
    assert "платени годишни отпуски е 1 ден" in text and not re.search(r"\b1 дни", text)
    if master.endswith("bg-en.docx"):
        assert "annual leave is 21 days." in text and "annual leave is 1 /one/ day" in text
        assert "/one/ days" not in text
    else:
        assert "отпуска составляет 21 день." in text and "составляет 1 /один/ день" in text
        assert "21 дней" not in text and "/один/ дней" not in text


def test_the_russian_contract_says_22_дня(tmp_path):
    out = render.fill_docx(MASTERS / "trudov-dogovor-bg-ru.docx", _ctx(leave_days=22, extra_leave_days=3),
                           tmp_path / "out.docx")
    text = _text(out)
    assert "составляет 22 дня." in text and "составляет 3 /три/ дня" in text


# ---------------------------------------------------------------- A: the scan of the masters' text (the class)

# a placeholder that prints a count (a number of months/days/years, or the count in words) ...
_COUNT = r"\{\{\s*[\w.]*_(?:months|days|years|words(?:_ru|_en)?)\s*\}\}"
# ... followed by a fixed unit word (Bulgarian, Russian, English), also after the „/words/“ form
_UNITS = (r"(?:месеца|месец|месеци|години|година|дни|ден|месяцев|месяца|месяц|лет|года|дней|дня|день"
          r"|months|month|years|year|days|day)\b")
_MASTER_HARD_CODED = re.compile(_COUNT + r"\s*/?\s*" + _UNITS)


def test_the_master_scan_sees_the_old_forms():
    for old in ("е {{ case.extra_leave_days }} дни", "{{ case.leave_days }} дней.",
                "{{ case.extra_leave_days }} /{{ case.extra_leave_words_en }}/ days",
                "/{{ case.extra_leave_words_ru }}/ дней", "{{ case.contract_months }} месеца"):
        assert _MASTER_HARD_CODED.search(old), old
    for ok in ("{{ case.leave_days }} {{ case.leave_unit }}", "{{ case.pay_day }} число на",
               "{{ case.notice_months }} /{{ case.notice_words_ru }}/ {{ case.notice_unit_ru }}"):
        assert not _MASTER_HARD_CODED.search(ok), ok


def test_no_master_prints_a_count_with_a_hard_coded_unit():
    """Every .docx master (also masters/sm/): a count placeholder is followed by its unit placeholder, never by a
    fixed „дни/дней/days/месеца…“, which reads „1 дни“, „21 дней“, „one days“."""
    hits = []
    for p in sorted(MASTERS.rglob("*.docx")):
        for line in _text(p).splitlines():
            for m in _MASTER_HARD_CODED.finditer(line):
                hits.append(f"{p.relative_to(MASTERS)}: {m.group(0)}")
    assert not hits, "\n".join(hits)


# ---------------------------------------------------------------- A: installed copies reach the new master

def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_superseded_list_names_real_masters_and_never_a_current_one():
    data = json.loads((MASTERS / "superseded.json").read_text(encoding="utf-8"))
    for rel, hashes in data["released"].items():     # R6: every released version, the current one last
        assert (MASTERS / rel).is_file(), rel
        assert _sha(MASTERS / rel) not in hashes[:-1], rel


def test_an_untouched_earlier_master_is_refreshed_and_a_staff_copy_is_kept(app, tmp_path, monkeypatch):
    from docautomate import app as app_mod
    conn = _db(app)
    templates = Path(app.config["DATA_DIR"]) / "templates"
    old_ru, staff_en = b"old shipped master bytes", b"staff replaced this file"
    rows = {r["master_key"]: r["filename"] for r in conn.execute(
        "SELECT master_key, filename FROM doc_template WHERE master_key IN (?,?)",
        ("trudov-dogovor-bg-ru.docx", "trudov-dogovor-bg-en.docx"))}
    (templates / rows["trudov-dogovor-bg-ru.docx"]).write_bytes(old_ru)
    (templates / rows["trudov-dogovor-bg-en.docx"]).write_bytes(staff_en)
    conn.execute("UPDATE doc_template SET placeholders='x' WHERE master_key='trudov-dogovor-bg-ru.docx'")
    conn.commit()
    monkeypatch.setattr(app_mod, "_superseded_masters",
                        lambda: {"trudov-dogovor-bg-ru.docx": {hashlib.sha256(old_ru).hexdigest()}})
    app_mod.install_masters(conn, templates)
    assert (templates / rows["trudov-dogovor-bg-ru.docx"]).read_bytes() == \
        (MASTERS / "trudov-dogovor-bg-ru.docx").read_bytes()
    used = conn.execute("SELECT placeholders FROM doc_template WHERE master_key='trudov-dogovor-bg-ru.docx'"
                        ).fetchone()[0].split(",")
    assert "case.leave_unit_ru" in used and "case.extra_leave_unit" in used
    assert (templates / rows["trudov-dogovor-bg-en.docx"]).read_bytes() == staff_en   # not a shipped version: kept
    conn.close()


def test_the_real_superseded_list_is_read(app):
    from docautomate import app as app_mod
    got = app_mod._superseded_masters()
    assert "trudov-dogovor-bg-ru.docx" in got and all(len(h) == 64 for h in got["trudov-dogovor-bg-ru.docx"])


# ---------------------------------------------------------------- B: one ЛНЧ notice for the form and the import

def test_import_reports_a_number_taken_as_lnch():
    spec = sm_import.EmployerSpec(name="ПРИМЕР ЕООД", eik="", address="гр. София", rep_name="Иван Тестов",
                                  rep_egn="1000000001")
    warnings = spec.warnings()
    assert any(sm_import.LNCH_ACCEPTED in w for w in warnings), warnings
    _, form_warnings = forms.check_employer({"eik": "", "rep_egn": "1000000001"})
    assert any(sm_import.LNCH_ACCEPTED in w for w in form_warnings), form_warnings


def test_the_lnch_helper_only_for_a_number_that_fails_as_егн():
    assert sm_import.accepted_as_lnch("1000000001")
    assert not sm_import.accepted_as_lnch("7501010010")    # a valid ЕГН
    assert not sm_import.accepted_as_lnch("12345")
    assert not sm_import.accepted_as_lnch("")


# ---------------------------------------------------------------- C: one count rule

def test_count_word_is_the_grammar_rule(monkeypatch):
    monkeypatch.setattr(grammar, "_count_bg", lambda n, one, many: f"grammar:{n}:{one}:{many}")
    assert lease_ops.count_word(1, "ден", "дни") == "grammar:1:ден:дни"
