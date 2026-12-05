"""A pro forma refused for a month without hours says why, and the invoices page lists the months waiting for one
(operator, 2026-12-05: Ресторант Бета, November 2026 and December 2028 — „Няма часове за този месец“ every time,
with no hint which months have hours; design approved: „Yes, build it“).

- No leasing worker at the employer in that month → „<работодател> няма работник по преотдаване през <месец>“.
- Workers but no hours entered → names them, says to enter the hours, links the hours page for that month.
- Either way: „Месеци с часове без фактура: …“ for that employer (or „Няма други месеци с часове без фактура“).
- The refusal stays on the invoices page with the chosen employer and month still selected.
- „Чакат проформа“ on the invoices page: each finished month with hours and no pro forma or invoice (a cancelled
  one does not count), with a button that makes the pro forma."""
import re
from datetime import date, timedelta

from docautomate import lease_ops, lease_pay
from test_lease_ops import assign, last_month, ym
from test_lease_pay import month_of_work, put_hours, rates, workdays
from test_lease_portal import db, lapp, seed, staff  # noqa: F401  (fixtures)

TODAY = date.today()


def make(staff, client, m):
    return staff.post("/leasing/invoices/new", data={"client": str(client), "m": m})


def waiting_section(html):
    m = re.search(r"<h2>Чакат проформа</h2>(.*?)</section>", html, re.S)
    assert m, "no „Чакат проформа“ section"
    return m.group(1)


def test_a_refusal_says_the_employer_has_no_worker_that_month(lapp, staff):
    ns = seed(lapp)
    rates(lapp)
    first, _last = last_month()
    m = ym(first)
    # like the demo: Ресторант Бета had a worker earlier in the year (so it is in the list), none in the month asked
    earlier = lease_ops.month_bounds(lease_ops.shift_month(m, -3))
    assign(lapp, ns.sunita, ns.b, earlier[0], earlier[1], ns.eor)
    r = make(staff, ns.b, m)
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    assert f"Ресторант Бета ООД няма работник по преотдаване през {lease_pay.month_label(m)}." in html
    assert "Няма други месеци с часове без фактура." in html
    assert re.search(r'<option value="' + str(ns.b) + r'" selected>', html)       # the choice stays
    assert re.search(r'name="m" type="month" value="' + m + '"', html)
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_invoice").fetchone()[0] == 0
    conn.close()


def test_a_refusal_with_workers_but_no_hours_names_them_and_links_the_hours(lapp, staff):
    ns = seed(lapp)
    rates(lapp)
    first, last = last_month()
    m = ym(first)
    assign(lapp, ns.sunita, ns.b, first, last + timedelta(days=30), ns.eor)
    html = make(staff, ns.b, m).get_data(as_text=True)
    assert (f"Ресторант Бета ООД има работници по преотдаване през {lease_pay.month_label(m)} (Sunita Rai), но за "
            "месеца няма въведени часове") in html
    assert re.search(r'<a href="/leasing/hours\?client=' + str(ns.b) + '&amp;m=' + m + '"[^>]*data-help="in-hours"', html)


def test_the_refusal_lists_the_months_with_hours_and_no_invoice(lapp, staff):
    ns = seed(lapp)
    rates(lapp)
    _aid, first, _last = month_of_work(lapp, ns)                                   # Хотел Алфа, last month
    earlier = lease_ops.shift_month(ym(first), -1)
    html = make(staff, ns.a, earlier).get_data(as_text=True)
    assert f"Хотел Алфа ЕООД няма работник по преотдаване през {lease_pay.month_label(earlier)}." in html
    assert f"Месеци с часове без фактура: {lease_pay.month_label(ym(first))}." in html
    assert make(staff, ns.a, ym(first)).status_code == 302                         # the pro forma for that month
    html = make(staff, ns.a, earlier).get_data(as_text=True)
    assert "Няма други месеци с часове без фактура." in html


def test_the_invoices_page_lists_finished_months_waiting_for_a_pro_forma(lapp, staff):
    ns = seed(lapp)
    rates(lapp)
    _aid, first, _last = month_of_work(lapp, ns)
    now = assign(lapp, ns.anil, ns.b, TODAY.replace(day=1), TODAY + timedelta(days=40), ns.eor)
    put_hours(lapp, now, [TODAY.replace(day=1)])                                    # the current month: not listed
    rows = waiting_section(staff.get("/leasing/invoices").get_data(as_text=True))
    label = lease_pay.month_label(ym(first))
    assert "Хотел Алфа ЕООД" in rows and label in rows and "84" in rows
    assert "Ресторант Бета ООД" not in rows
    form = re.search(r'<form method="post" action="/leasing/invoices/new"[^>]*>(.*?)</form>', rows, re.S).group(1)
    assert f'name="client" value="{ns.a}"' in form and f'name="m" value="{ym(first)}"' in form
    assert re.search(r'<button[^>]*data-help="in-make-row"', form)
    r = staff.post("/leasing/invoices/new", data={"client": str(ns.a), "m": ym(first)})
    assert r.status_code == 302
    rows = waiting_section(staff.get("/leasing/invoices").get_data(as_text=True))
    assert "Хотел Алфа ЕООД" not in rows and "Няма" in rows
    conn = db(lapp)                                                                  # a cancelled invoice: listed again
    conn.execute("UPDATE a3_invoice SET status='cancelled'")
    conn.commit()
    conn.close()
    assert "Хотел Алфа ЕООД" in waiting_section(staff.get("/leasing/invoices").get_data(as_text=True))


def test_hours_outside_a_leasing_assignment_month_are_not_offered(lapp, staff):
    """The list offers only what a pro forma would bill: hours of a leasing assignment that covers the month."""
    ns = seed(lapp)
    rates(lapp)
    first, last = last_month()
    aid = assign(lapp, ns.sunita, ns.b, first, last, ns.eor)
    put_hours(lapp, aid, workdays(first, 2))
    conn = db(lapp)
    conn.execute("UPDATE a3_assignment SET terminated_on=? WHERE assignment_id=?",
                 ((first - timedelta(days=1)).isoformat(), aid))                   # ended before the month began
    conn.commit()
    with lapp.test_request_context():
        assert lease_pay.months_to_invoice(conn, TODAY) == []
    conn.close()
