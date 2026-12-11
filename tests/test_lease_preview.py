"""A preview link for prospects (docs/leasing.md §10; operator, 2026-12-05: „Build with defaults“).

A company that has signed nothing gets a link on its draft contract: it sees the worker cards until a date, as a
short card, and cannot reserve. The link stops on its date, when the contract is signed or terminated. A preview
session reaches only the pages on an allow-list: the sweep below walks the whole portal URL map, so a portal page
added later is closed to previews until it is put on that list. All data is invented."""
import re
from datetime import date, timedelta

import pytest

from conftest import make_user
from docautomate import lease_portal, lease_status
from docautomate.lease_portal import sha
from test_lease_card import files_dir, profile
from test_lease_ops import assign
from test_lease_portal import NS, SECRETS, FakeSMTP, csrf_of, db, lapp, portal, seed, staff  # noqa: F401  (fixtures)

TODAY = date.today()
OPEN = {"lease_portal.enter", "lease_portal.asset"}
PREVIEW_OK = {"lease_portal.home", "lease_portal.worker", "lease_portal.code", "lease_portal.code_send",
              "lease_portal.logout"}


def prospect(app, staff_client, name="Хотел Гама ЕООД", eik="200000009", email="p@example.com", rate="12.50"):
    """A company with a draft contract (the offer) and a preview link made by staff."""
    conn = db(app)
    eid = conn.execute("INSERT INTO employer (name, eik, address, rep_name, phone, email) VALUES (?,?,?,?,?,?)",
                       (name, eik, "Несебър", "Гергана Гергова", "0554", email)).lastrowid
    conn.execute("INSERT INTO a3_client (employer_id, contact_email, public_label) VALUES (?,?, 'Хотел, Несебър')",
                 (eid, email))
    cid = conn.execute("INSERT INTO a3_contract (employer_id, number, status) VALUES (?, 'Оферта 1', 'draft')",
                       (eid,)).lastrowid
    conn.execute("INSERT INTO a3_contract_rate (contract_id, position, hour_type, rate) VALUES (?, 'Готвач', '', ?)",
                 (cid, rate))
    conn.commit()
    conn.close()
    html = staff_client.post(f"/leasing/contracts/{cid}/link", data={"kind": "preview"}).get_data(as_text=True)
    token = re.search(r"/naem/l/([A-Za-z0-9_-]+)", html).group(1)
    conn = db(app)
    lid = conn.execute("SELECT id FROM a3_link WHERE token_hash=?", (sha(token),)).fetchone()[0]
    conn.close()
    return NS(e=eid, c=cid, token=token, link=lid, html=html)


def contract_form(number, status, signed=""):
    return {"number": number, "status": status, "signed_date": signed, "payment_term_days": "15", "notes": "",
            "rate_position": ["Готвач"], "rate_type": [""], "rate_value": ["12.50"]}


# ---------------------------------------------------------------------------------------- making the link

def test_a_preview_link_is_made_only_on_a_draft_contract_and_the_full_link_only_on_a_signed_one(lapp, staff):
    ns = seed(lapp)
    conn = db(lapp)
    links_before = conn.execute("SELECT count(*) FROM a3_link").fetchone()[0]
    p = prospect(lapp, staff)
    assert "Линк за преглед" in p.html and f"до {lease_status.bg(TODAY + timedelta(days=14))}" in p.html
    row = conn.execute("SELECT * FROM a3_link WHERE id=?", (p.link,)).fetchone()
    assert row["valid_until"] == (TODAY + timedelta(days=14)).isoformat()
    assert conn.execute("SELECT count(*) FROM a3_link_preview WHERE link_id=?", (p.link,)).fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM a3_link").fetchone()[0] == links_before + 1
    journal = conn.execute("SELECT new_value FROM audit_log WHERE entity='a3_link' AND entity_id=?",
                           (p.link,)).fetchone()[0]
    assert journal.startswith("нов линк за преглед (до ")
    # the buttons: the preview on a draft, the full link on a signed contract
    draft = staff.get(f"/leasing/contracts/{p.c}").get_data(as_text=True)
    signed = staff.get(f"/leasing/contracts/{ns.ca}").get_data(as_text=True)
    assert 'data-help="make-preview-link"' in draft and 'data-help="make-link"' not in draft
    assert 'data-help="make-link"' in signed and 'data-help="make-preview-link"' not in signed
    # refused the other way round, and nothing is made
    r = staff.post(f"/leasing/contracts/{ns.ca}/link", data={"kind": "preview"}, follow_redirects=True)
    assert "Линк за преглед се прави само за договор в „Чернова“" in r.get_data(as_text=True)
    r = staff.post(f"/leasing/contracts/{p.c}/link", follow_redirects=True)
    assert "само за подписан договор" in r.get_data(as_text=True)
    assert conn.execute("SELECT count(*) FROM a3_link").fetchone()[0] == links_before + 1
    # the staff pages say which kind it is
    client = staff.get(f"/leasing/clients/{p.e}").get_data(as_text=True)
    row = re.search(r'<tr class="lk-row".*?</tr>', client, re.S).group(0)        # the shared list (§11)
    assert ">Преглед<" in row and f"Работи до {lease_status.bg(TODAY + timedelta(days=14))}" in row
    assert "Линк за преглед" in staff.get(f"/leasing/links/{p.link}").get_data(as_text=True)
    conn.close()


