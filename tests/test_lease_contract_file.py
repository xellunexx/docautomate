"""The signed contract as a file on the contract page (operator, 2026-12-05: „maybe an upload or some method to
access the actual contract? like in proforma?“; item 2 of that list, design approved as proposed).

PDF only; „Отвори договора“ opens the newest file in a new tab; a replacement keeps the older files, listed below;
every upload is a line in the change history; the office only — the portal never serves these files."""
import io
import re
from pathlib import Path

from test_lease_portal import db, lapp, portal, seed, staff  # noqa: F401  (fixtures)

PDF1 = b"%PDF-1.4 signed contract, first scan"
PDF2 = b"%PDF-1.7 signed contract, second scan"


def upload(client, cid, data, name="договор.pdf"):
    return client.post(f"/leasing/contracts/{cid}/file", data={"file": (io.BytesIO(data), name)},
                       content_type="multipart/form-data")


def files_on_disk(app):
    d = Path(app.config["DATA_DIR"]) / "lease"
    return sorted(p.name for p in d.glob("contract-*")) if d.exists() else []


def file_links(html):
    return re.findall(r'<a [^>]*href="(/leasing/contracts/\d+/file/\d+)"[^>]*>', html)


def test_a_signed_contract_pdf_is_uploaded_and_opens_in_a_new_tab(lapp, staff):
    ns = seed(lapp)
    assert 'name="file"' in staff.get(f"/leasing/contracts/{ns.ca}").get_data(as_text=True)
    r = upload(staff, ns.ca, PDF1, "Договор Д-А1 подписан.pdf")
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/leasing/contracts/{ns.ca}")
    html = staff.get(f"/leasing/contracts/{ns.ca}").get_data(as_text=True)
    opener = re.search(r'<a [^>]*data-help="k-file-open"[^>]*>', html).group(0)
    assert 'target="_blank"' in opener and 'rel="noopener"' in opener and 'class="btn' in opener
    url = re.search(r'href="([^"]+)"', opener).group(1)
    f = staff.get(url)
    assert f.status_code == 200 and f.mimetype == "application/pdf" and f.data == PDF1
    assert "attachment" not in f.headers.get("Content-Disposition", "")
    assert "Договор Д-А1 подписан.pdf" in html                                   # the name it was uploaded with
    conn = db(lapp)
    log = conn.execute("SELECT action, field, old_value, new_value, username FROM audit_log"
                       " WHERE entity='a3_contract' AND entity_id=? AND field='файл на договора'", (ns.ca,)).fetchall()
    conn.close()
    assert [tuple(x) for x in log] == [("update", "файл на договора", "", "Договор Д-А1 подписан.pdf", "Админ Тестов")]
    assert len(files_on_disk(lapp)) == 1


def test_a_replacement_keeps_the_older_file_listed_below(lapp, staff):
    ns = seed(lapp)
    upload(staff, ns.ca, PDF1, "първи.pdf")
    upload(staff, ns.ca, PDF2, "втори.pdf")
    html = staff.get(f"/leasing/contracts/{ns.ca}").get_data(as_text=True)
    opener = re.search(r'<a [^>]*data-help="k-file-open"[^>]*>', html).group(0)
    newest = re.search(r'href="([^"]+)"', opener).group(1)
    assert staff.get(newest).data == PDF2
    links = file_links(html)
    older = [u for u in links if u != newest]
    assert len(older) == 1 and staff.get(older[0]).data == PDF1
    assert html.index("втори.pdf") < html.index("първи.pdf")
    for a in re.findall(r'<a [^>]*href="/leasing/contracts/\d+/file/\d+"[^>]*>', html):
        assert 'target="_blank"' in a and 'rel="noopener"' in a, a
    conn = db(lapp)
    log = conn.execute("SELECT old_value, new_value FROM audit_log WHERE entity='a3_contract' AND entity_id=?"
                       " AND field='файл на договора' ORDER BY id", (ns.ca,)).fetchall()
    conn.close()
    assert [tuple(x) for x in log] == [("", "първи.pdf"), ("първи.pdf", "втори.pdf")]
    assert len(files_on_disk(lapp)) == 2


def test_only_a_pdf_is_accepted(lapp, staff):
    ns = seed(lapp)
    for data, name in ((b"MZ\x90\x00 not a pdf", "договор.pdf"), (b"", "празен.pdf"), (b"hello", "договор.docx")):
        r = upload(staff, ns.ca, data, name)
        page = staff.get(f"/leasing/contracts/{ns.ca}").get_data(as_text=True) if r.status_code == 302 else \
            r.get_data(as_text=True)
        assert "качете файл PDF" in page, name
    r = staff.post(f"/leasing/contracts/{ns.ca}/file", data={}, content_type="multipart/form-data",
                   follow_redirects=True)
    assert "изберете файл" in r.get_data(as_text=True)
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_contract_file").fetchone()[0] == 0
    conn.close()
    assert files_on_disk(lapp) == []


def test_the_file_is_for_the_office_only_and_for_its_own_contract(lapp, staff):
    ns = seed(lapp)
    upload(staff, ns.ca, PDF1)
    conn = db(lapp)
    fid = conn.execute("SELECT id FROM a3_contract_file").fetchone()[0]
    conn.close()
    url = f"/leasing/contracts/{ns.ca}/file/{fid}"
    assert staff.get(url).status_code == 200
    assert staff.get(f"/leasing/contracts/{ns.cb}/file/{fid}").status_code == 404     # another contract's address
    anon = lapp.test_client().get(url)
    assert anon.status_code == 302 and "/login" in anon.headers["Location"]
    a = portal(lapp, ns.ta)                                                          # the employer's portal session
    r = a.get(url)
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert a.post(f"/leasing/contracts/{ns.ca}/file", data={"file": (io.BytesIO(PDF2), "x.pdf")},
                  content_type="multipart/form-data").status_code == 302
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_contract_file").fetchone()[0] == 1
    conn.close()
    for page in ("/naem/", "/naem/fakturi"):                                          # nothing in the portal links it
        assert "/file/" not in a.get(page).get_data(as_text=True)


def test_a_new_contract_has_no_upload_until_it_is_saved(lapp, staff):
    ns = seed(lapp)
    html = staff.get(f"/leasing/contracts/new?employer={ns.b}").get_data(as_text=True)
    assert 'name="file"' not in html
    assert staff.post("/leasing/contracts/999/file", data={"file": (io.BytesIO(PDF1), "x.pdf")},
                      content_type="multipart/form-data").status_code == 404
