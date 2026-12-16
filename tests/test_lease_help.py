"""Leasing D7: every leasing page (staff and portal) carries its help, and every button, field and checkbox on it
has a help entry and a hover text — the same rules tests/test_help.py applies to the rest of the program."""
import re
from datetime import date, timedelta

from docautomate import help as H
from test_help import INPUT_TYPES_WITH_TITLE, LAYOUT_KEYS, NEEDS_TITLE, Controls, _in_help_json
from test_lease_portal import db, lapp, portal, reserve, seed, staff  # noqa: F401  (fixtures)


def lease_pages(app, staff_client):  # noqa: F811
    ns = seed(app)
    a = portal(app, ns.ta)
    reserve(a, ns.ramesh)
    conn = db(app)
    rid = conn.execute("SELECT id FROM a3_reservation").fetchone()[0]
    conn.close()
    # Stage 2: one live and one finished assignment, an extension request, a dispute, hours, a rating
    from test_lease_ops import assign
    live = assign(app, ns.sunita, ns.a, date.today() - timedelta(days=5), date.today() + timedelta(days=10), ns.eor)
    assign(app, ns.mohammed, ns.a, date.today() - timedelta(days=3), date.today() + timedelta(days=40), ns.eor)  # „Удължи“ form
    first = date.today().replace(day=1) - timedelta(days=1)
    first, last = first.replace(day=1), first
    done = assign(app, ns.anil, ns.a, first, last, ns.eor)
    staff_client.post(f"/leasing/hours/{done}", data={"m": first.strftime("%Y-%m"), f"h-{first.isoformat()}-regular": "8"})
    a.post(f"/naem/naznachenie/{live}/udalzhi", data={"csrf": a.csrf, "new_end": (date.today() + timedelta(days=90)).isoformat()})
    a.post(f"/naem/naznachenie/{done}/otsenka", data={"csrf": a.csrf, "stars": "4", "comment": "добре"})
    a.post("/naem/chasove/nesaotvetstvie", data={"csrf": a.csrf, "kind": "month", "start": first.isoformat(), "note": "проверете"})
    ym = first.strftime("%Y-%m")
    created = staff_client.post(f"/leasing/contracts/{ns.ca}/link").get_data(as_text=True)
    from test_lease_contract_file import PDF1, PDF2, upload        # the contract page with a file and an older one
    upload(staff_client, ns.ca, PDF1, "първи.pdf")
    upload(staff_client, ns.ca, PDF2, "втори.pdf")
    out = [("lease_link_created", f"/leasing/contracts/{ns.ca}/link", created)]
    for pid, url in [("lease_home", "/leasing"), ("lease_clients", "/leasing/clients"),
                     ("lease_client", f"/leasing/clients/{ns.a}"), ("lease_contract", f"/leasing/contracts/{ns.ca}"),
                     ("lease_contract", f"/leasing/contracts/new?employer={ns.b}"),
                     ("lease_link", f"/leasing/links/{ns.la}"), ("lease_workers", "/leasing/workers"),
                     ("lease_worker", f"/leasing/workers/{ns.ramesh}"), ("lease_reservations", "/leasing/reservations"),
                     ("lease_reservation", f"/leasing/reservations/{rid}"), ("lease_settings", "/leasing/settings"),
                     ("lease_assignments", "/leasing/assignments"),
                     ("lease_assignments", f"/leasing/assignments?view=calendar&by=worker&m={ym}"),
                     ("lease_assignment", f"/leasing/assignments/{live}"), ("lease_assignment", f"/leasing/assignments/{done}"),
                     ("lease_hours", f"/leasing/hours?client={ns.a}&m={ym}"), ("lease_hours_grid", f"/leasing/hours/{done}?m={ym}"),
                     ("lease_ratings", "/leasing/ratings")]:
        r = staff_client.get(url)
        assert r.status_code == 200, url
        out.append((pid, url, r.get_data(as_text=True)))
    # Stage 3: the payroll first without the rates (its „Настройки“ link), then with them; a deduction and a cost;
    # a pro forma, and (made directly) an approved and an issued invoice, so each invoice form is on a page
    out.append(("lease_payroll", "/leasing/payroll (no rates)",
                staff_client.get(f"/leasing/payroll?m={ym}").get_data(as_text=True)))
    from test_lease_pay import rates
    rates(app)
    staff_client.post("/leasing/deductions", data={"what": "deduction", "worker": str(ns.anil), "kind": "accommodation",
                                                   "amount": "50", "mode": "monthly", "from_month": ym, "to_month": ""})
    staff_client.post("/leasing/deductions", data={"what": "cost", "worker": str(ns.anil), "kind": "transport",
                                                   "amount": "20", "month": ym, "note": ""})
    # before the pro forma: last month waits in „Чакат проформа“; the current month (workers, no hours) is refused
    # with the link to the hours
    out.append(("lease_invoices", "/leasing/invoices (a month waiting)", staff_client.get("/leasing/invoices").get_data(as_text=True)))
    refused = staff_client.post("/leasing/invoices/new", data={"client": str(ns.a), "m": date.today().strftime("%Y-%m")})
    assert refused.status_code == 200 and 'data-help="in-hours"' in refused.get_data(as_text=True)
    out.append(("lease_invoices", "/leasing/invoices/new (refused)", refused.get_data(as_text=True)))
    staff_client.post("/leasing/invoices/new", data={"client": str(ns.a), "m": ym})
    conn = db(app)
    pro = conn.execute("SELECT id FROM a3_invoice").fetchone()[0]
    prev = (first - timedelta(days=1)).strftime("%Y-%m")
    past_d = conn.execute("SELECT min(id) FROM a3_deduction").fetchone()[0]       # from last month: changes from a month
    cost_x = conn.execute("SELECT min(id) FROM a3_cost").fetchone()[0]
    fresh_d = conn.execute("INSERT INTO a3_deduction (candidate_id, kind, amount, mode, from_month) VALUES"
                           " (?, 'transport', '10', 'monthly', ?)", (ns.anil, date.today().strftime("%Y-%m"))).lastrowid
    once_d = conn.execute("INSERT INTO a3_deduction (candidate_id, kind, amount, mode, from_month) VALUES"
                          " (?, 'advance', '50', 'once', ?)", (ns.anil, ym)).lastrowid
    appr = conn.execute("INSERT INTO a3_invoice (employer_id, period, status, vat_rate) VALUES (?,?,'approved','0.2')",
                        (ns.a, prev)).lastrowid
    paid_pro = conn.execute("INSERT INTO a3_invoice (employer_id, period, status, vat_rate, gross) VALUES"
                            " (?,?,'approved','0.2','100.00')", (ns.b, prev)).lastrowid    # paid before the invoice
    conn.execute("INSERT INTO a3_payment (invoice_id, paid_on, amount) VALUES (?,?,'100.00')",
                 (paid_pro, date.today().isoformat()))
    iss = conn.execute("INSERT INTO a3_invoice (employer_id, period, status, vat_rate, gross, number, issue_date, due_date)"
                       " VALUES (?,?,'issued','0.2','120.00','0000000001',?,?)",
                       (ns.b, ym, last.isoformat(), (last + timedelta(days=15)).isoformat())).lastrowid
    conn.commit()
    conn.close()
    for pid, url in [("lease_payroll", f"/leasing/payroll?m={ym}"), ("lease_deductions", "/leasing/deductions"),
                     ("lease_invoices", "/leasing/invoices"), ("lease_invoice", f"/leasing/invoices/{pro}"),
                     ("lease_invoice", f"/leasing/invoices/{appr}"), ("lease_invoice", f"/leasing/invoices/{iss}"),
                     ("lease_invoice", f"/leasing/invoices/{paid_pro}"), ("lease_home", "/leasing?with=paid-proforma"),
                     ("lease_reports", f"/leasing/reports?from={ym}&to={ym}"), ("lease_client", f"/leasing/clients/{ns.a}"),
                     ("lease_deduction_edit", f"/leasing/deductions/deduction/{past_d}"),
                     ("lease_deduction_edit", f"/leasing/deductions/deduction/{fresh_d}"),
                     ("lease_deduction_edit", f"/leasing/deductions/deduction/{once_d}"),
                     ("lease_deduction_edit", f"/leasing/deductions/cost/{cost_x}")]:
        r = staff_client.get(url)
        assert r.status_code == 200, url
        out.append((pid, url, r.get_data(as_text=True)))
    for pid, url in [("lease_portal_invoices", "/naem/fakturi"),
                     ("lease_portal_workers", "/naem/"), ("lease_portal_workers", "/naem/?view=b"),
                     ("lease_portal_worker", f"/naem/rabotnik/{ns.ramesh}"),
                     ("lease_portal_worker", f"/naem/rabotnik/{ns.mohammed}"),
                     ("lease_portal_reservations", "/naem/rezervacii"), ("lease_portal_at_us", "/naem/pri-nas"),
                     ("lease_portal_hours", f"/naem/chasove?m={ym}"), ("lease_portal_hours_grid", f"/naem/chasove/{done}?m={ym}")]:
        r = a.get(url)
        assert r.status_code == 200, url
        out.append((pid, url, r.get_data(as_text=True)))
    fresh = app.test_client()
    fresh.get(f"/naem/l/{ns.tb}")
    code = fresh.get("/naem/kod").get_data(as_text=True)
    out.append(("lease_portal_code", "/naem/kod", code))
    csrf = re.search(r'name="csrf" value="([^"]+)"', code).group(1)
    fresh.post("/naem/kod/izprati", data={"csrf": csrf})
    out.append(("lease_portal_code", "/naem/kod (code sent)", fresh.get("/naem/kod").get_data(as_text=True)))
    # a prospect: a draft contract with a preview link (docs/leasing.md §10), the staff pages and the preview portal
    from test_lease_preview import prospect
    p = prospect(app, staff_client)
    out.append(("lease_link_created", f"/leasing/contracts/{p.c}/link (preview)", p.html))
    for pid, url in [("lease_contract", f"/leasing/contracts/{p.c}"), ("lease_link", f"/leasing/links/{p.link}"),
                     ("lease_client", f"/leasing/clients/{p.e}")]:
        r = staff_client.get(url)
        assert r.status_code == 200, url
        out.append((pid, url + " (preview)", r.get_data(as_text=True)))
    pv = portal(app, p.token)
    for pid, url, status in [("lease_portal_workers", "/naem/", 200), ("lease_portal_workers", "/naem/?view=b", 200),
                             ("lease_portal_worker", f"/naem/rabotnik/{ns.ramesh}", 200),
                             ("lease_portal_reservations", "/naem/rezervacii", 403)]:
        r = pv.get(url)
        assert r.status_code == status, url
        out.append((pid, url + " (preview)", r.get_data(as_text=True)))
    return out