def _links_cell(html, eid):
    row = re.search(r'<tr><td><a href="/leasing/clients/%d">.*?</tr>' % eid, html, re.S).group(0)
    return " ".join(re.findall(r"<td>(.*?)</td>", row, re.S)[-1].split())


def test_the_client_list_counts_working_links_by_the_same_rule(lapp, staff):
    """„Активни линкове“ counts the links that work today (one rule, `link_usable`): a prospect's working preview is
    shown beside it, and a full link past its end date is not counted."""
    ns = seed(lapp)
    p = prospect(lapp, staff)
    html = staff.get("/leasing/clients").get_data(as_text=True)
    assert _links_cell(html, p.e) == "0 + 1 за преглед"
    assert _links_cell(html, ns.a) == "1"
    conn = db(lapp)
    conn.execute("UPDATE a3_link SET valid_until=? WHERE id=?", ((TODAY - timedelta(days=1)).isoformat(), ns.la))
    conn.commit()
    conn.close()
    assert _links_cell(staff.get("/leasing/clients").get_data(as_text=True), ns.a) == "0"


def test_the_link_rule_needs_the_preview_flag():
    """A query that forgot to select the flag fails loudly instead of treating a preview as a full link."""
    with pytest.raises(KeyError):
        lease_portal.link_usable({"active": 1, "contract_status": "signed", "valid_until": None}, TODAY)


# ---------------------------------------------------------------------------------------- what a preview reaches

def _portal_rules(app, worker_id):
    out = []
    with app.test_request_context():
        from flask import url_for
        for rule in app.url_map.iter_rules():
            if not rule.endpoint.startswith("lease_portal.") or rule.endpoint in OPEN:
                continue
            values = {a: (worker_id if type(rule._converters[a]).__name__ == "IntegerConverter" else "x")
                      for a in rule.arguments}
            out.append((rule.endpoint, url_for(rule.endpoint, **values), rule.methods & {"GET", "POST"}))
    return out


def test_a_preview_session_reaches_only_the_worker_pages(lapp, staff):
    ns = seed(lapp)
    p = prospect(lapp, staff)
    c = portal(lapp, p.token)
    assert c.get("/naem/").status_code == 200
    assert c.get(f"/naem/rabotnik/{ns.ramesh}").status_code == 200
    closed = set()
    for endpoint, url, methods in _portal_rules(lapp, ns.ramesh):
        if endpoint in PREVIEW_OK:
            continue
        closed.add(endpoint)
        for method in methods:
            r = c.get(url) if method == "GET" else c.post(url, data={"csrf": c.csrf, "worker": str(ns.ramesh)})
            assert r.status_code == 403, (method, url, r.status_code)
            assert "Това е линк за преглед" in r.get_data(as_text=True), url
    assert {"lease_portal.reserve", "lease_portal.reservations", "lease_portal.at_us", "lease_portal.hours",
            "lease_portal.invoices", "lease_portal.photo", "lease_portal.cv", "lease_portal.cv_view"} <= closed
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_reservation").fetchone()[0] == 0
    conn.close()
    # the client's full link is not touched by the rule
    assert portal(lapp, ns.ta).get("/naem/rezervacii").status_code == 200


