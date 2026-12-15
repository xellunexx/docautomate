"""Компас visual-parity tests for the shared app shell and /board (REQ-01, a-board-1440-light.png)."""
import re
from datetime import datetime, timedelta
from pathlib import Path

from conftest import make_user
from docautomate.app import create_app
from docautomate.db import connect

STATIC = Path(__file__).resolve().parent.parent / "docautomate" / "static"


def _add_worker(conn, ref, name, status, days, assigned_user_id=None, employer_id=None):
    when = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        "INSERT INTO candidate (ref_no, name_cyr, name_lat, status, status_changed_at, created_at, assigned_user_id, employer_id)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (ref, name, name, status, when, when, assigned_user_id, employer_id),
    )


def _col(html, status):
    marker = f'data-status="{status}"'
    idx = html.index(marker)
    return html[html.rindex("<section", 0, idx):html.index("</section>", idx)]


def test_shell_matches_kompas_light_parity(client):
    html = client.get("/board").get_data(as_text=True)

    # Compact program switcher (<details class="app-switch">) keeping POST forms
    assert '<details class="app-switch">' in html
    assert 'class="prog" data-help="app-switch"' in html
    assert "Друга програма" in html
    assert 'method="post" action="/portal/go/synchro"' in html

    # Rail footer: #help-open, .who.me with .av initials, and #rail-fold with [ keycap
    foot_start = html.index('<div class="rail-foot">')
    foot_end = html.index("</header>", foot_start)
    rail_foot = html[foot_start:foot_end]
    assert 'id="help-open"' in rail_foot and "Помощ" in rail_foot
    assert 'class="who me"' in rail_foot and 'class="av"' in rail_foot
    assert "супер юзър" in rail_foot
    assert 'id="rail-fold"' in rail_foot and '<kbd class="nav-kbd" aria-hidden="true">[</kbd>' in rail_foot

    # Minimal topbar: left page title .top-h + right #top-search, no #help-open in signed-in topbar
    top_start = html.index('<div class="topbar">')
    top_end = html.index("<main>", top_start)
    topbar = html[top_start:top_end]
    assert '<span class="top-h">По статуси</span>' in topbar
    assert 'id="top-search"' in topbar
    assert 'id="help-open"' not in topbar

    # Light theme only
    assert 'id="theme-toggle"' not in html
    assert 'data-theme="dark"' not in html
    assert "da-theme" not in html


def test_board_columns_phases_cards_and_toggles(client, app):
    make_user(app, "maria", "Мария Димитрова")
    conn = connect(Path(app.config["DATABASE"]))
    maria_id = conn.execute("SELECT id FROM app_user WHERE username=?", ("maria",)).fetchone()[0]
    conn.execute("INSERT INTO employer (name) VALUES (?)", ("Пример Логистик ЕООД",))
    eid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    _add_worker(conn, 9001, "Свеж Работник", "Нов", 2, assigned_user_id=maria_id, employer_id=eid)
    _add_worker(conn, 9002, "Оранжев Работник", "Нов", 16, assigned_user_id=None, employer_id=eid)
    _add_worker(conn, 9003, "Червен Работник", "Нов", 29, assigned_user_id=maria_id, employer_id=eid)
    _add_worker(conn, 9004, "Миграция Работник", "Подаден Миграция", 5, assigned_user_id=maria_id, employer_id=eid)
    _add_worker(conn, 9005, "Виза Работник", "Интервю за виза", 3, assigned_user_id=maria_id, employer_id=eid)
    _add_worker(conn, 9006, "Работещ Човек", "Работещ", 10, assigned_user_id=maria_id, employer_id=eid)
    conn.commit()

    html = client.get("/board").get_data(as_text=True)

    # Toolbar & toggles persisted in localStorage
    assert 'class="toolbar board-toolbar"' in html
    assert 'id="board-compact"' in html and "Компактно" in html and "da-board-compact" in html
    assert 'id="board-hide-empty"' in html and "Свий празните" in html and "da-board-hide-empty" in html

    # Phase classes on columns
    nov = _col(html, "Нов")
    mig = _col(html, "Подаден Миграция")
    visa = _col(html, "Интервю за виза")
    live = _col(html, "Работещ")
    assert "ph-prep" in nov and "col-dot" in nov
    assert "ph-mig" in mig
    assert "ph-visa" in visa
    assert "ph-live" in live

    # Header count + separate red & orange clock badges
    assert re.search(r'<b class="col-c board-n"[^>]*>3</b>', nov)
    assert re.search(r'<span class="col-late red"[^>]*><svg[^>]*>.*?</svg>1</span>', nov, re.S)
    assert re.search(r'<span class="col-late orange"[^>]*><svg[^>]*>.*?</svg>1</span>', nov, re.S)

    # Empty column collapsed thin by default
    empty_col = _col(html, "Готови документи")
    assert "empty thin" in empty_col

    # Cards: late-first order, d-red/d-orange classes, ref pill, initials avatar, clock days
    card_names = re.findall(r'<span class="card-n">([^<]+)</span>', nov)
    assert card_names == ["Червен Работник", "Оранжев Работник", "Свеж Работник"]
    assert "card delay-red d-red" in nov
    assert "card delay-orange d-orange" in nov
    assert '<span class="ref">№ 9003</span>' in nov
    assert '<span class="card-e">Пример Логистик ЕООД</span>' in nov
    assert '<span class="av" title="Мария Димитрова">МД</span>' in nov
    assert '<span class="av av-none" title="Без отговорник">–</span>' in nov
    assert "late late-red" in nov
    assert "late late-orange" in nov
    assert re.search(r'href="/candidates/\d+" data-help="card"', nov)


def test_board_stafconsult_apostille_phase_and_brand(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")
    app = create_app(data_dir=tmp_path / "data-stafconsult", testing=True)
    make_user(app, "smuser", "Ива Николова", is_super=True)
    c = app.test_client()
    assert c.post("/login", data={"username": "smuser", "password": "parola-123"}).status_code == 302

    html = c.get("/board").get_data(as_text=True)
    assert '<html lang="bg" data-brand="stafconsult">' in html
    assert '<span class="av" aria-hidden="true">ИН</span>' in html
    ap = _col(html, "Подаден за апостил")
    assert "ph-prep" in ap and "empty thin" in ap
    assert 'method="post" action="/portal/go/docautomate"' in html
