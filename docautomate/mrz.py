"""Passport MRZ (ICAO 9303 TD3: two lines of 44 characters) reading and parsing.

parse_mrz() is pure and works on text. read_mrz_from_file() runs OCR when the optional
OCR package is installed. The result is always a *suggestion*: the operator checks and
corrects it on the form before saving.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import re
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

from . import childproc

log = logging.getLogger(__name__)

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
    """A failure whose text is written for the operator (Bulgarian, no server paths): shown as it is. `kind`
    tells callers with their own wording what happened: "format" (not a picture we read), "damaged",
    "too_big", "busy", "timeout" or "failed" (the decoding itself did not work: an administrator's matter)."""

    def __init__(self, message: str = "", kind: str = "damaged"):
        super().__init__(message)
        self.kind = kind


# Uploaded files are decoded only by these Pillow readers: never by every format Pillow knows (an EPS named
# .png would otherwise reach Ghostscript). The JPEG reader also opens phone-camera MPO files.
RASTER_FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF")
# Pixels decoded from one picture, after JPEG's reduced-scale decoding: a small file can declare a huge
# bitmap (a 160 KB PNG of 12000x12000 is 144 Mpx, ~580 MB of memory). Two hard caps of one decode, separate
# from the working size (MAX_WORK_SIDE): MAX_PIXELS, and MAX_DECODE_BYTES for the memory every working copy
# of the decode takes at its peak (_decode_peak): the decoded picture (Pillow keeps 1 byte a pixel for 1/L/P,
# 2 for I;16 and 4 for every other mode, RGB included), the smoothing copy made before the shrink, and the
# shrink's own intermediate and result, plus the buffers a format's decoder makes itself (_DECODER_BUFFERS).
# Measured peaks (PeakPagefileUsage, Pillow 13, Windows): a 64 Mpx RGB PNG (8000x8000: 448 MB counted, 459 MB
# measured) still opens, as do 6000x6000 BMP/TIFF/GIF/JPEG (304 counted, 307-314 measured); RGBA (8 bytes a
# pixel with its RGB copy) stops at ~56 Mpx (7480x7480 PNG: 448 counted, 458 measured; a 64 Mpx RGBA PNG took
# 716 MB before it was counted and is refused). WEBP stops at 25 Mpx (5000x5000: 444 counted): 8000x8000 RGB
# WEBP 1024 counted, 1034 measured, refused; 5300x5300 486 counted, 495 measured, refused. libwebp makes its
# canvases inside Image.open, so a WEBP is first measured from its header (_check_webp_header): a refused
# 6000x6000 WEBP took 296 MB to say no before that, under 20 MB now.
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


# Full-size 4-byte (RGBA/RGBX) buffers a reader keeps besides the Pillow picture, per format: (held from
# Image.open until the file is closed, made only while the pixels load). Pillow's WEBP reader opens every file
# with libwebp's animation decoder, which holds two canvases (measured: 2 x w*h*4 right after open), and
# load() gets the frame as one more bytes copy (measured: 4 x w*h*4 at the end of load). Every other reader
# here decodes straight into the picture (measured within ~10 MB of the count, see MAX_DECODE_BYTES).
_DECODER_BUFFERS = {"WEBP": (2, 1)}


def _decode_peak(w: int, h: int, mode: str, max_side: int, fmt: str | None = None) -> int:
    """Bytes open_image holds at its peak for a w x h picture decoded in `mode` by the `fmt` reader: the
    decoded picture and its smoothing copy together, then that copy (or the decoded picture) with what
    thumbnail makes - the reduce() copy when it reduces by a whole factor, the horizontal pass (new width x
    old height; Pillow resizes horizontally first) and the result; plus the reader's own buffers (all of
    the time: the held ones; while loading: the load-time ones, next to the decoded picture)."""
    held, loading = _DECODER_BUFFERS.get(fmt or "", (0, 0))
    canvas = w * h * 4
    return held * canvas + max(loading * canvas + w * h * _bytes_per_pixel(mode),
                               _working_peak(w, h, mode, max_side))


def _working_peak(w: int, h: int, mode: str, max_side: int) -> int:
    """The picture's own working copies at their peak (see _decode_peak)."""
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


def _webp_size(head: bytes) -> tuple[int, int] | None:
    """The canvas size a WEBP file's first 30 bytes declare (RFC 9649: lossy 'VP8 ', lossless 'VP8L', extended
    'VP8X'), read without decoding; None when the header does not hold one."""
    chunk = head[12:16]
    if chunk == b"VP8 " and len(head) >= 30 and head[23:26] == b"\x9d\x01\x2a":
        return (int.from_bytes(head[26:28], "little") & 0x3FFF, int.from_bytes(head[28:30], "little") & 0x3FFF)
    if chunk == b"VP8L" and len(head) >= 25 and head[20] == 0x2F:
        bits = int.from_bytes(head[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8X" and len(head) >= 30:
        return int.from_bytes(head[24:27], "little") + 1, int.from_bytes(head[27:30], "little") + 1
    return None


def _too_big(w: int, h: int) -> MrzError:
    return MrzError(f"Изображението е твърде голямо ({w}x{h} точки). Качете го в по-малък размер.", "too_big")


_JPEG_SOF = frozenset((0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF))
_JPEG_NO_LENGTH = frozenset((0x01, *range(0xD0, 0xDA)))


def _jpeg_size(f) -> tuple[int, int] | None:
    """The size a JPEG's first frame header (SOFn) declares, found by stepping over the segments before it
    (a few reads, no decoding); None when there is none before the scan data."""
    frame = _jpeg_frame(f)
    return frame[:2] if frame else None


# Progressive (and lossless/hierarchical) JPEG frames: libjpeg keeps every DCT coefficient of the whole picture
# (2 bytes a sample, per component) for the full original size, whatever scale draft() picks.
_JPEG_BUFFERED_SOF = frozenset((0xC2, 0xC6, 0xCA, 0xCE))


def _jpeg_coefficient_bytes(w: int, h: int, components: int, progressive: bool) -> int:
    return w * h * components * 2 if progressive else 0


def _jpeg_frame(f) -> tuple[int, int, int, bool] | None:
    """(width, height, components, progressive) from a JPEG's first frame header; None when there is none
    before the scan data."""
    f.seek(2)
    for _ in range(1000):
        b = f.read(1)
        while b == b"\xff":                    # fill bytes before a marker
            b = f.read(1)
        if not b:
            return None
        marker = b[0]
        if marker in _JPEG_NO_LENGTH:
            continue
        if marker == 0xDA:                      # start of scan: no frame header before it
            return None
        seg = f.read(2)
        if len(seg) < 2:
            return None
        length = int.from_bytes(seg, "big")
        if marker in _JPEG_SOF:
            body = f.read(6)
            if len(body) < 6:
                return None
            return (int.from_bytes(body[3:5], "big"), int.from_bytes(body[1:3], "big"), body[5],
                    marker in _JPEG_BUFFERED_SOF)
        if length < 2:
            return None
        f.seek(length - 2, 1)
        if f.read(1) != b"\xff":
            return None
    return None


def _header_size(path: Path) -> tuple[int, int] | None:
    """The size a picture's header declares, read from its first bytes (JPEG: its segment headers) without
    Pillow; None for a format it does not read here (TIFF, ...) or a header it cannot make out: the child
    decides about those."""
    with open(path, "rb") as f:
        head = f.read(32)
        if head.startswith(b"\x89PNG\r\n\x1a\n") and head[12:16] == b"IHDR":
            return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
        if head[:4] in (b"GIF8",) and len(head) >= 10:
            return int.from_bytes(head[6:8], "little"), int.from_bytes(head[8:10], "little")
        if head[:2] == b"BM" and len(head) >= 26:
            if int.from_bytes(head[14:18], "little") == 12:     # OS/2 header: 16-bit sides
                return int.from_bytes(head[18:20], "little"), int.from_bytes(head[20:22], "little")
            return (abs(int.from_bytes(head[18:22], "little", signed=True)),
                    abs(int.from_bytes(head[22:26], "little", signed=True)))
        if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
            return _webp_size(head[:30])
        if head[:2] == b"\xff\xd8":
            return _jpeg_size(f)
    return None


def _check_webp_header(path: Path, max_side: int, max_pixels: int | None = None,
                       max_decode_bytes: int | None = None) -> None:
    """Pillow's WEBP reader makes libwebp's two full-size canvases inside Image.open, before open_image can
    look at the size: a WEBP is measured from its header first, by its smallest count (RGB; the decoded mode
    is checked again after the open)."""
    with open(path, "rb") as f:
        head = f.read(30)
    if not (head.startswith(b"RIFF") and head[8:12] == b"WEBP"):
        return
    size = _webp_size(head)
    if size is None:
        raise MrzError("Изображението е повредено и не може да се прочете.")
    w, h = size
    max_pixels = MAX_PIXELS if max_pixels is None else max_pixels
    max_decode_bytes = MAX_DECODE_BYTES if max_decode_bytes is None else max_decode_bytes
    if w * h > max_pixels or _decode_peak(w, h, "RGB", max_side, "WEBP") > max_decode_bytes:
        raise _too_big(w, h)


# Every uploaded picture (and the first page of an uploaded PDF) is decoded in a child process, never in the
# web process: what one decoder allocates on its own (libwebp's canvases, a progressive JPEG's coefficient
# buffer, a single-strip TIFF's strip) cannot be made complete by counting, reader after reader. The child
# (`python -I`, see childproc) opens the file with the RASTER_FORMATS readers only, applies MAX_PIXELS and the
# MAX_DECODE_BYTES count, shrinks to max_side and writes the result as a plain PPM of at most max_side² pixels,
# which the parent loads after checking its size. The child is stopped after IMAGE_TIMEOUT seconds (its whole
# process tree is killed) and on Linux may use at most IMAGE_MEMORY bytes of address space more than it needs
# to start. The parent first reads the size the file's header declares (_header_size: no Pillow) and refuses a
# picture over MAX_PIXELS by its original size, so a plain bomb never starts a child.
# At most IMAGE_CHILDREN decode children run at once, apart from the FILL_CHILDREN fill children (render.py): a
# record card asks for several previews at once, and they must neither wait behind 20-second template fills nor
# make generation "busy". Together that is 4 children at most, the same as waitress's 4 request threads.
IMAGE_CHILDREN = 2
IMAGE_TIMEOUT = 20
IMAGE_SLOT_WAIT = IMAGE_TIMEOUT
IMAGE_MEMORY = 1 << 30
MAX_IMAGE_ERROR = 500                   # characters of the child's error text the parent takes back
MAX_IMAGE_RESULT_BYTES = 4_000          # result.json: the capped text JSON-escaped fits
_IMAGE_SLOTS = threading.BoundedSemaphore(IMAGE_CHILDREN)
_IMAGE_CHILD_CODE = ("import sys; sys.path.insert(0, sys.argv[1]); "
                     "from docautomate.mrz import _image_child_main; _image_child_main(sys.argv[2], sys.argv[3])")
_MSG_FORMAT = "Файлът не е изображение, което може да се прочете (JPG, PNG, WEBP, GIF, BMP, TIFF) или PDF."
_MSG_DAMAGED = "Изображението е повредено и не може да се прочете."
_MSG_MEMORY = "Изображението е твърде голямо за обработка. Качете го в по-малък размер."
_MSG_TIMEOUT = ("Обработката на изображението продължи твърде дълго и беше спряна. "
                "Качете го в по-малък размер.")
_MSG_BUSY = "Сървърът обработва други изображения в момента. Опитайте отново след малко."
_MSG_FAILED = "Изображението не можа да бъде обработено – обработката не работи. Обадете се на администратора."


def _check_header(path: Path, max_side: int) -> None:
    """The parent's first line: the size the header declares, over MAX_PIXELS (or, for a WEBP, over the
    decode count) is refused without starting a child."""
    _check_webp_header(path, max_side)
    with open(path, "rb") as f:
        frame = _jpeg_frame(f) if f.read(2) == b"\xff\xd8" else None
    if frame:
        # A JPEG is capped by what is decoded (draft scales 108/200 MP phone photos down to 1/2..1/8), not by
        # its original size - except a progressive one's full-size coefficient buffer.
        w, h, components, progressive = frame
        if (-(-w // 8)) * (-(-h // 8)) > MAX_PIXELS or \
                _jpeg_coefficient_bytes(w, h, components, progressive) > MAX_DECODE_BYTES:
            raise _too_big(w, h)
        return
    size = _header_size(path)
    if size and size[0] * size[1] > MAX_PIXELS:
        raise _too_big(*size)


def open_image(path: Path, max_side: int):
    """An uploaded picture as RGB, its longest side at most max_side, decoded in a bounded child process (see
    above). Raises MrzError with the text to show."""
    try:
        _check_header(path, max_side)
    except OSError as exc:
        raise MrzError(_MSG_DAMAGED) from exc
    return _decode_in_child({"kind": "raster", "path": str(Path(path).resolve()), "max_side": max_side,
                             "max_pixels": MAX_PIXELS, "max_decode_bytes": MAX_DECODE_BYTES}, max_side)


def open_pdf_page(path: Path, max_side: int, dpi: int | None = None):
    """The first page of an uploaded PDF as RGB, rendered at `dpi` (None: as large as max_side allows) and
    never past max_side, in the same bounded child process. Raises MrzError with the text to show."""
    return _decode_in_child({"kind": "pdf", "path": str(Path(path).resolve()), "max_side": max_side, "dpi": dpi},
                            max_side)


def _decode_in_child(job: dict, max_side: int):
    if not _IMAGE_SLOTS.acquire(timeout=IMAGE_SLOT_WAIT):
        log.warning("picture not decoded: %d decode children already running for %g s", IMAGE_CHILDREN,
                    IMAGE_SLOT_WAIT)
        raise MrzError(_MSG_BUSY, "busy")
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            return _run_decode(Path(tmp), job, max_side)
    finally:
        _IMAGE_SLOTS.release()


def _run_decode(tmp: Path, job: dict, max_side: int):
    what = f"decoding of {Path(job['path']).name}"
    job_path, result = tmp / "job.json", tmp / "result.json"
    job_path.write_text(json.dumps({**job, "memory": IMAGE_MEMORY}), encoding="utf-8")
    try:
        code, err = childproc.run_python(_IMAGE_CHILD_CODE, [str(job_path), str(tmp)], IMAGE_TIMEOUT)
    except OSError as exc:
        log.error("%s could not start: %s", what, exc)
        raise MrzError(_MSG_FAILED, "failed") from exc
    if code is None:
        log.warning("%s stopped after %g s", what, IMAGE_TIMEOUT)
        raise MrzError(_MSG_TIMEOUT, "timeout")
    try:
        if result.stat().st_size > MAX_IMAGE_RESULT_BYTES:
            log.error("%s wrote an oversized result: not read", what)
            raise MrzError(_MSG_FAILED, "failed")
        error = json.loads(result.read_text(encoding="utf-8"))["error"]
    except (OSError, ValueError, KeyError, TypeError):
        # killed by a signal (the OOM killer, an abort when memory ran out) or a MemoryError it could not report
        if code < 0 or "MemoryError" in err:
            log.warning("%s ran out of memory (exit %s): %s", what, code, err)
            raise MrzError(_MSG_MEMORY, "too_big") from None
        log.error("%s could not run (exit %s): %s", what, code, err)
        raise MrzError(_MSG_FAILED, "failed") from None
    if error is not None:
        kind = str(error.get("kind"))
        if kind == "memory":
            log.warning("%s ran out of memory: %s", what, err)
            raise MrzError(_MSG_MEMORY, "too_big")
        if kind in ("format", "damaged", "too_big"):
            raise MrzError(str(error.get("text") or _MSG_DAMAGED)[:MAX_IMAGE_ERROR], kind)
        log.error("%s failed: %s %s", what, str(error.get("text"))[:MAX_IMAGE_ERROR], err)
        raise MrzError(_MSG_FAILED, "failed")
    return _load_result(tmp / "image.ppm", max_side, what)


def _load_result(ppm: Path, max_side: int, what: str):
    """The child's picture: a PPM of at most max_side x max_side RGB pixels, checked before it is loaded."""
    from PIL import Image, UnidentifiedImageError
    try:
        if ppm.stat().st_size > max_side * max_side * 3 + 64:
            raise ValueError("oversized result")
        im = Image.open(ppm, formats=("PPM",))
        if im.mode != "RGB" or max(im.size) > max_side:
            im.close()
            raise ValueError(f"result {im.mode} {im.size}")
        im.load()                       # a single-frame file opened by name is closed once loaded
    except (OSError, ValueError, UnidentifiedImageError) as exc:
        log.error("%s returned an unusable picture: %s", what, exc)
        raise MrzError(_MSG_FAILED, "failed") from exc
    return im


def _image_child_main(job_path: str, out_dir: str) -> None:
    """Runs in the decode child: decode the job's file, write image.ppm and result.json
    ({"error": null | {"kind": "format" | "damaged" | "too_big" | "memory" | "failed", "text": ...}})."""
    out = Path(out_dir)
    error: dict | None
    try:
        job = json.loads(Path(job_path).read_text(encoding="utf-8"))
        childproc.limit_memory(int(job["memory"]))
        if job["kind"] == "pdf":
            img = _render_pdf_page(Path(job["path"]), int(job["max_side"]), job.get("dpi"))
        else:
            img = _decode(Path(job["path"]), int(job["max_side"]), int(job["max_pixels"]),
                          int(job["max_decode_bytes"]))
        img.save(out / "image.ppm", "PPM")
        error = None
    except MrzError as exc:
        error = {"kind": exc.kind, "text": str(exc)[:MAX_IMAGE_ERROR]}
    except MemoryError:
        error = {"kind": "memory", "text": ""}
    except Exception as exc:  # noqa: BLE001 - reported to the parent, which logs it
        error = {"kind": "failed", "text": f"{type(exc).__name__}: {exc}"[:MAX_IMAGE_ERROR]}
    (out / "result.json").write_text(json.dumps({"error": error}), encoding="utf-8")


def _decode(path: Path, max_side: int, max_pixels: int, max_decode_bytes: int):
    """In the decode child: the picture as RGB, its longest side at most max_side. Only RASTER_FORMATS are
    decoded; a picture over max_pixels (its original size) or whose counted peak is over max_decode_bytes is
    refused before its pixels are decoded; a smaller one is decoded once and shrunk."""
    from PIL import Image, UnidentifiedImageError
    try:
        _check_webp_header(path, max_side, max_pixels, max_decode_bytes)
        try:
            im = Image.open(path, formats=RASTER_FORMATS)
        except Image.DecompressionBombError as exc:   # Pillow's own limit on the declared size
            raise MrzError(_MSG_MEMORY, "too_big") from exc
        with im:
            w, h = im.size
            extra = 0
            if im.format == "JPEG":
                # capped by the decoded (drafted) size below, plus a progressive frame's full-size
                # coefficient buffer, counted from the frame header
                with open(path, "rb") as f:
                    f.read(2)
                    frame = _jpeg_frame(f)
                if frame:
                    extra = _jpeg_coefficient_bytes(*frame)
                if extra > max_decode_bytes:
                    raise _too_big(w, h)
            elif w * h > max_pixels:
                raise _too_big(w, h)
            # JPEG decodes at 1/2..1/8 scale when that is enough. Ask for the box the picture fits with its
            # proportions kept (as thumbnail does): draft picks the scale from the side reduced least, so a
            # square box would never reduce a 9248x6936 phone photo for a 4000 box.
            r = max(w, h) / max_side
            if r > 1:
                im.draft("RGB", (max(1, int(w / r)), max(1, int(h / r))))
            w, h = im.size
            smooth = _SMOOTH_MODE.get(im.mode)
            if w * h > max_pixels or _decode_peak(w, h, im.mode, max_side, im.format) + extra > max_decode_bytes:
                raise _too_big(w, h)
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
        raise MrzError(_MSG_FORMAT, "format") from exc
    except (OSError, ValueError, SyntaxError) as exc:   # truncated or damaged file
        raise MrzError(_MSG_DAMAGED) from exc
    return img


def _render_pdf_page(path: Path, max_side: int, dpi: int | None):
    """In the decode child: the first page of a PDF as RGB, never past max_side."""
    import pypdfium2 as pdfium
    try:
        pdf = pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError as exc:
        raise MrzError("PDF файлът е повреден и не може да се прочете.") from exc
    try:
        if len(pdf) == 0:
            raise MrzError("PDF файлът няма страници.")
        page = pdf[0]
        # the page size comes from the file, not from paper: never past max_side
        scale = max_side / max(max(page.get_size()), 1)
        if dpi:
            scale = min(dpi / 72, scale)
        img = page.render(scale=scale).to_pil().convert("RGB")
    finally:
        pdf.close()
    if max(img.size) > max_side:        # rounding of the rendered size
        img.thumbnail((max_side, max_side))
    return img


def _image_from_file(path: Path):
    if path.suffix.lower() == ".pdf":
        return open_pdf_page(path, MAX_WORK_SIDE, PDF_DPI)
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
