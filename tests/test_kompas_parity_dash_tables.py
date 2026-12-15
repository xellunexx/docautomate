"""Turn 3 Kompas visual-parity assertions for /, /schedule, and /candidates (light-only)."""
import re
import subprocess
from pathlib import Path

from docautomate.db import connect

REPO = Path(__file__).resolve().parent.parent


def _seed_worker(app, ref_no=1, name="Иван Петров", name_lat="IVAN PETROV", status="Нов"):
    c = connect(Path(app.config["DATABASE"]))
    c.execute(
        "INSERT INTO candidate (ref_no, name_cyr, name_lat, status) VALUES (?, ?, ?, ?)",
        (ref_no, name, name_lat, status),
    )
    c.commit()


def test_dashboard_kompas_parity_kpis_sparklines_calendar_and_two_col_grid(client, app):
    _seed_worker(app, 101, "Анна Тестова", "ANNA TESTOVA", "Нов")
    r = client.get("/")
    assert r.status_code == 200
    html = r.get_data(as_text=True)

    # 6 KPI cards with preserved sheet hooks + inline sparklines
    kpis = re.findall(r'<details class="kpi[^"]*"[^>]*>', html)
    assert len(kpis) == 6
    assert html.count('class="kpi-spark"') == 6
    assert '<script src="/static/sheet.js"></script>' in html

    # 7-day calendar strip + segmented Седмица / Месец toggle
    assert 'id="calendar"' in html
    assert 'class="seg"' in html
    assert 'data-help="cal-week"' in html and "Седмица" in html
    assert 'data-help="cal-month"' in html and "Месец" in html

    # 2-col lower dashboard grid: По етапи на маршрута progress bars + read-only #waiting
    assert 'class="dash-cols"' in html
    assert "По етапи на маршрута" in html
    assert 'class="stg"' in html and 'class="stg-bar"' in html
    assert 'id="waiting"' in html

    # Light-only HTML (no dark-mode hooks)
    assert 'id="theme-toggle"' not in html
    assert 'data-theme="dark"' not in html
    assert "da-theme" not in html


def test_schedule_kompas_parity_pill_bar_density_and_table_card(client, app):
    _seed_worker(app, 102, "Борис Иванов", "BORIS IVANOV", "Подаден Миграция")
    r = client.get("/schedule")
    assert r.status_code == 200
    html = r.get_data(as_text=True)

    assert 'class="at-bar"' in html
    assert 'id="grid-density"' in html and "seg-density" in html
    assert 'data-help="density"' in html
    assert 'id="sched-chips"' in html and 'class="chips"' in html
    assert 'class="agrid-wrap" id="sched"' in html
    assert 'id="theme-toggle"' not in html
    assert 'data-theme="dark"' not in html


def test_candidates_kompas_parity_filters_and_rounded_table_card(client, app):
    _seed_worker(app, 103, "Георги Димитров", "GEORGI DIMITROV", "Получена виза")
    r = client.get("/candidates")
    assert r.status_code == 200
    html = r.get_data(as_text=True)

    assert 'class="filters workers-filters"' in html
    assert 'class="table-wrap workers-table-wrap"' in html
    assert 'class="list workers-table"' in html
    assert 'class="pill ph-visa"' in html
    assert 'id="theme-toggle"' not in html
    assert 'data-theme="dark"' not in html


def test_brand_sm_css_untouched():
    out = subprocess.check_output(
        ["git", "-C", str(REPO), "--no-pager", "diff", "--name-only", "HEAD"],
        text=True,
    )
    assert "docautomate/static/brand-sm.css" not in out.splitlines()
