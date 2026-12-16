"""Battery round 2, group "files": FILES-1 (big phone photos open again), FILES-2 (size limits while a template
is filled), FILES-3 (unicode digits in case_types; no orphan template file when the upload is refused)."""
import io
import sqlite3
import time
from pathlib import Path

import docx
import pytest

from docautomate import mrz, render
from docautomate.context import sample_context
from docautomate.db import connect


# ------------------------------------------------------------------ FILES-1

@pytest.fixture(scope="module")
def phone_jpeg(tmp_path_factory):
    from PIL import Image
    p = tmp_path_factory.mktemp("photo") / "p64.jpg"
    Image.new("RGB", (9248, 6936), (200, 180, 160)).save(p, "JPEG", quality=70)
    return p


def test_64_mpx_phone_photo_opens_for_the_passport_reader(phone_jpeg):
    img = mrz.open_image(phone_jpeg, mrz.MAX_WORK_SIDE)
    assert max(img.size) <= mrz.MAX_WORK_SIDE and img.size[0] > img.size[1]


def test_portrait_photo_is_reduced_too(tmp_path, monkeypatch):
    from PIL import Image
    p = tmp_path / "portrait.jpg"
    Image.new("RGB", (1734, 2312)).save(p, "JPEG")          # the 6936x9248 case at 1/4 size
    # refused unless JPEG decoding reduces it (MAX_PIXELS holds for the original size since round 6: the count)
    monkeypatch.setattr(mrz, "MAX_DECODE_BYTES", mrz._decode_peak(1734, 2312, "RGB", 1000, "JPEG") - 1)
    img = mrz.open_image(p, 1000)
    assert max(img.size) <= 1000 and img.size[1] > img.size[0]


# ------------------------------------------------------------------ FILES-2

def _make(tmp_path, text):
    d = docx.Document()
    d.add_paragraph(text)
    path = tmp_path / "t.docx"
    d.save(path)
    return path


ABUSE = [
    "{{ 'A' * 50000000 }}",
    "{{ ['A'] * 50000000 }}",
    "{% set a = 'A' * 600000 %}{{ a + a }}",
    "{% set a = 'A' * 600000 %}{{ a ~ a }}",
    "{{ ('A' * 1000)|replace('A', 'A' * 100000) }}",
    "{{ ('A' * 1000).replace('A', 'A' * 100000) }}",
    "{{ 'x'|center(1000000000) }}",
    "{{ 'x'.ljust(1000000000) }}",
    "{{ '%999999999s'|format('x') }}",
    "{{ '%999999999s' % 'x' }}",
    "{{ '{:>999999999}'.format('x') }}",
    "{{ ('a\\n' * 100000)|indent('A' * 1000) }}",
    "{{ (['A' * 900000] * 1)|join('B' * 900000) }}",
    "{% set l = ['A' * 1000] %}{% for i in range(30) %}{% set _ = l.extend(l) %}{% endfor %}{{ l|length }}",
    "{{ 10 ** (10 ** 8) }}",
    "{% for i in range(20000) %}{% endfor %}",
    "{% for i in range(10000) %}{% for j in range(10000) %}AAAAAAAAAA{% endfor %}{% endfor %}",
]


@pytest.mark.parametrize("payload", [a for a in ABUSE if "range" not in a])
def test_template_asking_for_too_much_is_refused_at_upload_check(tmp_path, payload):
    t0 = time.perf_counter()
    c = render.check_template(_make(tmp_path, payload))
    assert not c.ok
    assert "твърде" in " ".join(c.errors), c.errors
    assert time.perf_counter() - t0 < 15


@pytest.mark.parametrize("payload", ABUSE)
def test_template_asking_for_too_much_fails_generation_quickly(tmp_path, payload):
    # range() is refused by check_template as an unknown name; the fill itself is limited as well
    t0 = time.perf_counter()
    with pytest.raises(render.TemplateLimitError, match="Бланката прави твърде"):
        render.fill_docx(_make(tmp_path, payload), sample_context(), tmp_path / "out.docx")
    assert time.perf_counter() - t0 < 15


