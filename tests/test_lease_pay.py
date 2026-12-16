"""Leasing Stage 3 (spec 5.3–5.6): payroll from the hours, deductions and costs, invoices (pro forma → approval on
accepted, unchanged hours → the tax invoice's number and dates → payments), the employer's „Фактури“ page and its
PDFs (scoped by employer), exports, and the reports for the super user only.

The rates here (10 %, 20 %, 10 %, VAT 20 %, coefficient 1,5) are invented test values typed over the statutory
defaults (turn 4, docs/lease-calc.md), so the arithmetic stays easy to follow; an emptied rate still stops the payroll.
All data is invented."""
import csv
import io
from datetime import date, timedelta

from openpyxl import load_workbook

from conftest import make_user
from docautomate import lease_db, lease_pay
from test_lease_ops import assign, grid_form, last_month, ym
from test_lease_portal import db, lapp, portal, seed, staff  # noqa: F401  (fixtures)

TODAY = date.today()


def rates(app, **more):
    """Invented payroll and VAT rates; overtime paid and billed at 1,5 of the regular rate."""
    conn = db(app)
    for k, v in {"employee_contribution_pct": "10", "employer_contribution_pct": "20", "income_tax_pct": "10",
                 "vat_pct": "20", **more}.items():
        lease_db.set_setting(conn, k, v)
    types = lease_db.hour_types(conn)
    for t in types:
        if t["key"] == "overtime":
            t["pay_coef"], t["bill_coef"] = "1.5", "1.5"
    import json
    lease_db.set_setting(conn, "hour_types", json.dumps(types, ensure_ascii=False))
    conn.commit()
    conn.close()


def put_hours(app, aid, days, hour_type="regular", hours="8"):
    conn = db(app)
    for d in days:
        conn.execute("INSERT INTO a3_hours (assignment_id, day, hour_type, hours, source) VALUES (?,?,?,?, 'admin')",
                     (aid, d.isoformat(), hour_type, hours))
    conn.commit()
    conn.close()


def workdays(first, n):
    out, d = [], first
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def month_of_work(app, ns, worker=None, client=None, pay="5.00", bill="10.00"):
    """Last month: 10 working days × 8 h regular and 4 h overtime on the first of them.
    Pay: 80 × 5 + 4 × 7,50 = 430,00. Invoice: 80 × 10 + 4 × 15 (no agreed overtime rate: 10 × 1,5) = 860,00."""
    first, last = last_month()
    aid = assign(app, worker or ns.ramesh, client or ns.a, first, last + timedelta(days=60), ns.eor, pay=pay, bill=bill)
    days = workdays(first, 10)
    put_hours(app, aid, days)
    put_hours(app, aid, days[:1], "overtime", "4")
    return aid, first, last


# ---------------------------------------------------------------------------------------- payroll

def test_payroll_waits_for_the_rates_then_computes_each_worker_and_exports(lapp, staff):
    ns = seed(lapp)
    _aid, first, _last = month_of_work(lapp, ns)
    m = ym(first)
    rates(lapp, employee_contribution_pct="")          # turn 4: the rates have defaults; an emptied one still stops
    page = staff.get(f"/leasing/payroll?m={m}").get_data(as_text=True)
    assert "Ведомостта не може да се смята" in page and "осигуровки" in page.lower()
    r = staff.get(f"/leasing/payroll/export.csv?m={m}", follow_redirects=True)
    assert r.mimetype == "text/html" and "Ведомостта не може да се смята" in r.get_data(as_text=True)  # no export
    rates(lapp)
    page = staff.get(f"/leasing/payroll?m={m}").get_data(as_text=True)
    assert "Ведомостта не може да се смята" not in page
    # gross 430,00; employee 10 % = 43,00; tax 10 % of 387,00 = 38,70; net 348,30; employer 20 % = 86,00
    for v in (">80<", ">4<", "430,00", "43,00", "38,70", "348,30", "86,00"):
        assert v in page, v
    rows = list(csv.reader(io.StringIO(staff.get(f"/leasing/payroll/export.csv?m={m}").data.decode("utf-8-sig")),
                           delimiter=";"))
    head, row = rows[0], rows[1]
    got = dict(zip(head, row))
    assert got["Работник"] == "Ramesh Kumar" and got["Месец"] == m
    assert (got["Редовни, ч"], got["Извънредни, ч"], got["Бруто"], got["Нето"]) == ("80", "4", "430,00", "348,30")
    wb = load_workbook(io.BytesIO(staff.get(f"/leasing/payroll/export.xlsx?m={m}").data))
    ws = wb.active
    head = [c.value for c in ws[1]]
    assert ws.cell(2, head.index("Осигуровки (работодател)") + 1).value == 86.0


