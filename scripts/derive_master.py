"""Make a master template FROM the client's own filled Word file, keeping all of its formatting.

    python scripts/derive_master.py masters/derive/invitation-letter.json "<path to her filled .docx>"

Why: masters re-typed in code (build_masters.py) lose the client's page setup, alignment, bullets,
bold and exact wording. Here her file is the master: only the variable data is replaced by
{{ placeholders }}, inside the runs that held it, so every placeholder inherits the formatting of
the data it replaces. Her red marker colour (variable data) is printed black.

The spec (JSON, committed) holds no personal data: per paragraph a regular expression whose named
groups mark the data spots by their position in the sentence, and the placeholder for each group.
Her filled file holds real personal data, so it is read from where it lies and never copied into the
repository. The derive step checks that none of her data values survive in the master, and writes a
layout signature (no text) next to the master so a test can prove the formatting stayed hers.
"""
from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from docautomate.context import is_plain_tag  # noqa: E402

MARKER_COLOURS = {"EE0000", "FF0000"}


def all_paragraphs(doc):
    """Every paragraph of the body in document order, including those inside tables."""
    from docx.text.paragraph import Paragraph
    return [Paragraph(el, doc) for el in doc.element.body.iter(qn("w:p"))]


def _runs(p):
    return [r for r in p._p.iter(qn("w:r"))]


def _run_text(r) -> str:
    out = []
    for el in r:
        if el.tag == qn("w:t"):
            out.append(el.text or "")
        elif el.tag == qn("w:tab"):
            out.append("\t")
        elif el.tag in (qn("w:br"), qn("w:cr")):
            out.append("\n")
    return "".join(out)


def _set_run_text(r, text: str) -> None:
    """Replace a run's text content (keeps rPr), turning \\n and \\t back into Word elements."""
    for el in list(r):
        if el.tag in (qn("w:t"), qn("w:tab"), qn("w:br"), qn("w:cr")):
            r.remove(el)
    for i, part in enumerate(re.split(r"(\n|\t)", text)):
        if part == "\n":
            r.append(r.makeelement(qn("w:br"), {}))
        elif part == "\t":
            r.append(r.makeelement(qn("w:tab"), {}))
        elif part:
            t = r.makeelement(qn("w:t"), {})
            t.text = part
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            r.append(t)


def make_bold(p, tag: str) -> None:
    """Bold exactly the placeholder `tag` in paragraph p: its run is split so the text around it keeps
    its own formatting, and only the placeholder run gets bold."""
    for r in _runs(p):
        t = _run_text(r)
        i = t.find(tag)
        if i < 0:
            continue
        before, after = t[:i], t[i + len(tag):]
        parent = r.getparent()
        if before:
            rb = copy.deepcopy(r)
            _set_run_text(rb, before)
            parent.insert(parent.index(r), rb)
        if after:
            ra = copy.deepcopy(r)
            _set_run_text(ra, after)
            parent.insert(parent.index(r) + 1, ra)
        _set_run_text(r, tag)
        rpr = r.find(qn("w:rPr"))
        if rpr is None:
            rpr = r.makeelement(qn("w:rPr"), {})
            r.insert(0, rpr)
        for name in ("w:b", "w:bCs"):
            el = rpr.find(qn(name))
            if el is None:
                el = rpr.makeelement(qn(name), {})
                rpr.insert(0, el)
            el.attrib.pop(qn("w:val"), None)
        return
    raise ValueError(f"placeholder {tag} not found for bold")


