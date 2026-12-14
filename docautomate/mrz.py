"""Passport MRZ (ICAO 9303 TD3: two lines of 44 characters) reading and parsing.

parse_mrz() is pure and works on text. read_mrz_from_file() runs OCR when the optional
OCR package is installed. The result is always a *suggestion*: the operator checks and
corrects it on the form before saving.
"""
from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, field
from pathlib import Path

_WEIGHTS = (7, 3, 1)


def _char_value(c: str) -> int:
    if c.isdigit():
        return int(c)
    if "A" <= c <= "Z":
        return ord(c) - 55
    return 0  # '<'


def check_digit(data: str) -> str:
    return str(sum(_char_value(c) * _WEIGHTS[i % 3] for i, c in enumerate(data)) % 10)


@dataclass
class MrzResult:
    surname: str = ""
    given_names: str = ""
    passport_no: str = ""
    nationality: str = ""       # ISO3
    issuing_country: str = ""   # ISO3
    birth_date: str | None = None   # ISO
    expiry_date: str | None = None  # ISO
    gender: str = ""            # M / F / ''
    valid: bool = False         # all check digits passed
    found: bool = False         # an MRZ (two lines) was located at all
    warnings: list[str] = field(default_factory=list)
    raw: str = ""

    @property
    def name_lat(self) -> str:
        return " ".join(x for x in (self.surname, self.given_names) if x).title()


def _fix_digits(s: str) -> str:
    """OCR often confuses letters/digits in numeric fields."""
    return s.translate(str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1",
                                      "Z": "2", "S": "5", "B": "8", "G": "6"}))


def _date(yymmdd: str, is_expiry: bool) -> str | None:
    if not re.fullmatch(r"\d{6}", yymmdd):
        return None
    yy, mm, dd = int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:])
    this = _dt.date.today().year % 100
    if is_expiry:
        year = 2000 + yy
    else:
        year = 1900 + yy if yy > this else 2000 + yy
    try:
        return _dt.date(year, mm, dd).isoformat()
    except ValueError:
        return None


def _normalise_lines(text: str) -> list[str]:
    lines = []
    for raw in text.upper().splitlines():
        s = re.sub(r"\s+", "", raw).replace("«", "<").replace("‹", "<")
        s = re.sub(r"[^A-Z0-9<]", "", s)
        # line 2 may have no '<' filler when every optional position is used
        if len(s) >= 30 and ("<" in s or len(s) >= 42):
            lines.append(s)
    return lines


def _looks_like_line2(line: str) -> bool:
    """True when the passport-number, birth-date and expiry check digits all pass."""
    s = (line + "<" * 44)[:44]
    pairs = ((s[0:9], s[9]), (_fix_digits(s[13:19]), _fix_digits(s[19])), (_fix_digits(s[21:27]), _fix_digits(s[27])))
    return all(check_digit(data) == cd for data, cd in pairs)


def find_mrz_lines(text: str) -> tuple[str, str] | None:
    lines = _normalise_lines(text)
    pad = lambda x: (x + "<" * 44)[:44]  # noqa: E731
    # 1) best evidence: a line starting with P directly above a line whose check digits pass.
    #    Finds line 1 even when OCR misread its '<' fillers (e.g. as K), and skips headings.
    for i in range(len(lines) - 1):
        if lines[i].startswith("P") and _looks_like_line2(lines[i + 1]):
            return pad(lines[i]), pad(lines[i + 1])
    # 2) line 1 always has '<' (surname<<given names); a long filler-free heading is not line 1
    for i, line in enumerate(lines):
        if line.startswith("P") and "<" in line and i + 1 < len(lines):
            return pad(line), pad(lines[i + 1])
    if len(lines) >= 2:
        return pad(lines[-2]), pad(lines[-1])
    return None


