"""PDF overlay masters: an official PDF form without form fields, filled by drawing the data on its lines
and boxes.

A master of this kind is a file that ends in .pdf plus a sidecar map <name>.fields.json next to it:
    {"fields": [{"page": 1, "x": 125, "y": 587, "width": 300, "size": 9, "source": "candidate.surname_lat"},
                {"page": 1, "x": 52.6, "y": 288.6, "size": 9, "tick_if": ["candidate.gender", "M"]},
                {"page": 2, "x": 52.6, "y": 248.6, "size": 9, "tick": true},
                {"page": 3, "x": 54, "y": 272, "width": 510, "lines": 2,
                 "parts": [{"source": "employer.name"}, {"source": "employer.eik", "prefix": "ЕИК "}]}]}
page is 1-based; x, y are PDF points from the bottom-left corner (y = the text baseline); width is the room
on the line (text shrinks down to min_size to fit, and wraps when "lines" > 1). A value that is empty prints
nothing (no dots): the form stays blank there. "tick_if" draws an X when the value equals the given one;
"tick" draws a constant X. Text still wider than its room at min_size is drawn anyway and reported (the
field's "q" label + „не се побира – проверете на ръка“), so generation can tell the operator to check it.

Rendering: reportlab draws one overlay page per form page with an embedded TrueType font (Cyrillic), then
pdfium places each overlay page onto the form page as a form XObject. pdfium is not thread-safe: every
pypdfium2 user in the application holds PDFIUM_LOCK.
"""
from __future__ import annotations

import io
import json
import os
import threading
from pathlib import Path

from .context import Blank, flatten

# The one lock for every pypdfium2 caller in the application (render, mrz, attachment previews, this module).
PDFIUM_LOCK = threading.RLock()

# Liberation Sans is installed on the Linux server; Arial (same metrics) on Windows.
FONT_PATHS = ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
              "C:/Windows/Fonts/arial.ttf")
FONT_NAME = "DocautomateSans"
DEFAULT_SIZE = 9
DEFAULT_MIN_SIZE = 5
TICK = "X"


def is_overlay_master(path) -> bool:
    return Path(path).suffix.lower() == ".pdf"


def map_path(template: Path) -> Path:
    """The sidecar map of a PDF master: same folder, <stem>.fields.json."""
    template = Path(template)
    return template.with_name(template.stem + ".fields.json")


def load_map(template: Path) -> list[dict]:
    path = map_path(template)
    if not path.exists():
        raise RuntimeError(f"Липсва картата на полетата на PDF бланката ({path.name}).")
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["fields"] if isinstance(data, dict) else data


def install_map(master: Path, templates_dir: Path) -> set[str]:
    """Copy the sidecar map of `master` next to the installed template (where generation reads it).
    Returns the context keys the map reads."""
    src = map_path(master)
    dst = map_path(Path(templates_dir) / Path(master).name)
    dst.write_bytes(src.read_bytes())
    return used_keys(load_map(Path(templates_dir) / Path(master).name))


def _sources(field: dict) -> list[str]:
    keys = []
    if field.get("source"):
        keys.append(field["source"])
    if field.get("tick_if"):
        keys.append(field["tick_if"][0])
    keys += [p["source"] for p in field.get("parts", []) if p.get("source")]
    return keys


def used_keys(fields: list[dict]) -> set[str]:
    """Every context key the map reads (shown as the template's placeholders, used for 'липсват N')."""
    return {k for f in fields for k in _sources(f)}


def _text(v) -> str:
    if v is None or isinstance(v, Blank) or isinstance(v, (list, dict)):
        return ""
    return str(v).strip()


def field_text(field: dict, flat: dict) -> str:
    """The text a field prints; '' when its value is missing."""
    if field.get("tick"):
        return TICK
    if field.get("tick_if"):
        key, want = field["tick_if"]
        return TICK if _text(flat.get(key)) == str(want) else ""
    if field.get("parts"):
        out = []
        for p in field["parts"]:
            v = _text(flat.get(p.get("source"))) if p.get("source") else ""
            if v:
                out.append(p.get("prefix", "") + v + p.get("suffix", ""))
        return field.get("separator", ", ").join(out)
    return _text(flat.get(field.get("source")))


_font_lock = threading.Lock()