def test_a_worker_without_a_pay_rate_is_flagged_not_guessed(lapp, staff):
    ns = seed(lapp)
    rates(lapp)
    month_of_work(lapp, ns)
    first, last = last_month()
    aid = assign(lapp, ns.sunita, ns.b, first, last, ns.eor, pay="")
    put_hours(lapp, aid, workdays(first, 2))
    page = staff.get(f"/leasing/payroll?m={ym(first)}").get_data(as_text=True)
    assert "няма ставка на работника в назначение при Ресторант Бета ООД" in page
    conn = db(lapp)
    pr = lease_pay.payroll(conn, ym(first), TODAY)
    conn.close()
    assert [r["slip"] is None for r in pr["rows"]] == [False, True]     # Ramesh computed, Sunita not
    assert str(pr["totals"]["gross"]) == "430.00"


def test_deductions_never_make_the_net_negative_and_the_rest_is_shown_as_shortfall(lapp, staff):
    ns = seed(lapp)
    rates(lapp)
    _aid, first, _last = month_of_work(lapp, ns)
    m = ym(first)
    bad = staff.post("/leasing/deductions", data={"what": "deduction", "worker": str(ns.ramesh), "kind": "accommodation",
                                                  "amount": "-5", "mode": "monthly", "from_month": m, "to_month": ""})
    assert "Сума: положително число" in bad.get_data(as_text=True)
    assert staff.post("/leasing/deductions", data={"what": "deduction", "worker": str(ns.ramesh), "kind": "accommodation",
                                                   "label": "", "amount": "400", "mode": "monthly", "from_month": m,
                                                   "to_month": ""}).status_code == 302
    page = staff.get(f"/leasing/payroll?m={m}").get_data(as_text=True)
    assert "348,30" in page and "51,70" in page and "<strong>0,00</strong>" in page   # taken, shortfall, net 0
    conn = db(lapp)
    did = conn.execute("SELECT id FROM a3_deduction").fetchone()[0]
    staff.post(f"/leasing/deductions/{did}/stop")
    assert conn.execute("SELECT to_month FROM a3_deduction").fetchone()[0] == max(m, ym(TODAY.replace(day=1) - timedelta(days=1)))
    assert staff.post("/leasing/deductions", data={"what": "cost", "worker": str(ns.ramesh), "kind": "accommodation",
                                                   "amount": "100", "month": m, "note": ""}).status_code == 302
    assert conn.execute("SELECT amount FROM a3_cost").fetchone()[0] == "100"
    assert {r[0] for r in conn.execute("SELECT entity FROM audit_log WHERE entity IN ('a3_deduction','a3_cost')")} == {
        "a3_deduction", "a3_cost"}
    conn.close()


# ---------------------------------------------------------------------------------------- invoices

