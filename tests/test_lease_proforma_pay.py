"""Paying the approved pro forma first, then issuing the invoice (operator, 2026-12-05: „maybe once proforma paid -
click to issue the invoice??“; item 5 of that list, design approved as proposed).

- A payment can be recorded on an approved pro forma; when it is paid in full, its page shows „Издай фактура“ at the
  top (the number from the accounting program, or the program's own numbering when that setting is on).
- The payments stay with the row when the invoice is issued (it is the same row).
- The portal shows the pro forma „Платена“, then the invoice. The old order (issue first, then payments) still works.
- The leasing home page reminds: „проформата е платена на … – издайте фактурата“ until the invoice is issued.
  No legal deadline is shown: the accountant is to say whether one applies (not checked)."""
import re
from datetime import date

from docautomate import lease_notify
from test_lease_ops import ym
from test_lease_pay import month_of_work, rates
from test_lease_portal import db, lapp, portal, seed, staff  # noqa: F401  (fixtures)

TODAY = date.today()
D = TODAY.strftime("%d.%m.%Y")
REMINDER = f"проформата е платена на {D} – издайте фактурата"


def approved(app, staff, ns, **settings):
    """An approved pro forma for last month: 860,00 without VAT, 1 032,00 in all."""
    rates(app, **settings)
    _aid, first, _last = month_of_work(app, ns)
    a = portal(app, ns.ta)
    a.post("/naem/chasove/potvardi", data={"csrf": a.csrf, "kind": "month", "start": first.isoformat()})
    r = staff.post("/leasing/invoices/new", data={"client": str(ns.a), "m": ym(first)})
    iid = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    assert staff.post(f"/leasing/invoices/{iid}", data={"action": "approve"}).status_code == 302
    return iid, a


def pay(staff, iid, amount):
    return staff.post(f"/leasing/invoices/{iid}", data={"action": "pay", "paid_on": D, "amount": amount, "note": ""})


def page(staff, iid):
    return staff.get(f"/leasing/invoices/{iid}").get_data(as_text=True)


def test_the_approved_pro_forma_takes_payments_and_asks_for_the_invoice_when_paid(lapp, staff):
    ns = seed(lapp)
    iid, _a = approved(lapp, staff, ns)
    html = page(staff, iid)
    assert 'name="paid_on"' in html and 'data-help="iv-issue-paid"' not in html
    assert pay(staff, iid, "500").status_code == 302
    html = page(staff, iid)
    assert "Платена частично" in html and 'data-help="iv-issue-paid"' not in html
    assert 'data-help="iv-record"' in html                                     # the old order: issue before payment
    assert pay(staff, iid, "532,00").status_code == 302                         # 500 + 532 = 1 032,00
    html = page(staff, iid)
    button = re.search(r'<button[^>]*data-help="iv-issue-paid"[^>]*>([^<]+)</button>', html)
    assert button and button.group(1).strip() == "Издай фактура"
    assert html.index('data-help="iv-issue-paid"') < html.index('<table class="list">')   # at the top
    assert 'data-help="iv-record"' not in html and 'name="number"' in html
    conn = db(lapp)
    labels = [r[0] for r in conn.execute("SELECT label FROM audit_log WHERE entity='a3_payment' ORDER BY id")]
    assert len(labels) == 2 and all(x.startswith("плащане по проформа") for x in labels)
    # issued: the same row, the payments stay with it
    r = staff.post(f"/leasing/invoices/{iid}", data={"action": "issue", "number": "0000000777", "issue_date": D})
    assert r.status_code == 302
    assert conn.execute("SELECT status, number FROM a3_invoice WHERE id=?", (iid,)).fetchone()[:] == ("issued", "0000000777")
    assert conn.execute("SELECT count(*) FROM a3_payment WHERE invoice_id=?", (iid,)).fetchone()[0] == 2
    conn.close()
    html = page(staff, iid)
    assert "Фактура № 0000000777" in html and "Платена:" in html and "остават 0,00" in html
    assert 'data-help="iv-issue-paid"' not in html


