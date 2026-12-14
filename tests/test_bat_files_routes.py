"""Battery group "files": D3-05 (IntegrityError redirect follows the Referer), D3-06 (non-numeric case_types),
D2-03 (template upload with an oversized unpacked size)."""
import io
import zipfile
from pathlib import Path

from docautomate.db import connect


def test_integrity_error_never_redirects_off_site(client):
    data = {"name": "Тестландия", "iso3": "TST"}
    assert client.post("/countries", data=data).status_code == 302
    r = client.post("/countries", data=data, headers={"Sec-Fetch-Site": "same-origin",
                                                     "Referer": "https://evil.example/phish?x=1"})
    assert r.status_code == 302
    loc = r.headers["Location"]
    assert "evil.example" not in loc and not loc.startswith("//"), loc


def test_integrity_error_keeps_the_same_site_page(client):
    data = {"name": "Тестландия", "iso3": "TST"}
    client.post("/countries", data=data)
    r = client.post("/countries", data=data, headers={"Sec-Fetch-Site": "same-origin",
                                                     "Referer": "http://localhost/countries?x=1"})
    assert r.headers["Location"].endswith("/countries?x=1")
    r = client.post("/countries", data=data, headers={"Sec-Fetch-Site": "same-origin",
                                                     "Referer": "http://localhost//evil.example/x"})
    assert "evil.example" not in r.headers["Location"].split("://", 1)[-1].split("/", 1)[0]
    assert not r.headers["Location"].startswith("//")


def _template_and_types(app):
    conn = connect(Path(app.config["DATABASE"]))
    tid = conn.execute("SELECT min(id) FROM doc_template").fetchone()[0]
    ct = conn.execute("SELECT min(id) FROM case_type").fetchone()[0]
    conn.close()
    return tid, ct


def test_template_settings_ignore_non_numeric_and_unknown_case_types(client, app):
    tid, ct = _template_and_types(app)
    r = client.post(f"/templates/{tid}/settings", data={"name": "x", "case_types": ["abc", str(ct), "999999", "-1"]})
    assert r.status_code == 302
    conn = connect(Path(app.config["DATABASE"]))
    linked = [r[0] for r in conn.execute("SELECT case_type_id FROM case_type_template WHERE template_id=?", (tid,))]
    conn.close()
    assert linked == [ct]


def _docx_with_big_member(size):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", b"<" + b"a" * size)
    return buf.getvalue()


def test_template_upload_refuses_an_oversized_unpacked_docx(client, app, monkeypatch):
    import docautomate.app as appmod
    monkeypatch.setattr(appmod, "TEMPLATE_UNZIPPED_MAX", 1_000_000, raising=False)
    r = client.post("/templates/upload", data={"file": (io.BytesIO(_docx_with_big_member(2_000_000)), "b.docx"),
                                               "case_types": ["abc"]},
                    content_type="multipart/form-data")
    assert r.status_code == 302, r.status_code
    page = client.get("/templates").get_data(as_text=True)
    assert "разархивиране" in page


def test_template_upload_refuses_a_file_that_is_not_a_zip(client):
    r = client.post("/templates/upload", data={"file": (io.BytesIO(b"plain text"), "b.docx")},
                    content_type="multipart/form-data")
    assert r.status_code in (302, 422)
