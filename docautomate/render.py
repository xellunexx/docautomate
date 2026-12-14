"""Word template checking, filling and PDF conversion."""
from __future__ import annotations

import logging
import os
import platform
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import jinja2
from jinja2 import nodes
from jinja2.sandbox import SandboxedEnvironment
from docxtpl import DocxTemplate

from .context import PLACEHOLDERS, sample_context
from .pdf_overlay import PDFIUM_LOCK

log = logging.getLogger(__name__)

TOP_LEVEL = {"candidate", "employer", "position", "case", "today", "agency"}
_XML_PARTS = ("word/document.xml", "word/header", "word/footer")


def _jinja_env() -> jinja2.Environment:
    # Sandboxed: an uploaded template cannot reach Python internals (no code execution).
    # StrictUndefined: a misspelled tag fails loudly instead of printing nothing.
    return SandboxedEnvironment(undefined=jinja2.StrictUndefined, autoescape=True)


@dataclass
class TemplateCheck:
    ok: bool
    used: set[str] = field(default_factory=set)       # dotted placeholders used
    unknown: list[str] = field(default_factory=list)  # not in PLACEHOLDERS
    errors: list[str] = field(default_factory=list)


def _template_sources(tpl: DocxTemplate) -> list[str]:
    tpl.init_docx()
    out = []
    for part in tpl.docx.part.package.iter_parts():
        name = str(part.partname).lstrip("/")
        if name.startswith(_XML_PARTS) and name.endswith(".xml"):
            out.append(tpl.patch_xml(part.blob.decode("utf-8")))
    return out


def _collect(ast: nodes.Template) -> tuple[set[str], set[str]]:
    """Return (dotted names like 'candidate.name_cyr', bare top-level names)."""
    dotted, bare = set(), set()
    assigned = {n.name for n in ast.find_all(nodes.Name) if n.ctx in ("store", "param")}
    # Jinja's implicit `loop` variable is defined inside {% for %} bodies only
    in_loop = {id(n) for f in ast.find_all(nodes.For) for part in f.body for n in part.find_all(nodes.Name)
               if n.name == "loop"}
    for n in ast.find_all(nodes.Getattr):
        if isinstance(n.node, nodes.Name) and n.node.name in TOP_LEVEL - {"today"}:
            dotted.add(f"{n.node.name}.{n.attr}")
    for n in ast.find_all(nodes.Getitem):
        if isinstance(n.node, nodes.Name) and isinstance(n.arg, nodes.Const) and n.node.name in TOP_LEVEL:
            dotted.add(f"{n.node.name}.{n.arg.value}")
    for n in ast.find_all(nodes.Name):
        if n.ctx == "load" and n.name not in assigned and id(n) not in in_loop:
            bare.add(n.name)
    return dotted, bare


def check_template(path: Path) -> TemplateCheck:
    """Find every {{ tag }} in a .docx, report unknown or broken ones, and try a test fill."""
    res = TemplateCheck(ok=False)
    try:
        tpl = DocxTemplate(str(path))
        sources = _template_sources(tpl)
    except Exception as exc:  # not a docx, corrupted zip, …
        res.errors.append(f"Файлът не може да се отвори като Word (.docx): {exc}")
        return res

    env = _jinja_env()
    for src in sources:
        try:
            ast = env.parse(src)
        except jinja2.TemplateSyntaxError as exc:
            res.errors.append(f"Грешно поле или условие около: „{_snippet(src, exc.lineno)}“ – {exc.message}")
            continue
        dotted, bare = _collect(ast)
        res.used |= dotted
        for name in bare - TOP_LEVEL:
            # top-level placeholders without a dot (e.g. housing_workers) are listed in PLACEHOLDERS too
            (res.used.add if name in PLACEHOLDERS else res.unknown.append)(name)
        if "today" in bare:
            res.used.add("today")
    res.unknown += sorted(k for k in res.used if k not in PLACEHOLDERS)
    res.unknown = sorted(set(res.unknown))
    res.used = {k for k in res.used if k in PLACEHOLDERS}

    if not res.errors and not res.unknown:
        try:
            with tempfile.TemporaryDirectory() as tmp:
                fill_docx(path, sample_context(), Path(tmp) / "test.docx")
        except Exception as exc:
            res.errors.append(f"Пробното попълване не успя: {exc}")
    res.ok = not res.errors and not res.unknown
    return res


def _snippet(src: str, lineno: int | None) -> str:
    import re
    text = re.sub(r"<[^>]+>", "", src)
    lines = text.splitlines() or [text]
    line = lines[min(max((lineno or 1) - 1, 0), len(lines) - 1)]
    i = line.find("{")
    return (line[max(i - 20, 0): i + 60] if i >= 0 else line[:80]).strip()


