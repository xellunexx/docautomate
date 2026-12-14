"""Browser-side scripts, run in a DOM (jsdom) under Node. Skipped where Node or jsdom is not installed.
JSDOM_FROM may point at any node_modules folder that has jsdom (e.g. another project's)."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
CANDIDATES = [os.environ.get("JSDOM_FROM", ""), str(HERE.parent / "node_modules"),
              r"C:\lab\oneidiottwoidiots\rel1\erp\frontend\node_modules"]


def _jsdom_root():
    for c in CANDIDATES:
        if c and (Path(c) / "jsdom").is_dir():
            return Path(c)
    return None


needs_node = pytest.mark.skipif(not shutil.which("node") or _jsdom_root() is None, reason="Node or jsdom missing")


def _chromium():
    """A Chromium for the real-engine checks: CHROMIUM_PATH, or one that Playwright installed (any revision)."""
    c = os.environ.get("CHROMIUM_PATH")
    if c and Path(c).is_file():
        return Path(c)
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".cache") / "ms-playwright"
    for pattern in ("chromium_headless_shell-*/chrome-headless-shell-*/chrome-headless-shell.exe",
                    "chromium_headless_shell-*/chrome-linux/headless_shell", "chromium-*/chrome-win/chrome.exe",
                    "chromium-*/chrome-linux/chrome"):
        found = sorted(base.glob(pattern), reverse=True)
        if found:
            return found[0]
    return None


needs_chromium = pytest.mark.skipif(not shutil.which("node") or _jsdom_root() is None
                                    or not (_jsdom_root() / "playwright").is_dir() or _chromium() is None,
                                    reason="Node, Playwright or a Chromium missing")


def run_js(name):
    root = _jsdom_root()
    env = {**os.environ, "JSDOM_FROM": (root / "package.json").as_uri() if (root / "package.json").exists()
           else (root / "x.js").as_uri()}
    r = subprocess.run(["node", str(HERE / "js" / name)], capture_output=True, text=True, env=env, timeout=60,
                       encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


@needs_node
def test_grid_search_finds_what_the_user_sees():
    assert "all passed" in run_js("grid_search.mjs")


@needs_node
def test_help_panel_tour_and_what_is_this():
    assert "all passed" in run_js("help.mjs")


@needs_node
def test_grid_columns_hide_show_and_export(client, app, tmp_path):
    """The real rendered График: × in a header, „Колони“, „Покажи всички“, Addition info and the export links."""
    from pathlib import Path as P
    from docautomate.db import connect
    c = connect(P(app.config["DATABASE"]))
    c.execute("INSERT INTO candidate (name_cyr, name_lat, status) VALUES ('Колона Тест', 'Kolona Test', 'Нов')")
    c.commit()
    page = tmp_path / "grid.html"
    page.write_text(client.get("/schedule?group=none").get_data(as_text=True), encoding="utf-8")
    os.environ["GRID_HTML"] = str(page)
    try:
        assert "all passed" in run_js("grid_columns.mjs")
    finally:
        os.environ.pop("GRID_HTML", None)


@needs_node
def test_inline_status_change_regroups_and_reverts_on_error(client, app, tmp_path):
    """Inline status change in Справки (График) moves the row to its new status group at once and reverts on error."""
    from pathlib import Path as P
    from docautomate.db import connect
    c = connect(P(app.config["DATABASE"]))
    c.execute("INSERT INTO candidate (ref_no, name_cyr, name_lat, status) VALUES"
              " (1, 'Анна Първа', 'Anna First', 'Нов'),"
              " (2, 'Виктор Втори', 'Viktor Second', 'Подаден Миграция'),"
              " (3, 'Борис Третия', 'Boris Third', 'Нов')")
    c.commit()
    page = tmp_path / "grid_grouped.html"
    page.write_text(client.get("/schedule").get_data(as_text=True), encoding="utf-8")
    filtered = tmp_path / "grid_filtered.html"
    filtered.write_text(client.get("/schedule?status=Нов").get_data(as_text=True), encoding="utf-8")
    os.environ["GRID_HTML"] = str(page)
    os.environ["GRID_FILTERED_HTML"] = str(filtered)
    try:
        assert "all passed" in run_js("grid_regroup.mjs")
        assert "all passed" in run_js("grid_col_copy.mjs")
    finally:
        os.environ.pop("GRID_HTML", None)
        os.environ.pop("GRID_FILTERED_HTML", None)


@needs_node
def test_grid_cells_are_text_with_one_shared_editor(client, app, tmp_path):
    """Справки (График) with 40 workers: plain-text cells, ONE editor over the clicked cell (Enter/Tab/blur save
    through POST /schedule/<cid>, Escape cancels), the shared select for Статус / Тип виза / Отговорник, search,
    column copy and the one „Генерирай“ form (Safari typed 0.6–1.4 s late with a form control per cell, 04.12.2026)."""
    import json
    from test_schedule import _seed_grid
    ids = _seed_grid(app, 40)
    page = tmp_path / "grid_editor.html"
    page.write_text(client.get("/schedule").get_data(as_text=True), encoding="utf-8")
    os.environ["GRID_HTML"] = str(page)
    os.environ["GRID_IDS"] = json.dumps(ids)
    try:
        assert "all passed" in run_js("grid_editor.mjs")
    finally:
        os.environ.pop("GRID_HTML", None)
        os.environ.pop("GRID_IDS", None)


@needs_node
def test_grid_editor_sends_nothing_from_a_row_the_program_hid(client, app, tmp_path):
    """Only the user's own actions save (Enter, Tab, a click away): when the answer to an earlier save hides the row
    that is being typed in (active filter, search), the half-typed text is not sent and the message says so."""
    from test_schedule import _seed_grid
    _seed_grid(app, 40)
    page = tmp_path / "grid_filtered.html"
    page.write_text(client.get("/schedule", query_string={"status": "Подаден Миграция", "group": "none"})
                    .get_data(as_text=True), encoding="utf-8")
    os.environ["GRID_FILTERED_HTML"] = str(page)
    try:
        assert "all passed" in run_js("grid_editor_hide.mjs")
    finally:
        os.environ.pop("GRID_FILTERED_HTML", None)


@needs_chromium
def test_grid_editor_stays_under_the_sticky_header_and_columns(client, app, tmp_path):
    """Real engine (headless Chromium): the shared editor never takes a click meant for the sticky header or the
    frozen Име column (a click on a column title or a name opened the status list), a cell opened from the keyboard
    or by a click is scrolled clear of them first, and a screen reader hears a cell's value (no aria-label on the
    cells; the worker name is the row header)."""
    from test_schedule import _seed_grid
    _seed_grid(app, 40)
    page = tmp_path / "grid_layers.html"
    page.write_text(client.get("/schedule?group=none").get_data(as_text=True), encoding="utf-8")
    env = {"GRID_HTML": str(page), "STATIC_DIR": str(HERE.parent / "docautomate" / "static"),
           "CHROMIUM": str(_chromium())}
    os.environ.update(env)
    try:
        assert "all passed" in run_js("grid_layers.mjs")
    finally:
        for k in env:
            os.environ.pop(k, None)


@needs_node
def test_employer_address_rows_keep_their_original_text(client, app, tmp_path):
    """„+ Още адрес“ adds an empty row (no original text); „махни“ drops the whole row."""
    from test_app import _employer, _id_from
    eid = _id_from(client.post("/employers/new", data={**_employer("ОБЕКТИ ЕООД"), "addresses": ["Обект А", "Обект Б"]}))
    page = tmp_path / "employer.html"
    page.write_text(client.get(f"/employers/{eid}").get_data(as_text=True), encoding="utf-8")
    os.environ["EMPLOYER_HTML"] = str(page)
    try:
        assert "all passed" in run_js("employer_addr.mjs")
    finally:
        os.environ.pop("EMPLOYER_HTML", None)


@needs_node
def test_mobile_nav_drawer_and_table_card_labels(client, app, tmp_path):
    """Mobile menu toggle opens/closes the drawer and Escape dismisses it; table.list cells get data-label."""
    from pathlib import Path as P
    from docautomate.db import connect
    c = connect(P(app.config["DATABASE"]))
    c.execute("INSERT INTO candidate (ref_no, name_cyr, name_lat, status) VALUES"
              " (1, 'Анна Първа', 'Anna First', 'Нов')")
    c.commit()
    page = tmp_path / "candidates.html"
    page.write_text(client.get("/candidates").get_data(as_text=True), encoding="utf-8")
    os.environ["MOBILE_HTML"] = str(page)
    try:
        assert "all passed" in run_js("mobile_nav.mjs")
    finally:
        os.environ.pop("MOBILE_HTML", None)


@needs_node
def test_dependent_lists_hold_only_what_applies(client, app, tmp_path):
    """Safari ignores <option hidden>: the job/address lists of „Нов работник“ and the job/worker lists of
    „Нов случай“ must HOLD only the chosen employer's (or the search's) entries, not hide the rest (04.12.2026)."""
    import json
    from pathlib import Path as P
    from docautomate.db import connect
    from test_app import _employer, _id_from
    from test_new_case import WORKER
    new_emp = lambda name, eik, addrs: _id_from(client.post("/employers/new", data={  # noqa: E731
        **_employer(name, eik=eik), "addresses": addrs}))
    new_pos = lambda eid, title, nkpd="": _id_from(client.post(  # noqa: E731
        f"/employers/{eid}/positions/new", data={"title": title, "nkpd": nkpd}))
    a = new_emp("АПОЛО ТЕСТ ЕООД", "200000600", ["Обект А1", "Обект А2"])
    b = new_emp("БЕТА ТЕСТ ЕООД", "200000618", ["Обект Б1"])
    cc = new_emp("ГАМА ТЕСТ ЕООД", "200000625", [])
    a_general, a_moto = new_pos(a, "Общ работник", "96220001"), new_pos(a, "Мотокарист")
    b_pos = [new_pos(b, "Общ работник", "96220002"), new_pos(b, "Готвач")]
    c_pos = new_pos(cc, "Общ работник")
    kgz = connect(P(app.config["DATABASE"])).execute("SELECT id FROM country WHERE iso3='KGZ'").fetchone()[0]
    saved = _id_from(client.post("/candidates/new", data={
        **WORKER, "name_cyr": "Алимбекова Тест", "name_lat": "Alymbekova Test", "passport_no": "AC0000601",
        "citizenship_id": str(kgz), "employer_id": str(a), "position_id": str(a_moto), "workplace_address": "Обект А2"}))
    _id_from(client.post("/candidates/new", data={
        **WORKER, "name_cyr": "Петрова Втора", "name_lat": "Petrova Vtora", "passport_no": "AC0000602",
        "citizenship_id": str(kgz), "employer_id": str(b)}))
    pages = {"CAND_NEW_HTML": "/candidates/new", "CAND_EDIT_HTML": f"/candidates/{saved}", "CASE_NEW_HTML": "/cases/new"}
    for env, url in pages.items():
        f = tmp_path / (env.lower() + ".html")
        f.write_text(client.get(url).get_data(as_text=True), encoding="utf-8")
        os.environ[env] = str(f)
    os.environ["STATIC_DIR"] = str(HERE.parent / "docautomate" / "static")
    os.environ["FILTER_IDS"] = json.dumps({
        "a": a, "b": b, "c": cc, "a_pos": [a_general, a_moto], "a_general": a_general, "a_moto": a_moto,
        "b_pos": b_pos, "c_pos": c_pos, "a_addr": ["Обект А1", "Обект А2"], "b_addr": ["Обект Б1"],
        "cand_alim": saved})
    try:
        assert "all passed" in run_js("select_filter.mjs")
    finally:
        for env in (*pages, "STATIC_DIR", "FILTER_IDS"):
            os.environ.pop(env, None)


@needs_node
def test_lease_runway_filters_like_the_server_and_keeps_the_team(tmp_path, monkeypatch):
    """The employer portal's runway (lease-runway.js) filters without a reload: every stop and every filter must
    show the cards and counts the server shows for the same query (lease_portal._matches, incl. the „can start“
    rule), the view links keep the filters, and the team survives a refused reservation. Invented data."""
    import json
    import re
    from datetime import date, timedelta
    from urllib.parse import urlencode
    from test_lease_portal import db, portal, seed
    from docautomate.app import create_app
    monkeypatch.setenv("DOCAUTOMATE_LEASING", "1")
    app = create_app(data_dir=tmp_path / "data", testing=True)
    ns = seed(app)
    conn = db(app)
    aid = conn.execute("INSERT INTO a2_assignment (candidate_id, employer_id, start_date, end_date) VALUES (?,?,?,?)",
                       (ns.sunita, ns.eor, "2025-01-05", "2025-03-30")).lastrowid
    conn.execute("INSERT INTO a3_assignment (assignment_id, contract_id) VALUES (?,?)", (aid, ns.ca))
    conn.execute("INSERT INTO a3_rating (assignment_id, stars) VALUES (?, 5)", (aid,))
    conn.execute("INSERT INTO a2_assignment (candidate_id, employer_id, start_date, end_date) VALUES (?,?,?,?)",
                 (ns.anil, ns.eor, (date.today() - timedelta(days=5)).isoformat(),
                  (date.today() + timedelta(days=12)).isoformat()))
    conn.execute("INSERT INTO candidate (name_lat, name_cyr, gender, status) VALUES ('Kiran Thapa', 'Киран Тапа', 'M',"
                 " 'Работещ')")
    kiran = conn.execute("SELECT id FROM candidate WHERE name_lat='Kiran Thapa'").fetchone()[0]
    conn.execute("INSERT INTO a3_worker (candidate_id, profession) VALUES (?, 'Готвач')", (kiran,))
    conn.commit()
    conn.close()
    a = portal(app, ns.ta)
    start = (date.today() + timedelta(days=7)).isoformat()
    assert a.post("/naem/rezervacia", data={"csrf": a.csrf, "worker": str(kiran), "start": start,
                                             "duration": "weeks:2"}).status_code == 302     # A now holds Kiran

    def server(query):
        html = a.get("/naem/" + ("?" + urlencode(query) if query else "")).get_data(as_text=True)
        ids = sorted(int(x) for x in re.findall(r'data-rw-cell data-id="(\d+)"', html))
        stops = {k: int(n) for k, n in re.findall(r'data-rw-stop="(\w+)".*?data-rw-stop-count>(\d+)<', html, re.S)}
        return html, ids, stops

    html, _ids, stops = server({})
    stop_by = dict(re.findall(r'data-rw-stop="(\w+)" data-by="([\d-]*)"', html))
    combos = []
    for q in ({"q": "RAMESH"}, {"q": "готвач"}, {"q": " a "}, {"rated": "4"}, {"status": "soon"}, {"status": "free"},
              {"status": "working"}, {"status": "preparing"}, {"status": "reserved"}, {"prof": "Готвач"},
              {"by": stop_by["week"]}, {"by": stop_by["now"], "q": "i"}, {"by": stop_by["month"], "status": "soon"},
              {"rated": "4", "q": "sun"}):
        _h, ids, st = server(q)
        combos.append({"query": q, "q": q.get("q", ""), "status": q.get("status", ""), "rated": q.get("rated") == "4",
                       "prof": q.get("prof", ""), "by": q.get("by", ""), "ids": ids, "stops": st})
    page = tmp_path / "runway.html"
    page.write_text(html, encoding="utf-8")
    expect = tmp_path / "runway.json"
    expect.write_text(json.dumps({
        "stops": stops, "stop_ids": {k: server({"by": b} if b else {})[1] for k, b in stop_by.items()},
        "preparing": ns.mohammed, "combos": combos,
        "team": [{"id": i, "name": "x", "initials": "X", "profession": ""} for i in (kiran, ns.ramesh, ns.sunita)],
        "keep": [ns.ramesh, ns.sunita]}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("RUNWAY_HTML", str(page))
    monkeypatch.setenv("RUNWAY_EXPECT", str(expect))
    assert "all passed" in run_js("lease_runway.mjs")
