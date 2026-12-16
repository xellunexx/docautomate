"""Changing a deduction or a company cost after it was entered (operator, 2026-12-05: „maybe be able to edit the
inputs?“ on /leasing/deductions; item 3 of that list, design approved as proposed).

- A monthly deduction with months already passed changes from a chosen month (this month by default, never earlier):
  the old row ends the month before, a new row starts; the past months keep their amounts.
- A monthly deduction none of whose months has passed, a one-off deduction and a company cost change in place.
- „Изтрий“ only while none of the row's months has passed. Every change is in the change history."""
import re
from datetime import date
from decimal import Decimal as D

from docautomate import lease_ops, lease_pay
from test_lease_portal import db, lapp, seed, staff  # noqa: F401  (fixtures)

C = date.today().strftime("%Y-%m")


def m(n: int) -> str:
    return lease_ops.shift_month(C, n)


def add_deduction(app, cid, amount="100", mode="monthly", frm=None, to=None, kind="accommodation", label=""):
    conn = db(app)
    did = conn.execute("INSERT INTO a3_deduction (candidate_id, kind, label, amount, mode, from_month, to_month,"
                       " created_by) VALUES (?,?,?,?,?,?,?, 'тест')",
                       (cid, kind, label, amount, mode, frm or C, to)).lastrowid
    conn.commit()
    conn.close()
    return did


def add_cost(app, cid, amount="30", month=None, kind="transport", note=""):
    conn = db(app)
    xid = conn.execute("INSERT INTO a3_cost (candidate_id, month, kind, amount, note, created_by) VALUES (?,?,?,?,?,"
                       " 'тест')", (cid, month or C, kind, amount, note)).lastrowid
    conn.commit()
    conn.close()
    return xid


def rows(app, sql, *args):
    conn = db(app)
    out = [dict(r) for r in conn.execute(sql, args)]
    conn.close()
    return out


def amounts(app, ym, cid):
    conn = db(app)
    out = [D(d.amount) for d in lease_pay.deductions_for(conn, ym).get(cid, [])]
    conn.close()
    return out


def journal(app, entity, eid):
    return [(r["action"], r["field"], r["old_value"], r["new_value"])
            for r in rows(app, "SELECT * FROM audit_log WHERE entity=? AND entity_id=? ORDER BY id", entity, eid)]


def test_a_monthly_deduction_with_passed_months_changes_from_the_chosen_month(lapp, staff):
    ns = seed(lapp)
    did = add_deduction(lapp, ns.anil, "100", frm=m(-2))
    url = f"/leasing/deductions/deduction/{did}"
    html = staff.get(url).get_data(as_text=True)
    assert re.search(r'<input[^>]*name="effective"[^>]*value="' + C + '"', html)
    assert 'name="from_month"' not in html                                       # the start is history now
    bad = staff.post(url, data={"kind": "accommodation", "label": "", "amount": "120", "to_month": "", "effective": m(-1)})
    assert bad.status_code == 200 and "не по-рано от текущия месец" in bad.get_data(as_text=True)
    assert len(rows(lapp, "SELECT * FROM a3_deduction")) == 1
    r = staff.post(url, data={"kind": "accommodation", "label": "Квартира 2", "amount": "120", "to_month": "",
                              "effective": C})
    assert r.status_code == 302
    old, new = rows(lapp, "SELECT * FROM a3_deduction ORDER BY id")
    assert (old["amount"], old["from_month"], old["to_month"]) == ("100", m(-2), m(-1))
    assert (D(new["amount"]), new["mode"], new["from_month"], new["to_month"], new["label"]) == \
        (D("120"), "monthly", C, None, "Квартира 2")
    assert amounts(lapp, m(-2), ns.anil) == [D(100)] and amounts(lapp, m(-1), ns.anil) == [D(100)]   # the past stays
    assert amounts(lapp, C, ns.anil) == [D(120)] and amounts(lapp, m(3), ns.anil) == [D(120)]
    assert ("update", "до месец", "", m(-1)) in journal(lapp, "a3_deduction", did)
    assert journal(lapp, "a3_deduction", new["id"])[0][0] == "create"


def test_a_later_month_can_be_chosen_and_the_old_amount_runs_until_then(lapp, staff):
    ns = seed(lapp)
    did = add_deduction(lapp, ns.anil, "100", frm=m(-1))
    staff.post(f"/leasing/deductions/deduction/{did}",
               data={"kind": "accommodation", "label": "", "amount": "90", "to_month": m(5), "effective": m(2)})
    assert amounts(lapp, m(1), ns.anil) == [D(100)] and amounts(lapp, m(2), ns.anil) == [D(90)]
    assert amounts(lapp, m(5), ns.anil) == [D(90)] and amounts(lapp, m(6), ns.anil) == []


def test_only_the_end_month_changes_in_place_when_the_amount_stays(lapp, staff):
    ns = seed(lapp)
    did = add_deduction(lapp, ns.anil, "100", frm=m(-2))
    url = f"/leasing/deductions/deduction/{did}"
    r = staff.post(url, data={"kind": "accommodation", "label": "", "amount": "100", "to_month": m(2), "effective": C})
    assert r.status_code == 302
    (only,) = rows(lapp, "SELECT * FROM a3_deduction")
    assert only["to_month"] == m(2)
    bad = staff.post(url, data={"kind": "accommodation", "label": "", "amount": "100", "to_month": m(-2), "effective": C})
    assert bad.status_code == 200 and "минали месеци" in bad.get_data(as_text=True)
    assert rows(lapp, "SELECT to_month FROM a3_deduction")[0]["to_month"] == m(2)


