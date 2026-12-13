"""Компас, stage 4: По статуси (MIGRATION.md, stage 4).

Each column scrolls on its own under a fixed header with its count, the late cards come first (red, then orange)
with their own count, a compact switch shows only the names, and an empty column is narrow. Nothing is posted:
the cards still open the profile."""
import re
from datetime import datetime, timedelta
from pathlib import Path

from docautomate import help as H
from docautomate.db import connect

STATIC = Path(__file__).resolve().parent.parent / "docautomate" / "static"


def _add(c, ref, name, status, days):
    when = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    c.execute("INSERT INTO candidate (ref_no, name_cyr, name_lat, status, status_changed_at, created_at)"
              " VALUES (?,?,?,?,?,?)", (ref, name, name, status, when, when))


def _col(html, status):
    i = html.index(f'data-status="{status}"')
    return html[html.rindex("<section", 0, i):html.index("</section>", i)]


def test_late_cards_first_with_their_count(client, app):
    c = connect(Path(app.config["DATABASE"]))
    _add(c, 1, "Свеж Работник", "Нов", 1)          # Нов: orange after 14 days, red after 21
    _add(c, 2, "Оранжев Работник", "Нов", 16)
    _add(c, 3, "Червен Работник", "Нов", 30)
    c.commit()
    html = client.get("/board").get_data(as_text=True)
    col = _col(html, "Нов")
    names = re.findall(r"<b>№ \d+ ([^<]+)</b>", col)
    assert names == ["Червен Работник", "Оранжев Работник", "Свеж Работник"], names
    head = re.search(r'<div class="board-head">.*?</div>', col, re.S).group(0)
    assert re.search(r'<span class="board-n"[^>]*>3</span>', head) and re.search(r'<span class="board-late delay-red"[^>]*>2 закъсн', head), head
    assert 'class="board-cards"' in col


def test_empty_columns_are_narrow_and_cards_still_open_the_profile(client, app):
    c = connect(Path(app.config["DATABASE"]))
    _add(c, 4, "Само Един", "Нов", 1)
    c.commit()
    html = client.get("/board").get_data(as_text=True)
    assert re.search(r'<section class="board-col empty" data-status="[^"]+"', html), "a main status with no cards is narrow"
    assert re.search(r'<a class="board-card delay-none" href="/candidates/\d+" data-help="card"', html)
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert ".board-col.empty" in css and ".board.compact" in css and "position: sticky" in css


def test_compact_switch_has_help_and_shows_only_with_the_script(client):
    html = client.get("/board").get_data(as_text=True)
    m = re.search(r'<button[^>]*id="board-compact"[^>]*>', html)
    assert m and "js-only" in m.group(0) and 'aria-pressed="false"' in m.group(0)
    board = H.PAGES["board"]
    keys = {c["key"]: c for c in board["controls"]}
    assert "compact" in keys and f'title="{keys["compact"]["text"]}"' in m.group(0)
    assert "da-board-compact" in html        # kept in this browser, like the folded menu
