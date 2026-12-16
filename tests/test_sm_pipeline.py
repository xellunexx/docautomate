"""Staff Management cases: apostille path, employer roles and seeding of bare candidates."""
from datetime import date, timedelta
from pathlib import Path

import pytest

from docautomate import pipeline, render
from docautomate import schedule as sched
from docautomate.db import connect

TODAY = date(2026, 11, 26)


@pytest.fixture(autouse=True)
def no_pdf(monkeypatch):
    monkeypatch.setattr(render, "to_pdf", lambda files, outdir: {})


def _w(**kw):
    base = {"status": "Нов", "visa_type": "3 години", "employer_id": 1, "position_id": 1,
            "created_at": "2026-11-26 10:00:00", "status_changed_at": None, "residence_until": None}
    return {**base, **kw}


def test_sm_path_has_apostille_and_sc_path_is_unchanged():
    assert pipeline.path_for("3 години") == sched.STATUSES
    assert pipeline.path_for("3 години", family="sm") == (
        "Нов", "Подаден за апостил", "Готови документи", "Подаден Миграция", "Подаден АЗ",
        "Получено разрешение", "Интервю за виза", "Преминал интервю", "Получена виза",
        "Пристигане България", "Работещ")
    assert pipeline.next_status("Нов", "3 години", family="sm") == "Подаден за апостил"
    assert pipeline.next_status("Подаден за апостил", "3 години", family="sm") == "Готови документи"
    assert "Подаден за апостил" not in pipeline.path_for("3 години")
    assert "Подаден за апостил" not in pipeline.path_for("Удължаване", family="sm")
    assert "Подаден Миграция" not in pipeline.path_for("3 месеца", family="sm")


def test_sm_apostille_step_uses_the_same_entry_checks():
    st = pipeline.plan_step(_w(position_id=None), attachments=set(), doc_plan=None, position=None,
                            family="sm", today=TODAY)
    assert st.next == "Подаден за апостил" and st.blocked
    st = pipeline.plan_step(_w(), attachments=set(), doc_plan=None, position=None, family="sm", today=TODAY)
    assert not st.blocked and [c.text for c in st.warnings] == ["Прикачен файл: Паспорт и свидетелство за съдимост"]


def test_sm_apostille_deadlines_and_stall():
    w = _w(status="Подаден за апостил", status_changed_at="2026-11-18 09:00:00")
    assert pipeline.stalled_days(w, TODAY, family="sm") == 8
    dl = pipeline.deadlines(w, TODAY, family="sm")
    texts = " | ".join(t for _, t, _ in dl)
    assert "Без движение 8 дни" in texts and "Подаден за апостил" in texts and "оранжевия праг" in texts
    assert pipeline.stalled_days(w, TODAY) is None  # the SC path does not know the SM-only stage


# Стаф Мениджмънт cases live in the Стаф Мениджмънт database, which holds only its own case types
pytestmark = pytest.mark.usefixtures("sm_instance")


def _db(app):
    return connect(Path(app.config["DATABASE"]))


def _sm_type(conn, period="3 години", ext=0):
    return conn.execute("SELECT * FROM case_type WHERE pipeline_family='sm' AND residence_period=?"
                        " AND is_extension=? ORDER BY sort_order LIMIT 1", (period, ext)).fetchone()


def test_sm_case_types_and_roles_exist_and_no_sc_type(app):
    conn = _db(app)
    try:
        sm = _sm_type(conn)
        assert sm and sm["pipeline_family"] == "sm"
        assert conn.execute("SELECT count(*) FROM case_type WHERE pipeline_family='sm'").fetchone()[0] == 3
        assert conn.execute("SELECT count(*) FROM case_type WHERE pipeline_family='sc'").fetchone()[0] == 0
        roles = {r["code"] for r in conn.execute("SELECT code FROM a1_employer_role")}
        assert {"employer_of_record", "client"} <= roles
        # the seeded SM mirrors can generate the same master-document set as their SC counterparts
        for row in conn.execute("SELECT id FROM case_type WHERE pipeline_family='sm'"):
            assert conn.execute("SELECT count(*) FROM case_type_template WHERE case_type_id=?",
                                (row["id"],)).fetchone()[0] > 0
    finally:
        conn.close()


def _make_sm_case(app, firm="СМ Работодател ООД"):
    conn = _db(app)
    eid = conn.execute("INSERT INTO employer (name, eik, address, rep_name) VALUES (?,?,?,?)",
                       (firm, "123456789", "София", "Иван Иванов")).lastrowid
    pid = conn.execute("INSERT INTO position (employer_id, title) VALUES (?,?)", (eid, "Общ работник")).lastrowid
    cid = conn.execute("INSERT INTO candidate (name_cyr, name_lat, passport_no) VALUES (?,?,?)",
                       ("СМ Работник", "SM Worker", "SM123")).lastrowid
    ct = _sm_type(conn)
    case_id = conn.execute('INSERT INTO "case" (candidate_id, employer_id, position_id, case_type_id, contract_months)'
                           " VALUES (?,?,?,?,36)", (cid, eid, pid, ct["id"])).lastrowid
    conn.commit()
    conn.close()
    return eid, pid, cid, case_id


