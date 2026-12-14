"""Battery 3, records group, round 6.

R5REC-3: the count's unit word ({{ case.leave_unit_en }} -> „days“) is a word of the sentence, not data. The master
generators printed every placeholder bold, so the BG/EN contract printed „21 **days**“. A unit placeholder now takes
the formatting of the text around it, in both generators, and no master may emphasise one differently from the text
before it.
R5REC-1: a corrected master reaches an existing installation only if the hash of its previous version is listed.
masters/superseded.json now records every released version of every master (oldest first, the current file last), so
a changed master fails a test until its new hash is appended - and appending keeps the old one listed. A git-backed
test checks that no released hash ever leaves the list.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import docx
import pytest
from docx.oxml.ns import qn

from docautomate import context

ROOT = Path(__file__).resolve().parent.parent
MASTERS = ROOT / "masters"
sys.path.insert(0, str(ROOT / "scripts"))
import build_masters  # noqa: E402
import derive_master  # noqa: E402

PH = re.compile(r"\{\{\s*([\w.]+)\s*\}\}")


def _bold(r) -> bool:
    rpr = r.find(qn("w:rPr"))
    b = rpr.find(qn("w:b")) if rpr is not None else None
    return b is not None and b.get(qn("w:val")) not in ("0", "false")


def _text(r) -> str:
    return "".join(t.text or "" for t in r.iter(qn("w:t")))


def _master_files():
    return sorted(p for p in MASTERS.rglob("*") if p.suffix in (".docx", ".pdf"))


# ---------------------------------------------------------------- R5REC-3: unit words keep the text's formatting

def test_plain_fields_are_the_unit_words():
    assert "case.leave_unit_en" in context.PLAIN_FIELDS and "case.notice_unit" in context.PLAIN_FIELDS
    assert "case.leave_days" not in context.PLAIN_FIELDS and "case.extra_leave_words_en" not in context.PLAIN_FIELDS
    assert context.PLAIN_FIELDS <= set(context.PLACEHOLDERS)


def test_no_master_emphasises_a_unit_word_differently_from_its_text():
    bad = []
    for path in _master_files():
        if path.suffix != ".docx":
            continue
        for p in docx.Document(str(path)).element.body.iter(qn("w:p")):
            runs = [r for r in p.iter(qn("w:r")) if _text(r)]
            for i, r in enumerate(runs):
                for m in PH.finditer(_text(r)):
                    if m.group(1) not in context.PLAIN_FIELDS:
                        continue
                    before = next((x for x in reversed(runs[:i]) if _text(x).strip() and "{{" not in _text(x)), None)
                    if before is not None and _bold(before) != _bold(r):
                        bad.append((path.relative_to(MASTERS).as_posix(), m.group(1)))
    assert not bad, bad


def _new_paragraph():
    d = docx.Document()
    p = d.add_paragraph()
    p.add_run("old text").font.size = docx.shared.Pt(10)
    return p


def test_build_masters_prints_data_bold_and_the_unit_plain():
    p = _new_paragraph()
    build_masters._set_segments(p, "The leave is {{ case.leave_days }} {{ case.leave_unit_en }}. More")
    got = [(r.text, bool(r.bold)) for r in p.runs]
    assert ("{{ case.leave_days }}", True) in got
    assert ("{{ case.leave_unit_en }}", False) in got
    assert all(r.font.size == docx.shared.Pt(10) for r in p.runs)       # the first run's formatting is kept


def test_build_masters_heading_stays_bold_throughout():
    p = _new_paragraph()
    build_masters._set_segments(p, "Term {{ case.contract_months }} {{ case.contract_unit_en }}", heading=True)
    assert all(r.bold for r in p.runs)


def test_derive_master_translation_prints_data_bold_and_the_unit_plain():
    p = _new_paragraph()
    new_p = derive_master._segments_paragraph(p._p, "Отпуск {{ case.leave_days }} {{ case.leave_unit_ru }}.")
    got = [(_text(r), _bold(r)) for r in new_p.iter(qn("w:r"))]
    assert ("{{ case.leave_days }}", True) in got
    assert ("{{ case.leave_unit_ru }}", False) in got


# ---------------------------------------------------------------- R5REC-1: every master change is recorded

def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _released() -> dict[str, list[str]]:
    return json.loads((MASTERS / "superseded.json").read_text(encoding="utf-8"))["released"]


def test_every_master_is_recorded_as_released_with_its_current_hash_last():
    released = _released()
    wrong = []
    for path in _master_files():
        rel = path.relative_to(MASTERS).as_posix()
        hashes = released.get(rel) or []
        if not hashes or hashes[-1] != _sha(path):
            wrong.append(f"{rel}: append {_sha(path)} to released[{rel!r}] in masters/superseded.json "
                         f"(keep the earlier hashes: they let start-up replace installed old copies)")
    assert not wrong, "\n".join(wrong)
    assert set(released) <= {p.relative_to(MASTERS).as_posix() for p in _master_files()}
    for rel, hashes in released.items():
        assert len(hashes) == len(set(hashes)) and all(re.fullmatch(r"[0-9a-f]{64}", h) for h in hashes), rel


def _git(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True)


def test_no_released_hash_ever_leaves_the_list():
    """Every hash a committed superseded.json listed (old format: "masters", new: "released") is still listed, so
    replacing a hash instead of appending one fails."""
    if shutil.which("git") is None or _git("rev-parse", "--git-dir").returncode != 0:
        pytest.skip("no git history here")
    commits = _git("log", "--format=%H", "--", "masters/superseded.json").stdout.decode().split()
    if not commits:
        pytest.skip("superseded.json has no history here")
    released = _released()
    lost = []
    for c in commits:
        old = json.loads(_git("show", f"{c}:masters/superseded.json").stdout.decode("utf-8"))
        for rel, hashes in {**old.get("masters", {}), **old.get("released", {})}.items():
            lost += [(c[:7], rel, h[:8]) for h in hashes if h not in released.get(rel, [])]
    assert not lost, lost


def test_every_committed_version_of_every_master_is_released():
    """Review R6REC-1 (measured): 7 masters had earlier committed versions missing from "released", so an
    installation still on one of those copies was never replaced. Every blob a master file ever had in git
    history must be listed (oldest first)."""
    if shutil.which("git") is None or _git("rev-parse", "--git-dir").returncode != 0:
        pytest.skip("no git history here")
    released = _released()
    missing = []
    for path in _master_files():
        rel = path.relative_to(MASTERS).as_posix()
        for c in _git("log", "--format=%H", "--", f"masters/{rel}").stdout.decode().split():
            blob = _git("show", f"{c}:masters/{rel}")
            if blob.returncode == 0:      # the commit that deleted or renamed it has no blob
                h = hashlib.sha256(blob.stdout).hexdigest()
                if h not in released.get(rel, []):
                    missing.append((rel, c[:7], h[:8]))
    assert not missing, missing


def test_superseded_versions_are_the_released_ones_but_the_current(app, tmp_path, monkeypatch):
    from docautomate import app as app_mod
    (tmp_path / "sm").mkdir()
    (tmp_path / "a.docx").write_bytes(b"a now")
    (tmp_path / "sm" / "a.docx").write_bytes(b"sm a now")
    h = lambda b: hashlib.sha256(b).hexdigest()   # noqa: E731
    (tmp_path / "superseded.json").write_text(json.dumps({"released": {
        "a.docx": [h(b"a 1"), h(b"a 2"), h(b"a now")],
        "sm/a.docx": [h(b"sm a 1"), h(b"sm a now")]}}), encoding="utf-8")
    monkeypatch.setattr(app_mod, "MASTERS_DIR", tmp_path)
    assert app_mod._superseded_masters() == {"a.docx": {h(b"a 1"), h(b"a 2"), h(b"sm a 1")}}


def test_a_master_changed_without_a_record_still_replaces_its_last_released_version(app, tmp_path, monkeypatch):
    """The current file's own hash is what is left out, not the last entry: if someone forgets to append, the
    version that was current is still replaced at the next start."""
    from docautomate import app as app_mod
    (tmp_path / "a.docx").write_bytes(b"a edited, not recorded")
    h = lambda b: hashlib.sha256(b).hexdigest()   # noqa: E731
    (tmp_path / "superseded.json").write_text(json.dumps({"released": {"a.docx": [h(b"a 1"), h(b"a 2")]}}),
                                              encoding="utf-8")
    monkeypatch.setattr(app_mod, "MASTERS_DIR", tmp_path)
    assert app_mod._superseded_masters() == {"a.docx": {h(b"a 1"), h(b"a 2")}}


def test_the_real_list_never_marks_a_current_master_as_superseded(app):
    from docautomate import app as app_mod
    got = app_mod._superseded_masters()
    for path in _master_files():
        assert _sha(path) not in got.get(path.name, set()), path
    assert len(got["trudov-dogovor-bg-en.docx"]) >= 4 and len(got["trudov-dogovor-bg-ru.docx"]) >= 2