def replace_span(p, start: int, end: int, new: str) -> None:
    """Replace paragraph characters [start, end) with `new`. The new text goes into the run that holds
    the value's first letter or digit (so it takes the formatting of the data itself, not of a quote
    mark sitting in its own run); covered characters are removed from the other runs."""
    full = "".join(_run_text(r) for r in _runs(p))
    anchor = next((i for i in range(start, end) if full[i].isalnum()), start)
    pos = 0
    placed = False
    for r in _runs(p):
        t = _run_text(r)
        a, b = pos, pos + len(t)
        pos = b
        if start == end:              # insertion at a point (e.g. a field at the end of a line)
            if not placed and a < start <= b:
                _set_run_text(r, t[:start - a] + new + t[start - a:])
                placed = True
            continue
        if b <= start or a >= end:
            continue
        lo, hi = max(start, a) - a, min(end, b) - a
        if not placed and a <= anchor < b:
            _set_run_text(r, t[:lo] + new + t[hi:])
            placed = True
        else:
            _set_run_text(r, t[:lo] + t[hi:])
    if not placed:
        raise ValueError("span not found")


def strip_marker_colour(doc) -> int:
    n = 0
    for c in doc.element.body.iter(qn("w:color")):
        if (c.get(qn("w:val")) or "").upper() in MARKER_COLOURS:
            c.getparent().remove(c)
            n += 1
    return n


def unwrap_data_hyperlinks(doc) -> int:
    """A link whose text became a placeholder would still point at her old value (e.g. mailto:her address):
    keep its runs, drop the link and its stored target."""
    n = 0
    for h in list(doc.element.body.iter(qn("w:hyperlink"))):
        if "{{" not in "".join(_run_text(r) for r in h.iter(qn("w:r"))):
            continue
        rid = h.get(qn("r:id"))
        parent, idx = h.getparent(), h.getparent().index(h)
        for child in list(h):
            parent.insert(idx, child)
            idx += 1
        parent.remove(h)
        if rid and rid in doc.part.rels:
            doc.part.drop_rel(rid)
        n += 1
    return n


def _scrub_package(path: Path) -> None:
    """Remove the hyperlink list Word caches in docProps/app.xml (it repeats the link targets)."""
    import shutil
    import zipfile
    tmp = path.with_suffix(".tmp")
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "docProps/app.xml":
                data = re.sub(rb"<HLinks>.*?</HLinks>", b"", data, flags=re.S)
            zout.writestr(item, data)
    shutil.move(str(tmp), str(path))


def _package_text(path: Path) -> str:
    """All XML of the package (body, relationships, properties) as one string, entities decoded."""
    import html
    import zipfile
    with zipfile.ZipFile(path) as z:
        return html.unescape("\n".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist()
                                       if n.endswith((".xml", ".rels"))))


def _package_paragraph_text(path: Path) -> str:
    """Every paragraph of every XML part as the reader sees it: the text of its runs joined, so a value
    split over runs ("Ivan " + "Petrov") is found as one string. Parsed by namespace, not by the "w:"
    prefix, so a part that names the WordprocessingML namespace differently is read too."""
    import zipfile
    import xml.etree.ElementTree as ET
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paras = []
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            if not n.endswith(".xml"):
                continue
            try:
                root = ET.fromstring(z.read(n))
            except ET.ParseError:
                raise SystemExit(f"{n}: not readable XML - the leak gate cannot check it, nothing saved")
            for p in root.iter(W + "p"):
                paras.append("".join(t.text or "" for t in p.iter(W + "t")))
    return "\n".join(paras)


def leak_gate(path: Path, removed_values) -> None:
    """None of her data values may survive ANYWHERE in the package: visible text (also when Word split a
    value over runs), link targets, document properties. Raises SystemExit, the caller discards the file."""
    master_text = _package_text(path)
    para_text = _package_paragraph_text(path)
    # (dotted blanks like "……" are not data: only values with a letter or digit are checked)
    leaked = [v for v in removed_values if len(v) > 3 and any(ch.isalnum() for ch in v)
              and (v in master_text or v in para_text)]
    if leaked:
        import html
        import zipfile
        with zipfile.ZipFile(path) as z:
            where = sorted({n for n in z.namelist() if n.endswith((".xml", ".rels"))
                            for v in leaked if v in html.unescape(z.read(n).decode("utf-8", "ignore"))})
        raise SystemExit(f"{len(leaked)} data value(s) still present in the master ({', '.join(where) or 'split text'})"
                         " - nothing saved")


