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
