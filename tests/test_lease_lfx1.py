"""LFX1 regression tests: the ten review findings fixed in this lane. All data is invented."""
import re
from datetime import date, timedelta
from pathlib import Path

from conftest import make_user
from docautomate import lease_db, lease_ops, lease_pay, lease_status
from test_lease_ops import assign, grid_form, last_month, ym
from test_lease_pay import month_of_work, rates
from test_lease_portal import db, lapp, portal, seed, staff  # noqa: F401  (fixtures)

TODAY = date.today()
ROOT = Path(__file__).resolve().parent.parent


def test_portal_nav_has_an_explicit_horizontal_portal_rule():
    css = (ROOT / "docautomate/static/lease.css").read_text(encoding="utf-8")
    assert re.search(r"\.lp-top\s+\.lp-nav\s*\{[^}]*flex-direction:\s*row", css), "portal nav lacks its own row rule"
    assert "order: 3" in css and "flex-basis: 100%" in css


def test_portal_mobile_header_and_counters_are_contained():
    css = (ROOT / "docautomate/static/lease.css").read_text(encoding="utf-8")
    assert re.search(r"\.lp-counters\s*\{[^}]*flex-wrap:\s*wrap", css)
    assert re.search(r"\.lp-who\s*\{[^}]*min-width:\s*0", css)
    assert "max-width: 100%" in css


def test_portal_tables_render_inside_scroll_wrappers(lapp):
    css = (ROOT / "docautomate/static/lease.css").read_text(encoding="utf-8")
    assert re.search(r"@media \(max-width: 700px\).*?\.lp-table-wrap \.lp-table\s*\{[^}]*width:\s*max-content", css, re.S)
    ns = seed(lapp)
    c = portal(lapp, ns.ta)
    for url in ("/naem/pri-nas", "/naem/chasove", "/naem/fakturi", "/naem/?view=b"):
        r = c.get(url)
        assert r.status_code == 200
        assert "lp-table-wrap" in r.get_data(as_text=True), url


