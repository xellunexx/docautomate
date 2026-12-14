"""Battery round 3, group "files", reviewer round 4.

FILES-R1 (architecture): the generation fill runs in the same bounded child process as the upload check (time
limit, RLIMIT_AS on Linux, the whole process tree killed on Windows). The in-process sandbox limits stay as the
first line; the child is the bound, so a template whose one filter call runs for minutes (sum(start=[]) is
O(n^2)) or builds hundreds of MB (loop|join, dict views) can no longer reach the web process.
FILES-R4a: RGBA/LA pictures are turned into RGB/L before they are shrunk, and every working copy (decoded
picture, converted copy, the shrink's intermediate and result) is counted in the decode budget."""
import logging
import pickle
import sys
import time
import tracemalloc
from datetime import date
from decimal import Decimal
from pathlib import Path

import docx
import pytest

from docautomate import mrz, render
from docautomate.context import PLACEHOLDERS, Blank, sample_context

from test_bat3_files import _make

ROOT = Path(__file__).resolve().parent.parent


def _boom_ctx():
    """Sample data whose Latin name reaches the branch the upload check never takes."""
    key = next(k for k in PLACEHOLDERS if k.endswith("name_lat"))
    obj, attr = key.split(".")
    ctx = sample_context()
    ctx[obj][attr] = "boom"
    return key, ctx


def _hidden(body):
    key, ctx = _boom_ctx()
    return "{% if " + key + " == 'boom' %}" + body + "{% endif %}ok", ctx


def _bounded(tmp_path, payload, ctx=None):
    """Fill through the generation path; return (exception or None, parent peak MB, seconds)."""
    path = _make(tmp_path, payload)
    tracemalloc.start()
    t0 = time.perf_counter()
    err = None
    try:
        render.fill_docx_bounded(path, ctx or sample_context(), tmp_path / "out.docx")
    except Exception as exc:      # noqa: BLE001 - the test looks at the type
        err = exc
    secs = time.perf_counter() - t0
    peak = tracemalloc.get_traced_memory()[1] / 1e6
    tracemalloc.stop()
    return err, peak, secs


def _text(path):
    d = docx.Document(path)
    parts = [p.text for p in d.paragraphs]
    for t in d.tables:
        for row in t.rows:
            parts += [c.text for c in row.cells]
    for s in d.sections:
        parts += [p.text for p in s.header.paragraphs] + [p.text for p in s.footer.paragraphs]
    return "\n".join(parts)


# ------------------------------------------------------------------ FILES-R1: generation fills in a child