def parse_mrz(text: str) -> MrzResult:
    found = find_mrz_lines(text)
    if not found:
        return MrzResult(warnings=["Не са намерени двата реда с <<< в долната част на паспорта."],
                         raw=text)
    l1, l2 = found
    res = MrzResult(raw=f"{l1}\n{l2}", found=True)
    res.issuing_country = l1[2:5].replace("<", "")
    names = l1[5:].rstrip("<")
    if "<<" in names:
        surname, _, given = names.partition("<<")
        res.surname = surname.replace("<", " ").strip()
        res.given_names = given.replace("<", " ").strip()
    elif "<" in l1[5:]:  # fillers were read, so this is a name with a surname only (allowed by ICAO)
        res.surname = names.replace("<", " ").strip()
        # can't tell from the MRZ alone whether << was misread inside the name, so ask for a check
        res.warnings.append("В паспорта има само фамилия (без собствено име) – проверете името.")
    else:  # no '<' at all on line 1: fillers/separator misread (e.g. as K) - do not suggest a garbled name
        res.warnings.append("Името не е разчетено ясно – въведете го ръчно.")

    pno, pno_cd = l2[0:9], l2[9]
    nat = l2[10:13]
    dob, dob_cd = _fix_digits(l2[13:19]), _fix_digits(l2[19])
    sex = l2[20]
    exp, exp_cd = _fix_digits(l2[21:27]), _fix_digits(l2[27])
    personal, personal_cd = l2[28:42], l2[42]
    final_cd = _fix_digits(l2[43])

    res.passport_no = pno.replace("<", "")
    res.nationality = nat.replace("<", "")
    res.birth_date = _date(dob, is_expiry=False)
    res.expiry_date = _date(exp, is_expiry=True)
    res.gender = sex if sex in ("M", "F") else ""

    checks = [
        ("номер на паспорта", pno, pno_cd),
        ("дата на раждане", dob, dob_cd),
        ("валидност", exp, exp_cd),
    ]
    if personal_cd != "<" or personal.strip("<"):
        checks.append(("личен номер", personal, personal_cd))
    composite = pno + pno_cd + dob + dob_cd + exp + exp_cd + personal + personal_cd
    checks.append(("общата контролна цифра", composite, final_cd))

    ok = True
    for label, data, cd in checks:
        if check_digit(data) != cd:
            ok = False
            res.warnings.append(f"Контролната цифра за {label} не съвпада – проверете ръчно.")
    if res.birth_date is None:
        res.warnings.append("Датата на раждане не е разчетена.")
    if res.expiry_date is None:
        res.warnings.append("Датата на валидност не е разчетена.")
    res.valid = (ok and res.birth_date is not None and res.expiry_date is not None
                 and bool(res.surname))  # no clean result without a readable name
    return res


# ---------------------------------------------------------------- OCR

_ocr_engine = None


def ocr_available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


class MrzError(RuntimeError):
    """A failure whose text is written for the operator (Bulgarian, no server paths): shown as it is."""


# Uploaded files are decoded only by these Pillow readers: never by every format Pillow knows (an EPS named
# .png would otherwise reach Ghostscript). The JPEG reader also opens phone-camera MPO files.
RASTER_FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF")
# Pixels decoded from one picture, after JPEG's reduced-scale decoding: a small file can declare a huge
# bitmap (a 160 KB PNG of 12000x12000 is 144 Mpx, ~580 MB of memory). Two hard caps of one decode, separate
# from the working size (MAX_WORK_SIDE): MAX_PIXELS, and MAX_DECODE_BYTES for the memory every working copy
# of the decode takes at its peak (_decode_peak): the decoded picture (Pillow keeps 1 byte a pixel for 1/L/P,
# 2 for I;16 and 4 for every other mode, RGB included), the smoothing copy made before the shrink, and the
# shrink's own intermediate and result. A 64 Mpx RGB PNG/WEBP (8000x8000: 448 MB counted, 459 MB peak
# measured) still opens; RGBA (8 bytes a pixel with its RGB copy) stops at ~56 Mpx (7480x7480: 448 MB
# counted, 458 MB measured; a 64 Mpx RGBA PNG took 716 MB before it was counted and is now refused).
MAX_PIXELS = 100_000_000
MAX_DECODE_BYTES = 450_000_000
# Pictures turned into this mode before they are shrunk: Pillow shrinks '1' and 'P' pixel by pixel (NEAREST),
# which drops thin strokes; 'L'/'RGB' are shrunk with smoothing. RGBA/LA would be shrunk through a full-size
# premultiplied copy (and the alpha is dropped at the end anyway), so they lose it first.
_SMOOTH_MODE = {"1": "L", "P": "RGB", "PA": "RGB", "RGBA": "RGB", "LA": "L", "RGBa": "RGB", "La": "L"}
_REDUCING_GAP = 2.0     # Image.thumbnail's default: it reduce()s by whole factors first when the gap allows
# The longest side of any picture the reader works on (A4 at 300 dpi is 2480x3508): a scan, a PDF page or
# the enlarged MRZ strip. Bounds every bitmap handed to OCR to MAX_WORK_SIDE² pixels.
MAX_WORK_SIDE = 4000
PDF_DPI = 300


def _bytes_per_pixel(mode: str) -> int:
    """Memory Pillow keeps for one pixel of a decoded picture in this mode."""
    if mode in ("1", "L", "P"):
        return 1
    if mode.startswith("I;16"):
        return 2
    return 4