def test_invoice_pro_forma_approval_on_accepted_unchanged_hours_then_number_dates_and_payments(lapp, staff):
    ns = seed(lapp)
    rates(lapp)
    aid, first, last = month_of_work(lapp, ns)
    m = ym(first)
    r = staff.post("/leasing/invoices/new", data={"client": str(ns.a), "m": m})
    assert r.status_code == 302
    iid = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    page = staff.get(f"/leasing/invoices/{iid}").get_data(as_text=True)
    # 800,00 + 60,00 = 860,00 without VAT; VAT 20 % = 172,00; 1 032,00 in all
    for v in ("800,00", "60,00", "860,00", "172,00", "1 032,00", "15,00"):
        assert v in page, v
    a = portal(lapp, ns.ta)
    inv = a.get("/naem/fakturi").get_data(as_text=True)
    assert "Следваща фактура (проформа)" in inv and "1 032,00" in inv and "чака потвърждение на часовете" in inv
    # not before the employer confirms the month
    r = staff.post(f"/leasing/invoices/{iid}", data={"action": "approve"})
    assert "още не е потвърдил часовете" in r.get_data(as_text=True)
    a.post("/naem/chasove/potvardi", data={"csrf": a.csrf, "kind": "month", "start": first.isoformat()})
    # hours changed after the pro forma (with a reason, the month is locked): approval refused until it is made again
    day = workdays(first, 1)[0]
    staff.post(f"/leasing/hours/{aid}", data={**grid_form(staff, day, regular="6", overtime="4"), "reason": "грешка"})
    assert "сменени след проформата" in staff.post(f"/leasing/invoices/{iid}", data={"action": "approve"}).get_data(as_text=True)
    staff.post("/leasing/invoices/new", data={"client": str(ns.a), "m": m})
    assert staff.post(f"/leasing/invoices/{iid}", data={"action": "approve"}).status_code == 302
    conn = db(lapp)
    assert conn.execute("SELECT status, net FROM a3_invoice WHERE id=?", (iid,)).fetchone()[:] == ("approved", "840.00")
    # the tax invoice: number and dates from the accounting program; the due date from the contract (15 days)
    issue = TODAY - timedelta(days=3)
    r = staff.post(f"/leasing/invoices/{iid}", data={"action": "issue", "number": "", "issue_date": issue.strftime("%d.%m.%Y")})
    assert "Номер на фактурата: задължително" in r.get_data(as_text=True)
    staff.post(f"/leasing/invoices/{iid}", data={"action": "issue", "number": "0000000123",
                                                "issue_date": issue.strftime("%d.%m.%Y"), "due_date": ""})
    row = conn.execute("SELECT * FROM a3_invoice WHERE id=?", (iid,)).fetchone()
    assert (row["status"], row["number"], row["due_date"]) == ("issued", "0000000123", (issue + timedelta(days=15)).isoformat())
    assert "вече има одобрена или издадена" in staff.post("/leasing/invoices/new", data={"client": str(ns.a), "m": m},
                                                         follow_redirects=True).get_data(as_text=True)
    # a number is used once
    other = conn.execute("INSERT INTO a3_invoice (employer_id, period, status) VALUES (?,?,'approved')", (ns.b, m)).lastrowid
    conn.commit()
    with lapp.test_request_context():
        assert "вече е записана" in lease_pay.record_tax_invoice(conn, other, "0000000123", issue, None)
    # payments: partly, then paid; the portal shows the same
    r = staff.post(f"/leasing/invoices/{iid}", data={"action": "pay", "paid_on": TODAY.strftime("%d.%m.%Y"), "amount": "0"})
    assert "Сума: положително число" in r.get_data(as_text=True)
    staff.post(f"/leasing/invoices/{iid}", data={"action": "pay", "paid_on": TODAY.strftime("%d.%m.%Y"), "amount": "500"})
    page = staff.get("/leasing/invoices").get_data(as_text=True)
    assert "Платена частично" in page and "остават 508,00" in page                 # 840 + 168 VAT = 1 008,00
    staff.post(f"/leasing/invoices/{iid}", data={"action": "pay", "paid_on": TODAY.strftime("%d.%m.%Y"), "amount": "508,00"})
    inv = a.get("/naem/fakturi").get_data(as_text=True)
    assert "0000000123" in inv and f"Платена {TODAY.strftime('%d.%m')}" in inv
    assert "0000000123" in staff.get(f"/leasing/clients/{ns.a}").get_data(as_text=True)   # the client's page lists it
    assert conn.execute("SELECT count(*) FROM audit_log WHERE entity IN ('a3_invoice','a3_payment')").fetchone()[0] >= 5
    conn.close()


def test_invoice_pdfs_answer_only_the_employer_they_belong_to(lapp, staff):
    ns = seed(lapp)
    rates(lapp)
    _aid, first, _last = month_of_work(lapp, ns)
    r = staff.post("/leasing/invoices/new", data={"client": str(ns.a), "m": ym(first)})
    iid = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    a, b = portal(lapp, ns.ta), portal(lapp, ns.tb)
    for url in (f"/naem/fakturi/{iid}.pdf", f"/naem/fakturi/{iid}/chasove.pdf"):
        ok = a.get(url)
        assert ok.status_code == 200 and ok.mimetype == "application/pdf" and ok.data[:4] == b"%PDF", url
        assert b.get(url).status_code == 404, url                      # another employer's invoice never answers
    assert "Още няма фактури" in b.get("/naem/fakturi").get_data(as_text=True)
    for kind in ("pdf", "annex"):
        r = staff.get(f"/leasing/invoices/{iid}/{kind}.pdf")
        assert r.status_code == 200 and r.data[:4] == b"%PDF"


def test_own_numbering_gives_the_next_number_when_the_setting_is_on(lapp, staff):
    ns = seed(lapp)
    rates(lapp, own_invoice_numbering="on", invoice_next_number="41")
    _aid, first, _last = month_of_work(lapp, ns)
    a = portal(lapp, ns.ta)
    a.post("/naem/chasove/potvardi", data={"csrf": a.csrf, "kind": "month", "start": first.isoformat()})
    conn = db(lapp)
    r = staff.post("/leasing/invoices/new", data={"client": str(ns.a), "m": ym(first)})
    iid = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    staff.post(f"/leasing/invoices/{iid}", data={"action": "approve"})
    page = staff.get(f"/leasing/invoices/{iid}").get_data(as_text=True)
    assert 'name="number"' not in page                                  # no number field: the program gives it
    staff.post(f"/leasing/invoices/{iid}", data={"action": "issue", "issue_date": TODAY.strftime("%d.%m.%Y")})
    assert conn.execute("SELECT number FROM a3_invoice WHERE id=?", (iid,)).fetchone()[0] == "0000000041"
    assert lease_db.setting(conn, "invoice_next_number") == "42"
    conn.close()


