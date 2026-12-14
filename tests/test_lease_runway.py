"""Leasing portal, „Работници“ view „Карти“: the runway (lease-runway.css/js on top of server-rendered cards).

What is pinned here: the server still filters and renders every card (the script only adds motion, instant
filtering, the team tray and the dossier); the page's JSON carries an allow-list of card fields and never the
assignment id or the rater; the time-scale stops count with the same rule as the `by` filter; the new files are
served only through the portal's static allow-list; the table view and preview mode keep their own rules.
All data is invented."""
import json
import re
from datetime import date, timedelta

from test_lease_portal import SECRETS, db, lapp, portal, seed, staff  # noqa: F401 (fixtures)


# a <script> element that runs code: no src and not a data block. The portal's CSP (script-src 'self') would block
# it, so the page must have none, whatever attributes it carries (S10-04).
INLINE_SCRIPT = re.compile(r"<script\b(?![^>]*\bsrc=)(?![^>]*\btype=[\"']application/json[\"'])[^>]*>", re.I)


def inline_scripts(html: str) -> list:
    return INLINE_SCRIPT.findall(html)


def runway_data(html: str) -> dict:
    return json.loads(re.search(r'<script id="lp-rw-data" type="application/json">(.*?)</script>', html, re.S).group(1))


def test_cards_view_is_the_runway_with_its_own_files_and_no_inline_script(lapp, staff):
    ns = seed(lapp)
    c = portal(lapp, ns.ta)
    page = c.get("/naem/").get_data(as_text=True)
    assert "data-rw-track" in page and page.count('data-rw-cell') == 4
    assert "lease-runway.css" in page and "lease-runway.js" in page
    assert inline_scripts(page) == []                                   # CSP: script-src 'self'
    for bad in ('<script>x()</script>', '<script type="text/javascript">x()</script>', '<SCRIPT nonce="n">x()</SCRIPT>',
                '<script type="module">x()</script>'):
        assert inline_scripts(bad), bad                                 # the check itself catches every form
    assert inline_scripts('<script src="/naem/static/help.js"></script><script id="d" type="application/json">{}</script>') == []
    for name in ("lease-runway.css", "lease-runway.js"):
        r = c.get(f"/naem/static/{name}")
        assert r.status_code == 200 and len(r.data) > 1000
    assert c.get("/naem/static/lease-runway.map").status_code == 404    # still an allow-list
    table = c.get("/naem/?view=b").get_data(as_text=True)
    assert "lease-runway" not in table and "data-rw-track" not in table and table.count('name="worker"') == 4


def test_runway_json_is_an_allow_list_without_assignment_or_rater(lapp, staff):
    ns = seed(lapp)
    conn = db(lapp)
    a = conn.execute("INSERT INTO a2_assignment (candidate_id, employer_id, start_date, end_date) VALUES (?,?,?,?)",
                     (ns.sunita, ns.b, "2026-01-05", "2026-04-30")).lastrowid
    conn.execute("INSERT INTO a3_assignment (assignment_id, contract_id) VALUES (?,?)", (a, ns.cb))
    conn.commit()
    conn.close()
    c = portal(lapp, ns.ta)
    html = c.get("/naem/").get_data(as_text=True)
    data = runway_data(html)
    assert any(card["previous"] for card in data["cards"])             # the history is there, only trimmed
    allowed = {"id", "name", "initials", "born", "profession", "country", "status_key", "status_label", "reservable",
               "preliminary", "free_from", "soon", "rating", "employers_rated", "docs_valid_to", "experience",
               "languages", "in_bg_since", "arrival", "reserve_label", "avail", "photo", "url", "previous", "can_start",
               "first_in_bg", "busy"}                      # busy: booking dates only (battery 3 LEASING-2)
    assert data["cards"] and all(set(card) == allowed for card in data["cards"])
    for card in data["cards"]:
        for h in card["previous"]:                                      # the agreed six, as a literal (S9-06)
            assert set(h) == {"who", "position", "period", "stars", "comment", "hours"}
    blob = json.dumps(data, ensure_ascii=False)
    assert "assignment_id" not in blob and "rater" not in blob

    def numbers(x):                                                     # every number anywhere in the JSON
        if isinstance(x, dict):
            return [n for v in x.values() for n in numbers(v)]
        if isinstance(x, list):
            return [n for v in x for n in numbers(v)]
        return [x] if isinstance(x, int) and not isinstance(x, bool) else []
    card_ids = {card["id"] for card in data["cards"]}
    assert a not in set(numbers(data)) - card_ids - {data["total"], data["hold_days"]}
    for secret in SECRETS.values():
        assert secret not in html
    assert data["partial"] is False and data["total"] == 4 and data["hold_days"] == 2


