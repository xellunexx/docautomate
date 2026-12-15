"""Компас, stage 7: Карта на работник — .route-band, sticky .secnav, 4-col grouped .grid-form cards,
sticky .savebar + static/form.js dirty tracking / revert / beforeunload guard."""
import os
from pathlib import Path

from test_app import _setup_case
from test_js import needs_node, run_js

STATIC = Path(__file__).resolve().parent.parent / "docautomate" / "static"


def test_candidate_new_ssr_has_stage7_cards_savebar_and_preserved_hooks(client, app):
    r = client.get("/candidates/new")
    assert r.status_code == 200
    html = r.get_data(as_text=True)

    # Grouped 4-column form cards + sticky savebar + form.js
    assert 'id="cand-form"' in html and 'data-savebar-form' in html
    assert 'class="panel form-section"' in html
    assert 'class="grid-form grid-form-4"' in html
    assert 'class="savebar"' in html
    assert 'savebar-revert' in html and 'data-help="revert"' in html
    assert 'static/form.js' in html

    # Preserved MRZ, selectfilter, and new-worker upload hooks
    for hook in ('id="mrz-panel"', 'id="mrz-toggle"', 'id="mrz-parse"', 'id="mrz-read"',
                 'id="f-employer_id"', 'id="f-workplace_address"', 'id="f-position_id"',
                 'id="pos-new-toggle"', 'id="f-passport-files"', 'data-help="save"'):
        assert hook in html, f"missing preserved hook: {hook}"

    # Light theme only
    assert 'id="theme-toggle"' not in html
    assert 'data-theme="dark"' not in html


def test_candidate_detail_ssr_has_route_band_secnav_savebars_and_sections(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    r = client.get(f"/candidates/{cid}")
    assert r.status_code == 200
    html = r.get_data(as_text=True)

    # Route band and sticky secnav with all 6 Bulgarian jump links
    assert 'class="route-band"' in html and 'class="route-full"' in html
    assert 'class="secnav"' in html
    for href, key, label in (
        ('#cand-form', 'sec-data', 'Данни'),
        ('#pipeline', 'sec-pipeline', 'Процес'),
        ('#schedule', 'sec-schedule', 'График'),
        ('#documents', 'sec-documents', 'Документи'),
        ('#attachments', 'sec-attachments', 'Прикачени'),
        ('#cases', 'sec-cases', 'Случаи'),
    ):
        assert f'href="{href}"' in html, f"missing secnav href {href}"
        assert f'data-help="{key}"' in html, f"missing secnav data-help {key}"
        assert f'>{label}</a>' in html, f"missing secnav label {label}"

    # Both #cand-form and #sched-form carry data-savebar-form and .savebar
    assert html.count('data-savebar-form') >= 2
    assert html.count('savebar-revert') >= 2
    assert 'static/form.js' in html
    assert 'static/datepick.js' in html

    # All existing sections and critical form hooks preserved
    for hook in ('id="mrz-panel"', 'id="cand-form"', 'id="pipeline"', 'id="schedule"',
                 'id="sched-form"', 'id="documents"', 'id="attachments"', 'id="cases"',
                 'name="expected"', 'data-help="save"', 'data-help="s-save"',
                 'id="f-employer_id"', 'id="f-workplace_address"', 'id="f-position_id"'):
        assert hook in html, f"missing preserved hook: {hook}"

    # Light theme only
    assert 'id="theme-toggle"' not in html
    assert 'data-theme="dark"' not in html


@needs_node
def test_stage7_form_js_in_jsdom():
    os.environ["KOMPAS_FORM_JS"] = str(STATIC / "form.js")
    try:
        assert "all passed" in run_js("kompas_form.mjs")
    finally:
        os.environ.pop("KOMPAS_FORM_JS", None)