def test_portal_validation_notice_is_an_error_not_success(lapp):
    ns = seed(lapp)
    c = portal(lapp, ns.ta)
    r = c.post("/naem/rezervacia", data={"csrf": c.csrf, "worker": str(ns.ramesh),
                                         "start": (TODAY + timedelta(days=7)).isoformat(), "duration": "months:3",
                                         "work_from": "25:00", "work_to": "15:00"}, follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "flash error" in page and "Работното време" in page and "flash ok" not in page
    conn = db(lapp)
    conn.execute("UPDATE a3_portal_session SET notice='Старо съобщение'")
    conn.commit(); conn.close()
    assert "flash error" in c.get("/naem/").get_data(as_text=True)


def test_unconfigured_portal_brand_is_staff_management(lapp):
    ns = seed(lapp)
    c = portal(lapp, ns.ta)
    page = c.get("/naem/").get_data(as_text=True)
    assert "staff management" in page.lower() and ">SM</span>" in page and "docautomate" not in page.lower()


def test_pending_hold_blocks_but_does_not_replace_working_status():
    args = dict(today=TODAY, gender="M", stage="Работещ", docs_ready_stages=("Работещ",),
                pending_hold_until=TODAY + timedelta(days=2))
    working = lease_status.derive(**args, assignments=[(TODAY - timedelta(days=10), TODAY + timedelta(days=20))])
    assert working.key == "working" and working.label.startswith("На работа") and not working.reservable
    held = lease_status.derive(**args, assignments=[])
    assert held.key == "reserved" and not held.reservable


def office_client(app):
    make_user(app, "office", "Служител Тестов", is_super=False)
    c = app.test_client()
    assert c.post("/login", data={"username": "office", "password": "parola-123"}).status_code == 302
    return c


def test_open_hours_are_office_work_but_locked_hours_are_administrator_only(lapp, staff):
    ns = seed(lapp)
    aid = assign(lapp, ns.ramesh, ns.a, TODAY - timedelta(days=3), TODAY + timedelta(days=10), ns.eor)
    office = office_client(lapp)
    assert office.get(f"/leasing/hours/{aid}").status_code == 200
    assert office.post("/leasing/hours/import", data={"client": str(ns.a), "m": ym(TODAY)}).status_code == 302
    assert office.post(f"/leasing/hours/{aid}", data=grid_form(office, TODAY, regular="8")).status_code == 302
    conn = db(lapp)
    assert conn.execute("SELECT hours FROM a3_hours WHERE assignment_id=? AND day=?",
                        (aid, TODAY.isoformat())).fetchone()[0] == "8"
    pid = conn.execute("INSERT INTO a3_hours_period (employer_id, kind, start, status) VALUES (?,?,?,'confirmed')",
                       (ns.a, "month", TODAY.replace(day=1).isoformat())).lastrowid
    conn.commit(); conn.close()
    refused = office.post(f"/leasing/hours/{aid}", data={**grid_form(office, TODAY, regular="6"), "reason": "грешка"})
    assert refused.status_code == 200 and "само от администратор" in refused.get_data(as_text=True)
    conn = db(lapp)
    assert conn.execute("SELECT hours FROM a3_hours WHERE assignment_id=? AND day=?",
                        (aid, TODAY.isoformat())).fetchone()[0] == "8"
    conn.close()
    assert staff.post(f"/leasing/hours/{aid}", data={**grid_form(staff, TODAY, regular="6"),
                                                   "reason": "грешка"}).status_code == 302
    conn = db(lapp)
    assert conn.execute("SELECT hours FROM a3_hours WHERE assignment_id=? AND day=?",
                        (aid, TODAY.isoformat())).fetchone()[0] == "6"
    conn.close()
    assert office.post(f"/leasing/hours/periods/{pid}/reopen", data={"reason": "грешка"}).status_code == 403


def make_invoice(conn, employer, gross="100.00"):
    return conn.execute("INSERT INTO a3_invoice (employer_id, period, status, number, net, vat, gross)"
                        " VALUES (?,?, 'issued', '0000009001', '83.33', '16.67', ?)",
                        (employer, TODAY.strftime("%Y-%m"), gross)).lastrowid


def test_payment_above_the_remaining_amount_is_refused(lapp):
    ns = seed(lapp)
    conn = db(lapp)
    iid = make_invoice(conn, ns.a)
    conn.commit()
    with lapp.test_request_context():
        assert lease_pay.add_payment(conn, iid, TODAY, "100", "") == ""
        before = conn.execute("SELECT COUNT(*) FROM a3_payment WHERE invoice_id=?", (iid,)).fetchone()[0]
        err = lease_pay.add_payment(conn, iid, TODAY, "0.01", "")
        after = conn.execute("SELECT COUNT(*) FROM a3_payment WHERE invoice_id=?", (iid,)).fetchone()[0]
    conn.close()
    assert err and "остават" in err and before == after == 1


def test_incomplete_or_bad_working_time_is_refused_in_the_portal(lapp):
    ns = seed(lapp)
    c = portal(lapp, ns.ta)
    conn = db(lapp)
    before = conn.execute("SELECT COUNT(*) FROM a3_reservation").fetchone()[0]
    conn.close()
    r = c.post("/naem/rezervacia", data={"csrf": c.csrf, "worker": str(ns.ramesh),
                                         "start": (TODAY + timedelta(days=7)).isoformat(), "duration": "months:3",
                                         "work_from": "07:00", "work_to": ""}, follow_redirects=True)
    conn = db(lapp)
    after = conn.execute("SELECT COUNT(*) FROM a3_reservation").fetchone()[0]
    conn.close()
    assert after == before and "flash error" in r.get_data(as_text=True)


def test_nonpositive_rates_and_bad_times_are_refused_on_office_write_paths(lapp, staff):
    ns = seed(lapp)
    aid = assign(lapp, ns.ramesh, ns.a, TODAY, TODAY + timedelta(days=30), ns.eor)
    conn = db(lapp)
    with lapp.test_request_context():
        assert lease_ops.update_terms(conn, aid, {"pay_rate": "0", "bill_rate": "10", "work_from": "08:00",
                                                  "work_to": "16:00", "site": "x"}, TODAY)
        assert lease_ops.update_terms(conn, aid, {"pay_rate": "3", "bill_rate": "10", "work_from": "08:00",
                                                  "work_to": "8x", "site": "x"}, TODAY)
        assert lease_ops.update_terms(conn, aid, {"pay_rate": "3", "bill_rate": "10", "work_from": "08:00",
                                                  "work_to": "", "site": "x"}, TODAY)
    row = conn.execute("SELECT pay_rate, work_to FROM a3_assignment WHERE assignment_id=?", (aid,)).fetchone()
    conn.close()
    assert row["pay_rate"] == "3.21" and row["work_to"] == "16:00"


def test_bulgarian_count_forms_for_one_day_and_one_hour(lapp):
    assert lease_ops.count_phrase(1, "ден", "дни") == "1 ден"
    assert lease_ops.count_phrase(2, "ден", "дни") == "2 дни"
    assert lease_ops.count_phrase(1, "отработен час", "отработени часа") == "1 отработен час"
    assert lease_ops.count_phrase(24, "отработен час", "отработени часа") == "24 отработени часа"
    assert lease_ops.saved_days_text(1) == "Записан е 1 ден."
    assert lease_ops.saved_days_text(2) == "Записани са 2 дни."
    assert lease_ops.saved_days_text(1, imported=True) == "Внесен е от Excel: 1 ден с промени."
    with lapp.test_request_context():
        from flask import render_template_string
        assert render_template_string("{{ 1|count_word('ден','дни') }}") == "ден"
    at_us = (ROOT / "docautomate/templates/lease_portal_at_us.html").read_text(encoding="utf-8")
    worker = (ROOT / "docautomate/templates/lease_portal_worker.html").read_text(encoding="utf-8")
    assignments = (ROOT / "docautomate/templates/lease_assignments.html").read_text(encoding="utf-8")
    assert "days_left|count_word('ден','дни')" in at_us
    assert "hours|count_word('отработен час','отработени часа')" in worker
    assert "days_left|count_word('ден','дни')" in assignments


def test_at_us_counter_and_total_hour_count_forms(lapp):
    ns = seed(lapp)
    c = portal(lapp, ns.ta)

    def page():
        return c.get("/naem/pri-nas").get_data(as_text=True)

    def counter_is(n, html):
        assert f">{n}</strong><span>приключващи до 30 дни</span>" in html
        assert "приключва до 30 дни" not in html

    counter_is(0, page())
    assign(lapp, ns.ramesh, ns.a, TODAY - timedelta(days=1), TODAY + timedelta(days=5), ns.eor)
    counter_is(1, page())
    assign(lapp, ns.sunita, ns.a, TODAY - timedelta(days=1), TODAY + timedelta(days=10), ns.eor)
    counter_is(2, page())

    conn = db(lapp)
    for days, counted in ((0, "0 дни"), (1, "1 ден"), (2, "2 дни")):
        conn.execute("INSERT INTO a3_setting (key, value) VALUES ('notice_days', ?)"
                     " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(days),))
        conn.commit()
        assert f"приключващи до {counted}" in page()

    finished = []
    for worker, hours in ((ns.ramesh, "1"), (ns.sunita, "2"), (ns.anil, "7.5")):
        aid = assign(lapp, worker, ns.a, TODAY - timedelta(days=20), TODAY - timedelta(days=1), ns.eor)
        finished.append((aid, hours))
    for aid, hours in finished:
        conn.execute("INSERT INTO a3_hours (assignment_id, day, hour_type, hours, source, entered_by)"
                     " VALUES (?,?,?,?,?,?)",
                     (aid, (TODAY - timedelta(days=2)).isoformat(), "regular", hours, "admin", "тест"))
    conn.commit(); conn.close()
    html = page()
    assert "1 отработен час" in html
    assert "2 отработени часа" in html
    assert "7,5 отработени часа" in html


def test_successful_extension_notice_is_success(lapp):
    ns = seed(lapp)
    aid = assign(lapp, ns.ramesh, ns.a, TODAY - timedelta(days=2), TODAY + timedelta(days=10), ns.eor)
    c = portal(lapp, ns.ta)
    r = c.post(f"/naem/naznachenie/{aid}/udalzhi", data={"csrf": c.csrf,
                                                        "new_end": (TODAY + timedelta(days=40)).isoformat(),
                                                        "note": ""}, follow_redirects=True)
    page = r.get_data(as_text=True)
    assert "flash ok" in page and "flash error" not in page
