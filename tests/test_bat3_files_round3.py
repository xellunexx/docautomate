"""Battery round 3, group "files", reviewer round 3: FILES-R1..FILES-R4.

FILES-R1: generation is bounded like the upload check: a per-fill time limit (FILL_TIMEOUT) checked by the
sandbox, and a lazy iterable (map/select/... output) handed to a filter or method is collected under the size
limit first, so join and friends are refused before the work - also when the heavy part hides behind a
data-dependent {% if %} that the sample data never reaches.
FILES-R2: 1-bit and palette pictures are shrunk with smoothing (thin strokes survive), not NEAREST.
FILES-R3: a test-fill child that leaves no result is reported as memory only when it ran out of memory.
FILES-R4: the decode cap counts bytes held in memory, not only pixels."""
import logging
import os
import sys

import pytest

from docautomate import mrz, render
from docautomate.context import PLACEHOLDERS, sample_context

from test_bat3_files import _fill_peak, _make


# ------------------------------------------------------------------ FILES-R1: generation is bounded too

@pytest.mark.parametrize("payload", [
    "{{ ('A' * 3000)|map('upper')|join('B' * 100000)|length }}",
    "{{ ('B' * 100000).join(('A' * 3000)|map('upper'))|length }}",
    "{{ range(10000)|map('string')|map('center', 1000)|list|length }}",
    "{{ range(10000)|map('string')|map('center', 1000)|select|list|length }}",
    "{% set n = namespace(l=[]) %}{{ n.l.extend(range(10000)|map('string')|map('center', 1000)) }}",
    "{{ lipsum(200000)|length }}",            # a global: its size is checked before it is made
])
def test_lazy_iterables_are_refused_before_the_work(tmp_path, payload):
    err, peak, secs = _fill_peak(tmp_path, payload)
    assert isinstance(err, render.TemplateLimitError), err
    assert peak < 30, peak
    assert secs < 5


def test_lazy_iterables_still_work_when_small(tmp_path):
    from docx import Document
    payload = ("{{ ['a', 'b', 'c']|map('upper')|join('-') }}|{{ '+'.join(['x', 'y']|map('upper')) }}|"
               "{{ range(5)|select('odd')|list }}|{{ ['b', 'a']|map('upper')|sort|first }}|"
               "{% for w in ['p', 'q']|map('upper') %}{{ w }}{% endfor %}")
    err, _, _ = _fill_peak(tmp_path, payload)
    assert err is None, err
    text = Document(tmp_path / "out.docx").paragraphs[0].text
    assert text == "A-B-C|X+Y|[1, 3]|A|PQ", text


def test_data_dependent_branch_is_bounded_at_generation(tmp_path):
    """The upload check fills sample data only; the heavy part runs with real data at generation."""
    key = next(k for k in PLACEHOLDERS if k.endswith("name_lat"))
    obj, attr = key.split(".")
    payload = ("{% if " + key + " == 'boom' %}{{ ('A' * 3000)|map('upper')|join('B' * 100000)|length }}"
               "{% endif %}ok")
    ctx = sample_context()
    target = ctx[obj]
    if isinstance(target, dict):
        target[attr] = "boom"
    else:
        setattr(target, attr, "boom")
    err, peak, secs = _fill_peak(tmp_path, payload, ctx)
    assert isinstance(err, render.TemplateLimitError), err
    assert peak < 30, peak            # was 301 MB before FILES-R1
    assert secs < 5


def test_generation_has_a_time_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "FILL_TIMEOUT", 0.3)
    # 40 000 loop steps (under MAX_LOOP), each lowering a 1 MB text: seconds of work without a clock
    payload = ("{% set s = 'A' * 1000000 %}{% for i in range(200) %}{% for j in range(200) %}"
               "{{ s.lower()|length > 0 }}{% endfor %}{% endfor %}")
    err, _, secs = _fill_peak(tmp_path, payload)
    assert isinstance(err, render.TemplateLimitError), err
    assert "твърде дълго" in str(err)
    assert secs < 5


def test_time_limit_counts_from_the_start_of_each_fill(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "FILL_TIMEOUT", 0.5)
    for _ in range(3):        # each fill gets its own budget; a quick one never hits it
        err, _, _ = _fill_peak(tmp_path, "{{ candidate.name_cyr }}")
        assert err is None, err


