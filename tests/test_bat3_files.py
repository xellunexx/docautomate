"""Battery round 3, group "files": FILES-1..FILES-7.

FILES-1/3: the upload test fill runs in a child process with a time limit (and a memory limit on Linux); the
in-process fill counts loop steps and checks list/tuple/dict literals and slice before they grow.
FILES-2: no bytes (encode / to_bytes refused; bytes checked like text). FILES-4: integer size budget for ** and *.
FILES-5: filter arguments are read by name (wordwrap). FILES-6: {}-format widths parsed like Python does.
FILES-7: big PNG/WEBP and JPEG photos that the reader can shrink are no longer refused."""
import os
import time
import tracemalloc
from pathlib import Path

import docx
import pytest

from docautomate import mrz, render
from docautomate.context import sample_context

ROOT = Path(__file__).resolve().parent.parent


def _make(tmp_path, text, name="t.docx"):
    d = docx.Document()
    d.add_paragraph(text)
    path = tmp_path / name
    d.save(path)
    return path


def _fill_peak(tmp_path, payload, ctx=None):
    """Fill in-process; return (exception or None, peak MB, seconds)."""
    path = _make(tmp_path, payload)
    tracemalloc.start()
    t0 = time.perf_counter()
    err = None
    try:
        render.fill_docx(path, ctx or sample_context(), tmp_path / "out.docx")
    except Exception as exc:      # noqa: BLE001 - the test looks at the type
        err = exc
    secs = time.perf_counter() - t0
    peak = tracemalloc.get_traced_memory()[1] / 1e6
    tracemalloc.stop()
    return err, peak, secs


# ------------------------------------------------------------------ FILES-1: refuse before building

@pytest.mark.parametrize("payload", [
    "{% set a = 'A' * 1000000 %}{% set b = [a, a, a, a, a] %}{% set c = [b, b, b, b, b] %}{{ c }}",
    "{% set a = 'A' * 1000000 %}{% set b = (a, a, a, a, a) %}{{ b }}",
    "{% set a = 'A' * 1000000 %}{% set b = {'x': a, 'y': a, 'z': a} %}{{ b }}",
    "{{ [1]|slice(3000000)|list|length }}",
])
def test_big_literal_or_slice_is_refused_before_it_is_built(tmp_path, payload):
    err, peak, secs = _fill_peak(tmp_path, payload)
    assert isinstance(err, render.TemplateLimitError), err
    assert peak < 30, peak
    assert secs < 5


def test_upload_check_fills_in_a_child_process(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("the upload test fill ran inside the web process")
    monkeypatch.setattr(render, "fill_docx", boom)
    c = render.check_template(_make(tmp_path, "{{ candidate.name_cyr }}"))
    assert c.ok, c.errors


def test_upload_check_that_runs_too_long_is_refused_and_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "CHECK_TIMEOUT", 0.05)
    t0 = time.perf_counter()
    c = render.check_template(_make(tmp_path, "{{ candidate.name_cyr }}"))
    assert not c.ok
    assert "твърде дълго" in " ".join(c.errors), c.errors
    assert time.perf_counter() - t0 < 30


def test_upload_check_child_that_dies_is_refused_in_bulgarian(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "_CHILD_CODE", "import sys; sys.exit(3)")
    c = render.check_template(_make(tmp_path, "{{ candidate.name_cyr }}"))
    assert not c.ok
    assert "Пробното попълване" in " ".join(c.errors), c.errors