def test_generation_fails_with_a_bulgarian_message(tmp_path):
    with pytest.raises(render.TemplateLimitError, match="Бланката прави твърде"):
        render.fill_docx(_make(tmp_path, "{{ 'A' * 50000000 }}"), sample_context(), tmp_path / "out.docx")
    assert not (tmp_path / "out.docx").exists()


@pytest.mark.parametrize("payload", [
    "{{ candidate.name_cyr * 3 }} {{ '-' * 40 }} {{ candidate.name_cyr + ' ' + candidate.name_lat }}",
    "{{ '%05.2f'|format(1500000.5) }} {{ '{} лв.'.format(1500000) }} {{ '{:>10}'.format(candidate.name_cyr) }}",
    "{{ '%s %s'|format(candidate.name_cyr, 2024) }} {{ ', '.join(['a', 'b']) }} {{ ['a', 'b']|join(', ') }}",
    "{{ 2 ** 10 }} {{ 7 % 3 }} {{ candidate.name_cyr|replace('а', 'аа')|center(60)|indent(2) }}",
])
def test_ordinary_templates_still_fill(tmp_path, payload):
    c = render.check_template(_make(tmp_path, payload))
    assert c.ok, (c.errors, c.unknown)


def test_a_short_range_still_fills(tmp_path):
    out = render.fill_docx(_make(tmp_path, "{% for i in range(100) %}{{ i }}{% endfor %}"), sample_context(),
                           tmp_path / "out.docx")
    assert "99" in docx.Document(str(out)).paragraphs[0].text


def test_template_upload_refuses_a_tiny_template_that_builds_a_huge_text(client, app):
    tdir = Path(app.config["DATABASE"]).parent / "templates"
    before = set(tdir.iterdir())
    buf = io.BytesIO()
    d = docx.Document()
    d.add_paragraph("{{ 'A' * 50000000 }}")
    d.save(buf)
    r = client.post("/templates/upload", data={"file": (io.BytesIO(buf.getvalue()), "bomb.docx")},
                    content_type="multipart/form-data")
    assert r.status_code == 422
    assert "твърде" in r.get_data(as_text=True)
    assert set(tdir.iterdir()) == before


# ------------------------------------------------------------------ FILES-3

def _good_docx():
    buf = io.BytesIO()
    d = docx.Document()
    d.add_paragraph("{{ candidate.name_cyr }}")
    d.save(buf)
    return buf.getvalue()


@pytest.mark.parametrize("value", ["²", "٣", "５", "abc", "-1"])
def test_unicode_digit_case_type_is_ignored_not_a_crash(client, app, value):
    conn = connect(Path(app.config["DATABASE"]))
    n0 = conn.execute("SELECT count(*) FROM doc_template").fetchone()[0]
    conn.close()
    r = client.post("/templates/upload", data={"file": (io.BytesIO(_good_docx()), "ok.docx"), "case_types": [value]},
                    content_type="multipart/form-data")
    assert r.status_code == 302, r.status_code
    conn = connect(Path(app.config["DATABASE"]))
    tid = conn.execute("SELECT max(id) FROM doc_template").fetchone()[0]
    assert conn.execute("SELECT count(*) FROM doc_template").fetchone()[0] == n0 + 1
    assert conn.execute("SELECT count(*) FROM case_type_template WHERE template_id=?", (tid,)).fetchone()[0] == 0
    conn.close()


def test_failed_save_leaves_no_orphan_template_file(client, app):
    tdir = Path(app.config["DATABASE"]).parent / "templates"
    before = set(tdir.iterdir())
    conn = sqlite3.connect(app.config["DATABASE"])
    conn.execute("CREATE TRIGGER no_tpl BEFORE INSERT ON doc_template BEGIN SELECT RAISE(ABORT, 'nope'); END")
    conn.commit()
    conn.close()
    r = client.post("/templates/upload", data={"file": (io.BytesIO(_good_docx()), "ok.docx")},
                    content_type="multipart/form-data")     # the app's IntegrityError handler answers
    assert r.status_code == 302
    assert set(tdir.iterdir()) == before
