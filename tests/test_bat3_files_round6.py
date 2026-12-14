"""Battery round 3, group "files", reviewer round 6.

FILES-R6-decode-child (architecture): uploaded pictures (the passport reader, the attachment preview, the lease
photo and intake uploads) and the first page of an uploaded PDF are decoded in a bounded child process
(python -I, time limit, RLIMIT_AS on Linux, the whole tree killed), at most IMAGE_CHILDREN at once; the web
process only reads the header (MAX_PIXELS on the ORIGINAL size) and loads the child's small PPM result.
R5-FILES-gen-slot-wait-per-template: one generation run waits for a fill slot once, not once per template.
R5-FILES-flash-cookie: a flash message is capped (count + the first few errors), so the session cookie that
carries it stays under the browser's ~4 KB limit."""
import io
import os
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PIL import Image

from docautomate import childproc, mrz, render

ROOT = Path(__file__).resolve().parent.parent


def _jpeg(path, size, **kw):
    Image.new("RGB", size, (200, 180, 160)).save(path, "JPEG", quality=70, **kw)
    return path


# ------------------------------------------------------------------ the decode runs in a child

def test_open_image_decodes_in_a_child_process(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("the picture was decoded inside the web process")
    monkeypatch.setattr(mrz, "_decode", boom)
    img = mrz.open_image(_jpeg(tmp_path / "a.jpg", (3000, 2000)), 480)
    assert img.mode == "RGB" and img.size == (480, 320)


def test_pdf_page_is_rendered_in_a_child_process(tmp_path, monkeypatch):
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument.new()
    pdf.new_page(595, 842)
    pdf.save(str(tmp_path / "a.pdf"))
    pdf.close()
    monkeypatch.setattr(mrz, "_render_pdf_page", lambda *a: (_ for _ in ()).throw(AssertionError("in-process")))
    img = mrz.open_pdf_page(tmp_path / "a.pdf", 480)
    assert img.mode == "RGB" and max(img.size) == 480
    big = mrz.open_pdf_page(tmp_path / "a.pdf", mrz.MAX_WORK_SIDE, mrz.PDF_DPI)
    want = (595 * 300 / 72, 842 * 300 / 72)                                  # 300 dpi, under MAX_WORK_SIDE
    assert all(abs(got - w) <= 1 for got, w in zip(big.size, want)), big.size


def test_original_size_over_max_pixels_is_refused_in_the_parent(tmp_path, monkeypatch):
    """MAX_PIXELS holds for the size the file declares and is read from the header: no child is started for it.
    (A JPEG is capped by its decoded size instead: see test_a_108_mpx_phone_jpeg_opens_again.)"""
    p = tmp_path / "big.png"
    Image.new("RGB", (2000, 1500), (1, 2, 3)).save(p)
    monkeypatch.setattr(mrz, "MAX_PIXELS", 2000 * 1500 - 1)
    started = []
    monkeypatch.setattr(childproc, "run_python", lambda *a: started.append(a) or (0, ""))
    with pytest.raises(mrz.MrzError) as e:
        mrz.open_image(p, 480)
    assert e.value.kind == "too_big" and "2000x1500" in str(e.value)
    assert not started


@pytest.mark.parametrize("fmt,size", [("PNG", (321, 123)), ("GIF", (321, 123)), ("BMP", (321, 123)),
                                      ("WEBP", (321, 123)), ("JPEG", (321, 123))])
def test_header_size_is_read_without_pillow(tmp_path, fmt, size):
    p = tmp_path / f"a.{fmt.lower()}"
    Image.new("RGB", size, (1, 2, 3)).save(p, fmt)
    assert mrz._header_size(p) == size


def test_header_size_of_a_jpeg_with_exif_and_a_tiff(tmp_path):
    p = tmp_path / "exif.jpg"
    exif = Image.Exif()
    exif[0x010E] = "x" * 30000                  # a long APP1 segment before the frame header
    Image.new("RGB", (640, 480)).save(p, "JPEG", exif=exif)
    assert mrz._header_size(p) == (640, 480)
    Image.new("RGB", (64, 48)).save(tmp_path / "a.tif", "TIFF")
    assert mrz._header_size(tmp_path / "a.tif") is None          # the child decides
    (tmp_path / "junk.jpg").write_bytes(b"\xff\xd8\xff\xe0\x00")
    assert mrz._header_size(tmp_path / "junk.jpg") is None


def test_child_limits_come_from_the_parent(tmp_path, monkeypatch):
    """The decode count is applied in the child with the parent's MAX_DECODE_BYTES."""
    p = tmp_path / "a.png"
    Image.new("RGBA", (300, 200)).save(p)
    need = mrz._decode_peak(300, 200, "RGBA", 100, "PNG")
    monkeypatch.setattr(mrz, "MAX_DECODE_BYTES", need - 1)
    with pytest.raises(mrz.MrzError) as e:
        mrz.open_image(p, 100)
    assert e.value.kind == "too_big"


def test_not_a_picture_is_refused_with_the_format_kind(tmp_path):
    p = tmp_path / "eps.png"
    p.write_bytes(b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 10 10\n")
    with pytest.raises(mrz.MrzError) as e:
        mrz.open_image(p, 100)
    assert e.value.kind == "format" and "JPG, PNG" in str(e.value)


def test_decode_child_over_time_is_killed(tmp_path, monkeypatch):
    monkeypatch.setattr(mrz, "_IMAGE_CHILD_CODE", "import time; time.sleep(30)")
    monkeypatch.setattr(mrz, "IMAGE_TIMEOUT", 1)
    t0 = time.perf_counter()
    with pytest.raises(mrz.MrzError) as e:
        mrz.open_image(_jpeg(tmp_path / "a.jpg", (60, 40)), 480)
    assert e.value.kind == "timeout" and time.perf_counter() - t0 < 10


def test_decode_child_out_of_memory_gets_the_too_big_message(tmp_path, monkeypatch):
    monkeypatch.setattr(mrz, "_IMAGE_CHILD_CODE", "raise MemoryError")
    with pytest.raises(mrz.MrzError) as e:
        mrz.open_image(_jpeg(tmp_path / "a.jpg", (60, 40)), 480)
    assert e.value.kind == "too_big" and str(e.value) == mrz._MSG_MEMORY


def test_decode_child_that_cannot_run_is_logged(tmp_path, monkeypatch, caplog):
    import logging
    monkeypatch.setattr(mrz, "_IMAGE_CHILD_CODE", "import no_such_module_for_the_test")
    with caplog.at_level(logging.ERROR, logger=mrz.__name__), pytest.raises(mrz.MrzError) as e:
        mrz.open_image(_jpeg(tmp_path / "a.jpg", (60, 40)), 480)
    assert e.value.kind == "failed" and "администратора" in str(e.value)
    assert any("no_such_module_for_the_test" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("payload", [
    # a picture bigger than max_side
    "from PIL import Image; import sys, json; Image.new('RGB', (600, 10)).save(sys.argv[3] + '/image.ppm', 'PPM');"
    " open(sys.argv[3] + '/result.json', 'w').write(json.dumps({'error': None}))",
    # an oversized result.json
    "import sys; open(sys.argv[3] + '/result.json', 'w').write('{\"error\": \"' + 'x' * 1_000_000 + '\"}')",
    # not a PPM
    "from PIL import Image; import sys, json; Image.new('RGB', (6, 6)).save(sys.argv[3] + '/image.ppm', 'PNG');"
    " open(sys.argv[3] + '/result.json', 'w').write(json.dumps({'error': None}))",
])
def test_parent_does_not_take_an_unexpected_result(tmp_path, monkeypatch, payload):
    monkeypatch.setattr(mrz, "_IMAGE_CHILD_CODE", payload)
    with pytest.raises(mrz.MrzError) as e:
        mrz.open_image(_jpeg(tmp_path / "a.jpg", (60, 40)), 480)
    assert e.value.kind == "failed"


def test_at_most_two_decode_children_and_busy_after_the_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(mrz, "IMAGE_SLOT_WAIT", 0.2)
    p = _jpeg(tmp_path / "a.jpg", (60, 40))
    held = 0
    try:
        while mrz._IMAGE_SLOTS.acquire(blocking=False):
            held += 1
        assert held == mrz.IMAGE_CHILDREN == 2
        t0 = time.perf_counter()
        with pytest.raises(mrz.MrzError) as e:
            mrz.open_image(p, 100)
        assert e.value.kind == "busy" and time.perf_counter() - t0 < 2
        # the fill slots are separate: a busy decode pool does not make generation busy
        assert render._FILL_SLOTS.acquire(blocking=False)
        render._FILL_SLOTS.release()
    finally:
        for _ in range(held):
            mrz._IMAGE_SLOTS.release()
    assert mrz.open_image(p, 50).size == (50, 33)


def test_every_upload_decode_goes_through_open_image():
    """No module calls Image.open on an upload in the web process: only the decode child (mrz._decode) and
    the parent's load of the child's own PPM result."""
    hits = []
    for f in (ROOT / "docautomate").glob("*.py"):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if "Image.open(" in line and not line.lstrip().startswith("#"):
                hits.append(f"{f.name}:{n}:{line.strip()}")
    assert len(hits) == 2 and all(h.startswith("mrz.py") for h in hits), hits


_PEAK_PROBE = r"""
import sys, ctypes, ctypes.wintypes as wt
sys.path.insert(0, sys.argv[1])
class PMC(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD)] + [(n, ctypes.c_size_t) for n in (
        "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
        "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
        "PrivateUsage")]
def peak():
    c = PMC(); c.cb = ctypes.sizeof(c); k = ctypes.windll.kernel32; k.GetCurrentProcess.restype = wt.HANDLE
    k.K32GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD]
    k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return c.PeakPagefileUsage
from pathlib import Path
from docautomate import mrz
base = peak()
img = mrz.open_image(Path(sys.argv[2]), int(sys.argv[3]))
print(peak() - base, img.size[0], img.size[1])
"""


@pytest.mark.skipif(os.name != "nt", reason="the peak is read with GetProcessMemoryInfo")
def test_progressive_jpeg_does_not_reach_the_web_process(tmp_path):
    """Before: an 8000x8000 progressive 4:4:4 JPEG took +449 MB in the web process at max_side 4000 (libjpeg's
    whole-image coefficient buffer, not counted). Now the parent holds the result only (at 480: < 1 MB)."""
    g = Image.linear_gradient("L").resize((8000, 8000))
    p = tmp_path / "prog.jpg"
    Image.merge("RGB", (g, g, g)).save(p, "JPEG", progressive=True, subsampling=0, quality=60)
    del g
    out = subprocess.run([sys.executable, "-c", _PEAK_PROBE, str(ROOT), str(p), "480"], capture_output=True,
                         text=True, timeout=120, check=True).stdout.split()
    assert (int(out[1]), int(out[2])) == (480, 480)
    assert int(out[0]) < 40_000_000, int(out[0])


# ------------------------------------------------------------------ the callers

def test_thumbnail_of_a_tiff_named_jpg_comes_from_the_child(client, app, monkeypatch):
    from test_bat_files_attachments import _upload, _workers
    monkeypatch.setattr(mrz, "_decode", lambda *a: (_ for _ in ()).throw(AssertionError("in-process")))
    buf = io.BytesIO()
    Image.new("RGB", (900, 600), (10, 200, 10)).save(buf, "TIFF")
    (a,) = _workers(app, 1)
    aid = _upload(client, app, a, buf.getvalue(), "photo.jpg")
    r = client.get(f"/attachments/{aid}/thumb")
    assert r.status_code == 200 and Image.open(io.BytesIO(r.data)).size == (480, 320)


def test_lease_photo_and_intake_go_through_the_child(tmp_path, monkeypatch):
    from docautomate import lease_admin, lease_intake
    from werkzeug.datastructures import FileStorage
    monkeypatch.setattr(mrz, "_decode", lambda *a: (_ for _ in ()).throw(AssertionError("in-process")))
    monkeypatch.setattr(lease_admin, "files_dir", lambda: tmp_path)
    monkeypatch.setattr(lease_intake, "_intake_dir", lambda: tmp_path)
    buf = io.BytesIO()
    Image.new("RGB", (1600, 1000), (1, 2, 3)).save(buf, "PNG")
    name = lease_admin._store_photo(7, FileStorage(io.BytesIO(buf.getvalue()), "p.png"))
    assert Image.open(tmp_path / name).size == (800, 500)
    rel, mime, size, _sha = lease_intake._store_intake_image(9, "passport", FileStorage(io.BytesIO(buf.getvalue()),
                                                                                         "p.png"))
    assert mime == "image/jpeg" and Image.open(tmp_path / Path(rel).name).size == (1200, 750)
    with pytest.raises(ValueError) as e:
        lease_admin._store_photo(7, FileStorage(io.BytesIO(b"%!PS-Adobe-3.0 EPSF"), "p.png"))
    assert "не е снимка" in str(e.value)
    with pytest.raises(ValueError) as e:
        lease_intake._store_intake_image(9, "passport", FileStorage(io.BytesIO(b"not a picture"), "p.png"))
    assert "valid JPG or PNG" in str(e.value)
    monkeypatch.setattr(mrz, "MAX_PIXELS", 1000)
    with pytest.raises(ValueError) as e:
        lease_intake._store_intake_image(9, "passport", FileStorage(io.BytesIO(buf.getvalue()), "p.png"))
    assert "too large" in str(e.value)


# ------------------------------------------------------------------ one slot wait per generation run

def _case_with_templates(client, app, n):
    """A case whose type has at least n Word templates in the main set (copies of one that fills)."""
    from test_app import _employer, _id_from
    from test_documents import _db, _worker
    from docautomate import db as dbm
    eid = _id_from(client.post("/employers/new", data=_employer("ДЕТЕ ООД")))
    cid = _worker(client, app, eid, "NPL", "3 години", residence_address="гр. София, ул. Жилищна 1")
    client.post(f"/candidates/{cid}/generate")
    c = _db(app)
    try:
        case = c.execute('SELECT id, case_type_id FROM "case" WHERE candidate_id=?', (cid,)).fetchone()
        made = c.execute("SELECT template_name FROM generated_file WHERE docx_name IS NOT NULL AND docx_name != ''"
                         " LIMIT 1").fetchone()
        src = c.execute("SELECT * FROM doc_template WHERE name=?", (made["template_name"],)).fetchone()
        cols = [r[1] for r in c.execute("PRAGMA table_info(doc_template)") if r[1] != "id"]
        with app.app_context():
            tdir = Path(dbm.data_dir()) / "templates"
        for i in range(n):
            fname = f"copy{i}-{src['filename']}"
            shutil.copyfile(tdir / src["filename"], tdir / fname)
            vals = [f"{src['name']} копие {i}" if k == "name" else fname if k == "filename"
                    else None if k == "master_key" else src[k] for k in cols]
            tid = c.execute(f"INSERT INTO doc_template ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                            vals).lastrowid
            c.execute("INSERT INTO case_type_template (case_type_id, template_id) VALUES (?,?)",
                      (case["case_type_id"], tid))
        c.commit()
    finally:
        c.close()
    return case["id"]


def test_generation_with_both_slots_held_waits_once(client, app, monkeypatch):
    monkeypatch.setattr(render, "to_pdf", lambda files, outdir: {})
    monkeypatch.setattr(render, "FILL_SLOT_WAIT", 0.5)
    case_id = _case_with_templates(client, app, 12)
    started = []
    monkeypatch.setattr(render, "_run_child_now", lambda *a: started.append(a) or ("ok", ""))
    held = 0
    try:
        while render._FILL_SLOTS.acquire(blocking=False):
            held += 1
        assert held == render.FILL_CHILDREN
        t0 = time.perf_counter()
        r = client.post(f"/cases/{case_id}/generate")
        secs = time.perf_counter() - t0
    finally:
        for _ in range(held):
            render._FILL_SLOTS.release()
    assert r.status_code == 302
    assert secs < 3 * render.FILL_SLOT_WAIT, secs          # before: 0.5 s per template (>= 6 s here)
    assert not started
    from test_documents import _db
    c = _db(app)
    rows = c.execute("SELECT error FROM generated_file WHERE generation_id=(SELECT MAX(id) FROM generation)"
                     ).fetchall()
    c.close()
    busy = [x for x in rows if x["error"] == render._GEN_BUSY]
    assert len(busy) >= 12, [x["error"] for x in rows]


# ------------------------------------------------------------------ the flash message fits the cookie

def _session_cookie(resp):
    return next((h for h in resp.headers.getlist("Set-Cookie") if h.startswith("session=")), "")


def test_flash_of_many_long_errors_fits_the_session_cookie(client, app, monkeypatch):
    monkeypatch.setattr(render, "to_pdf", lambda files, outdir: {})
    case_id = _case_with_templates(client, app, 12)
    rnd = random.Random(6)

    def fail(template, ctx, out):
        text = "".join(chr(rnd.randrange(0x410, 0x450)) for _ in range(render.MAX_ERROR_TEXT)) + render._CUT_NOTE
        raise render.FillError(text)
    monkeypatch.setattr(render, "fill_docx_bounded", fail)
    r = client.post(f"/cases/{case_id}/generate")
    cookie = _session_cookie(r)
    assert cookie and len(cookie) < 4000, len(cookie)       # before: one such error alone was 3112 bytes
    with client.session_transaction() as s:
        msgs = [m for _cat, m in s.get("_flashes", [])]
    text = next(m for m in msgs if m.startswith("Част от документите не са готови"))
    assert "и още" in text and len(text) <= 800, len(text)


def test_flash_is_capped_at_the_source(app):
    from docautomate import app as app_mod
    with app.test_request_context("/"):
        app_mod.flash("я" * 50_000, "error")
        from flask import session
        (_cat, msg), = session["_flashes"]
    assert len(msg) <= app_mod.MAX_FLASH
    summary = app_mod._issues([f"бланка {i}: " + "ж" * 3000 for i in range(12)])
    assert summary.count("бланка") == app_mod.FLASH_ISSUES and "и още 9" in summary
    assert len(summary) < app_mod.MAX_FLASH


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))


# ------------------------------------------------------------------ JPEG: the cap is the decoded size (review R6)

def test_a_108_mpx_phone_jpeg_opens_again(tmp_path):
    """Review of round 6 (measured): applying MAX_PIXELS to a JPEG's ORIGINAL size refused 108 and 200 MP phone
    photos, which a reduced-scale (draft) decode opens cheaply. A baseline JPEG is capped by what is decoded."""
    p = tmp_path / "phone.jpg"
    Image.new("L", (12000, 9000), 128).save(p, "JPEG", quality=60)     # 108 Mpx > MAX_PIXELS (100 Mpx)
    assert 12000 * 9000 > mrz.MAX_PIXELS
    img = mrz.open_image(p, mrz.MAX_WORK_SIDE)
    assert img.size == (4000, 3000)


def test_a_progressive_jpeg_is_counted_by_its_full_size_coefficient_buffer_in_the_parent(tmp_path, monkeypatch):
    """A progressive JPEG keeps a full-size coefficient buffer (2 bytes a sample) whatever draft picks: it is
    counted from the frame header (SOF2) and an oversized one never starts a child."""
    p = _jpeg(tmp_path / "prog.jpg", (2000, 1500), progressive=True)
    started = []
    monkeypatch.setattr(childproc, "run_python", lambda *a: started.append(a) or (0, ""))
    monkeypatch.setattr(mrz, "MAX_DECODE_BYTES", 2000 * 1500 * 3 * 2 - 1)
    with pytest.raises(mrz.MrzError) as e:
        mrz.open_image(p, 480)
    assert e.value.kind == "too_big" and not started


def test_the_same_size_baseline_jpeg_is_not_charged_the_progressive_buffer(tmp_path, monkeypatch):
    p = _jpeg(tmp_path / "base.jpg", (2000, 1500))
    monkeypatch.setattr(mrz, "MAX_DECODE_BYTES", 2000 * 1500 * 3 * 2 - 1)
    assert mrz.open_image(p, 480).size == (480, 360)


def test_pillows_own_bomb_limit_reads_as_too_big_not_as_a_wrong_format(tmp_path, monkeypatch):
    p = _jpeg(tmp_path / "a.jpg", (400, 300))
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)                 # in-process: call the child's code
    with pytest.raises(mrz.MrzError) as e:
        mrz._decode(p, 480, mrz.MAX_PIXELS, mrz.MAX_DECODE_BYTES)
    assert e.value.kind == "too_big"