def _in_later_column(p_el) -> bool:
    cell = p_el.getparent()
    return cell.tag == qn("w:tc") and cell.getparent().findall(qn("w:tc")).index(cell) > 0


def layout_signature(doc, left_only: bool = False) -> dict:
    """Formatting fingerprint without any text: page, margins, and per paragraph the alignment,
    list membership, indents, spacing and the sequence of run formats (bold/italic/size/font).
    left_only: skip paragraphs in the second column of a table (the translation of a bilingual master)."""
    s = doc.sections[0]
    paras = []
    for p in all_paragraphs(doc):
        if left_only and _in_later_column(p._p):
            continue
        ppr = p._p.pPr
        jc = ppr.find(qn("w:jc")) if ppr is not None else None
        ind = ppr.find(qn("w:ind")) if ppr is not None else None
        sp = ppr.find(qn("w:spacing")) if ppr is not None else None
        fmts = []
        for r in _runs(p):
            if not _run_text(r):
                continue
            rpr = r.find(qn("w:rPr"))
            def has(tag):
                el = rpr.find(qn(tag)) if rpr is not None else None
                return el is not None and el.get(qn("w:val")) not in ("0", "false")
            sz = rpr.find(qn("w:sz")) if rpr is not None else None
            f = ("B" if has("w:b") else "") + ("I" if has("w:i") else "") + (sz.get(qn("w:val")) if sz is not None else "")
            if not fmts or fmts[-1] != f:
                fmts.append(f)
        paras.append({
            "jc": jc.get(qn("w:val")) if jc is not None else "",
            "list": ppr is not None and ppr.find(qn("w:numPr")) is not None,
            "ind": {k: ind.get(qn("w:" + k)) for k in ("left", "hanging", "firstLine")} if ind is not None else {},
            "spacing": {k: sp.get(qn("w:" + k)) for k in ("before", "after", "line")} if sp is not None else {},
            "runs": fmts,
        })
    return {"page": [int(s.page_width), int(s.page_height)],
            "margins": [int(s.top_margin), int(s.bottom_margin), int(s.left_margin), int(s.right_margin)],
            "paragraphs": paras}


def _segments_paragraph(src_p, text: str):
    """A new paragraph for the second-language column: the paragraph settings of `src_p` (her paragraph next to
    it) and the run formatting of its first run; the data ({{ ... }}) bold, the clause text and a count's unit word
    (context.PLAIN_FIELDS) plain - her convention.
    A paragraph that is bold throughout in her file (a heading) stays bold throughout."""
    new_p = copy.deepcopy(src_p)
    for child in list(new_p):
        if child.tag != qn("w:pPr"):
            new_p.remove(child)
    runs = [r for r in src_p.iter(qn("w:r")) if _run_text(r).strip()]
    base_rpr = runs[0].find(qn("w:rPr")) if runs else None

    def is_bold(r):
        rpr = r.find(qn("w:rPr"))
        b = rpr.find(qn("w:b")) if rpr is not None else None
        return b is not None and b.get(qn("w:val")) not in ("0", "false")
    heading = bool(runs) and all(is_bold(r) for r in runs)
    for part in re.split(r"(\{\{.*?\}\}|\*\*.*?\*\*)", text):
        if not part:
            continue
        marked = part.startswith("**")          # **text**: bold where her paragraph has it bold
        if marked:
            part = part[2:-2]
        r = new_p.makeelement(qn("w:r"), {})
        rpr = copy.deepcopy(base_rpr) if base_rpr is not None else r.makeelement(qn("w:rPr"), {})
        for el in rpr.findall(qn("w:b")) + rpr.findall(qn("w:bCs")):
            rpr.remove(el)
        if heading or marked or (part.startswith("{{") and not is_plain_tag(part)):
            rpr.insert(0, rpr.makeelement(qn("w:b"), {}))
        r.append(rpr)
        _set_run_text(r, part)
        new_p.append(r)
    return new_p