def test_stops_count_with_the_by_rule_and_mark_the_active_one(lapp, staff):
    ns = seed(lapp)
    c = portal(lapp, ns.ta)
    html = c.get("/naem/").get_data(as_text=True)
    stops = re.findall(r'data-rw-stop="(\w+)" data-by="([\d-]*)" aria-current="(\w+)".*?data-rw-stop-count>(\d+)<', html, re.S)
    assert [s[0] for s in stops] == ["now", "week", "month", "later"]
    assert stops[-1][1] == "" and stops[-1][2] == "true"               # no `by`: „По-късно“ = everyone
    for key, by, _current, count in stops:
        shown = c.get(f"/naem/?by={by}" if by else "/naem/").get_data(as_text=True).count('data-rw-cell')
        assert int(count) == shown, key                               # the number a click on the stop shows
    today = date.today().isoformat()
    page = c.get(f"/naem/?by={today}").get_data(as_text=True)
    assert re.search(r'data-rw-stop="now" data-by="[\d-]+" aria-current="true"', page)
    assert runway_data(page)["partial"] is True                        # filtered: the script submits, not widens


def test_runway_keeps_the_reserve_texts_and_one_reservation_form(lapp, staff):
    ns = seed(lapp)
    conn = db(lapp)
    end = date.today() + timedelta(days=12)
    conn.execute("INSERT INTO a2_assignment (candidate_id, employer_id, start_date, end_date) VALUES (?,?,?,?)",
                 (ns.sunita, ns.b, "2026-01-05", end.isoformat()))
    conn.commit()
    conn.close()
    c = portal(lapp, ns.ta)
    page = c.get("/naem/").get_data(as_text=True)
    assert f"Резервирай от {end + timedelta(days=1):%d.%m}" in page
    assert "Предварителна резервация" in page
    assert page.count('action="/naem/rezervacia"') == 1 and 'name="back"' in page and 'name="csrf"' in page
    assert page.count('id="r-start"') == 1                              # the fields are included once


def test_preview_runway_has_no_reservation_team_or_form(lapp, staff):
    from test_lease_preview import prospect
    seed(lapp)
    p = prospect(lapp, staff)
    pv = portal(lapp, p.token)
    page = pv.get("/naem/").get_data(as_text=True)
    assert "data-rw-track" in page
    assert "data-rw-team" not in page and "data-rw-form" not in page and "data-rw-tray" not in page
    assert "data-rw-reserve" not in page and 'action="/naem/rezervacia"' not in page
    assert runway_data(page)["preview"] is True


def test_reservation_from_the_runway_form_reserves_the_whole_team(lapp, staff):
    """The panel posts one `worker` per team member to the same /rezervacia as the table: both get held."""
    ns = seed(lapp)
    c = portal(lapp, ns.ta)
    page = c.get("/naem/").get_data(as_text=True)
    back = re.search(r'data-rw-form.*?name="back" value="([^"]+)"', page, re.S).group(1)
    start = (date.today() + timedelta(days=7)).isoformat()
    r = c.post("/naem/rezervacia", data={"csrf": c.csrf, "back": back, "worker": [str(ns.anil), str(ns.ramesh)],
                                          "start": start, "duration": "months:3", "work_from": "07:00",
                                          "work_to": "15:00"})
    assert r.status_code == 302
    conn = db(lapp)
    held = {row[0] for row in conn.execute("SELECT candidate_id FROM a3_reservation")}
    conn.close()
    assert {ns.anil, ns.ramesh} <= held


def test_a_worker_still_preparing_documents_counts_only_from_the_arrival_date(lapp, staff):
    """„Кога ви трябва работник?“ and the date filter mean „can start work by“: a worker whose documents are in
    preparation can be reserved today (preliminary) but starts on arrival; without an arrival date, only „По-късно“."""
    ns = seed(lapp)
    c = portal(lapp, ns.ta)
    today = date.today()
    arrival = today + timedelta(days=40)                                 # Mohammed: preparing, arrives in 40 days
    for by, shown in [(today, False), (today + timedelta(days=39), False), (arrival, True)]:
        page = c.get(f"/naem/?by={by.isoformat()}").get_data(as_text=True)
        assert ("Mohammed Islam" in page) is shown, by
    page = c.get("/naem/").get_data(as_text=True)
    counts = dict(re.findall(r'data-rw-stop="(\w+)".*?data-rw-stop-count>(\d+)<', page, re.S))
    for key, by in [("now", today), ("week", today + timedelta(days=7))]:
        cells = c.get(f"/naem/?by={by.isoformat()}").get_data(as_text=True).count('data-rw-cell')
        assert int(counts[key]) == cells
    mo = next(x for x in runway_data(page)["cards"] if x["id"] == ns.mohammed)
    assert mo["can_start"] == arrival.isoformat()                        # what the page script compares
    conn = db(lapp)
    conn.execute("UPDATE candidate SET arrival_date=NULL WHERE id=?", (ns.mohammed,))
    conn.commit()
    conn.close()
    assert "Mohammed Islam" not in c.get("/naem/?by=2099-12-31").get_data(as_text=True)
    page = c.get("/naem/").get_data(as_text=True)
    assert "Mohammed Islam" in page                                     # still listed under „По-късно“
    assert next(x for x in runway_data(page)["cards"] if x["id"] == ns.mohammed)["can_start"] == ""