def fill_docx(template: Path, ctx: dict, out: Path) -> Path:
    tpl = DocxTemplate(str(template))
    tpl.render(ctx, jinja_env=_jinja_env(), autoescape=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    tpl.save(str(out))
    return out


# ---------------------------------------------------------------- PDF

class PdfConverterMissing(RuntimeError):
    pass


def find_soffice() -> str | None:
    env = os.environ.get("DOCAUTOMATE_SOFFICE")
    if env and Path(env).exists():
        return env
    for name in ("soffice", "libreoffice"):
        p = shutil.which(name)
        if p:
            return p
    if platform.system() == "Windows":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
            p = Path(base) / "LibreOffice" / "program" / "soffice.exe"
            if p.exists():
                return str(p)
    return None


def _word_available() -> bool:
    if platform.system() != "Windows":
        return False
    try:
        import win32com.client  # noqa: F401  (pywin32)
        import winreg
        # pywin32 alone is not enough: Word must be installed (its COM class registered)
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application\CLSID"))
        return True
    except (ImportError, OSError):
        return False


def converter_name() -> str | None:
    if find_soffice():
        return "LibreOffice"
    if __import__("os").environ.get("DOCAUTOMATE_NO_PDF_COM") != "1" and _word_available():
        return "Microsoft Word"
    return None


FURNITURE_BAND = 0.09   # top and bottom share of the page where headers, footers and page numbers sit
# The only text a page may hold and still count as blank: a page number ("6", "- 6 -", "6/7", "Стр. 6 от 7").
PAGE_NUMBER_ONLY = re.compile(r"^\s*(?:(?:стр\.?|страница|page)\s*)?[-–—\s]*\d+(?:\s*(?:/|от|of)\s*\d+)?[-–—\s]*$",
                              re.IGNORECASE)


def _objects(page):
    """(is_text, (left, bottom, right, top)) for every object on the page; bounds None when unknown."""
    import ctypes
    import pypdfium2.raw as raw
    out = []
    for i in range(raw.FPDFPage_CountObjects(page.raw)):
        obj = raw.FPDFPage_GetObject(page.raw, i)
        lo, b, r, t = (ctypes.c_float() for _ in range(4))
        ok = raw.FPDFPageObj_GetBounds(obj, lo, b, r, t)
        kind = raw.FPDFPageObj_GetType(obj)
        out.append((kind == raw.FPDF_PAGEOBJ_TEXT, kind,
                    (lo.value, b.value, r.value, t.value) if ok else None))
    return out


def _page_is_blank(page, previous=None, number=None) -> bool:
    """Nothing but page furniture, positively identified:
    - text: at most a page number that IS this page's number (a "2026" in the footer is not), and only
      inside the header or footer band;
    - a drawing or image: inside the band AND repeated (same kind, same place) on the previous page (a letterhead
      logo or footer line is on every page; a signature or a stamp is not).
    Anything else keeps the page."""
    textpage = page.get_textpage()
    try:
        text = textpage.get_text_range()
    finally:
        textpage.close()
    if text.strip():
        m = PAGE_NUMBER_ONLY.match(text)
        if not m or number is None or int(re.search(r"\d+", text).group()) != number:
            return False
    _, height = page.get_size()
    top, bottom = height * (1 - FURNITURE_BAND), height * FURNITURE_BAND
    in_band = lambda bx: bx[1] >= top or bx[3] <= bottom
    before = [(k, bx) for is_text, k, bx in (_objects(previous) if previous is not None else [])
              if not is_text and bx]
    for is_text, kind, bx in _objects(page):
        if bx is None or not in_band(bx):
            return False                      # cannot place it, or it sits in the body of the page
        if not is_text and not any(k == kind and all(abs(a - c) <= 1 for a, c in zip(bx, o)) for k, o in before):
            return False                      # a drawing/image that the page before does not repeat
    return True


def trim_trailing_blank_pages(pdf: Path) -> int:
    """Remove empty pages at the END of a PDF. A converter may push the last empty paragraph of a
    document (Word always keeps one after a final table) onto a page of its own when its fonts measure a
    little differently from Word's. Blank pages inside the document are left alone; the first page is
    never removed. Returns how many pages were removed."""
    try:
        import pypdfium2 as pdfium
    except ImportError:          # optional dependency (requirements-ocr.txt): leave the PDF as it is
        return 0
    removed = 0
    with PDFIUM_LOCK:                 # pdfium is not thread-safe (one lock for every caller)
        doc = pdfium.PdfDocument(str(pdf))
        try:
            while len(doc) > 1 and _page_is_blank(doc[len(doc) - 1], doc[len(doc) - 2], len(doc)):
                doc.del_page(len(doc) - 1)
                removed += 1
            if removed:
                tmp = pdf.with_suffix(".trim.pdf")
                doc.save(str(tmp))
        finally:
            doc.close()
    if removed:
        tmp.replace(pdf)
    return removed


def to_pdf(docx_files: list[Path], outdir: Path) -> dict[Path, Path]:
    """Convert .docx files to PDF (see _convert), then drop blank pages a converter adds at the end."""
    result = _convert(docx_files, outdir)
    for pdf in result.values():
        try:
            trim_trailing_blank_pages(pdf)
        except Exception as exc:  # noqa: BLE001 - trimming is cosmetic: keep the converted PDF as it is
            log.warning("could not trim blank pages of %s: %s", pdf.name, exc)
            try:
                pdf.with_suffix(".trim.pdf").unlink(missing_ok=True)
            except OSError as exc2:   # e.g. still locked: a stray temp file must not lose the PDFs
                log.warning("could not remove %s: %s", pdf.with_suffix(".trim.pdf").name, exc2)
    return result


SOFFICE_TIMEOUT = 300   # seconds for one LibreOffice run (all files of a set); then its whole process tree is killed


def pdf_is_readable(pdf: Path) -> bool:
    """A complete PDF: opens and has at least one page (pdfium when installed, else header and end marker)."""
    try:
        if pdf.stat().st_size == 0:
            return False
        with open(pdf, "rb") as fh:
            if fh.read(5) != b"%PDF-":
                return False
            fh.seek(max(0, pdf.stat().st_size - 2048))
            tail = fh.read()
    except OSError:
        return False
    try:
        import pypdfium2 as pdfium
    except ImportError:          # optional dependency: the end-of-file marker is the best check left
        return b"%%EOF" in tail
    try:
        with PDFIUM_LOCK:
            doc = pdfium.PdfDocument(str(pdf))
            try:
                return len(doc) > 0
            finally:
                doc.close()
    except Exception:  # noqa: BLE001 - pdfium could not open it: not a usable document
        return False


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill the converter and every process it started (soffice -> oosplash -> soffice.bin)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=False)
        else:
            import signal
            os.killpg(proc.pid, signal.SIGKILL)   # its own session: the group id is the launcher's pid
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("could not kill the converter's process tree: %s", exc)
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        log.warning("converter process %s did not exit after kill", proc.pid)


