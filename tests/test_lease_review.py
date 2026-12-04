"""Fixes after the independent review of lane L1 (leasing-L1-review.md, 2026-12-04). Each test names the review's
defect number. All data and rates are invented (see tests/test_lease_pay.py)."""
import sqlite3
from datetime import date, timedelta

import pytest

from conftest import make_user
from test_lease_ops import assign, ym
from test_lease_pay import month_of_work, rates
from test_lease_portal import db, lapp, portal, seed, staff  # noqa: F401  (fixtures)

TODAY = date.today()


def login(app, username):
    c = app.test_client()
    assert c.post("/login", data={"username": username, "password": "parola-123"}).status_code == 302
    return c


def invoiced(app, staff_c, ns, approve=True, issue=True):
    """Last month's work for Хотел Алфа: pro forma; the employer confirms; optionally approved and issued."""
    rates(app)
    aid, first, _last = month_of_work(app, ns)
    r = staff_c.post("/leasing/invoices/new", data={"client": str(ns.a), "m": ym(first)})
    iid = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    a = portal(app, ns.ta)
    a.post("/naem/chasove/potvardi", data={"csrf": a.csrf, "kind": "month", "start": first.isoformat()})
    if approve:
        assert staff_c.post(f"/leasing/invoices/{iid}", data={"action": "approve"}).status_code == 302
    if issue:
        assert staff_c.post(f"/leasing/invoices/{iid}", data={
            "action": "issue", "number": "0000000777", "issue_date": TODAY.strftime("%d.%m.%Y"),
            "due_date": ""}).status_code == 302
    return aid, iid, first, a


# ---------------------------------------------------------------------------------------- 1 (high): deleting

def test_1_a_leasing_assignment_with_hours_or_an_invoice_is_not_deleted_by_any_path(lapp, staff):
    ns = seed(lapp)
    aid, _iid, _first, _a = invoiced(lapp, staff, ns)
    make_user(lapp, "clerk", "Служител")
    clerk = login(lapp, "clerk")
    page = clerk.post(f"/assignments/{aid}/delete", follow_redirects=True).get_data(as_text=True)
    assert "не може да се изтрие" in page
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_hours WHERE assignment_id=?", (aid,)).fetchone()[0] == 11  # 10 + overtime
    assert conn.execute("SELECT count(*) FROM a2_assignment WHERE id=?", (aid,)).fetchone()[0] == 1
    page = staff.post(f"/candidates/{ns.ramesh}/delete", follow_redirects=True).get_data(as_text=True)
    assert "не може да се изтрие" in page
    assert conn.execute("SELECT count(*) FROM candidate WHERE id=?", (ns.ramesh,)).fetchone()[0] == 1
    # the database itself refuses, whatever path a delete takes (a cascade from the worker included)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM candidate WHERE id=?", (ns.ramesh,))
    conn.rollback()
    # an assignment with neither hours nor invoice lines is still deleted as before
    other = assign(lapp, ns.sunita, ns.b, TODAY + timedelta(days=30), TODAY + timedelta(days=60), ns.eor)
    assert clerk.post(f"/assignments/{other}/delete").status_code == 302
    assert conn.execute("SELECT count(*) FROM a2_assignment WHERE id=?", (other,)).fetchone()[0] == 0
    conn.close()


def test_1_an_invoice_line_without_its_assignment_still_gives_the_annex_and_the_report(lapp, staff):
    ns = seed(lapp)
    _aid, iid, first, a = invoiced(lapp, staff, ns, approve=False, issue=False)
    conn = db(lapp)
    conn.execute("UPDATE a3_invoice_line SET assignment_id=NULL WHERE invoice_id=?", (iid,))  # as a deletion left it
    conn.commit()
    conn.close()
    m = ym(first)
    for c, url in ((staff, f"/leasing/invoices/{iid}/annex.pdf"), (a, f"/naem/fakturi/{iid}/chasove.pdf"),
                   (staff, f"/leasing/reports?from={m}&to={m}")):
        r = c.get(url)
        assert r.status_code == 200, url
    page = staff.get(f"/leasing/reports?from={m}&to={m}").get_data(as_text=True)
    assert "860,00" in page and "без назначение" in page            # the revenue still counts, and says why

