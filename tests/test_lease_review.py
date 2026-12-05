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


# ---------------------------------------------------------------------------------------- 2: invoiced months

def test_2_an_invoiced_month_is_locked_for_staff_import_and_employer_and_the_annex_keeps_its_hours(lapp, staff):
    import io
    from decimal import Decimal

    from openpyxl import load_workbook

    from docautomate import lease_pay
    from test_lease_ops import grid_form
    from test_lease_pay import workdays
    ns = seed(lapp)
    aid, iid, first, a = invoiced(lapp, staff, ns, issue=False)              # approved, not yet issued
    day = workdays(first, 1)[0]
    locked = "е одобрена или издадена"
    r = staff.post(f"/leasing/hours/{aid}", data={**grid_form(staff, day, regular="2", overtime="4"),
                                                   "reason": "късна поправка"})
    assert locked in r.get_data(as_text=True)                               # a reason no longer opens it
    assert locked in a.post(f"/naem/chasove/{aid}", data=grid_form(a, day, regular="2", overtime="4")
                            ).get_data(as_text=True)
    wb = load_workbook(io.BytesIO(staff.get(f"/leasing/hours/template?client={ns.a}&m={ym(first)}").data))
    wb.active.cell(row=4 + (day - first).days, column=5, value=2)
    buf = io.BytesIO()
    wb.save(buf)
    page = staff.post("/leasing/hours/import", data={"client": str(ns.a), "m": ym(first), "reason": "късна поправка",
                                                     "file": (io.BytesIO(buf.getvalue()), "chasove.xlsx")},
                      content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert locked in page
    conn = db(lapp)
    total = lambda: Decimal(conn.execute("SELECT sum(hours) FROM a3_hours WHERE assignment_id=?", (aid,)).fetchone()[0])  # noqa: E731
    assert total() == Decimal("84")
    # the annex is the invoice's: built from the hours frozen at approval, even if the table changes behind it
    conn.execute("UPDATE a3_hours SET hours='1' WHERE assignment_id=?", (aid,))
    conn.commit()
    data = lease_pay.annex_data(conn, lease_pay.invoice_row(conn, iid))
    assert sum((h for _w, _d, _t, h in data["cells"]), Decimal(0)) == Decimal("84") == Decimal(data["total"])
    assert staff.get(f"/leasing/invoices/{iid}/annex.pdf").status_code == 200
    conn.close()


def test_2_a_month_with_only_a_pro_forma_stays_open_to_a_change_with_a_reason(lapp, staff):
    from test_lease_ops import grid_form
    from test_lease_pay import workdays
    ns = seed(lapp)
    aid, _iid, first, _a = invoiced(lapp, staff, ns, approve=False, issue=False)
    day = workdays(first, 1)[0]
    r = staff.post(f"/leasing/hours/{aid}", data={**grid_form(staff, day, regular="6", overtime="4"),
                                                   "reason": "грешка в отчета"})
    assert r.status_code == 302                                              # confirmed, not invoiced: reason enough


# ---------------------------------------------------------------------------------------- 3: billing coefficient

def test_3_overtime_without_an_agreed_rate_or_a_billing_coefficient_stops_the_pro_forma(lapp, staff):
    import json

    from docautomate import lease_db
    ns = seed(lapp)
    rates(lapp)
    conn = db(lapp)
    types = lease_db.hour_types(conn)
    for t in types:
        if t["key"] == "overtime":
            t["bill_coef"] = ""                       # the accountant has not given it yet
    lease_db.set_setting(conn, "hour_types", json.dumps(types, ensure_ascii=False))
    conn.commit()
    aid, first, _last = month_of_work(lapp, ns)
    conn.execute("UPDATE a3_assignment SET contract_id=? WHERE assignment_id=?", (ns.ca, aid))  # as confirmation sets it
    conn.commit()
    page = staff.post("/leasing/invoices/new", data={"client": str(ns.a), "m": ym(first)},
                      follow_redirects=True).get_data(as_text=True)
    assert "Извънредни" in page and "няма договорена ставка или коефициент за фактуриране" in page
    assert conn.execute("SELECT count(*) FROM a3_invoice").fetchone()[0] == 0     # no pro forma at the regular rate
    # an overtime rate agreed in the contract is enough without a coefficient
    conn.execute("INSERT INTO a3_contract_rate (contract_id, position, hour_type, rate) VALUES (?, 'Готвач', 'overtime',"
                 " '16.00')", (ns.ca,))
    conn.commit()
    assert staff.post("/leasing/invoices/new", data={"client": str(ns.a), "m": ym(first)}).status_code == 302
    assert [tuple(r) for r in conn.execute("SELECT hour_type, rate, amount, fallback FROM a3_invoice_line ORDER BY id")] == [
        ("regular", "10.00", "800.00", 0), ("overtime", "16.00", "64.00", 0)]
    conn.close()


# ---------------------------------------------------------------------------------------- 4: the PDF's title

def test_4_the_pdf_of_an_issued_invoice_says_it_holds_the_data_not_the_tax_invoice(lapp, staff):
    from docautomate import lease_pay
    ns = seed(lapp)
    _aid, iid, _first, a = invoiced(lapp, staff, ns)
    conn = db(lapp)
    doc = lease_pay.invoice_doc(conn, lease_pay.invoice_row(conn, iid))
    annex = lease_pay.annex_doc(conn, lease_pay.invoice_row(conn, iid))       # re-review item 2: the annex too
    conn.close()
    assert doc["title"].startswith("Данни за фактура № 0000000777")
    assert "Данъчната фактура се издава от счетоводната програма." in doc["intro"]
    words = " ".join([annex["title"], *annex["intro"]])
    assert "Данни за фактура № 0000000777" in words
    assert "фактура № 0000000777" not in words.replace("Данни за фактура № 0000000777", "")
    assert a.get(f"/naem/fakturi/{iid}.pdf").status_code == 200
    assert a.get(f"/naem/fakturi/{iid}/chasove.pdf").status_code == 200


# ---------------------------------------------------------------------------------------- 5: one writer at a time

def test_5_invoice_steps_open_a_write_transaction_and_change_only_the_expected_status(lapp, staff, monkeypatch):
    from docautomate import lease_calc, lease_pay, lease_reserve
    ns = seed(lapp)
    _aid, iid, first, _a = invoiced(lapp, staff, ns, issue=False)              # approved
    conn = db(lapp)
    opened = []
    real_begin = lease_reserve.begin
    monkeypatch.setattr(lease_reserve, "begin", lambda c: (opened.append(1), real_begin(c)))
    journal = lambda: conn.execute("SELECT count(*) FROM audit_log WHERE entity='a3_invoice'").fetchone()[0]  # noqa: E731
    before = journal()
    # a second user acts on what he read a moment ago: a pro forma (it is approved by now)
    stale = dict(lease_pay.invoice_row(conn, iid))
    stale["status"] = "proforma"
    monkeypatch.setattr(lease_pay, "invoice_row", lambda c, i, client_id=None: stale)
    with lapp.test_request_context():
        assert lease_pay.approve(conn, iid, TODAY)                            # refused
        conn.rollback()
        assert len(opened) == 1
        # making the pro forma again: refused, and the approved lines are never rewritten
        _new, err = lease_pay.make_proforma(conn, ns.a, ym(first), TODAY)
        conn.rollback()
        assert err and len(opened) == 2
        lines, aids, _p = lease_pay.invoice_input(conn, ns.a, ym(first), TODAY)
        assert lease_pay._store_invoice(conn, iid, lease_calc.invoice(lines, "0.2"), aids) is False
        conn.rollback()
        # recording the tax invoice on a row that is already issued: refused
        conn.execute("UPDATE a3_invoice SET status='issued', number='0000000555' WHERE id=?", (iid,))
        conn.commit()
        stale["status"] = "approved"
        assert lease_pay.record_tax_invoice(conn, iid, "0000000999", TODAY, TODAY + timedelta(days=15))
        conn.rollback()
        assert len(opened) == 3
    assert conn.execute("SELECT status, number FROM a3_invoice WHERE id=?", (iid,)).fetchone()[:] == ("issued", "0000000555")
    assert journal() == before
    conn.close()


# ---------------------------------------------------------------------------------------- 6, 7: help

def test_6_staff_consulting_help_never_mentions_leasing(tmp_path, monkeypatch):
    from docautomate.app import create_app
    from test_help import _in_help_json
    monkeypatch.setenv("DOCAUTOMATE_LEASING", "0")
    app = create_app(data_dir=tmp_path / "sc", testing=True)
    make_user(app, "admin", "Админ", is_super=True)
    c = login(app, "admin")
    assert "Преотдаване" not in c.get("/help").get_data(as_text=True)
    keys = {x["key"] for x in _in_help_json(c.get("/").get_data(as_text=True))["layout"]}
    assert "nav-leasing" not in keys and "help" in keys


def test_6_the_leasing_instance_still_explains_its_menu_item(lapp, staff):
    from test_help import _in_help_json
    assert "Преотдаване" in staff.get("/help").get_data(as_text=True)
    assert "nav-leasing" in {x["key"] for x in _in_help_json(staff.get("/leasing").get_data(as_text=True))["layout"]}


def test_7_the_portal_help_holds_only_the_portals_own_entries(lapp):
    from test_help import _in_help_json
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    for url in ("/naem/", "/naem/fakturi", "/naem/kod"):
        html = a.get(url).get_data(as_text=True) if url != "/naem/kod" else _code_page(lapp, ns)
        assert [x["key"] for x in _in_help_json(html)["layout"]] == ["help"], url
        assert "Synchro" not in html and "nav-home" not in html, url


def _code_page(app, ns):
    fresh = app.test_client()
    fresh.get(f"/naem/l/{ns.tb}")
    return fresh.get("/naem/kod").get_data(as_text=True)


# ---------------------------------------------------------------------------------------- 8, 9, 10, 12, 15: small

def test_8_amounts_are_shown_rounded_half_up_and_the_portal_price_never_goes_through_float(lapp):
    from decimal import Decimal

    from docautomate import lease_db
    assert lease_db.fmt_eur(Decimal("2.665")) == "2,67" and lease_db.fmt_eur("1234.565") == "1 234,57"
    ns = seed(lapp)
    conn = db(lapp)
    conn.execute("UPDATE a3_contract_rate SET rate='2.665' WHERE contract_id=?", (ns.ca,))
    conn.commit()
    conn.close()
    page = portal(lapp, ns.ta).get(f"/naem/rabotnik/{ns.ramesh}").get_data(as_text=True)
    assert "2,67 евро/час без ДДС" in page


def test_9_the_portal_security_settings_stay_inside_safe_bounds(lapp, staff):
    from docautomate import lease_db
    from test_lease_portal import settings_form
    seed(lapp)
    for key, bad, words in [("code_attempts", "0", "от 3 до 10"), ("code_attempts", "1000", "от 3 до 10"),
                            ("codes_per_hour", "0", "от 1 до 20"), ("code_minutes", "1", "от 5 до 60"),
                            ("device_days", "999", "от 1 до 180")]:
        page = staff.post("/leasing/settings", data=settings_form(**{key: bad})).get_data(as_text=True)
        assert words in page, key
    conn = db(lapp)
    assert lease_db.int_setting(conn, "code_attempts") == 5                  # nothing was saved
    lease_db.set_setting(conn, "codes_per_hour", "0")                       # a value written before the bounds
    assert lease_db.int_setting(conn, "codes_per_hour") == 1                 # is read inside them
    conn.close()


def test_10_a_new_contact_email_ends_the_links_open_sessions(lapp, staff):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    assert a.get("/naem/").status_code == 200
    until = (TODAY + timedelta(days=365)).strftime("%d.%m.%Y")
    staff.post(f"/leasing/links/{ns.la}", data={"visibility": "all", "contact_email": "a@example.com", "valid_until": until})
    assert a.get("/naem/").status_code == 200                                # same address: the session stays
    staff.post(f"/leasing/links/{ns.la}", data={"visibility": "all", "contact_email": "new@example.com",
                                                "valid_until": until})
    assert a.get("/naem/").status_code == 403                                # confirmed with the old address: ended
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_portal_session WHERE link_id=?", (ns.la,)).fetchone()[0] == 0
    conn.close()


def test_12_contract_rates_match_the_position_whatever_its_case_and_spaces(lapp, staff):
    from docautomate import lease_admin
    ns = seed(lapp)
    rates(lapp)
    conn = db(lapp)
    conn.execute("DELETE FROM a3_contract_rate WHERE contract_id=?", (ns.ca,))
    conn.executemany("INSERT INTO a3_contract_rate (contract_id, position, hour_type, rate) VALUES (?,?,?,?)",
                     [(ns.ca, " готвач ", "", "10.00"), (ns.ca, "ГОТВАЧ", "overtime", "16.00")])
    conn.commit()
    aid, first, _last = month_of_work(lapp, ns, bill="")                     # the billing rate comes from the contract
    conn.execute("UPDATE a3_assignment SET contract_id=? WHERE assignment_id=?", (ns.ca, aid))
    conn.commit()
    assert staff.post("/leasing/invoices/new", data={"client": str(ns.a), "m": ym(first)}).status_code == 302
    assert [tuple(r) for r in conn.execute("SELECT hour_type, rate, fallback FROM a3_invoice_line ORDER BY id")] == [
        ("regular", "10.00", 0), ("overtime", "16.00", 0)]
    with lapp.app_context():
        assert lease_admin._contract_rate(conn, ns.ca, "Готвач") == "10.00"
    assert "10,00 евро/час без ДДС" in portal(lapp, ns.ta).get(f"/naem/rabotnik/{ns.ramesh}").get_data(as_text=True)
    conn.close()


def test_15_invoice_lines_payments_and_deductions_are_indexed_by_their_parent(lapp):
    conn = db(lapp)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    conn.close()
    assert {"ix_a3_invoice_line_invoice", "ix_a3_payment_invoice", "ix_a3_deduction_candidate"} <= names


def test_12_a_contract_cannot_hold_two_rates_for_the_same_position_spelled_differently(lapp, staff):
    ns = seed(lapp)
    page = staff.post(f"/leasing/contracts/{ns.ca}", data={
        "number": "Д-1", "status": "draft", "signed_date": "", "payment_term_days": "", "notes": "",
        "rate_position": ["Главен готвач", "главен  готвач "], "rate_type": ["", ""],
        "rate_value": ["12.00", "14.00"]}).get_data(as_text=True)
    assert "въведена два пъти" in page                                       # one key for entry and for lookup


def test_the_help_says_what_the_review_fixes_changed(lapp, staff):
    from test_help import _in_help_json
    ns = seed(lapp)

    def helped(url):
        html = staff.get(url).get_data(as_text=True)
        page = _in_help_json(html)["page"]
        return " ".join([html, page["purpose"], *(c["text"] for c in page["controls"])])
    settings_page = helped("/leasing/settings")
    assert "Празно = 1" not in settings_page and "проформата спира" in settings_page    # fix 3: no silent default
    assert "одобрена или издадена фактура" in helped("/leasing/hours")                    # fix 2: invoiced month locked
    assert "интервалите нямат значение" in helped(f"/leasing/contracts/{ns.ca}")          # fix 7: one position match
    portal_help = _in_help_json(portal(lapp, ns.ta).get("/naem/fakturi").get_data(as_text=True))["page"]
    assert "данните на фактурата" in " ".join(c["text"] for c in portal_help["controls"])   # fix 4: the PDF holds data


# ---------------------------------------------------------------------------------------- re-review: hours, write lock

@pytest.mark.parametrize("route", ["staff grid", "excel import", "employer"])
def test_r1_an_approval_landing_between_the_check_and_the_write_never_gets_hours_into_its_month(
        lapp, staff, monkeypatch, route):
    import io

    from openpyxl import load_workbook

    from docautomate import lease_db, lease_ops, lease_pay
    from test_lease_ops import grid_form
    ns = seed(lapp)
    if route == "employer":                     # the employer edits days it has not confirmed; the month counts as
        rates(lapp)                             # accepted after the deadline (Q7 on, deadline already past)
        conn = db(lapp)
        lease_db.set_setting(conn, "unconfirmed_hours_accepted", "on")
        lease_db.set_setting(conn, "hours_confirm_days", "0")
        conn.commit()
        conn.close()
        aid, first, _last = month_of_work(lapp, ns)
        r = staff.post("/leasing/invoices/new", data={"client": str(ns.a), "m": ym(first)})
        iid = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
        a = portal(lapp, ns.ta)
    else:                                       # staff change a confirmed month with a reason
        aid, iid, first, a = invoiced(lapp, staff, ns, approve=False, issue=False)
    day = first
    real_check, seen = lease_ops.check_hours, []

    def check_then_someone_approves(conn, a_, cells, *, staff, reason, admin=False):
        errors = real_check(conn, a_, cells, staff=staff, reason=reason, admin=admin)
        if not seen and (reason or not staff):  # the route's own check (the import's pre-check has no reason)
            other = db(lapp)
            other.execute("PRAGMA busy_timeout = 200")
            try:
                refusal = lease_pay.approve(other, iid, TODAY)
                if refusal:
                    other.rollback()
                else:
                    other.commit()
                seen.append(refusal or "approved")
            except sqlite3.OperationalError as exc:              # the hours save holds the write lock
                seen.append(str(exc))
            other.close()
        return errors

    monkeypatch.setattr(lease_ops, "check_hours", check_then_someone_approves)
    if route == "staff grid":
        staff.post(f"/leasing/hours/{aid}", data={**grid_form(staff, day, regular="6"), "reason": "поправка"})
    elif route == "excel import":
        wb = load_workbook(io.BytesIO(staff.get(f"/leasing/hours/template?client={ns.a}&m={ym(first)}").data))
        next(row for row in wb.active.iter_rows(min_row=4) if row[3].value in (day, day.strftime("%d.%m.%Y"))
             or str(row[3].value).startswith(day.isoformat()))[4].value = 6
        buf = io.BytesIO()
        wb.save(buf)
        staff.post("/leasing/hours/import", data={"client": str(ns.a), "m": ym(first), "reason": "поправка",
                                                  "file": (io.BytesIO(buf.getvalue()), "chasove.xlsx")},
                   content_type="multipart/form-data")
    else:
        a.post(f"/naem/chasove/{aid}", data=grid_form(a, day, regular="6"))
    conn = db(lapp)
    status = conn.execute("SELECT status FROM a3_invoice WHERE id=?", (iid,)).fetchone()[0]
    live = conn.execute("SELECT hours FROM a3_hours WHERE assignment_id=? AND day=? AND hour_type='regular'",
                        (aid, day.isoformat())).fetchone()
    frozen = conn.execute("SELECT hours FROM a3_invoice_hours WHERE invoice_id=? AND day=? AND hour_type='regular'",
                          (iid, day.isoformat())).fetchone()
    conn.close()
    assert seen, f"{route}: the route never reached its check"
    assert not (status == "approved" and (live and live[0]) != (frozen and frozen[0])), \
        f"{route}: hours written into a month approved in between ({seen[0]})"
    assert "locked" in seen[0] and status == "proforma" and live[0] == "6"    # the approval waits for the save
