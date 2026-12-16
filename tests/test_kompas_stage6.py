"""Компас, stage 6: Справки (График) — calendar date picker, row density switch,
active-filter chips, arrow-key cell cursor, and light-only shell hygiene."""
import os
from pathlib import Path

from test_js import needs_node, run_js

from docautomate.db import connect

STATIC = Path(__file__).resolve().parent.parent / "docautomate" / "static"


def test_schedule_ssr_includes_stage6_controls_and_no_dark_mode(client, app):
    c = connect(Path(app.config["DATABASE"]))
    c.execute("INSERT INTO candidate (ref_no, name_cyr, name_lat, status) VALUES (1, 'Иван Тест', 'Ivan Test', 'Нов')")
    c.commit()

    r = client.get("/schedule")
    assert r.status_code == 200
    html = r.get_data(as_text=True)

    # datepick.js loaded before agrid.js
    assert 'static/datepick.js' in html and 'static/agrid.js' in html
    assert html.index('static/datepick.js') < html.index('static/agrid.js')

    # Stage 6 controls present with Bulgarian labels & help
    assert 'id="grid-density"' in html
    assert 'data-help="density"' in html
    assert 'id="sched-chips"' in html and 'class="chips"' in html

    # Existing schedule DOM hooks preserved
    for hook in ('class="at-bar"', 'class="at-pop"', 'id="addinfo-toggle"',
                 'class="agrid-wrap" id="sched"', 'id="grid-ed"', 'id="grid-ed-sel"'):
        assert hook in html, f"missing preserved hook: {hook}"

    # Light theme only: no dark-mode toggle or script hook
    assert 'id="theme-toggle"' not in html
    assert 'da-theme' not in html
    assert 'data-theme="dark"' not in html


@needs_node
def test_stage6_datepick_cursor_density_and_chips_in_jsdom():
    os.environ["KOMPAS_DATEPICK_JS"] = str(STATIC / "datepick.js")
    os.environ["KOMPAS_AGRID_JS"] = str(STATIC / "agrid.js")
    try:
        assert "all passed" in run_js("kompas_datepick.mjs")
    finally:
        os.environ.pop("KOMPAS_DATEPICK_JS", None)
        os.environ.pop("KOMPAS_AGRID_JS", None)
