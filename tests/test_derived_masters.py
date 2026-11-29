"""Masters made from the client's own Word files (scripts/derive_master.py) must keep her formatting.
The layout signature next to each spec was taken from the master at derive time, after the derive
step proved it equal to her file (page, margins, alignment, lists, indents, spacing)."""
import json
import sys
from pathlib import Path

from docx import Document

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import derive_master as dm  # noqa: E402
from docautomate import render  # noqa: E402
from docautomate.context import sample_context  # noqa: E402

SPECS = sorted((ROOT / "masters" / "derive").glob("*.json"))
SPECS = [p for p in SPECS if not p.name.endswith(".layout.json")]


def test_there_is_at_least_one_derived_master():
    assert any(json.loads(p.read_text(encoding="utf-8"))["master"] == "invitation-letter.docx" for p in SPECS)


def test_derived_masters_keep_the_recorded_layout():
    for spec_path in SPECS:
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        master = ROOT / "masters" / spec["master"]
        expected = json.loads(spec_path.with_suffix(".layout.json").read_text(encoding="utf-8"))
        assert dm.layout_signature(Document(str(master))) == expected, spec["master"]


def test_derived_masters_have_no_marker_colour_and_only_known_placeholders():
    for spec_path in SPECS:
        master = ROOT / "masters" / json.loads(spec_path.read_text(encoding="utf-8"))["master"]
        cp = Document(str(master)).core_properties
        assert cp.author == cp.last_modified_by == "Docautomate"   # no real person in the file properties
        xml = Document(str(master)).element.xml
        assert 'w:val="EE0000"' not in xml and 'w:val="FF0000"' not in xml
        check = render.check_template(master)
        assert not check.unknown and not check.errors, (master.name, check.unknown, check.errors)


def test_invitation_letter_keeps_her_layout_after_filling(tmp_path):
    out = render.fill_docx(ROOT / "masters" / "invitation-letter.docx", sample_context(), tmp_path / "inv.docx")
    d = Document(str(out))
    assert (int(d.sections[0].page_width), int(d.sections[0].page_height)) == (7560310, 10692130)  # A4
    sig = dm.layout_signature(d)
    assert [p["jc"] for p in sig["paragraphs"][:3]] == ["right", "right", "right"]       # To / From / Date
    assert sum(p["list"] for p in sig["paragraphs"]) == 8                               # the bullet list
    text = "\n".join(p.text for p in d.paragraphs)
    assert "{{" not in text and "Article 24i" in text and "Covered by the employee" in text
    # the worker's Latin name is bold where her letter has the name bold
    runs = [r for p in d.paragraphs for r in p.runs if sample_context()["candidate"]["name_lat"] in r.text]
    assert runs and all(r.bold for r in runs)


def test_replace_span_puts_the_value_in_the_run_of_its_first_letter():
    d = Document()
    p = d.add_paragraph()
    p.add_run("We, ")
    p.add_run('"')            # a quote mark in its own plain run
    b = p.add_run('ACME" OOD')
    b.bold = True
    p.add_run(", rest")
    full = p.text
    start, end = full.index('"'), full.index(", rest")
    dm.replace_span(p, start, end, "{{ employer.name }}")
    assert p.text == "We, {{ employer.name }}, rest"
    assert [r.text for r in p.runs if r.bold] == ["{{ employer.name }}"]


def test_housing_declaration_keeps_her_layout_after_filling(tmp_path):
    ctx = sample_context()
    out = render.fill_docx(ROOT / "masters" / "deklaracia-zhilishte.docx", ctx, tmp_path / "zh.docx")
    d = Document(str(out))
    text = "\n".join(p.text for p in d.paragraphs)
    assert "{{" not in text and "ДЕКЛАРАТОР" in text and "чл.313 от НК" in text
    sig = dm.layout_signature(d)
    assert sig["paragraphs"][0]["jc"] == "center" and sig["paragraphs"][2]["jc"] == "center"   # title, intro
    bold = {r.text for p in d.paragraphs for r in p.runs if r.bold}
    for value in (ctx["employer"]["rep_name"], ctx["employer"]["name"], ctx["candidate"]["passport_no"]):
        assert any(value in b for b in bold), value          # the data is bold, as in her declaration
    assert "Аз, " + ctx["employer"]["rep_dolupodpisan"].lower() in text   # lower case after "Аз,"


def test_working_conditions_declaration_has_the_worker_name_bold(tmp_path):
    """Client's note on this declaration: "може ли и тук да е болднато" - the worker's name bold, as in her file."""
    ctx = sample_context()
    out = render.fill_docx(ROOT / "masters" / "deklaracia-usloviya-na-trud.docx", ctx, tmp_path / "us.docx")
    d = Document(str(out))
    name = ctx["candidate"]["name_cyr"]
    runs = [r for p in d.paragraphs for r in p.runs if name in r.text]
    assert runs and all(r.bold for r in runs)
    # the title (г-н/г-жа) bold too, by the operator's request; the text before it stays plain
    para = [p for p in d.paragraphs if name in p.text][0]
    title = [r for r in para.runs if r.text.strip() == str(ctx["candidate"]["title"])]
    assert title and all(r.bold for r in title)
    assert not [r for r in para.runs if "заплащане на" in r.text and r.bold]
    assert "{{" not in "\n".join(p.text for p in d.paragraphs)


