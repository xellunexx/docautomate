"""Компас, stage 5: Табло (MIGRATION.md, stage 5).

Each KPI card opens its list in the side sheet (without the script the card still unfolds in place, as before), and
„Чакат ход“ (from design В) lists who needs the next move: the delayed first, then those without movement. It is
read-only: every entry is a link to the worker, and the block has no form and no button that posts."""
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

from test_js import needs_node, run_js

from docautomate import help as H
from docautomate.db import connect


def _add(c, ref, name, status, days):
    when = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    c.execute("INSERT INTO candidate (ref_no, name_cyr, name_lat, status, status_changed_at, created_at)"
              " VALUES (?,?,?,?,?,?)", (ref, name, name, status, when, when))
    return c.execute("SELECT id FROM candidate WHERE ref_no=?", (ref,)).fetchone()[0]


def _waiting(html):
    i = html.index('id="waiting"')
    return html[html.rindex("<section", 0, i):html.index("</section>", i)]


def test_kpi_cards_open_their_list_in_the_sheet_and_still_unfold_without_script(client):
    html = client.get("/").get_data(as_text=True)
    kpis = re.findall(r'<details class="kpi[^"]*"[^>]*>', html)
    assert len(kpis) == 6
    for k in kpis:
        assert "data-sheet-details" in k and "data-sheet-title=" in k, k
    assert '<script src="/static/sheet.js"></script>' in html


def test_waiting_for_a_move_lists_delayed_first_then_stalled_read_only(client, app):
    c = connect(Path(app.config["DATABASE"]))
    fresh = _add(c, 1, "Свеж Работник", "Нов", 0)
    stalled = _add(c, 2, "Застинал Работник", "Нов", 5)      # past the 3 days without movement, not late yet
    red = _add(c, 3, "Червен Работник", "Нов", 30)           # past 21 days: red
    c.commit()
    block = _waiting(client.get("/").get_data(as_text=True))
    ids = [int(x) for x in re.findall(r'href="/candidates/(\d+)"', block)]
    assert ids[:2] == [red, stalled] and fresh not in ids, ids
    assert "<form" not in block and "<button" not in block and 'method="post"' not in block
    for a in re.findall(r"<a [^>]*>", block):
        assert 'data-help="waiting-link"' in a and "title=" in a
    page = H.PAGES["home"]
    assert "waiting-link" in {x["key"] for x in page["controls"]}


def test_waiting_is_empty_when_nobody_waits(client):
    block = _waiting(client.get("/").get_data(as_text=True))
    assert "Никой не чака ход" in block

@needs_node
def test_a_card_opens_its_list_in_the_sheet_in_the_browser(client, app, tmp_path):
    c = connect(Path(app.config["DATABASE"]))
    _add(c, 3, "Червен Работник", "Нов", 30)
    _add(c, 4, "Оранжев Работник", "Нов", 16)
    c.commit()
    page = tmp_path / "dash.html"
    page.write_text(client.get("/").get_data(as_text=True), encoding="utf-8")
    os.environ.update(KOMPAS_DASH=str(page), KOMPAS_DELAYED="2",
                      KOMPAS_SHEET_JS=str(Path(__file__).resolve().parent.parent / "docautomate" / "static" / "sheet.js"))
    assert "all passed" in run_js("kompas_dashboard.mjs")