def test_sm_master_template_links_are_migrated_into_existing_databases(app):
    """A database whose master-template one-time step already ran still receives the new SM mirror links."""
    from docautomate.app import install_masters

    conn = _db(app)
    conn.execute("DELETE FROM case_type_template WHERE case_type_id IN"
                 " (SELECT id FROM case_type WHERE pipeline_family='sm')")
    conn.execute("DELETE FROM applied_step WHERE name='a1_sm_master_template_links'")  # as before this version
    conn.commit()
    install_masters(conn, Path(app.config["DATA_DIR"]) / "templates")
    missing = conn.execute(
        "SELECT count(*) FROM case_type ct WHERE ct.pipeline_family='sm' AND NOT EXISTS"
        " (SELECT 1 FROM case_type_template l WHERE l.case_type_id=ct.id)").fetchone()[0]
    assert missing == 0
    conn.close()


def test_sm_case_walks_through_apostille_documents_and_filing(client, app):
    _eid, pid, cid, case_id = _make_sm_case(app)
    conn = _db(app)
    obosnovka = conn.execute("SELECT id FROM doc_template WHERE master_key='obosnovka.docx'").fetchone()["id"]
    ct = conn.execute('SELECT case_type_id FROM "case" WHERE id=?', (case_id,)).fetchone()[0]
    conn.execute("INSERT OR IGNORE INTO case_type_template VALUES (?,?)", (ct, obosnovka))
    conn.commit()
    conn.close()

    html = client.get(f"/cases/{case_id}").data.decode()
    assert "Подаден за апостил" in html and "Следваща стъпка: Подаден за апостил" in html

    r = client.post(f"/cases/{case_id}/next-step", data={"expected": "Подаден за апостил"}, follow_redirects=True)
    assert "„Нов“ → „Подаден за апостил“" in r.data.decode()
    conn = _db(app)
    assert conn.execute("SELECT status FROM a1_case_progress WHERE case_id=?", (case_id,)).fetchone()[0] == \
        "Подаден за апостил"
    conn.close()

    r = client.post(f"/cases/{case_id}/next-step", data={"expected": "Готови документи"}, follow_redirects=True)
    assert "още не може" in r.data.decode()
    conn = _db(app)
    conn.execute("UPDATE position SET obosnovka=?, dh_duties=? WHERE id=?", ("Обосновка", "Задължение", pid))
    conn.commit()
    conn.close()

    r = client.post(f"/cases/{case_id}/next-step", data={"expected": "Готови документи"}, follow_redirects=True)
    assert "„Подаден за апостил“ → „Готови документи“" in r.data.decode()
    conn = _db(app)
    assert conn.execute("SELECT count(*) FROM generation WHERE case_id=?", (case_id,)).fetchone()[0] == 1
    assert conn.execute("SELECT status FROM a1_case_progress WHERE case_id=?", (case_id,)).fetchone()[0] == \
        "Готови документи"
    conn.close()

    r = client.post(f"/cases/{case_id}/progress",
                    data={"in_no": "СМ-1", "filed_date": "20.11.2026"}, follow_redirects=True)
    assert "Графикът на случая е записан" in r.data.decode()
    r = client.post(f"/cases/{case_id}/next-step", data={"expected": "Подаден Миграция"}, follow_redirects=True)
    assert "„Готови документи“ → „Подаден Миграция“" in r.data.decode()
    conn = _db(app)
    hist = [r[0] for r in conn.execute("SELECT new_status FROM a1_case_status_history WHERE case_id=? ORDER BY id",
                                       (case_id,))]
    assert hist == ["Подаден за апостил", "Готови документи", "Подаден Миграция"]
    assert conn.execute("SELECT count(*) FROM generation WHERE case_id=?", (case_id,)).fetchone()[0] == 2
    row = conn.execute("SELECT in_no, filed_date FROM a1_case_progress WHERE case_id=?", (case_id,)).fetchone()
    assert tuple(row) == ("СМ-1", "2026-11-20")
    conn.close()


def test_sm_case_progress_feeds_document_context(app):
    """The SM control sheet uses the case schedule, not stale worker-global schedule fields."""
    from docautomate import case_pipeline
    from docautomate.context import build_context

    _eid, _pid, cid, case_id = _make_sm_case(app, "СМ Контекст ООД")
    conn = _db(app)
    conn.execute("UPDATE candidate SET in_no=?, filed_date=? WHERE id=?", ("СТАР-1", "2020-01-01", cid))
    case_pipeline.ensure_progress(conn, case_id)
    case_pipeline.update_schedule(conn, case_id, {"in_no": "СМ-77", "filed_date": "2026-11-20"})
    conn.commit()
    ctx = build_context(conn, case_id)
    assert ctx["case"]["reg_no"] == "СМ-77"
    assert ctx["case"]["reg_date"] == "20.11.2026"
    conn.close()


