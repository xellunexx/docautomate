"""Компас, stages 8 & 9: Случай + редакция (.route-band, 2-col .case-cols, sticky .savebar + form.js)
and light-only CSS unification preserving Staff Management brand-sm.css."""
from pathlib import Path

from test_app import _setup_case

STATIC = Path(__file__).resolve().parent.parent / "docautomate" / "static"


def test_case_view_ssr_has_route_band_two_col_layout_and_light_only(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    r = client.get(f"/cases/{case_id}")
    assert r.status_code == 200
    html = r.get_data(as_text=True)

    # Stage 8: route band + responsive 2-column docs/history layout
    assert 'class="route-band"' in html
    assert 'class="case-route-summary"' in html
    assert 'class="case-cols"' in html
    assert 'case-col-docs' in html
    assert 'case-col-history' in html
    assert 'Документи за генериране' in html
    assert 'История на генерираните документи' in html

    # Preserved routes and help hooks
    for hook in ('data-help="edit"', 'data-help="copy"', 'data-help="employer"',
                 'data-help="worker"', 'data-help="generate"', f'/cases/{case_id}/edit',
                 f'/cases/{case_id}/generate'):
        assert hook in html, f"missing preserved hook: {hook}"

    # Light theme only
    assert 'id="theme-toggle"' not in html
    assert 'data-theme="dark"' not in html


def test_case_edit_new_and_existing_ssr_has_savebar_form_js_and_preserved_hooks(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)

    # New case form
    r_new = client.get("/cases/new")
    assert r_new.status_code == 200
    html_new = r_new.get_data(as_text=True)
    for hook in ('id="case-form"', 'data-savebar-form', 'savebar', 'savebar-revert',
                 'data-help="revert"', 'Откажи промените', 'data-help="save"',
                 'static/form.js', 'window.daForm', 'id="cand-search"',
                 'id="f-candidate"', 'id="f-employer"', 'id="f-position"', 'id="f-ctype"'):
        assert hook in html_new, f"missing hook on /cases/new: {hook}"
    assert 'id="theme-toggle"' not in html_new
    assert 'data-theme="dark"' not in html_new

    # Existing case edit form
    r_edit = client.get(f"/cases/{case_id}/edit")
    assert r_edit.status_code == 200
    html_edit = r_edit.get_data(as_text=True)
    for hook in ('id="case-form"', 'data-savebar-form', 'savebar', 'savebar-revert',
                 'data-help="revert"', 'data-help="save"', 'static/form.js',
                 'id="f-employer"', 'id="f-position"', 'id="f-ctype"', 'data-help="delete"'):
        assert hook in html_edit, f"missing hook on /cases/{case_id}/edit: {hook}"
    assert 'id="theme-toggle"' not in html_edit
    assert 'data-theme="dark"' not in html_edit


def test_stage9_style_css_light_only_and_brand_sm_preserved():
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert ".case-cols" in css
    assert ".case-route-summary" in css
    assert "@media (max-width: 960px)" in css
    assert 'data-theme="dark"' not in css
    assert "#theme-toggle" not in css

    brand = (STATIC / "brand-sm.css").read_text(encoding="utf-8")
    assert "--sm-red" in brand
    assert "body.lease-portal" in brand
