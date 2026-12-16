"""Стаф Мениджмънт: worker status „Подаден за апостил“ and the column „Дата апостил“.

The SM instance (DOCAUTOMATE_PORTAL_KEY=stafconsult) gets the status right after „Нов“ and a date column that
is filled with today's date the first time the status is set. Staff Consulting keeps its lists unchanged."""
import io
from datetime import date
from pathlib import Path

import pytest

from conftest import make_user
from docautomate import help as H
from docautomate.db import connect

APOSTILLE = "Подаден за апостил"


@pytest.fixture
def sm_app(tmp_path, monkeypatch):
    from docautomate.app import create_app
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")
    monkeypatch.setenv("DOCAUTOMATE_NO_AIRTABLE", "1")
    monkeypatch.setenv("DOCAUTOMATE_NO_MAILER", "1")
    return create_app(data_dir=tmp_path / "data-sm", testing=True)


def _login(app):
    c = app.test_client()
    make_user(app, "test", "Тест Тестов", is_super=True)
    assert c.post("/login", data={"username": "test", "password": "parola-123"}).status_code == 302
    return c


@pytest.fixture
def sm_client(sm_app):
    return _login(sm_app)


def _db(app):
    return connect(Path(app.config["DATABASE"]))


def _worker(app, **cols):
    conn = _db(app)
    cols = {"name_cyr": "СМ Работник", "name_lat": "SM Worker", "passport_no": "SM123", **cols}
    cid = conn.execute(f"INSERT INTO candidate ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                       list(cols.values())).lastrowid
    conn.commit()
    conn.close()
    return cid


def _row(app, cid):
    conn = _db(app)
    try:
        return conn.execute("SELECT * FROM candidate WHERE id=?", (cid,)).fetchone()
    finally:
        conn.close()


def _status_options(html):
    import re
    m = re.search(r'<select name="status" data-help="f-status".*?</select>', html, re.S)
    return re.findall(r"<option[^>]*>([^<]+)</option>", m.group(0))


# ---------------------------------------------------------------- SM instance
def test_sm_status_list_has_apostille_right_after_new(sm_app):
    from docautomate import schedule as sched
    with sm_app.app_context():
        lst = sched.worker_statuses()
    assert lst[:3] == ("Нов", APOSTILLE, "Изпратен легализация")
    assert lst[2:] == sched.STATUSES[1:] + sched.EXTRA_STATUSES
    assert sched.THRESHOLDS[APOSTILLE] == sched.THRESHOLDS["Изпратен легализация"]
    assert APOSTILLE in sched.STATUS_COLOR


def test_sm_grid_lists_the_status_and_the_date_column(sm_client, sm_app):
    _worker(sm_app)
    html = sm_client.get("/schedule").data.decode()
    opts = _status_options(html)
    assert opts[1:4] == ["Нов", APOSTILLE, "Изпратен легализация"]
    # the column sits right after the passport number and carries help + hover text
    assert html.index('data-col="passport_no"') < html.index('data-col="apostille_date"')
    import re
    cell = re.search(r'<td[^>]*data-field="apostille_date"[^>]*>', html).group(0)    # a text cell (light grid)
    assert 'data-kind="date"' in cell and 'data-help="apostille-date"' in cell and 'title="' in cell
    keys = {c["key"] for c in H.for_user("schedule", True)["controls"]}
    assert "apostille-date" in keys
    assert "apostille-date" in {c["key"] for c in H.for_user("candidate", True)["controls"]}


def test_sm_worker_page_has_the_date_input(sm_client, sm_app):
    cid = _worker(sm_app)
    html = sm_client.get(f"/candidates/{cid}").data.decode()
    import re
    inp = re.search(r'<input[^>]*name="apostille_date"[^>]*>', html).group(0)
    assert 'data-help="apostille-date"' in inp and 'title="' in inp
    assert f"<option selected>{APOSTILLE}</option>" not in html
    assert f"<option >{APOSTILLE}</option>" in html or f"<option>{APOSTILLE}</option>" in html


def test_sm_status_change_fills_today_with_history_and_audit(sm_client, sm_app):
    cid = _worker(sm_app)
    r = sm_client.post(f"/schedule/{cid}", json={"status": APOSTILLE})
    assert r.status_code == 200, r.get_json()
    row = _row(sm_app, cid)
    assert row["status"] == APOSTILLE and row["apostille_date"] == date.today().isoformat()
    conn = _db(sm_app)
    hist = conn.execute("SELECT * FROM status_history WHERE candidate_id=?", (cid,)).fetchall()
    audit = conn.execute("SELECT * FROM audit_log WHERE entity='candidate' AND entity_id=? AND field='apostille_date'",
                         (cid,)).fetchall()
    conn.close()
    assert [h["new_status"] for h in hist] == [APOSTILLE]
    assert len(audit) == 1 and audit[0]["new_value"] == date.today().isoformat() and audit[0]["username"] == hist[0]["changed_by"] != ""
    from docautomate import forms
    assert forms.column_labels()["apostille_date"] == "Дата апостил"


def test_sm_existing_apostille_date_is_never_overwritten(sm_client, sm_app):
    cid = _worker(sm_app, apostille_date="2026-10-01")
    assert sm_client.post(f"/schedule/{cid}", json={"status": APOSTILLE}).status_code == 200
    row = _row(sm_app, cid)
    assert row["status"] == APOSTILLE and row["apostille_date"] == "2026-10-01"


def test_sm_inline_edit_of_the_apostille_date(sm_client, sm_app):
    cid = _worker(sm_app)
    r = sm_client.post(f"/schedule/{cid}", json={"apostille_date": "15.11.2026"})
    assert r.status_code == 200 and r.get_json()["values"]["apostille_date"] == "15.11.2026"
    assert _row(sm_app, cid)["apostille_date"] == "2026-11-15"
    r = sm_client.post(f"/schedule/{cid}", json={"apostille_date": "32.13.2026"})
    assert r.status_code == 422


def _xlsx_strings(data):
    import re
    import zipfile
    xml = zipfile.ZipFile(io.BytesIO(data)).read("xl/sharedStrings.xml").decode()
    return re.findall(r"<t[^>]*>([^<]*)</t>", xml)


def test_sm_xlsx_export_has_the_column(sm_client, sm_app):
    _worker(sm_app, apostille_date="2026-11-15")
    head = _xlsx_strings(sm_client.get("/schedule.xlsx").data)   # the header row is written first
    assert "Дата апостил" in head
    assert head.index("Дата апостил") == head.index("Номер паспорт") + 1


def test_sm_board_and_filters_include_the_status(sm_client, sm_app):
    _worker(sm_app, status=APOSTILLE)
    board = sm_client.get("/board").data.decode()
    assert APOSTILLE in board
    home = sm_client.get("/").data.decode()
    assert APOSTILLE in home


def test_sm_case_stage_apostille_fills_the_workers_empty_date(sm_app):
    from docautomate import case_pipeline
    cid = _worker(sm_app)
    cid2 = _worker(sm_app, apostille_date="2026-09-09")
    conn = _db(sm_app)
    eid = conn.execute("INSERT INTO employer (name, eik, address, rep_name) VALUES (?,?,?,?)",
                       ("СМ Фирма ООД", "123456789", "София", "Иван Иванов")).lastrowid
    ct = conn.execute("SELECT id FROM case_type WHERE pipeline_family='sm' ORDER BY sort_order LIMIT 1").fetchone()[0]
    case_ids = [conn.execute('INSERT INTO "case" (candidate_id, employer_id, case_type_id, contract_months)'
                             " VALUES (?,?,?,36)", (w, eid, ct)).lastrowid for w in (cid, cid2)]
    conn.commit()
    with sm_app.test_request_context():
        for case_id in case_ids:
            assert case_pipeline.set_status(conn, case_id, APOSTILLE, by="test")
        conn.commit()
    assert _row(sm_app, cid)["apostille_date"] == date.today().isoformat()
    assert _row(sm_app, cid2)["apostille_date"] == "2026-09-09"
    # the date lives on the worker only
    cols = {r[1] for r in conn.execute("PRAGMA table_info(a1_case_progress)")}
    conn.close()
    assert "apostille_date" not in cols


# ---------------------------------------------------------------- Staff Consulting stays as it was
def test_sc_has_no_apostille_status_column_or_input(client, app):
    from docautomate import schedule as sched
    cid = _worker(app)
    with app.app_context():
        assert sched.worker_statuses() == sched.ALL_STATUSES
    html = client.get("/schedule").data.decode()
    assert APOSTILLE not in html and "apostille" not in html and "апостил" not in html.lower()
    page = client.get(f"/candidates/{cid}").data.decode()
    assert "apostille" not in page and "апостил" not in page.lower()
    assert "apostille-date" not in {c["key"] for c in H.for_user("schedule", True)["controls"]}
    assert "apostille-date" not in {c["key"] for c in H.for_user("candidate", True)["controls"]}
    r = client.post(f"/schedule/{cid}", json={"status": APOSTILLE})
    assert r.status_code == 422
    r = client.post(f"/schedule/{cid}", json={"apostille_date": "15.11.2026"})
    assert _row(app, cid)["apostille_date"] is None
    assert "Дата апостил" not in _xlsx_strings(client.get("/schedule.xlsx").data)


# ---------------------------------------------------------------- general bug: unchanged off-list status
def test_saving_the_worker_page_with_an_off_list_status_works(client, app):
    """The worker-page form always posts the current status. A worker whose status is not in the list (an old
    Airtable value) could not be saved at all: the unchanged status failed validation."""
    cid = _worker(app)
    conn = _db(app)
    conn.execute("UPDATE candidate SET status='Стар статус от импорт' WHERE id=?", (cid,))
    conn.commit()
    conn.close()
    r = client.post(f"/schedule/{cid}", data={"status": "Стар статус от импорт", "in_no": "ВХ-1"})
    assert r.status_code == 302
    row = _row(app, cid)
    assert row["in_no"] == "ВХ-1" and row["status"] == "Стар статус от импорт"
    # a real change to an off-list status is still refused
    r = client.post(f"/schedule/{cid}", json={"status": "Друг непознат"})
    assert r.status_code == 422


# ---------------------------------------------------------------- review fixes
def _apostille_audit(app, cid):
    conn = _db(app)
    try:
        return conn.execute("SELECT * FROM audit_log WHERE entity='candidate' AND entity_id=? AND field='apostille_date'"
                            " ORDER BY id", (cid,)).fetchall()
    finally:
        conn.close()


def test_sm_worker_page_save_keeps_the_auto_filled_date(sm_client, sm_app):
    """The worker-page form posts the (empty) date input together with the status: the auto-filled date stays."""
    cid = _worker(sm_app)
    r = sm_client.post(f"/schedule/{cid}", data={"status": APOSTILLE, "in_no": "", "apostille_date": ""})
    assert r.status_code == 302
    row = _row(sm_app, cid)
    assert row["status"] == APOSTILLE and row["apostille_date"] == date.today().isoformat()
    audit = _apostille_audit(sm_app, cid)
    assert [a["new_value"] for a in audit] == [date.today().isoformat()]


def test_sm_posted_date_with_the_status_change_is_kept(sm_client, sm_app):
    cid = _worker(sm_app)
    r = sm_client.post(f"/schedule/{cid}", data={"status": APOSTILLE, "apostille_date": "20.11.2026"})
    assert r.status_code == 302
    row = _row(sm_app, cid)
    assert row["status"] == APOSTILLE and row["apostille_date"] == "2026-11-20"


def test_sm_invalid_status_with_a_date_writes_nothing(sm_client, sm_app):
    cid = _worker(sm_app)
    r = sm_client.post(f"/schedule/{cid}", json={"status": "Друг непознат", "apostille_date": "20.11.2026"})
    assert r.status_code == 422
    assert _row(sm_app, cid)["apostille_date"] is None


def test_sc_sm_family_case_at_apostille_writes_no_date(app):
    """A Стаф Мениджмънт type in the Стаф Консултинг database (none is seeded there any more; an old one kept for
    its cases): nothing about apostille is written."""
    from docautomate import case_pipeline
    cid = _worker(app)
    conn = _db(app)
    eid = conn.execute("INSERT INTO employer (name, eik, address, rep_name) VALUES (?,?,?,?)",
                       ("СК Фирма ООД", "987654321", "София", "Петър Петров")).lastrowid
    ct = conn.execute("INSERT INTO case_type (name, residence_period, pipeline_family) VALUES"
                      " ('Стар СМ вид', '3 години', 'sm')").lastrowid
    case_id = conn.execute('INSERT INTO "case" (candidate_id, employer_id, case_type_id, contract_months)'
                           " VALUES (?,?,?,36)", (cid, eid, ct)).lastrowid
    conn.commit()
    with app.test_request_context():
        assert case_pipeline.set_status(conn, case_id, APOSTILLE, by="test")
        conn.commit()
    conn.close()
    assert _row(app, cid)["apostille_date"] is None
    assert _apostille_audit(app, cid) == []