def test_sm_case_employer_roles_can_be_linked_and_removed(client, app):
    _eid, _pid, _cid, case_id = _make_sm_case(app, "СМ Пас ООД")
    conn = _db(app)
    client_id = conn.execute("INSERT INTO employer (name) VALUES (?)", ("Клиентска Фирма ООД",)).lastrowid
    conn.commit()
    conn.close()

    r = client.post(f"/cases/{case_id}/employer-links",
                    data={"employer_id": str(client_id), "role_code": "client", "notes": "обект София"},
                    follow_redirects=True)
    html = r.data.decode()
    assert "Клиентска Фирма ООД" in html and "Клиентска фирма" in html and "обект София" in html
    conn = _db(app)
    link = conn.execute("SELECT id FROM a1_case_employer WHERE case_id=?", (case_id,)).fetchone()
    assert link
    conn.close()
    r = client.post(f"/cases/{case_id}/employer-links/{link['id']}/delete", follow_redirects=True)
    assert "Фирмената връзка е премахната" in r.data.decode()
    conn = _db(app)
    assert conn.execute("SELECT count(*) FROM a1_case_employer WHERE case_id=?", (case_id,)).fetchone()[0] == 0
    conn.close()


def test_seed_opens_sm_cases_for_bare_candidates_and_recovers_apostille(app, capsys):
    from docautomate import sm_seed

    conn = _db(app)
    eid = conn.execute("INSERT INTO employer (name) VALUES (?)", ("Преходен Работодател ООД",)).lastrowid
    ct = _sm_type(conn)
    cid = conn.execute(
        "INSERT INTO candidate (name_cyr, name_lat, passport_no, notes) VALUES (?,?,?,?)",
        ("Апостил Работник", "Apostil Worker", "AP1", "Статус в Airtable: Подаден за апостил\nДата подадане: 27.11.2026"),
    ).lastrowid
    other = conn.execute("INSERT INTO candidate (name_cyr, passport_no) VALUES (?,?)", ("Друг Работник", "AP2")).lastrowid
    conn.commit()
    db_path = Path(app.config["DATABASE"])
    conn.close()

    rc = sm_seed.main(["--database", str(db_path), "--employer-id", str(eid), "--case-type-id", str(ct["id"]),
                       "--candidate-id", str(cid), "--candidate-id", str(other)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "отворени: 2" in out
    conn = _db(app)
    rows = conn.execute(
        'SELECT c.id, c.candidate_id, c.employer_id, p.status FROM "case" c'
        " JOIN a1_case_progress p ON p.case_id=c.id WHERE c.candidate_id IN (?,?) ORDER BY c.candidate_id",
        (cid, other)).fetchall()
    assert len(rows) == 2 and all(r["employer_id"] == eid for r in rows)
    assert rows[0]["status"] == "Подаден за апостил" and rows[1]["status"] == "Нов"
    # the seed links the case, but does not take over the worker-profile fields (A2's lane)
    assert conn.execute("SELECT employer_id FROM candidate WHERE id=?", (cid,)).fetchone()[0] is None
    before = conn.execute('SELECT count(*) FROM "case"').fetchone()[0]
    conn.close()

    rc = sm_seed.main(["--database", str(db_path), "--employer-id", str(eid), "--case-type-id", str(ct["id"]),
                       "--candidate-id", str(cid)])
    assert rc == 0 and "пропуснати (вече имат случай): 1" in capsys.readouterr().out
    conn = _db(app)
    assert conn.execute('SELECT count(*) FROM "case"').fetchone()[0] == before
    conn.close()


def test_seed_dry_run_rolls_back_case_creation(app, capsys):
    from docautomate import sm_seed

    conn = _db(app)
    eid = conn.execute("INSERT INTO employer (name) VALUES (?)", ("Преходен Две ООД",)).lastrowid
    ct = _sm_type(conn)
    cid = conn.execute("INSERT INTO candidate (name_cyr, passport_no) VALUES (?,?)", ("Сух Работник", "DRY1")).lastrowid
    conn.commit()
    db_path = Path(app.config["DATABASE"])
    conn.close()
    rc = sm_seed.main(["--database", str(db_path), "--employer-id", str(eid), "--case-type-id", str(ct["id"]),
                       "--candidate-id", str(cid), "--dry-run"])
    assert rc == 0 and "проба" in capsys.readouterr().out
    conn = _db(app)
    assert conn.execute('SELECT count(*) FROM "case" WHERE candidate_id=?', (cid,)).fetchone()[0] == 0
    conn.close()