def test_every_control_on_every_leasing_page_has_help_and_a_hover_text(lapp, staff):  # noqa: F811
    problems = []
    for pid, url, html in lease_pages(lapp, staff):
        data = _in_help_json(html)
        if not (data and data["page"] and data["page"]["id"] == pid):
            problems.append(f"{url}: help page is not {pid}")
        known = {c["key"] for c in H.PAGES[pid]["controls"]} | LAYOUT_KEYS
        p = Controls()
        p.feed(html)
        for it in p.items:
            a, tag = it["a"], it["tag"]
            label = " ".join(it["text"].split())[:40] or a.get("name") or a.get("id") or "?"
            key = a.get("data-help")
            if not key:
                problems.append(f"{url}: <{tag}> «{label}» has no data-help")
                continue
            if key not in known:
                problems.append(f"{url}: data-help={key!r} («{label}») has no text in help page {pid!r}")
            needs = tag in NEEDS_TITLE or tag == "a" or (tag == "input" and a.get("type") in INPUT_TYPES_WITH_TITLE)
            if needs and not (a.get("title") or "").strip():
                problems.append(f"{url}: <{tag}> «{label}» has no hover text (title)")
    assert not problems, "\n".join(problems[:60])


def test_leasing_help_is_only_listed_where_leasing_is_on(lapp, staff, tmp_path, monkeypatch):  # noqa: F811
    from conftest import make_user
    from docautomate.app import create_app
    monkeypatch.setenv("DOCAUTOMATE_LEASING", "0")                       # e.g. the Staff Consulting instance
    off_app = create_app(data_dir=tmp_path / "off", testing=True)
    assert not off_app.config["LEASING"]
    make_user(off_app, "admin", "Админ", is_super=True)
    off = off_app.test_client()
    off.post("/login", data={"username": "admin", "password": "parola-123"})
    on_ids = {p["id"] for p in staff.get("/help/index.json").get_json()}
    off_ids = {p["id"] for p in off.get("/help/index.json").get_json()}
    assert {"lease_home", "lease_portal_workers"} <= on_ids
    assert not {p for p in off_ids if p.startswith("lease_")} and "home" in off_ids
    assert "Преотдаване" not in off.get("/").get_data(as_text=True)       # no menu item where leasing is off
    assert "Преотдаване" in staff.get("/").get_data(as_text=True)
    assert off.get("/leasing").status_code == 404 and off.get("/naem/").status_code == 404