def test_zayavlenie_takes_the_agency_details_where_the_client_marked_them(tmp_path):
    """Client's note: the yellow spots are always the agency's own details, not the employer's or worker's."""
    m = ROOT / "masters" / "zayavlenie-prilozhenie-3a.docx"
    used = render.check_template(m).used
    assert {"agency.phone", "agency.email", "agency.rep_name", "case.notification_email"} <= used
    assert "candidate.phone" not in used                      # contact phone is the agency's
    assert "employer.phone" not in used and "employer.email" not in used
    ctx = sample_context()
    out = render.fill_docx(m, ctx, tmp_path / "z.docx")
    text = "\n".join(p.text for p in dm.all_paragraphs(Document(str(out))))
    assert "contact phone " + ctx["agency"]["phone"] in text
    assert "Клас професии: " + ctx["position"]["occupation_class"] in text
    rels = Document(str(out)).part.rels.values()
    assert not [r for r in rels if r.is_external and "mailto" in r.target_ref]   # no stale e-mail link


def test_leak_gate_sees_a_value_split_over_runs(tmp_path):
    import docx
    d = docx.Document()
    p = d.add_paragraph()
    p.add_run("Ivan ")
    p.add_run("Petrov").bold = True
    out = tmp_path / "split.docx"
    d.save(str(out))
    assert "Ivan Petrov" not in dm._package_text(out)        # the raw XML hides it between run tags
    assert "Ivan Petrov" in dm._package_paragraph_text(out)  # the gate's joined text finds it


def test_leak_gate_reads_any_namespace_prefix(tmp_path):
    import zipfile
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    xml = (f'<x:document xmlns:x="{ns}"><x:body><x:p><x:r><x:t xml:space="preserve">Ivan </x:t></x:r>'
           '<x:r><x:t>Petrov</x:t></x:r></x:p></x:body></x:document>')
    out = tmp_path / "prefix.docx"
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("word/document.xml", xml)
    assert "Ivan Petrov" in dm._package_paragraph_text(out)


def test_leak_gate_refuses_a_part_it_cannot_read(tmp_path):
    import pytest
    import zipfile
    out = tmp_path / "broken.docx"
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("word/document.xml", "<w:document><w:p>")   # not well-formed
    with pytest.raises(SystemExit):
        dm.leak_gate(out, ["Ivan Petrov"])


def test_failed_gate_leaves_no_master_behind(tmp_path, monkeypatch):
    import docx
    import pytest
    ref = tmp_path / "hers.docx"
    d = docx.Document()
    d.add_paragraph("Name: Ivan Petrov")
    d.save(str(ref))
    spec = tmp_path / "t.json"
    spec.write_text('{"master": "gate-test.docx", "paragraphs": [{"index": 0, "pattern": "Name: (?P<n>.+)",'
                    ' "fields": {"n": "candidate.name_lat"}}]}', encoding="utf-8")
    monkeypatch.setattr(dm, "ROOT", tmp_path)
    (tmp_path / "masters").mkdir()
    def refuse(*_a):
        raise SystemExit("unreadable")
    monkeypatch.setattr(dm, "leak_gate", refuse)
    with pytest.raises(SystemExit):
        dm.derive(spec, ref)
    assert not (tmp_path / "masters" / "gate-test.docx").exists()


def test_derive_end_to_end_refuses_a_split_leftover_value(tmp_path, monkeypatch):
    import docx
    import pytest
    ref = tmp_path / "hers.docx"
    d = docx.Document()
    d.add_paragraph("Name: Ivan Petrov")           # the slot: replaced by a placeholder
    p = d.add_paragraph()                          # the same name again, split over two runs: not a slot
    p.add_run("Signed: Ivan ")
    p.add_run("Petrov").bold = True
    d.save(str(ref))
    spec = tmp_path / "t.json"
    spec.write_text('{"master": "split.docx", "paragraphs": [{"index": 0, "pattern": "Name: (?P<n>.+)",'
                    ' "fields": {"n": "candidate.name_lat"}}]}', encoding="utf-8")
    monkeypatch.setattr(dm, "ROOT", tmp_path)
    (tmp_path / "masters").mkdir()
    with pytest.raises(SystemExit, match="still present"):
        dm.derive(spec, ref)                       # the real gate, no stubs
    assert list((tmp_path / "masters").iterdir()) == []


def test_90_day_contracts_are_her_form_beside_the_translation(tmp_path):
    """Her BG 90-day form in the left column (her paragraphs, her formatting), the translation in the right one,
    clause by clause in the same row; data bold in the translation; signatures split by party."""
    ctx = sample_context()
    for suffix, label, emp in (("bg-ru", "РАБОТОДАТЕЛЬ", "{{ employer.name }}"),
                               ("bg-en", "EMPLOYER", "{{ employer.name_en }}")):
        master = ROOT / "masters" / f"trudov-dogovor-90-{suffix}.docx"
        d = Document(str(master))
        assert len(d.tables) == 1 and len(d.tables[0].columns) == 2
        rows = d.tables[0].rows
        assert len(rows) == 52                                    # one row per paragraph of her form
        left = [r.cells[0].text for r in rows]
        assert left[0] == "ТРУДОВ ДОГОВОР" and "чл. 68 ал.1 т. 1" in left[9]
        assert emp in rows[7].cells[1].text and label in rows[50].cells[0].text
        assert "РАБОТНИК (СЛУЖИТЕЛ)" in rows[50].cells[1].text and "РАБОТНИК (СЛУЖИТЕЛ)" not in left[50]
        assert "{{" not in "".join(p.text for p in d.paragraphs)  # nothing outside the table
        out = render.fill_docx(master, ctx, tmp_path / f"{suffix}.docx")
        filled = Document(str(out)).tables[0]
        text = "\n".join(c.text for r in filled.rows for c in r.cells)
        assert "{{" not in text and ctx["candidate"]["passport_no"] in filled.rows[9].cells[1].text
        runs = [r for p in filled.rows[9].cells[1].paragraphs for r in p.runs
                if ctx["candidate"]["passport_no"] in r.text]
        assert runs and all(r.bold for r in runs)