def test_a_preview_stops_on_its_date_when_the_contract_is_signed_and_when_it_is_terminated(lapp, staff):
    ns = seed(lapp)
    # its date
    p = prospect(lapp, staff)
    c = portal(lapp, p.token)
    conn = db(lapp)
    conn.execute("UPDATE a3_link SET valid_until=? WHERE id=?", ((TODAY - timedelta(days=1)).isoformat(), p.link))
    conn.commit()
    assert c.get("/naem/").status_code == 403
    assert lapp.test_client().get(f"/naem/l/{p.token}").status_code == 404
    conn.execute("UPDATE a3_link SET valid_until=? WHERE id=?", (TODAY.isoformat(), p.link))
    conn.commit()
    c = portal(lapp, p.token)                  # the expired visit dropped the cookie; the last day still counts
    assert c.get("/naem/").status_code == 200
    # signing: the preview stops at once, its sessions end, a journal line; then the full link is made as today
    r = staff.post(f"/leasing/contracts/{p.c}", data=contract_form("Д-Г1", "signed", TODAY.strftime("%d.%m.%Y")))
    assert r.status_code == 302
    row = conn.execute("SELECT active FROM a3_link WHERE id=?", (p.link,)).fetchone()
    assert row["active"] == 0
    assert conn.execute("SELECT count(*) FROM a3_portal_session WHERE link_id=?", (p.link,)).fetchone()[0] == 0
    stop = conn.execute("SELECT new_value FROM audit_log WHERE entity='a3_link' AND entity_id=? ORDER BY id DESC",
                        (p.link,)).fetchone()[0]
    assert stop.startswith("спрян: договорът вече е „Подписан“")
    assert c.get("/naem/").status_code == 403
    assert lapp.test_client().get(f"/naem/l/{p.token}").status_code == 404
    html = staff.post(f"/leasing/contracts/{p.c}/link").get_data(as_text=True)
    full = re.search(r"/naem/l/([A-Za-z0-9_-]+)", html).group(1)
    assert portal(lapp, full).get("/naem/rezervacii").status_code == 200
    # back to a draft: the stopped preview stays stopped
    staff.post(f"/leasing/contracts/{p.c}", data=contract_form("Д-Г1", "draft"))
    assert lapp.test_client().get(f"/naem/l/{p.token}").status_code == 404
    # termination of another prospect's draft
    q = prospect(lapp, staff, name="Ресторант Делта ООД", eik="200000010", email="d@example.com")
    d = portal(lapp, q.token)
    staff.post(f"/leasing/contracts/{q.c}", data=contract_form("Оферта 1", "terminated"))
    assert d.get("/naem/").status_code == 403
    assert conn.execute("SELECT active FROM a3_link WHERE id=?", (q.link,)).fetchone()["active"] == 0
    conn.close()


def test_the_preview_end_date_is_required_and_capped_by_the_setting(lapp, staff):
    seed(lapp)
    p = prospect(lapp, staff)
    form = {"visibility": "all", "contact_email": "p@example.com"}
    r = staff.post(f"/leasing/links/{p.link}", data={**form, "valid_until": ""})
    assert r.status_code == 200 and "Валиден до: задължително за линк за преглед" in r.get_data(as_text=True)
    late = TODAY + timedelta(days=31)
    r = staff.post(f"/leasing/links/{p.link}", data={**form, "valid_until": late.strftime("%d.%m.%Y")})
    assert r.status_code == 200
    assert f"най-много 30 дни – до {lease_status.bg(TODAY + timedelta(days=30))}" in r.get_data(as_text=True)
    ok = TODAY + timedelta(days=30)
    assert staff.post(f"/leasing/links/{p.link}", data={**form, "valid_until": ok.strftime("%d.%m.%Y")}).status_code == 302
    conn = db(lapp)
    assert conn.execute("SELECT valid_until FROM a3_link WHERE id=?", (p.link,)).fetchone()[0] == ok.isoformat()
    conn.execute("INSERT INTO a3_setting (key, value) VALUES ('preview_max_days', '10')")
    conn.commit()
    r = staff.post(f"/leasing/links/{p.link}", data={**form, "valid_until": (TODAY + timedelta(days=11)).strftime("%d.%m.%Y")})
    assert "най-много 10 дни" in r.get_data(as_text=True)
    assert conn.execute("SELECT valid_until FROM a3_link WHERE id=?", (p.link,)).fetchone()[0] == ok.isoformat()
    conn.close()


# ---------------------------------------------------------------------------------------- the short card