def _decode_peak(w: int, h: int, mode: str, max_side: int) -> int:
    """Bytes open_image holds at its peak for a w x h picture decoded in `mode`: the decoded picture and its
    smoothing copy together, then that copy (or the decoded picture) with what thumbnail makes - the reduce()
    copy when it reduces by a whole factor, the horizontal pass (new width x old height; Pillow resizes
    horizontally first) and the result."""
    decoded = w * h * _bytes_per_pixel(mode)
    smooth = _SMOOTH_MODE.get(mode)
    unit = _bytes_per_pixel(smooth or mode)
    copy = w * h * unit if smooth else 0
    shrink = 0
    r = max(w, h) / max_side
    if r > 1:
        new_w, new_h = max(1, round(w / r)), max(1, round(h / r))
        factor = int(r / _REDUCING_GAP)
        if factor >= 2:
            w, h = -(-w // factor), -(-h // factor)
            shrink += w * h * unit
        shrink += new_w * h * unit + new_w * new_h * unit
    return max(decoded + copy, (copy if smooth else decoded) + shrink)


def open_image(path: Path, max_side: int):
    """An uploaded picture as RGB, its longest side at most max_side. Only RASTER_FORMATS are decoded, and a
    picture over MAX_PIXELS is refused before its pixels are decoded; a smaller one is decoded once and
    shrunk. The file is closed on every path."""
    from PIL import Image, UnidentifiedImageError
    try:
        with Image.open(path, formats=RASTER_FORMATS) as im:
            # JPEG decodes at 1/2..1/8 scale when that is enough. Ask for the box the picture fits with its
            # proportions kept (as thumbnail does): draft picks the scale from the side reduced least, so a
            # square box would never reduce a 9248x6936 phone photo for a 4000 box.
            w, h = im.size
            r = max(w, h) / max_side
            if r > 1:
                im.draft("RGB", (max(1, int(w / r)), max(1, int(h / r))))
            w, h = im.size
            smooth = _SMOOTH_MODE.get(im.mode)
            if w * h > MAX_PIXELS or _decode_peak(w, h, im.mode, max_side) > MAX_DECODE_BYTES:
                raise MrzError(f"Изображението е твърде голямо ({w}x{h} точки). Качете го в по-малък размер.")
            # decode once and shrink in place (every format), so the RGB copy is working size
            if smooth:
                img = im.convert(smooth)
                im.close()                  # the decoded picture is not needed while the copy is shrunk
            else:
                img = im
            img.thumbnail((max_side, max_side), reducing_gap=_REDUCING_GAP)
            img = img.convert("RGB")
    except MrzError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise MrzError("Файлът не е изображение, което може да се прочете (JPG, PNG, WEBP, GIF, BMP, TIFF) "
                       "или PDF.") from exc
    except (OSError, ValueError, SyntaxError) as exc:   # truncated or damaged file
        raise MrzError("Изображението е повредено и не може да се прочете.") from exc
    return img


def _image_from_file(path: Path):
    if path.suffix.lower() == ".pdf":
        import pypdfium2 as pdfium

        from .pdf_overlay import PDFIUM_LOCK
        with PDFIUM_LOCK:             # pdfium is not thread-safe (one lock for every caller)
            try:
                pdf = pdfium.PdfDocument(str(path))
            except pdfium.PdfiumError as exc:
                raise MrzError("PDF файлът е повреден и не може да се прочете.") from exc
            try:
                if len(pdf) == 0:
                    raise MrzError("PDF файлът няма страници.")
                page = pdf[0]
                # 300 dpi, but never past MAX_WORK_SIDE: the page size comes from the file, not from paper
                scale = min(PDF_DPI / 72, MAX_WORK_SIDE / max(max(page.get_size()), 1))
                return page.render(scale=scale).to_pil().convert("RGB")
            finally:
                pdf.close()
    return open_image(path, MAX_WORK_SIDE)


def ocr_passes(path: Path) -> list[str]:
    """OCR the whole page, then the bottom third enlarged (where the MRZ is)."""
    global _ocr_engine
    if not ocr_available():
        raise MrzError("Модулът за разчитане (OCR) не е инсталиран. Въведете данните ръчно.")
    img = _image_from_file(path)      # an unreadable file is refused before the OCR engine loads
    import numpy as np
    from rapidocr_onnxruntime import RapidOCR
    if _ocr_engine is None:
        _ocr_engine = RapidOCR()
    texts = []
    for candidate in (img, _bottom(img)):
        result, _ = _ocr_engine(np.array(candidate))
        if result:
            # sort boxes top->bottom so MRZ line 1 comes before line 2
            result.sort(key=lambda r: (r[0][0][1], r[0][0][0]))
            texts.append("\n".join(r[1] for r in result))
    return texts


def _bottom(img):
    w, h = img.size
    crop = img.crop((0, int(h * 0.6), w, h))
    if crop.width < 1600:
        # enlarge to 1600 wide, but never more than 4x and never past MAX_WORK_SIDE on either side
        # (an 8x500 picture would otherwise become 1600x40000)
        f = min(1600 / crop.width, 4.0, MAX_WORK_SIDE / max(crop.height, 1))
        if f > 1:
            crop = crop.resize((max(1, int(crop.width * f)), max(1, int(crop.height * f))))
    return crop


def read_mrz_from_file(path: Path) -> MrzResult:
    """Try each OCR pass; return the first whose check digits pass, else the one with fewest warnings."""
    results = [parse_mrz(t) for t in ocr_passes(path)]
    if not results:
        return MrzResult(warnings=["Не е разчетен текст от изображението."])
    for r in results:
        if r.valid:
            return r
    # a detected MRZ (even with bad check digits) beats "no MRZ found"
    return min(results, key=lambda r: (not r.found, len(r.warnings)))
