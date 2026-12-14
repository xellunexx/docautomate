"""Battery round 3, group "files", reviewer round 5.

FILES-R5: the fill child's error text is capped where it is made (_child_main), and the parent reads neither
an oversized result.json nor more than the tail of the child's stderr, so a template whose error message is
hundreds of MB long cannot reach the web process through the error channel.
FILES-R4a-webp: the WEBP decoder's own buffers (two full-size canvases held while the file is open, plus the
frame copy made while it loads) are counted in the decode budget; the count is checked against a measured peak.
FILES-R1-concurrency: at most FILL_CHILDREN fill children run at once; a fill that cannot get a slot within
FILL_SLOT_WAIT seconds gets a neutral "busy, try again" message instead of waiting without end."""
import json
import os
import subprocess
import sys
import threading
import time
import tracemalloc
from pathlib import Path

import pytest

from docautomate import mrz, render

from test_bat3_files import _make

ROOT = Path(__file__).resolve().parent.parent
# A template whose error text is built from dict views (the in-child size check counts a view as 1): the
# message is n x ~1 M characters. Measured before the fix: n=100 put 200 MB in the web process.
_HUGE_ERROR = "{% set v = {1: 'a' * 999000}.values() %}{{ [1].index([v] * 30) }}"


def _peak(fn):
    tracemalloc.start()
    try:
        out = fn()
    finally:
        peak = tracemalloc.get_traced_memory()[1] / 1e6
        tracemalloc.stop()
    return out, peak


def _generate(tmp_path, payload):
    path = _make(tmp_path, payload)
    try:
        render.fill_docx_bounded(path, render.sample_context(), tmp_path / "out.docx")
    except render.FillError as exc:
        return str(exc)
    return None


# ------------------------------------------------------------------ FILES-R5: the error channel is bounded

def test_huge_template_error_is_cut_in_the_child_at_generation(tmp_path):
    msg, peak = _peak(lambda: _generate(tmp_path, _HUGE_ERROR))
    assert msg is not None
    assert len(msg) <= render.MAX_ERROR_TEXT + 100, len(msg)
    assert msg.endswith(render._CUT_NOTE), msg[-80:]
    assert peak < 10, peak                     # before: ~60 MB for n=30 (2 bytes a character, copies)


def test_huge_template_error_is_cut_at_the_upload_check(tmp_path):
    path = _make(tmp_path, _HUGE_ERROR)
    msg, peak = _peak(lambda: render._test_fill(path))
    assert msg.startswith("Пробното попълване не успя: ")
    assert len(msg) <= render.MAX_ERROR_TEXT + 200, len(msg)
    assert peak < 10, peak


def test_short_template_error_is_kept_whole(tmp_path):
    msg = _generate(tmp_path, "{{ [1].index(2) }}")
    assert msg and render._CUT_NOTE not in msg and "is not in list" in msg, msg


def test_oversized_result_file_is_not_read(tmp_path, monkeypatch, caplog):
    """Whatever the child writes, the parent does not load a result over MAX_RESULT_BYTES."""
    monkeypatch.setattr(render, "_CHILD_CODE", "import sys, json; open(sys.argv[3], 'w').write(json.dumps("
                        "{'error': {'kind': 'template', 'text': 'x' * 20_000_000}}))")
    msg, peak = _peak(lambda: _generate(tmp_path, "{{ candidate.name_cyr }}"))
    assert msg == render._GEN_TOO_LONG, msg[:80]
    assert peak < 5, peak                      # before: 20 MB text read, decoded and kept


def test_only_the_tail_of_the_child_stderr_is_read(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "_CHILD_CODE", "import sys; sys.stderr.write('e' * 30_000_000); sys.exit(3)")
    msg, peak = _peak(lambda: _generate(tmp_path, "{{ candidate.name_cyr }}"))
    assert msg == render._GEN_NOT_RUN, msg
    assert peak < 5, peak                      # before: the whole 30 MB read to keep 2000 bytes