@pytest.mark.skipif(os.name == "nt", reason="the memory limit exists on Linux (the server) only")
def test_child_memory_limit_is_set_on_linux():
    import resource
    import subprocess
    import sys
    code = ("import resource; from docautomate import render; render._limit_child_memory(); "
            "print(resource.getrlimit(resource.RLIMIT_AS)[0])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT, check=True)
    limit = int(out.stdout.strip())
    assert limit != resource.RLIM_INFINITY and limit <= 8 * render.CHECK_MEMORY


# ------------------------------------------------------------------ FILES-3: loop steps are counted

def test_nested_loops_over_a_text_are_stopped_quickly(tmp_path):
    payload = ("{% set s = 'A' * 300 %}{% for i in s %}{% for j in s %}{% for k in s %}"
               "{% endfor %}{% endfor %}{% endfor %}done")
    err, _, secs = _fill_peak(tmp_path, payload)
    assert isinstance(err, render.TemplateLimitError), err
    assert "Бланката прави твърде" in str(err)
    assert secs < 5


def test_recursive_loop_calls_are_counted_too(tmp_path):
    payload = "{% for x in [0] recursive %}{% if x < 3 %}{{ loop([x + 1] * 400) }}{% endif %}{% endfor %}"
    err, _, secs = _fill_peak(tmp_path, payload)
    assert isinstance(err, render.TemplateLimitError), err
    assert secs < 5


def test_slow_template_is_refused_at_upload(tmp_path):
    payload = ("{% set s = 'A' * 300 %}{% for i in s %}{% for j in s %}{% for k in s %}"
               "{% endfor %}{% endfor %}{% endfor %}done")
    c = render.check_template(_make(tmp_path, payload))
    assert not c.ok and "твърде" in " ".join(c.errors), c.errors


def test_ordinary_loops_still_fill(tmp_path):
    payload = ("{% for w in ['a', 'b', 'c'] %}{{ loop.index }}/{{ loop.length }}{{ w }}{% if loop.last %}!{% endif %}"
               "{% endfor %}{% for k, v in {'x': 1}.items() %}{{ k }}={{ v }}{% endfor %}"
               "{% for i in range(5) if i is odd %}{{ i }}{% else %}none{% endfor %}"
               "{% for x in [[1, [2]], [3]] recursive %}<{% if x is iterable %}{{ loop(x) }}{% else %}{{ x }}"
               "{% endif %}>{% endfor %}")
    out = render.fill_docx(_make(tmp_path, payload), sample_context(), tmp_path / "out.docx")
    text = docx.Document(str(out)).paragraphs[0].text
    assert text.startswith("1/3a2/3b3/3c!x=113"), text
    assert text.endswith("<<1><<2>>><<3>>"), text        # the same output as before the loop counter


# ------------------------------------------------------------------ FILES-2: bytes

@pytest.mark.parametrize("payload", [
    "{{ 'x'.encode().ljust(100000000)|length }}",
    "{{ (5).to_bytes(100000000, 'big')|length }}",
])
def test_bytes_cannot_be_made_in_a_template(tmp_path, payload):
    c = render.check_template(_make(tmp_path, payload))
    assert not c.ok, c.errors
    err, peak, _ = _fill_peak(tmp_path, payload)
    assert err is not None and peak < 30, (err, peak)
    assert "не е позволено" in str(err), err


@pytest.mark.parametrize("value", [b"x", bytearray(b"x")])
def test_bytes_from_the_data_are_limited_like_text(tmp_path, value):
    ctx = sample_context()
    ctx["candidate"]["blob"] = value
    err, peak, _ = _fill_peak(tmp_path, "{{ candidate.blob.ljust(100000000)|length }}", ctx)
    assert isinstance(err, render.TemplateLimitError), err
    assert peak < 30, peak


# ------------------------------------------------------------------ FILES-4: integer size

@pytest.mark.parametrize("payload", [
    "{% set n = (10 ** 10000) ** 1000 %}{{ n > 0 }}",
    "{% set a = 10 ** 9000 %}{% set m = a * a * a * a * a * a * a * a * a * a * a * a %}{{ m > 0 }}",
])
def test_huge_integers_are_refused_quickly(tmp_path, payload):
    err, _, secs = _fill_peak(tmp_path, payload)
    assert isinstance(err, render.TemplateLimitError), err
    assert "голямо число" in str(err)
    assert secs < 3


def test_ordinary_arithmetic_still_fills(tmp_path):
    out = render.fill_docx(_make(tmp_path, "{{ 2 ** 10 }} {{ 1500000 * 12 }} {{ (-3) ** 3 }} {{ 2 ** -1 }}"),
                           sample_context(), tmp_path / "out.docx")
    assert docx.Document(str(out)).paragraphs[0].text == "1024 18000000 -27 0.5"


# ------------------------------------------------------------------ FILES-5: arguments by name

def test_wordwrap_positional_wrapstring_is_checked_before_the_work(tmp_path):
    err, peak, _ = _fill_peak(tmp_path, "{{ ('a ' * 2000)|wordwrap(1, true, 'B' * 50000) }}")
    assert isinstance(err, render.TemplateLimitError), err
    assert peak < 20, peak


def test_filters_with_positional_arguments_still_work(tmp_path):
    payload = "{{ 'aaa bbb'|wordwrap(3, true, '|') }} {{ 'x'|center(5) }}|{{ 'ab'|replace('a', 'c') }} {{ [1, 2]|join('-') }}"
    out = render.fill_docx(_make(tmp_path, payload), sample_context(), tmp_path / "out.docx")
    assert docx.Document(str(out)).paragraphs[0].text == "aaa|bbb   x  |cb 1-2"


# ------------------------------------------------------------------ FILES-6: {}-format widths

@pytest.mark.parametrize("payload", [
    "{{ '{:0>20000000}'.format('x') }}",
    "{{ '{:>{}}'.format('x', '20000000') }}",
    "{{ '{0:>{w}}'.format('x', w=20000000) }}",
    "{{ '{:.20000000f}'.format(1.5) }}",
    "{{ '{a:x^20000000}'.format_map({'a': 'x'}) }}",
])
def test_format_width_is_checked_before_the_work(tmp_path, payload):
    err, peak, _ = _fill_peak(tmp_path, payload)
    assert isinstance(err, render.TemplateLimitError), err
    assert peak < 10, peak


def test_ordinary_format_still_works(tmp_path):
    payload = "{{ '{:>5}|{:0>3}|{:.2f}|{0:{1}}'.format('ab', 7, 1.234) }}"
    with pytest.raises(Exception):      # mixing automatic and manual numbering is Python's own error
        render.fill_docx(_make(tmp_path, payload), sample_context(), tmp_path / "x.docx")
    payload = "{{ '{:>5}|{:0>3}|{:.2f}'.format('ab', 7, 1.234) }} {{ '{0:{1}}|'.format('x', 3) }}"
    out = render.fill_docx(_make(tmp_path, payload), sample_context(), tmp_path / "out.docx")
    assert docx.Document(str(out)).paragraphs[0].text == "   ab|007|1.23 x  |"


# ------------------------------------------------------------------ FILES-7: big photos

@pytest.fixture(scope="module")
def big_pictures(tmp_path_factory):
    from PIL import Image
    d = tmp_path_factory.mktemp("big")
    jpg, png = d / "a.jpg", d / "b.png"
    Image.new("RGB", (7999, 6600), (200, 180, 160)).save(jpg, "JPEG", quality=60)
    Image.new("RGB", (9248, 6936), (200, 180, 160)).save(png, "PNG")
    return jpg, png


def test_big_jpeg_the_reader_cannot_reduce_opens(big_pictures):
    img = mrz.open_image(big_pictures[0], mrz.MAX_WORK_SIDE)
    assert max(img.size) <= mrz.MAX_WORK_SIDE and img.mode == "RGB"


def test_64_mpx_png_opens(big_pictures):
    img = mrz.open_image(big_pictures[1], mrz.MAX_WORK_SIDE)
    assert max(img.size) <= mrz.MAX_WORK_SIDE and img.size[0] > img.size[1] and img.mode == "RGB"


def test_picture_over_the_hard_cap_is_still_refused(tmp_path, monkeypatch):
    from PIL import Image
    p = tmp_path / "c.png"
    Image.new("RGBA", (300, 200)).save(p, "PNG")
    monkeypatch.setattr(mrz, "MAX_PIXELS", 300 * 200 - 1)
    with pytest.raises(mrz.MrzError, match="твърде голямо"):
        mrz.open_image(p, 100)


def test_palette_picture_is_reduced_and_converted(tmp_path):
    from PIL import Image
    p = tmp_path / "p.png"
    Image.new("P", (3000, 1000)).save(p, "PNG")
    img = mrz.open_image(p, 1000)
    assert img.size == (1000, 333) and img.mode == "RGB"


# ------------------------------------------------------------------ every shipped template still fills

def _shipped_templates():
    skip = {".venv", ".git", "node_modules"}
    out = []
    for p in ROOT.rglob("*.docx"):
        parts = p.relative_to(ROOT).parts
        if any(x in skip or x.startswith(("data", ".")) for x in parts[:-1]):
            continue
        out.append(p)
    return sorted(out)


SHIPPED = _shipped_templates()


def test_shipped_templates_are_found():
    assert len(SHIPPED) >= 15


@pytest.mark.parametrize("path", SHIPPED, ids=lambda p: str(p.relative_to(ROOT)))
def test_every_shipped_template_fills_in_the_sandbox(path, tmp_path):
    out = render.fill_docx(path, sample_context(), tmp_path / "out.docx")
    assert out.exists()
    c = render.check_template(path)
    assert c.ok, (c.errors, c.unknown)


def test_installing_the_shipped_masters_starts_no_test_fill(tmp_path, monkeypatch):
    from docautomate.app import create_app
    from docautomate.db import connect
    calls = []
    monkeypatch.setattr(render, "_test_fill", lambda path: calls.append(path))
    app = create_app(data_dir=tmp_path / "d", testing=True)
    conn = connect(Path(app.config["DATABASE"]))
    n = conn.execute("SELECT count(*) FROM doc_template WHERE is_master=1 AND placeholders<>''").fetchone()[0]
    conn.close()
    assert n > 0 and calls == []
