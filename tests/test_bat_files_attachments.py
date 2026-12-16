"""Battery group "files": attachment previews, downloads, the passport reader and the Airtable file copy.

D2-01/D3-02 thumbnail cache survives delete and is shown for a reused id; D2-11/D2-04 decompression bombs;
D2-06 every-format Pillow detection; D2-08 control characters in a file name; D2-09 raw exception text from
/mrz; D2-10 passport scan left in the temp folder; D2-07/D4-F7 Airtable attachment id in the file path.
"""
import io
from pathlib import Path

import pytest
from PIL import Image

from docautomate import airtable_files, mrz
from docautomate.db import connect

EPS = (b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 10 10\n"
       b"newpath 0 0 moveto 10 10 lineto stroke\nshowpage\n%%EOF\n")


def _png(color, size=(60, 40)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def _jpeg(size):
    buf = io.BytesIO()
    Image.new("RGB", size, (0, 128, 0)).save(buf, "JPEG")
    return buf.getvalue()


def _workers(app, n=2):
    conn = connect(Path(app.config["DATABASE"]))
    ids = [conn.execute("INSERT INTO candidate (name_cyr, name_lat) VALUES (?, ?)",
                        (f"Работник {i}", f"Worker {i}")).lastrowid for i in range(n)]
    conn.commit()
    conn.close()
    return ids


def _upload(client, app, cid, data, name):
    r = client.post(f"/attachments/worker/{cid}/passport", data={"files": [(io.BytesIO(data), name)]},
                    content_type="multipart/form-data")
    assert r.status_code == 302
    conn = connect(Path(app.config["DATABASE"]))
    aid = conn.execute("SELECT max(id) FROM attachment WHERE owner_id=?", (cid,)).fetchone()[0]
    conn.close()
    return aid


def _thumb_pixel(client, aid):
    r = client.get(f"/attachments/{aid}/thumb")
    assert r.status_code == 200
    return Image.open(io.BytesIO(r.data)).convert("RGB").getpixel((5, 5))


# ---------------------------------------------------------------- D2-01 / D3-02
def test_reused_attachment_id_never_shows_the_deleted_files_preview(client, app):
    a, b = _workers(app)
    aid = _upload(client, app, a, _png((255, 0, 0)), "pasport-a.png")
    assert _thumb_pixel(client, aid)[0] > 200                       # red preview cached
    assert client.post(f"/attachments/{aid}/delete").status_code == 302
    aid2 = _upload(client, app, b, _png((0, 0, 255)), "pasport-b.png")
    assert aid2 == aid                                              # sqlite reuses the highest id
    r, _g, bl = _thumb_pixel(client, aid2)
    assert bl > 200 and r < 60, "worker B's card shows worker A's deleted passport"


def test_deleting_an_attachment_removes_its_preview_from_disk(client, app):
    (a,) = _workers(app, 1)
    aid = _upload(client, app, a, _png((255, 0, 0)), "pasport.png")
    _thumb_pixel(client, aid)
    thumbs = Path(app.config["DATABASE"]).parent / "thumbs"
    assert any(thumbs.iterdir())
    client.post(f"/attachments/{aid}/delete")
    assert not any(thumbs.iterdir()), "the deleted passport preview stays on disk"


# ---------------------------------------------------------------- D2-11 / D2-06
def test_thumbnail_refuses_an_image_over_the_pixel_cap(client, app, monkeypatch):
    monkeypatch.setattr(mrz, "MAX_PIXELS", 1_000_000, raising=False)
    (a,) = _workers(app, 1)
    aid = _upload(client, app, a, _png((255, 0, 0), (2000, 1500)), "big.png")     # 3 Mpx, small file
    assert client.get(f"/attachments/{aid}/thumb").status_code == 404


def test_large_phone_jpeg_still_gets_a_preview(client, app, monkeypatch):
    """JPEG is decoded at a reduced scale, so a photo far over the decode count at full size still previews
    (MAX_PIXELS holds for the original size since round 6)."""
    monkeypatch.setattr(mrz, "MAX_DECODE_BYTES", mrz._decode_peak(3000, 2000, "RGB", 480, "JPEG") - 1)
    (a,) = _workers(app, 1)
    aid = _upload(client, app, a, _jpeg((3000, 2000)), "photo.jpg")
    r = client.get(f"/attachments/{aid}/thumb")
    assert r.status_code == 200 and max(Image.open(io.BytesIO(r.data)).size) <= 480


def test_eps_named_png_never_reaches_ghostscript(client, app, monkeypatch):
    from PIL import EpsImagePlugin
    calls = []
    monkeypatch.setattr(EpsImagePlugin, "Ghostscript", lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(
        OSError("ghostscript reached")))
    monkeypatch.setattr(EpsImagePlugin, "has_ghostscript", lambda: True)
    (a,) = _workers(app, 1)
    aid = _upload(client, app, a, EPS, "pasport.png")
    assert client.get(f"/attachments/{aid}/thumb").status_code == 404
    with pytest.raises(mrz.MrzError):
        mrz.open_image(Path(app.config["DATABASE"]).parent / "attachments" / next(
            (Path(app.config["DATABASE"]).parent / "attachments").iterdir()).name, 1000)
    assert calls == []


# ---------------------------------------------------------------- D2-04
def test_bottom_crop_upscale_is_bounded():
    out = mrz._bottom(Image.new("RGB", (8, 500)))
    assert out.width * out.height <= mrz.MAX_WORK_SIDE ** 2


def test_huge_pdf_page_is_rendered_at_a_bounded_size(tmp_path):
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument.new()
    pdf.new_page(2000, 2000)
    p = tmp_path / "big.pdf"
    pdf.save(str(p))
    pdf.close()
    img = mrz._image_from_file(p)
    assert max(img.size) <= mrz.MAX_WORK_SIDE


def test_a4_pdf_keeps_300_dpi(tmp_path):
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument.new()
    pdf.new_page(595, 842)
    p = tmp_path / "a4.pdf"
    pdf.save(str(p))
    pdf.close()
    img = mrz._image_from_file(p)
    assert abs(img.size[1] - round(842 * 300 / 72)) <= 2


# ---------------------------------------------------------------- D2-09 / D2-10
def _mrz_upload(client, data, name):
    return client.post("/mrz", data={"scan": (io.BytesIO(data), name)}, content_type="multipart/form-data")


def test_mrz_error_has_no_server_paths_and_leaves_no_temp_file(client, monkeypatch, tmp_path):
    import tempfile
    monkeypatch.setattr(mrz, "ocr_available", lambda: True)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    for data, name in ((b"not an image at all", "scan.png"), (EPS, "scan.png")):
        r = _mrz_upload(client, data, name)
        assert r.status_code == 422
        err = r.get_json()["error"]
        assert "\\" not in err and "/" not in err and "tmp" not in err.lower(), err
        assert any(ch in err for ch in "абвгдежзийклмнопрстуфхцчшщъьюя"), err   # a Bulgarian message
    assert list(scratch.rglob("*")) == [], "passport scan left in the temp folder"


def test_mrz_unknown_attachment_is_404_not_422(client):
    assert client.post("/mrz", data={"attachment_id": 999999}).status_code == 404


# ---------------------------------------------------------------- D2-08
def test_download_with_control_characters_in_the_stored_name(client, app):
    (a,) = _workers(app, 1)
    aid = _upload(client, app, a, b"%PDF-1.4 x", "doc.pdf")
    conn = connect(Path(app.config["DATABASE"]))
    conn.execute("UPDATE attachment SET original_name=? WHERE id=?", ("bad\r\nname.pdf", aid))
    conn.commit()
    conn.close()
    r = client.get(f"/attachments/{aid}?dl=1")
    assert r.status_code == 200
    assert "\n" not in r.headers["Content-Disposition"] and "\r" not in r.headers["Content-Disposition"]


# ---------------------------------------------------------------- D2-07 / D4-F7 / D2-08 (Airtable copy)
class _Resp:
    content = b"data"

    def raise_for_status(self):
        pass


class _Session:
    def get(self, url, timeout=None):
        return _Resp()


def _copy(app, att):
    conn = connect(Path(app.config["DATABASE"]))
    (cid,) = _workers(app, 1)
    folder = Path(app.config["DATABASE"]).parent / "attachments"
    stats = airtable_files._stats()
    airtable_files._copy(conn, _Session(), folder, "worker", cid, "passport", "Паспорт", att, stats, False, 0)
    rows = conn.execute("SELECT stored_name, original_name FROM attachment WHERE owner_id=?", (cid,)).fetchall()
    conn.close()
    return stats, rows, folder


def test_airtable_attachment_id_with_path_parts_is_refused(app):
    stats, rows, folder = _copy(app, {"id": "attX\\..\\..\\..\\escaped", "url": "https://x/y", "filename": "a.txt"})
    assert rows == [] and stats["failed"] == 1
    assert not (folder.parent.parent / "escaped.txt").exists() and not (folder.parent / "escaped.txt").exists()
    stats, rows, _ = _copy(app, {"id": "att/../../escaped2", "url": "https://x/y", "filename": "a.txt"})
    assert rows == [] and stats["failed"] == 1


def test_airtable_filename_control_characters_are_dropped(app):
    stats, rows, _ = _copy(app, {"id": "attAbc123", "url": "https://x/y", "filename": "pas\r\nport\x00.pdf"})
    assert stats["copied"] == 1 and rows[0][1] == "pasport.pdf" and rows[0][0].endswith("-at-attAbc123.pdf")
