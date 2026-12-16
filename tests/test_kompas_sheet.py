"""Компас, stage 3: База Работници (MIGRATION.md, stage 3).

The filter form makes live chips (each one GET parameter; „Покажи“ still works without the script), the results sit in
one swappable block, and a click on a row opens the quick view: the existing /schedule/<cid>/card in the side sheet.
The name link still opens the profile. The script runs in tests/js/kompas_sheet.mjs."""
import os
import re
from pathlib import Path

from test_js import needs_node, run_js

from docautomate import help as H
from docautomate.db import connect

STATIC = Path(__file__).resolve().parent.parent / "docautomate" / "static"


def _worker(app, ref=11, name="Карим Алиев", status="Нов"):
    c = connect(Path(app.config["DATABASE"]))
    c.execute("INSERT INTO candidate (ref_no, name_cyr, name_lat, status) VALUES (?, ?, 'Karim Aliev', ?)", (ref, name, status))
    c.commit()
    return c.execute("SELECT id FROM candidate WHERE ref_no=?", (ref,)).fetchone()[0]


def test_rows_open_the_existing_card_and_the_name_still_opens_the_profile(client, app):
    cid = _worker(app)
    html = client.get("/candidates").get_data(as_text=True)
    row = re.search(r'<tr class="row-link"[^>]*>', html).group(0)
    assert f'data-href="/candidates/{cid}"' in row and f'data-card="/schedule/{cid}/card"' in row
    assert f'<a href="/candidates/{cid}" data-help="row"' in html
    assert client.get(f"/schedule/{cid}/card").status_code == 200       # the sheet reads this page, unchanged
    assert '<script src="/static/sheet.js"></script>' in html


def test_filters_make_chips_with_the_same_get_parameters(client, app):
    _worker(app)
    html = client.get("/candidates?q=Карим&visa=-").get_data(as_text=True)
    form = re.search(r'<form class="filters[^"]*"[^>]*>', html).group(0)
    assert 'method="get"' in form and "data-chips" in form
    for name in ("q", "employer", "country", "visa", "group"):
        assert re.search(r'<(?:input|select)[^>]*name="%s"' % name, html), name
    assert html.count("data-results") == 1, "one block of results that the chips swap in place"
    assert re.search(r'<button class="btn(?:\s+small)?" data-help="apply"', html), "„Покажи“ stays for the page without the script"
    layout = {c["key"] for c in H.LAYOUT}
    for key in ("chip", "chips-clear", "sheet-close"):
        assert key in layout, key


@needs_node
def test_chips_and_sheet_in_the_browser(client, app, tmp_path):
    cid = _worker(app)
    _worker(app, ref=12, name="Алия Юсупова", status="Подаден Миграция")
    page = tmp_path / "list.html"
    page.write_text(client.get("/candidates?visa=-").get_data(as_text=True), encoding="utf-8")
    card = tmp_path / "card.html"
    card.write_text(client.get(f"/schedule/{cid}/card").get_data(as_text=True), encoding="utf-8")
    narrowed = tmp_path / "narrow.html"
    narrowed.write_text(client.get("/candidates?q=Алия").get_data(as_text=True), encoding="utf-8")
    os.environ.update(KOMPAS_LIST=str(page), KOMPAS_CARD=str(card), KOMPAS_NARROW=str(narrowed),
                      KOMPAS_SHEET_JS=str(STATIC / "sheet.js"), KOMPAS_CID=str(cid))
    assert "all passed" in run_js("kompas_sheet.mjs")