# ------------------------------------------------------------------ FILES-R2: thin strokes survive

def _lines(mode, w=2000, h=1000, every=9):
    from PIL import Image
    im = Image.new("L", (w, h), 255)
    px = im.load()
    for y in range(0, h, every):
        for x in range(w):
            px[x, y] = 0
    return im.convert(mode) if mode != "P" else im.convert("P", palette=Image.Palette.ADAPTIVE, colors=2)


def _dark_rows(img):
    from PIL import Image
    g = img.convert("L")
    w, h = g.size
    data = g.tobytes()
    return sum(1 for y in range(h) if min(data[y * w:(y + 1) * w]) < 200)


@pytest.mark.parametrize("mode,fmt", [("1", "TIFF"), ("1", "PNG"), ("P", "PNG"), ("P", "GIF")])
def test_thin_lines_survive_the_shrink(tmp_path, mode, fmt):
    p = tmp_path / f"lines.{fmt.lower()}"
    src = _lines(mode)
    src.save(p, fmt)
    img = mrz.open_image(p, 1000)
    assert img.mode == "RGB" and img.size == (1000, 500)
    reference = src.convert("RGB")
    reference.thumbnail((1000, 1000))            # the order used before FILES-7: smoothing on RGB
    assert _dark_rows(img) >= _dark_rows(reference) * 0.95, (_dark_rows(img), _dark_rows(reference))


# ------------------------------------------------------------------ FILES-R3: why the child left no result

def test_child_that_cannot_start_gets_a_neutral_message(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(render, "_CHILD_CODE", "import no_such_module_for_the_test")
    with caplog.at_level(logging.ERROR, logger=render.__name__):
        c = render.check_template(_make(tmp_path, "{{ candidate.name_cyr }}"))
    text = " ".join(c.errors)
    assert not c.ok
    assert "администратора" in text and "памет" not in text, text
    assert any("no_such_module_for_the_test" in r.getMessage() and r.levelno == logging.ERROR
               for r in caplog.records), caplog.records


def test_child_out_of_memory_keeps_the_memory_message(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "_CHILD_CODE", "raise MemoryError")
    c = render.check_template(_make(tmp_path, "{{ candidate.name_cyr }}"))
    assert not c.ok and "памет" in " ".join(c.errors), c.errors


@pytest.mark.skipif(os.name == "nt", reason="signals exist on Linux (the server) only")
def test_child_killed_by_a_signal_keeps_the_memory_message(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "_CHILD_CODE", "import os, signal; os.kill(os.getpid(), signal.SIGKILL)")
    c = render.check_template(_make(tmp_path, "{{ candidate.name_cyr }}"))
    assert not c.ok and "памет" in " ".join(c.errors), c.errors


# ------------------------------------------------------------------ FILES-R4: the cap counts bytes

def test_four_byte_picture_has_a_lower_pixel_cap_than_a_one_byte_one(tmp_path, monkeypatch):
    from PIL import Image
    gray, color = tmp_path / "g.png", tmp_path / "c.png"
    Image.new("L", (300, 200)).save(gray, "PNG")
    Image.new("RGBA", (300, 200)).save(color, "PNG")
    # room for 300x200 at 2 bytes a pixel: the gray picture fits, the 4-byte one does not
    monkeypatch.setattr(mrz, "MAX_DECODE_BYTES", 300 * 200 * 2)
    assert mrz.open_image(gray, 100).size == (100, 67)
    with pytest.raises(mrz.MrzError, match="твърде голямо"):
        mrz.open_image(color, 100)


def test_decode_cap_numbers():
    """Bytes a pixel as Pillow keeps them; the cap itself counts every working copy since FILES-R4a
    (test_bat3_files_round4): a 64 Mpx RGB picture opens, gray scans stop at MAX_PIXELS."""
    assert mrz._bytes_per_pixel("RGB") == 4 and mrz._bytes_per_pixel("L") == 1
    assert mrz._bytes_per_pixel("I;16") == 2 and mrz._bytes_per_pixel("CMYK") == 4
    assert mrz._decode_peak(10000, 10000, "L", mrz.MAX_WORK_SIDE) <= mrz.MAX_DECODE_BYTES


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