# ---------------------------------------------------------------------------------------- reports

def test_reports_are_for_the_super_user_only_and_show_margin_freeing_and_unpaid(lapp, staff):
    ns = seed(lapp)
    rates(lapp)
    _aid, first, _last = month_of_work(lapp, ns)
    m = ym(first)
    staff.post("/leasing/deductions", data={"what": "deduction", "worker": str(ns.ramesh), "kind": "accommodation",
                                            "amount": "60", "mode": "once", "from_month": m, "to_month": ""})
    staff.post("/leasing/deductions", data={"what": "cost", "worker": str(ns.ramesh), "kind": "accommodation",
                                            "amount": "100", "month": m, "note": ""})
    r = staff.post("/leasing/invoices/new", data={"client": str(ns.a), "m": m})
    iid = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    conn = db(lapp)
    conn.execute("UPDATE a3_invoice SET status='issued', number='0000000007', issue_date=?, due_date=? WHERE id=?",
                 ((TODAY - timedelta(days=30)).isoformat(), (TODAY - timedelta(days=15)).isoformat(), iid))
    conn.commit()
    conn.close()
    assign(lapp, ns.anil, ns.b, TODAY - timedelta(days=10), TODAY + timedelta(days=20), ns.eor)
    page = staff.get(f"/leasing/reports?from={m}&to={m}").get_data(as_text=True)
    # margin = 860,00 − 430,00 gross − 86,00 employer contributions − (100,00 cost − 60,00 recovered) = 304,00
    assert "304,00" in page and "860,00" in page
    assert "Anil Sharma" in page.split("До 30 дни")[1].split("До 60 дни")[0]
    assert "0000000007" in page and "Просрочена" in page
    make_user(lapp, "ivana", "Ивана Колева")
    plain = lapp.test_client()
    plain.post("/login", data={"username": "ivana", "password": "parola-123"})
    assert plain.get("/leasing/reports").status_code == 403
    assert "/leasing/reports" not in plain.get("/leasing/invoices").get_data(as_text=True)


# ---------------------------------------------------------------------------------------- settings

def test_settings_take_the_rates_as_percents_and_the_hour_type_coefficients(lapp, staff):
    from test_lease_portal import settings_form
    seed(lapp)
    form = settings_form(employee_contribution_pct="150", **{"ht-overtime-pay": "0"})
    page = staff.post("/leasing/settings", data=form).get_data(as_text=True)
    assert "процент от 0 до 100" in page and "коефициентът е число над 0" in page
    form = settings_form(employee_contribution_pct="13,78", vat_pct="20", **{"ht-overtime-pay": "1,5",
                                                                           "ht-overtime-label": "Извънреден труд"})
    assert staff.post("/leasing/settings", data=form).status_code == 302
    conn = db(lapp)
    assert lease_db.setting(conn, "employee_contribution_pct") == "13.78"
    t = {x["key"]: x for x in lease_db.hour_types(conn)}
    assert (t["overtime"]["pay_coef"], t["overtime"]["label"], t["regular"]["pay_coef"]) == ("1.5", "Извънреден труд", "1")
    assert str(lease_pay.payroll_settings(conn).employee_contribution_rate) == "0.1378"
    conn.close()


def test_the_spec_example_gives_the_margin_702_40_end_to_end(lapp, staff):
    """Spec 5.5: 168 h, pay 3,20, billing 10,00, employer contributions 240,00 (here: 25 % of a minimum insurable
    income of 960,00 – invented values that give the spec's 240), accommodation 200,00 carried → margin 702,40."""
    ns = seed(lapp)
    rates(lapp, employer_contribution_pct="25", min_insurable_income="960")
    first, last = last_month()
    aid = assign(lapp, ns.ramesh, ns.a, first, last, ns.eor, pay="3.20", bill="10.00")
    put_hours(lapp, aid, [first + timedelta(days=i) for i in range(21)])           # 21 days × 8 h = 168 h
    m = ym(first)
    staff.post("/leasing/deductions", data={"what": "cost", "worker": str(ns.ramesh), "kind": "accommodation",
                                            "amount": "200", "month": m, "note": ""})
    staff.post("/leasing/invoices/new", data={"client": str(ns.a), "m": m})
    page = staff.get(f"/leasing/reports?from={m}&to={m}").get_data(as_text=True)
    for v in ("1 680,00", "537,60", "240,00", "200,00", "702,40"):
        assert v in page, v