def test_generation_fill_runs_in_a_child_process(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("the generation fill ran inside the web process")
    monkeypatch.setattr(render, "fill_docx", boom)
    out = render.fill_docx_bounded(_make(tmp_path, "{{ candidate.name_cyr }}"), sample_context(),
                                   tmp_path / "sub" / "out.docx")
    assert out == tmp_path / "sub" / "out.docx"
    assert sample_context()["candidate"]["name_cyr"] in _text(out)


def test_app_generation_uses_the_bounded_fill():
    src = (ROOT / "docautomate" / "app.py").read_text(encoding="utf-8")
    assert "render.fill_docx(" not in src
    assert "render.fill_docx_bounded(" in src


def test_every_master_fills_the_same_in_the_child(tmp_path):
    """The context crosses the process boundary unchanged: Blank, numbers, lists, nested dicts."""
    masters = [p for p in sorted((ROOT / "masters").glob("*.docx"))]
    assert masters
    ctx = sample_context()
    for m in masters:
        a = render.fill_docx(m, ctx, tmp_path / f"in-{m.name}")
        b = render.fill_docx_bounded(m, ctx, tmp_path / f"child-{m.name}")
        assert _text(a) == _text(b), m.name


def test_context_types_survive_the_trip(tmp_path):
    ctx = sample_context()
    ctx["candidate"]["name_cyr"] = Blank()
    ctx["case"]["extra_amount"] = Decimal("1234.50")
    ctx["case"]["extra_day"] = date(2026, 3, 1)
    ctx["case"]["extra_list"] = [{"a": 1}, {"a": 2}]
    payload = ("{% if candidate.name_cyr %}FULL{% else %}EMPTY:{{ candidate.name_cyr }}{% endif %}|"
               "{{ case.extra_amount + 1 }}|{{ case.extra_day.year }}|{{ case.extra_list|map(attribute='a')|sum }}")
    render.fill_docx_bounded(_make(tmp_path, payload), ctx, tmp_path / "out.docx")
    assert _text(tmp_path / "out.docx").strip() == f"EMPTY:{Blank.DOTS}|1235.50|2026|3"


def test_blank_pickles_as_itself():
    b = pickle.loads(pickle.dumps(Blank()))
    assert type(b) is Blank and not b and str(b) == Blank.DOTS


@pytest.mark.parametrize("body", [
    "{% for c in 'x' * 2000 %}{% if loop.first %}{{ loop|join('B' * 100000)|length }}{% endif %}{% endfor %}",
    "{% set d = {} %}{% for c in 'x' * 1000 %}{% set _ = d.update({loop.index: 1}) %}{% endfor %}"
    "{{ d.values()|join('B' * 100000)|length }}",
])
def test_heavy_hidden_branch_does_not_reach_the_web_process(tmp_path, body):
    payload, ctx = _hidden(body)
    err, peak, secs = _bounded(tmp_path, payload, ctx)
    assert isinstance(err, render.FillError), err
    assert peak < 30, peak              # in-process: 201 MB / 101 MB in the web process
    assert not (tmp_path / "out.docx").exists()


def test_one_long_filter_call_is_stopped_by_the_child_time_limit(tmp_path, monkeypatch):
    """sum(start=[]) is O(n^2) inside one C call: the sandbox clock never ticks, the child is killed."""
    monkeypatch.setattr(render, "CHECK_TIMEOUT", 3)
    payload, ctx = _hidden("{{ ([[1]] * 240000)|sum(start=[])|length }}")       # 88 s in-process
    err, peak, secs = _bounded(tmp_path, payload, ctx)
    assert isinstance(err, render.FillError), err
    assert "твърде дълго" in str(err) and "Пробното" not in str(err), err
    assert secs < 15, secs
    assert peak < 30, peak
    assert not (tmp_path / "out.docx").exists()


def test_sandbox_message_from_the_child_is_kept(tmp_path):
    err, _, _ = _bounded(tmp_path, "{{ 'A' * 50000000 }}")
    assert isinstance(err, render.FillError), err
    assert "Бланката прави твърде" in str(err), err


def test_child_that_cannot_start_is_reported_and_logged(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(render, "_CHILD_CODE", "import no_such_module_for_the_test")
    with caplog.at_level(logging.ERROR, logger=render.__name__):
        err, _, _ = _bounded(tmp_path, "{{ candidate.name_cyr }}")
    assert isinstance(err, render.FillError), err
    assert "администратора" in str(err) and "памет" not in str(err) and "Пробното" not in str(err), err
    assert any("no_such_module_for_the_test" in r.getMessage() and r.levelno == logging.ERROR
               for r in caplog.records), caplog.records


def test_child_out_of_memory_gets_the_memory_message(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "_CHILD_CODE", "raise MemoryError")
    err, _, _ = _bounded(tmp_path, "{{ candidate.name_cyr }}")
    assert isinstance(err, render.FillError) and "памет" in str(err), err
    assert "Пробното" not in str(err), err


def test_context_that_cannot_cross_is_reported_not_crashing(tmp_path, caplog):
    ctx = sample_context()
    ctx["case"]["bad"] = lambda: 1           # nothing the context builder makes; still not a crash
    with caplog.at_level(logging.ERROR, logger=render.__name__):
        err, _, _ = _bounded(tmp_path, "{{ candidate.name_cyr }}", ctx)
    assert isinstance(err, render.FillError) and "администратора" in str(err), err


def test_generation_records_the_child_error_for_that_template_only(client, app, monkeypatch):
    """End to end: a broken template does not stop the others; its message is stored."""
    from test_app import _employer, _id_from
    from test_documents import _worker, _db
    monkeypatch.setattr(render, "to_pdf", lambda files, outdir: {})
    calls = []
    real = render.fill_docx_bounded

    def spy(template, ctx, out):
        calls.append(Path(template).name)
        if len(calls) == 1:
            raise render.FillError("пробна грешка")
        return real(template, ctx, out)
    monkeypatch.setattr(render, "fill_docx_bounded", spy)
    eid = _id_from(client.post("/employers/new", data=_employer("ДЕТЕ ООД")))
    cid = _worker(client, app, eid, "NPL", "3 години", residence_address="гр. София, ул. Жилищна 1")
    client.post(f"/candidates/{cid}/generate")
    c = _db(app)
    rows = c.execute("SELECT template_name, docx_name, error FROM generated_file").fetchall()
    assert len(calls) >= 2
    assert sum(1 for r in rows if r["error"] == "пробна грешка") == 1
    assert any(r["docx_name"] for r in rows)


# ------------------------------------------------------------------ FILES-R4a: every working copy counted

def test_alpha_pictures_are_made_opaque_before_the_shrink(tmp_path, monkeypatch):
    from PIL import Image
    seen = []
    real = Image.Image.thumbnail

    def spy(self, *a, **k):
        seen.append(self.mode)
        return real(self, *a, **k)
    monkeypatch.setattr(Image.Image, "thumbnail", spy)
    for mode in ("RGBA", "LA"):
        p = tmp_path / f"{mode}.png"
        Image.new(mode, (400, 200)).save(p, "PNG")
        # the decode itself (since round 6 it runs in the decode child: called here to watch it)
        assert mrz._decode(p, 100, mrz.MAX_PIXELS, mrz.MAX_DECODE_BYTES).mode == "RGB"
        assert mrz.open_image(p, 100).mode == "RGB"
    assert seen == ["RGB", "L"], seen


def test_decode_budget_counts_every_working_copy():
    side = mrz.MAX_WORK_SIDE
    # RGB 8000x8000 shrunk to 4000: decoded 4 B/px + the horizontal pass (4000x8000) + the result (4000x4000)
    assert mrz._decode_peak(8000, 8000, "RGB", side) == 8000 * 8000 * 4 + 4000 * 8000 * 4 + 4000 * 4000 * 4
    # RGBA: the decoded picture and its RGB copy are held together
    assert mrz._decode_peak(8000, 8000, "RGBA", side) >= 8000 * 8000 * 8
    # nothing to shrink: only the decoded picture
    assert mrz._decode_peak(3000, 2000, "RGB", side) == 3000 * 2000 * 4


def test_64_mpx_rgb_promise_and_rgba_cap():
    side = mrz.MAX_WORK_SIDE
    assert mrz._decode_peak(8000, 8000, "RGB", side) <= mrz.MAX_DECODE_BYTES        # 64 Mpx RGB opens
    assert mrz._decode_peak(9248, 6936, "RGB", side) <= mrz.MAX_DECODE_BYTES        # 64 Mpx phone sensor
    assert mrz._decode_peak(8000, 8000, "RGBA", side) > mrz.MAX_DECODE_BYTES        # 64 Mpx RGBA: refused


def test_budget_refuses_by_the_counted_peak(tmp_path, monkeypatch):
    from PIL import Image
    p = tmp_path / "a.png"
    Image.new("RGBA", (300, 200)).save(p, "PNG")
    need = mrz._decode_peak(300, 200, "RGBA", 100)
    monkeypatch.setattr(mrz, "MAX_DECODE_BYTES", need - 1)
    with pytest.raises(mrz.MrzError, match="твърде голямо"):
        mrz.open_image(p, 100)
    monkeypatch.setattr(mrz, "MAX_DECODE_BYTES", need)
    assert mrz.open_image(p, 100).size == (100, 67)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
