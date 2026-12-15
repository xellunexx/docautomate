"""Компас Turn 2 visual parity: /cases/<id> (vs a-case-1440-light.png) and
/candidates/<id> (vs a-worker-1440-light.png), light-only theme."""
from pathlib import Path

from test_app import _setup_case

STATIC = Path(__file__).resolve().parent.parent / "docautomate" / "static"


def test_case_view_parity_standard_docautomate_case(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    r = client.get(f"/cases/{case_id}")
    assert r.status_code == 200
    html = r.get_data(as_text=True)

    # Full 10-step circle stepper rendered for standard DocAutomate cases (not only SM)
    assert 'class="route-band"' in html
    assert '<ol class="route-full">' in html
    assert 'class="rs ' in html
    assert 'class="case-route-summary"' in html

    # Two-column layout: left docs checklist, right .case-side with 3 white cards
    assert 'class="case-cols"' in html
    assert 'class="panel case-col-docs"' in html
    assert 'class="case-side"' in html
    assert 'class="panel case-facts"' in html
    assert 'Условия по договора' in html
    assert 'class="panel case-stage-history"' in html
    assert 'История на етапите' in html
    assert 'class="panel case-col-history"' in html
    assert 'История на генерираните документи' in html

    # Light theme only
    assert 'id="theme-toggle"' not in html
    assert 'data-theme="dark"' not in html


def test_candidate_detail_parity_prof_grid_vertical_secnav_and_psec(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    r = client.get(f"/candidates/{cid}")
    assert r.status_code == 200
    html = r.get_data(as_text=True)

    # .prof 2-col grid with sticky vertical .secnav + .prof-main + .psec cards + .savebar
    assert '<div class="prof">' in html
    assert '<div class="prof-main">' in html
    assert 'class="secnav"' in html
    assert 'class="route-band"' in html and 'class="route-full"' in html
    assert 'class="panel form-section psec"' in html
    assert 'class="panel psec" id="pipeline"' in html
    assert 'class="panel psec" id="schedule"' in html
    assert 'class="panel psec" id="documents"' in html
    assert 'class="panel psec" id="cases"' in html
    assert 'class="savebar"' in html

    # Light theme only
    assert 'id="theme-toggle"' not in html
    assert 'data-theme="dark"' not in html


def test_candidate_new_keeps_non_prof_layout(client, app):
    r = client.get("/candidates/new")
    assert r.status_code == 200
    html = r.get_data(as_text=True)

    assert '<div class="prof">' not in html
    assert 'class="panel form-section"' in html
    assert 'class="grid-form grid-form-4"' in html
    assert 'class="savebar"' in html


def test_style_css_has_kompas_case_and_worker_parity_rules():
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    for sel in (
        ".prof {",
        ".prof .secnav",
        ".prof .grid-form-4",
        ".psec",
        ".case-side",
        ".case-facts",
        ".hist",
        "1.35fr",
    ):
        assert sel in css, f"missing parity CSS rule: {sel}"
    assert 'data-theme="dark"' not in css
    assert "#theme-toggle" not in css