def make_two_columns(doc, translations: dict) -> list:
    """Put her paragraphs in the left column of a borderless table, one row per paragraph, and the second-language
    text in the right column of the same row (so every clause starts on the same line in both languages).
    Returns her paragraphs (now in the left column) for the layout check."""
    body = doc.element.body
    sect = body.find(qn("w:sectPr"))
    paras = [el for el in body if el.tag == qn("w:p")]
    s = doc.sections[0]
    half = int((s.page_width - s.left_margin - s.right_margin) / 2 / 635)   # EMU -> twentieths of a point
    tbl = body.makeelement(qn("w:tbl"), {})
    tblpr = tbl.makeelement(qn("w:tblPr"), {})
    w = tblpr.makeelement(qn("w:tblW"), {qn("w:w"): str(half * 2), qn("w:type"): "dxa"})
    layout = tblpr.makeelement(qn("w:tblLayout"), {qn("w:type"): "fixed"})
    borders = tblpr.makeelement(qn("w:tblBorders"), {})
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        borders.append(borders.makeelement(qn("w:" + side), {qn("w:val"): "nil"}))
    tblpr.extend([w, borders, layout])
    grid = tbl.makeelement(qn("w:tblGrid"), {})
    for _ in range(2):
        grid.append(grid.makeelement(qn("w:gridCol"), {qn("w:w"): str(half)}))
    tbl.extend([tblpr, grid])
    left_paras = []
    for i, p in enumerate(paras):
        tr = tbl.makeelement(qn("w:tr"), {})
        for col in range(2):
            tc = tr.makeelement(qn("w:tc"), {})
            tcpr = tc.makeelement(qn("w:tcPr"), {})
            tcpr.append(tcpr.makeelement(qn("w:tcW"), {qn("w:w"): str(half), qn("w:type"): "dxa"}))
            tc.append(tcpr)
            if col == 0:
                body.remove(p)
                tc.append(p)
                left_paras.append(p)
            else:
                tc.append(_segments_paragraph(p, translations.get(str(i), "")))
            tr.append(tc)
        tbl.append(tr)
    if sect is not None:
        sect.addprevious(tbl)
    else:
        body.append(tbl)
    return left_paras


