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
    created = staff_client.post(f"/leasing/contracts/{ns.ca}/link").get_data(as_text=True)
    out = [("lease_link_created", f"/leasing/contracts/{ns.ca}/link", created)]
    for pid, url in [("lease_home", "/leasing"), ("lease_clients", "/leasing/clients"),
                     ("lease_client", f"/leasing/clients/{ns.a}"), ("lease_contract", f"/leasing/contracts/{ns.ca}"),
                     ("lease_contract", f"/leasing/contracts/new?employer={ns.b}"),
                     ("lease_link", f"/leasing/links/{ns.la}"), ("lease_workers", "/leasing/workers"),
                     ("lease_worker", f"/leasing/workers/{ns.ramesh}"), ("lease_reservations", "/leasing/reservations"),
                     ("lease_reservation", f"/leasing/reservations/{rid}"), ("lease_settings", "/leasing/settings")]:
        r = staff_client.get(url)
        assert r.status_code == 200, url
        out.append((pid, url, r.get_data(as_text=True)))
    for pid, url in [("lease_portal_workers", "/naem/"), ("lease_portal_workers", "/naem/?view=b"),
                     ("lease_portal_worker", f"/naem/rabotnik/{ns.ramesh}"),
                     ("lease_portal_worker", f"/naem/rabotnik/{ns.mohammed}"),
                     ("lease_portal_reservations", "/naem/rezervacii")]:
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