def _run_converter(cmd: list[str], timeout: float) -> tuple[int, str]:
    """Run the converter in its own process group / session. Output goes to a file, not a pipe, so a
    grandchild that keeps the handle cannot make this wait. On timeout the whole tree is killed and
    RuntimeError is raised. Returns (exit code, the end of its error output)."""
    kw: dict = {}
    if os.name == "nt":
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kw["start_new_session"] = True
    with tempfile.TemporaryFile() as errf:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=errf, stderr=errf, **kw)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            raise RuntimeError(f"LibreOffice не завърши за {timeout:g} s и беше спрян.") from None
        except BaseException:
            _kill_tree(proc)
            raise
        errf.seek(0)
        err = errf.read()[-500:].decode("utf-8", "replace")
    return code, err


def _convert(docx_files: list[Path], outdir: Path) -> dict[Path, Path]:
    """Convert .docx files to PDF. Returns {docx: pdf} for every file that converted (may be partial;
    the caller reports the missing ones). Raises PdfConverterMissing, or RuntimeError if nothing converted."""
    outdir.mkdir(parents=True, exist_ok=True)
    soffice = find_soffice()
    result: dict[Path, Path] = {}
    if soffice:
        # LibreOffice writes into a scratch folder; a PDF reaches outdir only after it opens as a whole PDF,
        # so a file left half-written by a crashed or killed converter is never taken for a document
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile, \
                tempfile.TemporaryDirectory(dir=outdir, prefix=".convert-", ignore_cleanup_errors=True) as scratch:
            cmd = [soffice, f"-env:UserInstallation={Path(profile).as_uri()}", "--headless",
                   "--convert-to", "pdf", "--outdir", scratch, *map(str, docx_files)]
            code, err = _run_converter(cmd, SOFFICE_TIMEOUT)
            bad = []
            for f in docx_files:
                made = Path(scratch) / (f.stem + ".pdf")
                if not made.exists():
                    continue
                if not pdf_is_readable(made):
                    bad.append(made.name)
                    continue
                pdf = outdir / made.name
                os.replace(made, pdf)
                result[f] = pdf
        if code != 0:
            log.warning("LibreOffice exited with code %s (%d of %d PDF converted): %s",
                        code, len(result), len(docx_files), err)
        if bad:
            log.warning("LibreOffice left unreadable PDFs (discarded): %s", ", ".join(bad))
        if not result:
            raise RuntimeError(f"LibreOffice не създаде нито един PDF (код {code}). {err}")
        return result
    if __import__("os").environ.get("DOCAUTOMATE_NO_PDF_COM") != "1" and _word_available():
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        try:
            for f in docx_files:
                pdf = outdir / (f.stem + ".pdf")
                try:
                    doc = word.Documents.Open(str(f.resolve()), ReadOnly=True)
                    try:
                        doc.SaveAs2(str(pdf.resolve()), FileFormat=17)  # wdFormatPDF
                    finally:
                        doc.Close(False)
                    result[f] = pdf
                except Exception:  # one bad file must not lose the others
                    continue
        finally:
            word.Quit()
        if not result:
            raise RuntimeError("Microsoft Word не създаде нито един PDF.")
        return result
    raise PdfConverterMissing(
        "Няма програма за PDF. Инсталирайте LibreOffice (безплатно) или Microsoft Word с pywin32."
    )
