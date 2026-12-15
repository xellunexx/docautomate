"""Компас, stage 1: the shell (MIGRATION.md, stage 1).

<html data-brand> names the program (Стаф Мениджмънт turns teal through the tokens), the menu is four groups with an
icon on every link (Работа, Бази, Документи, Настройки – the last one folds), the fold button and the
search field are there with their help, light theme only (no #theme-toggle / da-theme), and the search works as a
plain GET to База Работници without the script. The script itself (fold, Ctrl K palette) runs in
tests/js/kompas_shell.mjs."""
import os
import re
from pathlib import Path

from conftest import make_user
from test_js import needs_node, run_js

from docautomate import help as H
from docautomate.app import create_app

STATIC = Path(__file__).resolve().parent.parent / "docautomate" / "static"

GROUPS = [
    ("Работа", ["nav-home", "nav-schedule", "nav-board", "nav-assignments", "nav-reports", "nav-comm"]),
    ("Бази", ["nav-candidates", "nav-employers", "nav-cases"]),
    ("Документи", ["nav-templates"]),
    ("Настройки", ["nav-agency", "nav-case-types", "nav-countries", "nav-import", "nav-users", "nav-mail", "nav-history"]),
]


def _groups(html):
    nav = html[html.index('<nav id="main-nav"'):html.index("</nav>")]
    out = []
    for chunk in re.split(r'<(?:div|details) class="nav-g', nav)[1:]:
        head = re.search(r'class="nav-h"[^>]*>(?:<svg.*?</svg>)?(?:<span class="nav-t">)?([^<]+)<', chunk, re.S)
        out.append((head.group(1).strip(), re.findall(r'<a [^>]*data-help="([^"]+)"', chunk), chunk))
    return out


def _sm_client(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")
    app = create_app(data_dir=tmp_path / "data-stafconsult", testing=True)
    make_user(app, "test", "Тест Тестов", is_super=True)
    c = app.test_client()
    assert c.post("/login", data={"username": "test", "password": "parola-123"}).status_code == 302
    return app, c


def test_html_names_the_program_and_each_program_has_its_colour(client, tmp_path, monkeypatch):
    assert '<html lang="bg" data-brand="docautomate">' in client.get("/").get_data(as_text=True)
    _, sm = _sm_client(tmp_path, monkeypatch)
    assert '<html lang="bg" data-brand="stafconsult">' in sm.get("/").get_data(as_text=True)
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert re.search(r'\[data-brand="stafconsult"\]\s*\{\s*--accent:\s*var\(--brand-stafconsult\);', css)


def test_menu_is_four_groups_with_an_icon_on_every_link(client):
    html = client.get("/").get_data(as_text=True)
    got = _groups(html)
    assert [g[0] for g in got] == [g[0] for g in GROUPS]
    for (name, keys, chunk), (_, want) in zip(got, GROUPS):
        if name == "Работа" and 'data-help="nav-insurance"' in html:
            want = want + ["nav-insurance"]          # only where Застраховки is on
        assert keys == want, f"{name}: {keys}"
        for a in re.findall(r"<a [^>]*>.*?</a>", chunk, re.S):
            assert '<svg class="ic"' in a and 'aria-hidden="true"' in a and '<span class="nav-t">' in a, a[:160]
    # the settings group folds: closed on a work page, open on a settings page
    assert '<details class="nav-g nav-set">' in html
    assert '<details class="nav-g nav-set" open>' in client.get("/case-types").get_data(as_text=True)


def test_stafconsult_shows_its_leasing_link_in_the_work_group(tmp_path, monkeypatch):
    app, sm = _sm_client(tmp_path, monkeypatch)
    html = sm.get("/").get_data(as_text=True)
    work = dict((g[0], g[1]) for g in _groups(html))["Работа"]
    if app.config.get("LEASING"):
        assert work.index("nav-leasing") == work.index("nav-assignments") + 1, work
    else:
        assert "nav-leasing" not in html


def test_fold_and_search_carry_help_and_light_only_shell(client):
    html = client.get("/").get_data(as_text=True)
    layout = {c["key"]: c for c in H.LAYOUT}
    assert "theme" not in layout
    for key in ("nav-settings", "nav-fold", "top-search", "palette-input"):
        assert key in layout and layout[key]["text"].strip(), key
    for key in ("nav-settings", "nav-fold", "top-search"):
        m = re.search(r'<(?:button|summary|input)\b[^>]*data-help="%s"[^>]*>' % key, html)
        assert m and f'title="{layout[key]["text"]}"' in m.group(0), key
    # light theme only: no theme-toggle button or da-theme script hook
    assert 'id="theme-toggle"' not in html
    assert "da-theme" not in html
    assert 'data-theme="dark"' not in html
    # the fold button only shows when the script runs; the shortcut label is written by the script
    assert re.search(r'class="rail-btn js-only" id="rail-fold"', html)
    assert '<kbd class="search-k js-only" aria-hidden="true"></kbd>' in html
    assert "html:not(.js) .js-only { display: none !important; }" in (STATIC / "style.css").read_text(encoding="utf-8")


def test_search_without_the_script_is_a_get_to_the_workers_list(client):
    html = client.get("/").get_data(as_text=True)
    form = re.search(r'<form id="top-search"[^>]*>', html).group(0)
    assert 'method="get"' in form and 'action="/candidates"' in form
    assert 'data-src-workers="/candidates"' in form and 'data-src-employers="/employers"' in form and 'data-src-cases="/cases"' in form
    r = client.get("/candidates?q=Каримов")
    assert r.status_code == 200
    # no new route for the palette (R-K3): it reads the existing pages
    assert not [str(r) for r in client.application.url_map.iter_rules() if "palette" in str(r) or "search.json" in str(r)]


def test_one_header_and_the_mobile_drawer_still_hold(client):
    html = client.get("/").get_data(as_text=True)
    assert html.count("<header") == 1, "the rail is the one header; the top bar is a div"
    assert 'class="top has-nav"' in html and 'id="nav-toggle"' in html and 'id="main-nav"' in html
    scripts = re.findall(r"<script>([\s\S]*?)</script>", html)
    assert sum("nav-toggle" in s for s in scripts) == 1, "the drawer script stays the one inline script with nav-toggle"


@needs_node
def test_shell_script_folds_and_opens_the_palette(client, tmp_path):
    page = tmp_path / "shell.html"
    page.write_text(client.get("/").get_data(as_text=True), encoding="utf-8")
    os.environ["KOMPAS_HTML"] = str(page)
    os.environ["KOMPAS_SHELL_JS"] = str(STATIC / "shell.js")
    assert "all passed" in run_js("kompas_shell.mjs")