def derive(spec_path: Path, reference: Path) -> Path:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    doc = Document(str(reference))
    paragraphs = all_paragraphs(doc)
    removed_values = []
    for slot in spec["paragraphs"]:
        p = paragraphs[slot["index"]]
        text = "".join(_run_text(r) for r in _runs(p))
        m = re.fullmatch(slot["pattern"], text, flags=re.S)
        if not m:
            raise SystemExit(f"paragraph {slot['index']}: the pattern does not match her file any more")
        # a field is a placeholder name, or literal text holding one (e.g. " {{ candidate.specialty }}"
        # when a space must precede the value), or {"key": ..., "bold": true} when the operator asks for
        # the value in bold although her file has it plain
        def tag_of(spec):
            if isinstance(spec, dict) and "text" in spec:      # literal text from an aligned master
                return spec["text"]
            key = spec["key"] if isinstance(spec, dict) else spec
            return key if ("{{" in key or "{%" in key) else "{{ " + key + " }}"
        # {"word": true}: the spot is a grammar word swapped for its gendered form (роден/родена), not her data -
        # the same word may stay elsewhere as fixed text, so the data gate does not look for it
        spans = sorted(((m.start(g), m.end(g), tag_of(f), isinstance(f, dict) and f.get("bold"),
                         isinstance(f, dict) and f.get("word")) for g, f in slot["fields"].items()), reverse=True)
        for a, b, tag, bold, word in spans:
            if not word:
                removed_values.append(text[a:b].strip())
            replace_span(p, a, b, tag)
            if bold:        # the data is bold, never the fixed words a literal field carries around it
                for t in re.findall(r"\{\{.*?\}\}", tag) or [tag.strip()]:
                    make_bold(p, t)
    # "repeat": her one sample paragraph (a worker line) becomes one paragraph per item, between {%p %} loop
    # paragraphs that vanish when the master is filled (the layout gate leaves them out)
    for slot in spec.get("repeat", []):
        p = paragraphs[slot["index"]]._p
        first_run = next((r for r in _runs(paragraphs[slot["index"]]) if _run_text(r)), None)
        for tag, put in (("{%p for " + slot["for"] + " %}", p.addprevious), ("{%p endfor %}", p.addnext)):
            loop_p = copy.deepcopy(p)
            for child in list(loop_p):
                if child.tag != qn("w:pPr"):
                    loop_p.remove(child)
            r = copy.deepcopy(first_run) if first_run is not None else loop_p.makeelement(qn("w:r"), {})
            _set_run_text(r, tag)
            loop_p.append(r)
            put(loop_p)
    # "align_left": paragraphs whose alignment is changed on purpose (signature lines that wrap in a half-width
    # column would be stretched by justification); the layout gate skips only their alignment
    for idx in spec.get("align_left", []):
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        paragraphs[idx].alignment = WD_ALIGN_PARAGRAPH.LEFT     # python-docx keeps the schema order of pPr
    if "translations" in spec:          # bilingual master: her paragraphs left, the translation right
        make_two_columns(doc, spec["translations"])
    recoloured = strip_marker_colour(doc)
    unlinked = unwrap_data_hyperlinks(doc)
    # her file's properties name a real person (author, last editor): a master carries no personal data
    cp = doc.core_properties
    cp.author = cp.last_modified_by = "Docautomate"
    cp.title = cp.subject = cp.comments = cp.keywords = ""
    out = ROOT / "masters" / spec["master"]
    # staged outside the repository: the master reaches masters/ only after every gate has passed, so an
    # error anywhere below (a leak, a part that cannot be read, a layout change) leaves nothing behind
    import shutil
    import tempfile
    stage_dir = Path(tempfile.mkdtemp(prefix="derive-"))
    staged = stage_dir / spec["master"]
    try:
        doc.save(str(staged))
        _scrub_package(staged)
        leak_gate(staged, removed_values)
        sig = layout_signature(Document(str(staged)))
        ref_sig = layout_signature(Document(str(reference)))
        # gate: page, margins and every paragraph's alignment, list, indents and spacing stay exactly hers
        # (two-column master: her paragraphs are the left column, so only those are compared with her file;
        # "align_left" paragraphs may differ in alignment only)
        mine = layout_signature(Document(str(staged)), left_only=True) if "translations" in spec else sig
        if spec.get("repeat"):          # the {%p %} loop paragraphs are not in her file and vanish on filling
            loops = [i for i, p in enumerate(all_paragraphs(Document(str(staged))))
                     if re.fullmatch(r"\{%p .*%\}", "".join(_run_text(r) for r in _runs(p)))]
            mine = {**mine, "paragraphs": [p for i, p in enumerate(mine["paragraphs"]) if i not in loops]}
        free = set(spec.get("align_left", []))
        strip = lambda s: [{k: v for k, v in p.items() if k != "runs" and not (k == "jc" and i in free)}
                           for i, p in enumerate(s["paragraphs"])]
        if (mine["page"], mine["margins"], strip(mine)) != (ref_sig["page"], ref_sig["margins"], strip(ref_sig)):
            raise SystemExit("the master's layout differs from her file - nothing saved")
        shutil.move(str(staged), str(out))
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)
    sig_path = spec_path.with_suffix(".layout.json")
    sig_path.write_text(json.dumps(sig, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{out.name}: {len(removed_values)} data spots replaced, {recoloured} marker colours removed,"
          f" {unlinked} data links unwrapped;"
          f" layout signature -> {sig_path.name}")
    return out


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    derive(Path(sys.argv[1]), Path(sys.argv[2]))