# ------------------------------------------------------------------ FILES-R4a-webp: decoder buffers counted

def test_webp_budget_counts_the_decoder_canvases_and_frame_copy():
    side = mrz.MAX_WORK_SIDE
    for w, h, mode in ((8000, 8000, "RGB"), (7000, 7000, "RGBA"), (3000, 2000, "RGB")):
        base = mrz._decode_peak(w, h, mode, side)
        canvas = w * h * 4
        assert mrz._decode_peak(w, h, mode, side, "WEBP") == 2 * canvas + max(canvas + w * h * 4, base)
        assert mrz._decode_peak(w, h, mode, side, "PNG") == base       # other readers: no extra buffer


def test_webp_caps_and_png_promise():
    side = mrz.MAX_WORK_SIDE
    assert mrz._decode_peak(8000, 8000, "RGB", side, "PNG") <= mrz.MAX_DECODE_BYTES     # 64 Mpx PNG opens
    assert mrz._decode_peak(8000, 8000, "RGB", side, "WEBP") > mrz.MAX_DECODE_BYTES     # measured 1034 MB
    assert mrz._decode_peak(5000, 5000, "RGB", side, "WEBP") <= mrz.MAX_DECODE_BYTES    # 25 Mpx WEBP opens
    assert mrz._decode_peak(5100, 5100, "RGB", side, "WEBP") > mrz.MAX_DECODE_BYTES
    assert mrz._decode_peak(5000, 5000, "RGBA", side, "WEBP") <= mrz.MAX_DECODE_BYTES


def test_open_image_refuses_a_webp_by_its_counted_peak(tmp_path, monkeypatch):
    from PIL import Image
    p = tmp_path / "a.webp"
    Image.new("RGB", (300, 200), (10, 20, 30)).save(p, "WEBP", lossless=True)
    need = mrz._decode_peak(300, 200, "RGB", 100, "WEBP")
    monkeypatch.setattr(mrz, "MAX_DECODE_BYTES", need - 1)
    with pytest.raises(mrz.MrzError, match="твърде голямо"):
        mrz.open_image(p, 100)
    monkeypatch.setattr(mrz, "MAX_DECODE_BYTES", need)
    assert mrz.open_image(p, 100).size == (100, 67)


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
from PIL import Image
from docautomate import mrz
base = peak()
try:
    # the decode as the decode child runs it (round 6: open_image only starts that child)
    mrz._decode(Path(sys.argv[2]), 1000, mrz.MAX_PIXELS, mrz.MAX_DECODE_BYTES)
    ok = "opened"
except mrz.MrzError:
    ok = "refused"
measured = peak() - base
with Image.open(sys.argv[2]) as im:         # after the measure: opening a WEBP makes its canvases
    w, h = im.size; counted = mrz._decode_peak(w, h, im.mode, 1000, im.format)
