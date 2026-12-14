"""Smoke tests for the command-line scripts the README and the docstrings tell people to run (battery D10-02,
D10-09). No network: Airtable is replaced by read-only fakes; no PDF converter: render.to_pdf is replaced."""
import importlib.util
import sqlite3
from pathlib import Path

import pytest
from docx import Document

from docautomate import airtable_files, airtable_sync, importer, mailer, render
from docautomate.app import create_app

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _script(name):
    spec = importlib.util.spec_from_file_location(f"bat_kit_{name}", SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- make_demo.py (README: "Пример с измислени данни")
@pytest.fixture
def demo_env(monkeypatch):
    # make_demo switches the background workers off in os.environ; monkeypatch puts the old values back
    monkeypatch.setenv("DOCAUTOMATE_NO_MAILER", "")
    monkeypatch.setenv("DOCAUTOMATE_NO_AIRTABLE", "")
    started = []
    monkeypatch.setattr(mailer, "start_scheduler", lambda *a, **k: started.append("mailer"))
    monkeypatch.setattr(airtable_sync, "start", lambda *a, **k: started.append("airtable"))
    return started


def test_make_demo_generates_one_case(tmp_path, monkeypatch, demo_env):
    def fake_pdf(files, outdir):
        out = {}
        for f in files:
            pdf = Path(outdir) / (Path(f).stem + ".pdf")
            pdf.write_bytes(b"%PDF-1.4 demo")
            out[f] = pdf
        return out

    monkeypatch.setattr(render, "to_pdf", fake_pdf)
    data = tmp_path / "demo-data"
    assert _script("make_demo").main([str(data)]) == 0
    assert demo_env == []                                   # no e-mail scheduler, no Airtable reader
    conn = sqlite3.connect(data / "docautomate.db")
    gen = conn.execute("SELECT id, folder FROM generation").fetchall()
    assert len(gen) == 1
    files = conn.execute("SELECT pdf_name, error FROM generated_file WHERE generation_id=?", (gen[0][0],)).fetchall()
    conn.close()
    assert files and all(pdf for pdf, _ in files)
    assert list((data / "generated" / gen[0][1]).glob("*.pdf"))
    # a second run reuses the demo case and makes a second set
    assert _script("make_demo").main([str(data)]) == 0


def test_make_demo_reports_a_pdf_failure_with_exit_1(tmp_path, monkeypatch, demo_env):
    def no_converter(files, outdir):
        raise RuntimeError("няма конвертор")

    monkeypatch.setattr(render, "to_pdf", no_converter)
    assert _script("make_demo").main([str(tmp_path / "demo-data")]) == 1


# ---------------------------------------------------------------- spec_from_master.py
def _docx(path, *paras):
    d = Document()
    for p in paras:
        d.add_paragraph(p)
    d.save(path)
    return path


def test_spec_from_master_marks_the_placeholders_as_data_spots(tmp_path):
    import json
    import re
    sfm = _script("spec_from_master")
    ref = _docx(tmp_path / "ref.docx", "Заглавие на документа", "Работникът Измислен Измисленов работи тук.")
    mas = _docx(tmp_path / "master.docx", "Заглавие на документа", "Работникът {{ name_cyr }} работи тук.")
    out = tmp_path / "spec.json"
    sfm.main(ref, mas, out)
    spec = json.loads(out.read_text(encoding="utf-8"))
    assert spec["master"] == "master.docx" and len(spec["paragraphs"]) == 1
    para = spec["paragraphs"][0]
    assert para["index"] == 1 and [f["text"] for f in para["fields"].values()] == ["{{ name_cyr }}"]
    assert re.fullmatch(para["pattern"], "Работникът Измислен Измисленов работи тук.")
    assert "Измислен" not in out.read_text(encoding="utf-8")          # no value from her file in the spec


def test_spec_from_master_stops_on_a_wording_change(tmp_path):
    sfm = _script("spec_from_master")
    ref = _docx(tmp_path / "ref.docx", "Срокът е една година.")
    mas = _docx(tmp_path / "master.docx", "Срокът е две години.")
    with pytest.raises(SystemExit, match="wording differs"):
        sfm.main(ref, mas, tmp_path / "spec.json")
    assert not (tmp_path / "spec.json").exists()


# ---------------------------------------------------------------- import_airtable_files.py main()
class _ReadOnlySession:
    def __init__(self):
        self.methods = []

    def get(self, url, **k):
        self.methods.append("GET")
        raise AssertionError("a dry run downloads nothing")

    def post(self, *a, **k):
        raise AssertionError("write attempted")
    patch = put = delete = request = post


@pytest.fixture
def iaf(monkeypatch):
    mod = _script("import_airtable_files")
    monkeypatch.setattr(mod, "load_dotenv", lambda *a, **k: None)     # never the real .env in a test
    return mod


def test_import_files_without_a_token_stops_with_2(iaf, tmp_path, capsys):
    assert iaf.main(["--data-dir", str(tmp_path)]) == 2
    assert "AIRTABLE_TOKEN" in capsys.readouterr().err


def test_import_files_with_an_unknown_group_stops_with_2(iaf, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AIRTABLE_TOKEN", "fake-token")
    assert iaf.main(["--fields", "passport,nesashtestvuvasht", "--data-dir", str(tmp_path)]) == 2
    assert "nesashtestvuvasht" in capsys.readouterr().err


def test_import_files_dry_run_counts_and_writes_nothing(iaf, tmp_path, monkeypatch, capsys):
    import requests
    data = tmp_path / "data"
    create_app(data_dir=data, testing=True)
    conn = sqlite3.connect(data / "docautomate.db")
    conn.execute("INSERT INTO candidate (name_cyr, airtable_id) VALUES ('Файлов', 'recF')")
    eid = conn.execute("INSERT INTO employer (name) VALUES ('АЛФА ООД')").lastrowid
    conn.commit()
    conn.close()
    monkeypatch.setenv("AIRTABLE_TOKEN", "fake-token")
    workers = [{"_id": "recF", "Паспорт и свидетелство": [{"id": "attX", "url": "https://example/x",
                                                          "filename": "pas.pdf", "size": 13}]}]
    reqs = [{"_id": "rq1", "Job Title": "Алфа ООД", "Department": "Нова длъжност",
             "ЗАЯВКА": [{"id": "attQ", "url": "https://example/q", "filename": "zayavka.pdf"}]}]
    monkeypatch.setattr(importer, "fetch_airtable", lambda *a, **k: workers)
    monkeypatch.setattr(airtable_files, "fetch_requests", lambda *a, **k: reqs)
    session = _ReadOnlySession()
    monkeypatch.setattr(requests, "Session", lambda: session)
    assert iaf.main(["--dry-run", "--data-dir", str(data)]) == 0
    out = capsys.readouterr().out
    assert "ПРОБА" in out and session.methods == []
    conn = sqlite3.connect(data / "docautomate.db")
    assert conn.execute("SELECT count(*) FROM attachment").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM audit_log WHERE entity='attachment'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM airtable_file").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM position WHERE employer_id=?", (eid,)).fetchone()[0] == 0
    conn.close()
    folder = data / "attachments"
    assert not folder.exists() or not any(folder.iterdir())


# ---------------------------------------------------------------- requirements-lock.txt (battery D10-08)
def test_lock_pins_every_requirement_within_its_range():
    """Every package of requirements.txt is pinned in the lock, and the pinned version is one requirements.txt
    allows. (Whether the lock equals this machine's packages: scripts/lock_requirements.py --check.)"""
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
    lsr = _script("lock_requirements")
    pins = {}
    for line in lsr.LOCK.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            req = Requirement(line)
            (spec,) = req.specifier
            assert spec.operator == "==", line
            pins[canonicalize_name(req.name)] = spec.version
    top = lsr._top_level(lsr.SOURCE)
    assert top
    for req in top:
        key = canonicalize_name(req.name)
        assert key in pins, req.name
        assert req.specifier.contains(pins[key], prereleases=True), (req.name, pins[key], str(req.specifier))