def test_the_portal_shows_the_pro_forma_paid_then_the_invoice(lapp, staff):
    ns = seed(lapp)
    iid, a = approved(lapp, staff, ns)
    paid_mark = f"Платена {TODAY.strftime('%d.%m')}"
    html = a.get("/naem/fakturi").get_data(as_text=True)
    assert paid_mark not in html
    pay(staff, iid, "1032")
    html = a.get("/naem/fakturi").get_data(as_text=True)
    row = re.search(r"<tr><td>Проформа</td>.*?</tr>", html, re.S).group(0)
    assert paid_mark in row
    assert re.search(r"За плащане</span><strong>0,00 евро", html)               # nothing left to pay, nothing doubled
    staff.post(f"/leasing/invoices/{iid}", data={"action": "issue", "number": "0000000777", "issue_date": D})
    html = a.get("/naem/fakturi").get_data(as_text=True)
    row = re.search(r"<tr><td>0000000777</td>.*?</tr>", html, re.S).group(0)
    assert paid_mark in row and "<td>Проформа</td>" not in html


def test_the_home_page_reminds_until_the_invoice_is_issued(lapp, staff):
    ns = seed(lapp)
    iid, _a = approved(lapp, staff, ns)
    assert REMINDER not in staff.get("/leasing").get_data(as_text=True)
    conn = db(lapp)
    before = lease_notify.staff_notices(conn, TODAY)["count"]
    pay(staff, iid, "1000")
    assert REMINDER not in staff.get("/leasing").get_data(as_text=True)          # not in full yet
    pay(staff, iid, "32")
    html = staff.get("/leasing").get_data(as_text=True)
    assert REMINDER in html and f'href="/leasing/invoices/{iid}"' in html
    assert lease_notify.staff_notices(conn, TODAY)["count"] == before + 1
    staff.post(f"/leasing/invoices/{iid}", data={"action": "issue", "number": "0000000777", "issue_date": D})
    assert REMINDER not in staff.get("/leasing").get_data(as_text=True)
    assert lease_notify.staff_notices(conn, TODAY)["count"] == before
    conn.close()


def test_own_numbering_issues_the_paid_pro_forma_with_the_next_number(lapp, staff):
    ns = seed(lapp)
    iid, _a = approved(lapp, staff, ns, own_invoice_numbering="on", invoice_next_number="41")
    pay(staff, iid, "1032")
    html = page(staff, iid)
    assert 'data-help="iv-issue-paid"' in html and 'name="number"' not in html
    staff.post(f"/leasing/invoices/{iid}", data={"action": "issue", "issue_date": D})
    conn = db(lapp)
    assert conn.execute("SELECT status, number FROM a3_invoice WHERE id=?", (iid,)).fetchone()[:] == ("issued", "0000000041")
    conn.close()


def test_a_payment_waits_for_the_approval_and_the_lists_show_the_paid_pro_forma(lapp, staff):
    ns = seed(lapp)
    rates(lapp)
    _aid, first, _last = month_of_work(lapp, ns)
    r = staff.post("/leasing/invoices/new", data={"client": str(ns.a), "m": ym(first)})
    pro = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    r = pay(staff, pro, "100")                                                   # a pro forma not yet approved
    assert r.status_code == 200 and "одобрена проформа или издадена фактура" in r.get_data(as_text=True)
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_payment").fetchone()[0] == 0
    a = portal(lapp, ns.ta)
    a.post("/naem/chasove/potvardi", data={"csrf": a.csrf, "kind": "month", "start": first.isoformat()})
    staff.post(f"/leasing/invoices/{pro}", data={"action": "approve"})
    pay(staff, pro, "1032")
    for url in ("/leasing/invoices", f"/leasing/clients/{ns.a}"):
        html = staff.get(url).get_data(as_text=True)
        assert "Одобрена проформа · Платена" in html, url
    reports = staff.get(f"/leasing/reports?from={ym(first)}&to={ym(first)}").get_data(as_text=True)
    assert "Одобрена проформа" not in reports                                     # unpaid list: issued invoices only
    conn.close()