print(measured, counted, ok)
"""


def _probe(path):
    out = subprocess.run([sys.executable, "-c", _PEAK_PROBE, str(ROOT), str(path)], capture_output=True,
                         text=True, timeout=120, check=True).stdout.split()
    return int(out[0]), int(out[1]), out[2]


@pytest.mark.skipif(os.name != "nt", reason="the peak is read with GetProcessMemoryInfo")
@pytest.mark.parametrize("mode,fmt", [("RGB", "WEBP"), ("RGBA", "WEBP"), ("RGB", "PNG")])
def test_counted_peak_covers_the_measured_peak(tmp_path, mode, fmt):
    from PIL import Image
    p = tmp_path / f"a.{fmt.lower()}"
    Image.new(mode, (3000, 3000), (200, 100, 50, 128)[:len(mode)]).save(p, fmt, **(
        {"lossless": True} if fmt == "WEBP" else {}))
    measured, counted, ok = _probe(p)
    assert ok == "opened"
    # before: WEBP RGB 3000x3000 counted 36 MB, measured ~145 MB (four 36 MB buffers at load)
    assert measured <= counted + 12_000_000, (measured, counted)
    assert counted <= measured * 1.25 + 12_000_000, (measured, counted)   # not wildly over-counted either


@pytest.mark.skipif(os.name != "nt", reason="the peak is read with GetProcessMemoryInfo")
def test_a_refused_webp_is_refused_before_its_decoder_is_made(tmp_path):
    """libwebp allocates its two canvases when the file is opened: the size is checked from the header first."""
    from PIL import Image
    p = tmp_path / "big.webp"
    Image.new("RGB", (6000, 6000), (200, 100, 50)).save(p, "WEBP", lossless=True)     # 592 MB counted
    measured, counted, ok = _probe(p)
    assert ok == "refused" and counted > mrz.MAX_DECODE_BYTES
    assert measured < 20_000_000, measured        # before: ~288 MB (two 144 MB canvases) just to say no


@pytest.mark.parametrize("w,h,lossless", [(300, 200, True), (300, 200, False), (17, 5, True)])
def test_webp_header_size_matches_pillow(tmp_path, w, h, lossless):
    from PIL import Image
    for mode in ("RGB", "RGBA"):
        p = tmp_path / f"a_{mode}.webp"
        Image.new(mode, (w, h), (1, 2, 3, 4)[:len(mode)]).save(p, "WEBP", lossless=lossless)
        assert mrz._webp_size(p.read_bytes()[:30]) == (w, h)
    assert mrz._webp_size(b"RIFF" + bytes(4) + b"WEBPVP8 " + bytes(14)) is None   # no start code: no size


def test_a_webp_without_a_readable_size_is_refused_as_damaged(tmp_path):
    p = tmp_path / "bad.webp"
    p.write_bytes(b"RIFF" + (64).to_bytes(4, "little") + b"WEBPVP8L" + bytes(60))
    with pytest.raises(mrz.MrzError, match="повредено|не може"):
        mrz.open_image(p, 100)


# ------------------------------------------------------------------ FILES-R1-concurrency: two children at most

def test_at_most_two_fill_children_run_at_once(tmp_path, monkeypatch):
    live, most = [0], [0]
    lock = threading.Lock()

    def slow(tmp, job, what):
        with lock:
            live[0] += 1
            most[0] = max(most[0], live[0])
        time.sleep(0.3)
        with lock:
            live[0] -= 1
        return "ok", ""
    monkeypatch.setattr(render, "_run_child_now", slow)
    monkeypatch.setattr(render, "FILL_SLOT_WAIT", 30)
    out = []
    threads = [threading.Thread(target=lambda: out.append(render._run_child(tmp_path, {}, "t")))
               for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert render.FILL_CHILDREN == 2
    assert most[0] == 2, most
    assert out == [("ok", "")] * 6


def test_a_fill_that_cannot_get_a_slot_gets_the_busy_message(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(render, "_run_child_now", lambda *a: started.append(a) or ("ok", ""))
    monkeypatch.setattr(render, "FILL_SLOT_WAIT", 0.2)
    path = _make(tmp_path, "{{ candidate.name_cyr }}")
    held = 0
    try:
        while render._FILL_SLOTS.acquire(blocking=False):
            held += 1
        assert held == render.FILL_CHILDREN
        t0 = time.perf_counter()
        assert render._test_fill(path) == render._MSG_BUSY
        with pytest.raises(render.FillError) as e:
            render.fill_docx_bounded(path, render.sample_context(), tmp_path / "out.docx")
        assert str(e.value) == render._GEN_BUSY
        assert time.perf_counter() - t0 < 2
        assert not started
    finally:
        for _ in range(held):
            render._FILL_SLOTS.release()
    assert render._test_fill(path) is None and len(started) == 1     # slots free again: it runs


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