def test_a_deduction_that_has_not_started_changes_in_place(lapp, staff):
    ns = seed(lapp)
    for start in (C, m(1)):
        did = add_deduction(lapp, ns.anil, "100", frm=start)
        url = f"/leasing/deductions/deduction/{did}"
        assert 'name="effective"' not in staff.get(url).get_data(as_text=True)
        r = staff.post(url, data={"kind": "transport", "label": "автобус", "amount": "80", "from_month": start,
                                  "to_month": m(3)})
        assert r.status_code == 302
        row = rows(lapp, "SELECT * FROM a3_deduction WHERE id=?", did)[0]
        assert (row["kind"], row["label"], D(row["amount"]), row["from_month"], row["to_month"]) == \
            ("transport", "автобус", D(80), start, m(3))
        fields = {f for _a, f, _o, _n in journal(lapp, "a3_deduction", did)}
        assert {"вид", "описание", "сума", "до месец"} <= fields
    assert len(rows(lapp, "SELECT * FROM a3_deduction")) == 2


def test_a_one_off_deduction_and_a_company_cost_change_in_place(lapp, staff):
    ns = seed(lapp)
    did = add_deduction(lapp, ns.anil, "50", mode="once", frm=m(-1), kind="advance")
    assert staff.post(f"/leasing/deductions/deduction/{did}",
                      data={"kind": "advance", "label": "", "amount": "60", "month": m(-1)}).status_code == 302
    assert D(rows(lapp, "SELECT amount FROM a3_deduction WHERE id=?", did)[0]["amount"]) == D(60)
    assert ("update", "сума", "50", "60") in journal(lapp, "a3_deduction", did)
    xid = add_cost(lapp, ns.anil, "30", month=m(-1))
    assert staff.post(f"/leasing/deductions/cost/{xid}",
                      data={"kind": "transport", "amount": "35", "month": m(-1), "note": "карта"}).status_code == 302
    row = rows(lapp, "SELECT * FROM a3_cost WHERE id=?", xid)[0]
    assert (D(row["amount"]), row["note"]) == (D(35), "карта")
    assert ("update", "сума", "30", "35") in journal(lapp, "a3_cost", xid)
    bad = staff.post(f"/leasing/deductions/cost/{xid}", data={"kind": "transport", "amount": "-1", "month": m(-1)})
    assert bad.status_code == 200 and "положително число" in bad.get_data(as_text=True)


def test_delete_only_while_none_of_its_months_has_passed(lapp, staff):
    ns = seed(lapp)
    fresh = add_deduction(lapp, ns.anil, "100", frm=C)
    started = add_deduction(lapp, ns.anil, "100", frm=m(-1))
    once_past = add_deduction(lapp, ns.anil, "50", mode="once", frm=m(-1))
    cost_now, cost_past = add_cost(lapp, ns.anil, month=C), add_cost(lapp, ns.anil, month=m(-1))
    cases = (("deduction", fresh, True), ("deduction", started, False), ("deduction", once_past, False),
             ("cost", cost_now, True), ("cost", cost_past, False))
    for what, rid, allowed in cases:
        html = staff.get(f"/leasing/deductions/{what}/{rid}").get_data(as_text=True)
        assert ('data-help="de-delete"' in html) == allowed, (what, rid)
        r = staff.post(f"/leasing/deductions/{what}/{rid}/delete")
        table = "a3_deduction" if what == "deduction" else "a3_cost"
        left = rows(lapp, f"SELECT id FROM {table} WHERE id=?", rid)
        assert (not left) == allowed, (what, rid, r.status_code)
        if allowed:
            assert journal(lapp, table, rid)[-1][0] == "delete"


def test_a_deduction_whose_months_all_passed_is_not_changed(lapp, staff):
    ns = seed(lapp)
    did = add_deduction(lapp, ns.anil, "100", frm=m(-3), to=m(-1))
    url = f"/leasing/deductions/deduction/{did}"
    html = staff.get(url).get_data(as_text=True)
    assert "всички месеци" in html.lower() and 'name="amount"' not in html
    staff.post(url, data={"kind": "accommodation", "label": "", "amount": "1", "to_month": "", "effective": C})
    row = rows(lapp, "SELECT * FROM a3_deduction")
    assert len(row) == 1 and row[0]["amount"] == "100"


def test_the_lists_link_every_row_to_its_change_page(lapp, staff):
    ns = seed(lapp)
    did, xid = add_deduction(lapp, ns.anil), add_cost(lapp, ns.anil)
    html = staff.get("/leasing/deductions").get_data(as_text=True)
    assert re.search(r'<a class="btn small" href="/leasing/deductions/deduction/' + str(did) + '"[^>]*data-help="dd-edit"', html)
    assert re.search(r'<a class="btn small" href="/leasing/deductions/cost/' + str(xid) + '"[^>]*data-help="cs-edit"', html)
    assert staff.get("/leasing/deductions/other/1").status_code == 404
    assert staff.get(f"/leasing/deductions/deduction/{did + 100}").status_code == 404
