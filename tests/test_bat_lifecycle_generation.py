"""Battery group „lifecycle“: document generation must not lock the database while it converts, must leave no
untracked files behind when it fails, and must reserve its folder atomically (D5-01, S5-02, D5-02, D5-07, D5-08)."""
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from docautomate import pdf_overlay, render
from test_app import _employer, _id_from
from test_documents import VISA_FORM, _db, _fake_to_pdf, _worker


class _Killed(BaseException):
    """Stands in for a process kill / anything that escapes the per-template error handling."""


def _new_worker(client, app, iso3="IND"):
    eid = _id_from(client.post("/employers/new", data=_employer("ФИРМА ООД")))
    return _worker(client, app, eid, iso3, "3 години", residence_address="гр. София, ул. Жилищна 1")


def _gen_root(app) -> Path:
    return Path(app.config["DATA_DIR"]) / "generated"


def _untracked_folders(app):
    """Generation folders on disk that have no generation row."""
    c = _db(app)
    try:
        known = {r[0] for r in c.execute("SELECT folder FROM generation")}
    finally:
        c.close()
    root = _gen_root(app)
    if not root.exists():
        return []
    on_disk = {p.relative_to(root).as_posix() for p in root.glob("*/*") if p.is_dir()}
    return sorted(on_disk - known)


def test_other_writers_are_not_locked_out_while_documents_convert(client, app, monkeypatch):
    """D5-01 / S5-02: while the converter runs, another connection can write (no write transaction is open)."""
    cid = _new_worker(client, app)
    seen = {}
    convert = _fake_to_pdf([])

    def slow_pdf(files, outdir):
        other = sqlite3.connect(app.config["DATABASE"], timeout=0.3)
        try:
            other.execute("UPDATE settings SET value=value WHERE key='agency.phone'")
            other.commit()
            seen["write"] = "ok"
        except sqlite3.OperationalError as exc:
            seen["write"] = str(exc)
        finally:
            other.close()
        return convert(files, outdir)

    monkeypatch.setattr(render, "to_pdf", slow_pdf)
    r = client.post(f"/candidates/{cid}/generate", follow_redirects=True)
    assert seen["write"] == "ok", seen
    assert "Документите са генерирани" in r.data.decode()
    c = _db(app)
    try:
        gen = c.execute("SELECT id FROM generation").fetchall()
        assert len(gen) == 1
        files = c.execute("SELECT pdf_name, docx_name, error FROM generated_file WHERE generation_id=?",
                          (gen[0][0],)).fetchall()
        assert files and all(f["pdf_name"] and f["docx_name"].startswith("docx/") for f in files
                             if not f["error"]), [dict(f) for f in files]
    finally:
        c.close()


def test_a_failed_generation_leaves_no_folder_behind(client, app, monkeypatch):
    """D5-02: anything that escapes after the folder was made removes the folder (no files outside history)."""
    cid = _new_worker(client, app)

    def killed(files, outdir):
        raise _Killed()

    monkeypatch.setattr(render, "to_pdf", killed)
    with pytest.raises(_Killed):
        client.post(f"/candidates/{cid}/generate")
    assert _untracked_folders(app) == []
    c = _db(app)
    try:
        assert c.execute("SELECT count(*) FROM generation").fetchone()[0] == 0
    finally:
        c.close()


def test_the_generation_folder_is_reserved_atomically(client, app, monkeypatch):
    """D5-07: when another request takes the same folder between the check and the create, the next free name
    is used instead of crashing with FileExistsError."""
    monkeypatch.setattr(render, "to_pdf", _fake_to_pdf([]))
    fixed = datetime(2026, 12, 14, 5, 25, 19)

    class _Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed

    import docautomate.app as app_mod
    monkeypatch.setattr(app_mod, "datetime", _Frozen)
    cid = _new_worker(client, app)
    client.post(f"/candidates/{cid}/generate")
    orig_exists = Path.exists

    def racing_exists(self):
        # the other request's folder is not visible yet at check time (it is made right after the check)
        if self.parent.parent.name == "generated" and self.name.startswith("2026-12-14_052519"):
            return False
        return orig_exists(self)

    monkeypatch.setattr(Path, "exists", racing_exists)
    client.post(f"/candidates/{cid}/generate")
    monkeypatch.setattr(Path, "exists", orig_exists)
    c = _db(app)
    try:
        folders = [r[0] for r in c.execute("SELECT folder FROM generation ORDER BY id")]
    finally:
        c.close()
    assert len(folders) == 2 and len(set(folders)) == 2, folders
    assert folders[1].endswith("2026-12-14_052519-2"), folders


def test_overlay_output_is_not_left_half_written(client, app, monkeypatch):
    """D5-08: a PDF form whose save fails leaves no partial file at its final name."""
    monkeypatch.setattr(render, "to_pdf", _fake_to_pdf([]))
    import pypdfium2 as pdfium

    def broken_save(self, dest, *a, **k):
        Path(dest).write_bytes(b"%PDF-1.7 partial")
        raise OSError("disk full")

    monkeypatch.setattr(pdfium.PdfDocument, "save", broken_save)
    cid = _new_worker(client, app, iso3="UZB")
    client.post(f"/candidates/{cid}/interview-docs")
    c = _db(app)
    try:
        rows = c.execute("SELECT f.template_name, f.pdf_name, f.docx_name, f.error, g.folder FROM generated_file f"
                         " JOIN generation g ON g.id=f.generation_id").fetchall()
    finally:
        c.close()
    form = next(r for r in rows if r["template_name"] == VISA_FORM)
    assert "disk full" in form["error"] and not form["pdf_name"]
    folder = _gen_root(app) / form["folder"]
    tracked = {r["pdf_name"] for r in rows} | {r["docx_name"] for r in rows}
    stray = [p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()
             and p.relative_to(folder).as_posix() not in tracked]
    assert stray == [], stray


def test_interview_attachments_are_not_orphaned_when_copying_fails(client, app, monkeypatch):
    """D5-08: a copy that fails partway removes the files already copied (their rows are rolled back)."""
    monkeypatch.setattr(render, "to_pdf", _fake_to_pdf([]))
    cid = _new_worker(client, app, iso3="UZB")
    import docautomate.app as app_mod
    real_copy = shutil.copy2
    calls = []

    def flaky_copy(src, dst, *a, **k):
        calls.append(dst)
        if len(calls) == 2:
            raise OSError("source vanished")
        return real_copy(src, dst, *a, **k)

    monkeypatch.setattr(app_mod.shutil, "copy2", flaky_copy)
    with pytest.raises(OSError):
        client.post(f"/candidates/{cid}/interview-docs")
    monkeypatch.setattr(app_mod.shutil, "copy2", real_copy)
    att_dir = Path(app.config["DATA_DIR"]) / "attachments"
    left = sorted(p.name for p in att_dir.glob(f"worker-{cid}-gen-*")) if att_dir.exists() else []
    c = _db(app)
    try:
        rows = c.execute("SELECT count(*) FROM attachment WHERE owner_id=? AND category='visa_interview'",
                         (cid,)).fetchone()[0]
    finally:
        c.close()
    assert rows == 0 and left == [], (rows, left)