def _rich_ramesh(app, ns):
    """Ramesh with a photo, a CV, a video, work before Bulgaria and a rated assignment at Хотел Алфа."""
    d = files_dir(app)
    (d / "r.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    (d / "r-cv.pdf").write_bytes(b"%PDF-1.4\n%demo\n")
    profile(app, ns.ramesh, photo_file="r.png", cv_file="r-cv.pdf", video_url="https://cdn.example.com/media/ramesh.mp4")
    first = TODAY.replace(day=1) - timedelta(days=40)
    aid = assign(app, ns.ramesh, ns.a, first, first + timedelta(days=20), ns.eor)
    conn = db(app)
    conn.execute("INSERT INTO a3_rating (assignment_id, stars, comment) VALUES (?, 4, 'Точен и бърз')", (aid,))
    conn.execute("INSERT INTO a2_employment_history (candidate_id, employer_name, position_title, start_date, end_date)"
                 " VALUES (?, 'Хималайски Хотел', 'готвач', '2018-01-01', '2023-01-01')", (ns.ramesh,))
    conn.execute("INSERT INTO a3_setting (key, value) VALUES ('previous_employer_display', 'name')")
    conn.execute("INSERT INTO a3_setting (key, value) VALUES ('portal_contact', 'Офис: 0888 123 456')")
    conn.commit()
    conn.close()


def _pages(c, ns):
    out = []
    for url in ("/naem/", "/naem/?view=b", f"/naem/rabotnik/{ns.ramesh}", f"/naem/rabotnik/{ns.sunita}"):
        r = c.get(url)
        assert r.status_code == 200, url
        out.append(r.get_data(as_text=True))
    return "\n".join(out)


def test_the_short_card_shows_a_prospect_no_full_name_birth_date_photo_cv_video_comment_or_firm(lapp, staff):
    ns = seed(lapp)
    _rich_ramesh(lapp, ns)
    client = _pages(portal(lapp, ns.ta), ns)                        # what a client sees, so the values are there
    for value in ("Ramesh Kumar", "12.03.1994", "/snimka", "/cv", "ramesh.mp4", "Точен и бърз", "Хотел Алфа ЕООД",
                  "Хималайски Хотел", 'data-help="p-reserve"'):
        assert value in client, value
    assert "Офис: 0888 123 456" not in client and "Това е преглед" not in client
    p = prospect(lapp, staff)
    c = portal(lapp, p.token)
    text = _pages(c, ns)
    for value in ("Kumar", "12.03.1994", "/snimka", "/cv", "ramesh.mp4", "Точен и бърз", "Хотел Алфа ЕООД",
                  "Хималайски Хотел", 'data-help="w-reserve"', 'data-help="b-reserve"', 'data-help="b-pick"',
                  'data-help="p-reserve"', 'data-help="pn-reservations"', 'data-help="pn-invoices"', *SECRETS.values()):
        assert value not in text, value
    age = lease_status.age("1994-03-12", TODAY)
    for value in ("Ramesh K.", f"{age} г.", "Хотел, Варна", "4/5", "Цена по оферта", "12,50 евро/час без ДДС",
                  f"Преглед до {lease_status.bg(TODAY + timedelta(days=14))}", "Офис: 0888 123 456",
                  "Резервация се прави след подписан договор"):
        assert value in text, value
    assert c.get(f"/naem/rabotnik/{ns.ramesh}/snimka").status_code == 403
    assert c.get("/naem/?q=kumar").get_data(as_text=True).count("lp-worker") == 0   # the hidden name is not searchable


def test_with_the_full_card_setting_a_prospect_sees_the_client_card_but_never_firm_names_or_a_reserve_button(lapp, staff):
    ns = seed(lapp)
    _rich_ramesh(lapp, ns)
    conn = db(lapp)
    conn.execute("INSERT INTO a3_setting (key, value) VALUES ('preview_card', 'full')")
    conn.commit()
    conn.close()
    p = prospect(lapp, staff)
    c = portal(lapp, p.token)
    text = _pages(c, ns)
    for value in ("Ramesh Kumar", "/snimka", "Точен и бърз", "Хотел, Варна"):
        assert value in text, value
    for value in ("Хотел Алфа ЕООД", 'data-help="p-reserve"', 'data-help="w-reserve"', 'data-help="b-reserve"'):
        assert value not in text, value
    assert c.get(f"/naem/rabotnik/{ns.ramesh}/snimka").status_code == 200
    assert c.get("/naem/rezervacii").status_code == 403


# ---------------------------------------------------------------------------------------- mail

def test_with_mail_set_up_the_preview_link_goes_by_mail_with_its_own_text(lapp, staff, monkeypatch):
    from docautomate import mailer
    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", FakeSMTP)
    FakeSMTP.sent, FakeSMTP.fail = [], False
    seed(lapp)
    make_user(lapp, "boss", "Шеф", is_super=True)
    conn = db(lapp)
    for k, v in (("smtp_host", "smtp.example.com"), ("mail_from", "office@example.com")):
        conn.execute("INSERT INTO setting (key, value) VALUES (?,?)", (k, v))
    conn.commit()
    conn.close()
    p = prospect(lapp, staff)
    assert "изпратен на p@example.com" in p.html
    mail = FakeSMTP.sent[-1]
    body = mail.get_body(("html",)).get_content()
    assert mail["To"] == "p@example.com" and "преглед" in mail["Subject"]
    assert p.token in body and lease_status.bg(TODAY + timedelta(days=14)) in body
    assert "Резервация се прави след подписан договор" in body