def font_name() -> str:
    """Register the embedded TrueType font once; error in Bulgarian when none is installed."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    with _font_lock:
        if FONT_NAME in pdfmetrics.getRegisteredFontNames():
            return FONT_NAME
        for p in FONT_PATHS:
            if Path(p).exists():
                pdfmetrics.registerFont(TTFont(FONT_NAME, p))
                return FONT_NAME
    raise RuntimeError("Няма шрифт за попълване на PDF бланката (Liberation Sans или Arial).")


def fit_size(text: str, font: str, width: float, size: float, min_size: float) -> float:
    """The largest size (step 0.25 pt) from `size` down to `min_size` at which `text` fits `width`."""
    from reportlab.pdfbase.pdfmetrics import stringWidth
    s = size
    while s > min_size and stringWidth(text, font, s) > width:
        s -= 0.25
    return max(s, min_size)


def _wrap(text: str, font: str, width: float, size: float) -> list[str]:
    from reportlab.pdfbase.pdfmetrics import stringWidth
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if cur and stringWidth(trial, font, size) > width:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def layout(text: str, field: dict, font: str) -> tuple[float, list[str], bool]:
    """(size, lines, fits) for a field: one line shrinks to fit; several lines wrap first, then shrink.
    fits is False when some line is still wider than the field's room at min_size."""
    from reportlab.pdfbase.pdfmetrics import stringWidth
    size = float(field.get("size", DEFAULT_SIZE))
    min_size = float(field.get("min_size", DEFAULT_MIN_SIZE))
    width = field.get("width")
    max_lines = int(field.get("lines", 1))
    if not width:
        return size, [text], True

    def fits(s, lines):
        return all(stringWidth(line, font, s) <= float(width) + 0.01 for line in lines)

    if max_lines <= 1:
        s = fit_size(text, font, width, size, min_size)
        return s, [text], fits(s, [text])
    s = size
    while True:
        lines = _wrap(text, font, width, s)
        if len(lines) <= max_lines or s <= min_size:
            break
        s -= 0.25
    if len(lines) > max_lines:          # still too long at the minimum size: keep it on the last line
        lines = lines[:max_lines - 1] + [" ".join(lines[max_lines - 1:])]
        s = min(s, fit_size(lines[-1], font, width, s, min_size))
    return s, lines, fits(s, lines)


def field_label(field: dict) -> str:
    """How a warning names the field: its "q" (question) label from the map, else page and source."""
    return str(field.get("q") or field.get("label") or f"стр. {field.get('page')}, {field.get('source', '')}")


def _overlay_pdf(sizes: list[tuple[float, float]], fields: list[dict], flat: dict,
                 warnings: list[str] | None = None) -> bytes:
    """One overlay page per form page (blank where nothing is drawn). A field whose text does not fit its
    room is added to `warnings`."""
    from reportlab.pdfgen import canvas
    font = font_name()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=sizes[0] if sizes else (595, 842))
    for i, size in enumerate(sizes, 1):
        c.setPageSize(size)
        for f in fields:
            if int(f["page"]) != i:
                continue
            text = field_text(f, flat)
            if not text:
                continue
            s, lines, ok = layout(text, f, font)
            if not ok and warnings is not None:
                warnings.append(f"„{field_label(f)}“: текстът не се побира – проверете на ръка")
            leading = float(f.get("leading", s * 1.2))
            for n, line in enumerate(lines):
                c.setFont(font, s)
                c.drawString(float(f["x"]), float(f["y"]) - n * leading, line)
        c.showPage()
    c.save()
    return buf.getvalue()


def fill_template(template: Path, ctx: dict, out: Path) -> tuple[Path, list[str]]:
    """Write `out`: the PDF form `template` with the values of `ctx` drawn at the places of its map.
    Returns (out, warnings): one Bulgarian warning per field whose text does not fit its room."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw
    fields = load_map(template)
    flat = flatten(ctx)
    pages = {int(f["page"]) for f in fields if field_text(f, flat)}
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(str(template))
        try:
            sizes = [doc[i].get_size() for i in range(len(doc))]
            warnings: list[str] = []
            overlay = pdfium.PdfDocument(_overlay_pdf(sizes, fields, flat, warnings))
            try:
                for i in range(len(doc)):
                    if i + 1 not in pages:
                        continue
                    page = doc[i]
                    xobj = raw.FPDF_NewXObjectFromPage(doc.raw, overlay.raw, i)
                    if not xobj:
                        raise RuntimeError(f"PDF бланката: страница {i + 1} не може да се попълни.")
                    try:
                        form = raw.FPDF_NewFormObjectFromXObject(xobj)
                        if not form:
                            raise RuntimeError(f"PDF бланката: страница {i + 1} не може да се попълни.")
                        raw.FPDFPage_InsertObject(page.raw, form)      # the page owns the object now
                    finally:
                        raw.FPDF_CloseXObject(xobj)
                    if not raw.FPDFPage_GenerateContent(page.raw):
                        raise RuntimeError(f"PDF бланката: страница {i + 1} не може да се запише.")
                out = Path(out)
                out.parent.mkdir(parents=True, exist_ok=True)
                # written under a temporary name and moved in place: a failed save leaves no partial PDF
                tmp = out.with_name(out.name + ".part")
                try:
                    doc.save(str(tmp))
                    os.replace(tmp, out)
                finally:
                    tmp.unlink(missing_ok=True)
            finally:
                overlay.close()
        finally:
            doc.close()
    return out, warnings
