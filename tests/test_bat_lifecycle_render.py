"""Battery group „lifecycle“: the LibreOffice run (D5-04, S5-04, D5-06). A fake converter stands in for soffice;
it has the same shape (a launcher that starts a child which outlives it), so no LibreOffice is needed."""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from docautomate import render

CHILD = """
import os, sys, time
open(sys.argv[1], "w").write(str(os.getpid()))
time.sleep(25)
"""

FAKE_CONVERTER = """
import os, sys, shutil
args = sys.argv[1:]
out = args[args.index("--outdir") + 1]
for a in args:
    if a.endswith(".docx"):
        dest = os.path.join(out, os.path.splitext(os.path.basename(a))[0] + ".pdf")
        src = os.environ.get("FAKE_PDF_SRC")
        if src:
            shutil.copy(src, dest)
        else:
            open(dest, "wb").write(b"%PDF-1.4\\n1 0 obj << /Type /Catalog")   # cut off mid-write
sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
"""


def _alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)       # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            k32.GetExitCodeProcess(h, ctypes.byref(code))
            return code.value == 259                  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _launcher(tmp_path, body_lines) -> Path:
    if os.name == "nt":
        p = tmp_path / "fake_soffice.bat"
        p.write_text("@echo off\r\n" + "\r\n".join(body_lines) + "\r\n", encoding="ascii")
    else:
        p = tmp_path / "fake_soffice.sh"
        p.write_text("#!/bin/sh\n" + "\n".join(body_lines) + "\n", encoding="ascii")
        p.chmod(0o755)
    return p


def test_a_hung_converter_is_killed_with_its_whole_process_tree(tmp_path, monkeypatch):
    child = tmp_path / "child.py"
    child.write_text(CHILD, encoding="ascii")
    py, pids = sys.executable, [tmp_path / "bg.pid", tmp_path / "fg.pid"]
    if os.name == "nt":
        body = [f'start "" /b "{py}" "{child}" "{pids[0]}"', f'"{py}" "{child}" "{pids[1]}"']
    else:
        body = [f'"{py}" "{child}" "{pids[0]}" &', f'"{py}" "{child}" "{pids[1]}"']
    monkeypatch.setenv("DOCAUTOMATE_SOFFICE", str(_launcher(tmp_path, body)))
    monkeypatch.setattr(render, "SOFFICE_TIMEOUT", 3, raising=False)
    docx = tmp_path / "a.docx"
    docx.write_bytes(b"x")
    started = time.monotonic()
    try:
        with pytest.raises(Exception) as info:
            render._convert([docx], tmp_path / "out")
        elapsed = time.monotonic() - started
        assert elapsed < 15, f"the timeout did not stop the run: {elapsed:.1f} s ({info.value!r})"
        for _ in range(50):
            if all(p.exists() for p in pids):
                break
            time.sleep(0.1)
        alive = []
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            alive = [int(p.read_text()) for p in pids if p.exists() and _alive(int(p.read_text()))]
            if not alive:
                break
            time.sleep(0.2)
        assert alive == [], f"converter children outlived the timeout: {alive}"
    finally:   # never leave a test process behind
        for p in pids:
            if p.exists() and _alive(int(p.read_text())):
                if os.name == "nt":
                    subprocess.run(["taskkill", "/F", "/PID", p.read_text()], capture_output=True)
                else:
                    os.kill(int(p.read_text()), 9)


def _fake_converter(tmp_path, monkeypatch):
    script = tmp_path / "fake_converter.py"
    script.write_text(FAKE_CONVERTER, encoding="ascii")
    args = "%*" if os.name == "nt" else '"$@"'
    monkeypatch.setenv("DOCAUTOMATE_SOFFICE", str(_launcher(tmp_path, [f'"{sys.executable}" "{script}" {args}'])))


def test_a_truncated_pdf_from_a_failed_run_is_not_taken_as_converted(tmp_path, monkeypatch):
    _fake_converter(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_EXIT", "1")
    monkeypatch.delenv("FAKE_PDF_SRC", raising=False)
    docx = tmp_path / "doc.docx"
    docx.write_bytes(b"x")
    out = tmp_path / "out"
    with pytest.raises(RuntimeError):
        render._convert([docx], out)
    assert not (out / "doc.pdf").exists()


def test_a_whole_pdf_is_converted(tmp_path, monkeypatch):
    pdfium = pytest.importorskip("pypdfium2")
    src = tmp_path / "good.pdf"
    d = pdfium.PdfDocument.new()
    d.new_page(200, 200)
    d.save(str(src))
    d.close()
    _fake_converter(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_EXIT", "0")
    monkeypatch.setenv("FAKE_PDF_SRC", str(src))
    docx = tmp_path / "doc.docx"
    docx.write_bytes(b"x")
    out = tmp_path / "out"
    result = render._convert([docx], out)
    assert result == {docx: out / "doc.pdf"} and render.pdf_is_readable(out / "doc.pdf")
    assert [p.name for p in out.iterdir()] == ["doc.pdf"]      # the scratch folder is gone
