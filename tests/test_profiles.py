"""Worker profile, Nepal employment history and Bulgaria assignment-chain tests (agent A2)."""
import sqlite3
from pathlib import Path

import pytest

from docautomate.db import connect
from docautomate.profiles import assignment_rows, overlap_ids
from test_app import _employer, _id_from, _setup_case


def _db(app):
    return connect(Path(app.config["DATABASE"]))


def _one_id(app, sql, *args):
    conn = _db(app)
    value = conn.execute(sql, args).fetchone()[0]
    conn.close()
    return value


def test_worker_profile_renders_bare_candidate_without_errors(client, app):
    conn = _db(app)
    cid = conn.execute("INSERT INTO candidate (name_cyr) VALUES ('')").lastrowid
    conn.commit()
    conn.close()
    r = client.get(f"/workers/{cid}/profile")
    html = r.data.decode()
    assert r.status_code == 200
    assert "Трудов профил" in html
    assert "Все още няма въведена работа в Непал" in html
    assert "Все още няма разпределение в България" in html
    assert "Няма файлове" in html


def test_worker_profile_renders_complete_chain_data(client, app):
    eid, pid, cid, _case_id = _setup_case(client, app)
    r = client.post(f"/workers/{cid}/history/new", data={
        "employer_name": "Хималая Треъд", "position_title": "готвач", "location": "Катманду",
        "start_date": "01.02.2019", "end_date": "31.01.2022", "description": "Работа в кухня",
        "source": "разговор"})
    assert r.status_code == 302
    r = client.post(f"/workers/{cid}/assignments/new", data={
        "employer_id": str(eid), "client_employer_id": str(eid), "position_id": str(pid),
        "start_date": "01.03.2026", "wage_basis": "1200", "wage_currency": "лв", "wage_period": "месечно",
        "hours_per_week": "40", "payroll_notes": "без изчисления", "notes": "първо разпределение"})
    assert r.status_code == 302
    html = client.get(f"/workers/{cid}/profile").data.decode()
    assert "Тестова Анна" in html and "Хималая Треъд" in html and "Катманду" in html
    assert "ТЕСТ ЕООД" in html and "Общ работник" in html and "текущо" in html
    assert "1200" in html and "първо разпределение" in html


def test_employment_history_crud_and_date_order_rule(client, app):
    eid, pid, cid, _case_id = _setup_case(client, app)
    bad = client.post(f"/workers/{cid}/history/new", data={
        "employer_name": "Грешен период", "start_date": "10.05.2022", "end_date": "09.05.2022"})
    assert bad.status_code == 200 and "не може да е преди началната дата" in bad.data.decode()
    assert _one_id(app, "SELECT count(*) FROM a2_employment_history") == 0

    freeform = client.post(f"/workers/{cid}/history/new", data={
        "description": "Работа в шивашки цех; името на фирмата не се помни"})
    assert freeform.status_code == 302
    free_id = _one_id(app, "SELECT id FROM a2_employment_history")
    assert _one_id(app, "SELECT employer_name FROM a2_employment_history WHERE id=?", free_id) == ""
    deleted_freeform = client.post(f"/workers/{cid}/history/{free_id}/delete")
    assert deleted_freeform.status_code == 302
    assert _one_id(app, "SELECT count(*) FROM a2_employment_history") == 0

    created = client.post(f"/workers/{cid}/history/new", data={
        "employer_name": "Първа фирма", "position_title": "работник", "location": "Покхара",
        "start_date": "01.01.2020", "end_date": "31.12.2021", "description": "складова работа"})
    assert created.status_code == 302
    hid = _one_id(app, "SELECT id FROM a2_employment_history")
    assert _one_id(app, "SELECT start_date FROM a2_employment_history WHERE id=?", hid) == "2020-01-01"

    edited = client.post(f"/workers/{cid}/history/{hid}/edit", data={
        "employer_name": "Първа фирма променена", "position_title": "шофьор", "location": "Катманду",
        "start_date": "01.01.2020", "end_date": "", "description": "нова бележка", "source": "автобиография"})
    assert edited.status_code == 302
    assert _one_id(app, "SELECT employer_name FROM a2_employment_history WHERE id=?", hid) == "Първа фирма променена"
    assert _one_id(app, "SELECT end_date IS NULL FROM a2_employment_history WHERE id=?", hid) == 1

    deleted = client.post(f"/workers/{cid}/history/{hid}/delete")
    assert deleted.status_code == 302
    assert _one_id(app, "SELECT count(*) FROM a2_employment_history") == 0
    conn = _db(app)
    audit = conn.execute("SELECT action, label, field, old_value, new_value FROM audit_log"
                         " WHERE entity='a2_employment_history'").fetchall()
    conn.close()
    assert {"create", "update", "delete"} <= {r["action"] for r in audit}
    assert any("Тестова Анна" in r["label"] for r in audit)
    assert any(r["field"] == "employer_name" and r["new_value"] == "Първа фирма променена" for r in audit)


def test_assignment_crud_and_board_filtering(client, app):
    eid, pid, cid, _case_id = _setup_case(client, app)
    created = client.post(f"/workers/{cid}/assignments/new", data={
        "employer_id": str(eid), "client_employer_id": "", "position_id": str(pid),
        "position_title": "", "start_date": "01.01.2026", "end_date": "", "wage_basis": "15",
        "wage_currency": "лв", "wage_period": "на час", "hours_per_week": "40", "notes": "начало"})
    assert created.status_code == 302
    aid = _one_id(app, "SELECT id FROM a2_assignment")
    assert _one_id(app, "SELECT client_employer_id IS NULL FROM a2_assignment WHERE id=?", aid) == 1

    board = client.get(f"/assignments?employer={eid}&worker={cid}").data.decode()
    assert "Тестова Анна" in board and "ТЕСТ ЕООД" in board and "продължава" in board
    profile = client.get(f"/workers/{cid}/profile").data.decode()
    assert "на час" in profile and "начало" in profile

    edited = client.post(f"/assignments/{aid}/edit", data={
        "employer_id": str(eid), "client_employer_id": str(eid), "position_id": "",
        "position_title": "линейна позиция", "start_date": "01.01.2026", "end_date": "31.12.2026",
        "wage_basis": "1300", "wage_currency": "лв", "wage_period": "на седмица", "hours_per_week": "40",
        "payroll_notes": "аванс по уговорка", "notes": "променено"})
    assert edited.status_code == 302
    assert _one_id(app, "SELECT position_title FROM a2_assignment WHERE id=?", aid) == "линейна позиция"
    assert _one_id(app, "SELECT end_date FROM a2_assignment WHERE id=?", aid) == "2026-12-31"
    assert _one_id(app, "SELECT wage_period FROM a2_assignment WHERE id=?", aid) == "на седмица"

    deleted = client.post(f"/assignments/{aid}/delete")
    assert deleted.status_code == 302
    assert _one_id(app, "SELECT count(*) FROM a2_assignment") == 0
    conn = _db(app)
    audit = conn.execute("SELECT action, label, field, new_value FROM audit_log"
                         " WHERE entity='a2_assignment'").fetchall()
    conn.close()
    assert {"create", "update", "delete"} <= {r["action"] for r in audit}
    assert any("Тестова Анна" in r["label"] and "разпределение" in r["label"] for r in audit)
    assert any(r["field"] == "position_title" and r["new_value"] == "линейна позиция" for r in audit)


def test_assignment_position_scope_is_neutral_and_bad_dates_rejected(client, app):
    eid, pid, cid, _case_id = _setup_case(client, app)
    other_resp = client.post("/employers/new", data=_employer("ДРУГА ФИРМА ООД"))
    other = _id_from(other_resp)
    missing_employer = client.post(f"/workers/{cid}/assignments/new", data={"start_date": "01.01.2026"})
    assert missing_employer.status_code == 200 and "задължително поле" in missing_employer.data.decode()
    missing_rows = client.post(f"/workers/{cid}/assignments/new", data={
        "employer_id": "999999", "client_employer_id": "999999", "position_id": "999999",
        "start_date": "01.01.2026"})
    assert missing_rows.status_code == 200
    assert missing_rows.data.decode().count("няма такъв запис") == 3
    assert _one_id(app, "SELECT count(*) FROM a2_assignment") == 0

    cross_position = client.post(f"/workers/{cid}/assignments/new", data={
        "employer_id": str(other), "position_id": str(pid), "start_date": "01.01.2026"})
    assert cross_position.status_code == 302
    cross_aid = _one_id(app, "SELECT id FROM a2_assignment")
    assert _one_id(app, "SELECT position_id FROM a2_assignment WHERE id=?", cross_aid) == pid
    conn = _db(app)
    conn.execute("DELETE FROM a2_assignment WHERE id=?", (cross_aid,))
    conn.commit()
    conn.close()

    bad_dates = client.post(f"/workers/{cid}/assignments/new", data={
        "employer_id": str(eid), "start_date": "10.05.2026", "end_date": "09.05.2026"})
    assert bad_dates.status_code == 200 and "не може да е преди началната дата" in bad_dates.data.decode()
    assert _one_id(app, "SELECT count(*) FROM a2_assignment") == 0

    conn = _db(app)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO a2_assignment (candidate_id, employer_id, start_date, end_date)"
                     " VALUES (?,?,?,?)", (cid, eid, "2026-05-10", "2026-05-09"))
    conn.rollback()
    conn.close()


def test_assignment_referential_integrity_rules(app):
    conn = _db(app)
    eid = conn.execute("INSERT INTO employer (name) VALUES ('ИНТЕГРИТЕТ ООД')").lastrowid
    pid = conn.execute("INSERT INTO position (employer_id, title) VALUES (?, 'тестова длъжност')", (eid,)).lastrowid
    cid = conn.execute("INSERT INTO candidate (name_cyr) VALUES ('Тестов Работник')").lastrowid
    conn.execute("INSERT INTO a2_employment_history (candidate_id, employer_name) VALUES (?, 'Непал тест')", (cid,))
    aid = conn.execute("INSERT INTO a2_assignment (candidate_id, employer_id, position_id, start_date)"
                       " VALUES (?,?,?,?)", (cid, eid, pid, "2026-01-01")).lastrowid
    conn.commit()

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM employer WHERE id=?", (eid,))
    conn.rollback()

    conn.execute("DELETE FROM position WHERE id=?", (pid,))
    conn.commit()
    assert _one_id(app, "SELECT position_id IS NULL FROM a2_assignment WHERE id=?", aid) == 1

    conn.execute("DELETE FROM candidate WHERE id=?", (cid,))
    conn.commit()
    conn.close()
    assert _one_id(app, "SELECT count(*) FROM a2_employment_history") == 0
    assert _one_id(app, "SELECT count(*) FROM a2_assignment") == 0


def test_employer_delete_prechecks_assignment_use(client, app):
    conn = _db(app)
    eid = conn.execute("INSERT INTO employer (name) VALUES ('САМО РАЗПРЕДЕЛЕНИЕ ООД')").lastrowid
    cid = conn.execute("INSERT INTO candidate (name_cyr) VALUES ('Разпределен Работник')").lastrowid
    conn.execute("INSERT INTO a2_assignment (candidate_id, employer_id, start_date) VALUES (?,?,?)",
                 (cid, eid, "2026-01-01"))
    conn.commit()
    conn.close()
    r = client.post(f"/employers/{eid}/delete", follow_redirects=True)
    assert "не се изтрива" in r.data.decode() and "разпределения" in r.data.decode()
    assert _one_id(app, "SELECT count(*) FROM employer WHERE id=?", eid) == 1


def test_employer_delete_prechecks_case_role_use(client, app):
    conn = _db(app)
    main_id = conn.execute("INSERT INTO employer (name) VALUES ('ОСНОВЕН РАБОТОДАТЕЛ ООД')").lastrowid
    linked_id = conn.execute("INSERT INTO employer (name) VALUES ('САМО КЛИЕНТСКА РОЛЯ ООД')").lastrowid
    cid = conn.execute("INSERT INTO candidate (name_cyr) VALUES ('Работник Случай')").lastrowid
    ct = conn.execute("SELECT id FROM case_type ORDER BY id LIMIT 1").fetchone()[0]
    case_id = conn.execute('INSERT INTO "case" (candidate_id, employer_id, case_type_id) VALUES (?,?,?)',
                           (cid, main_id, ct)).lastrowid
    conn.execute("INSERT INTO a1_case_employer (case_id, employer_id, role_code) VALUES (?,?, 'client')",
                 (case_id, linked_id))
    conn.commit()
    conn.close()
    r = client.post(f"/employers/{linked_id}/delete", follow_redirects=True)
    assert "не се изтрива" in r.data.decode() and "фирмени роли по случаи" in r.data.decode()
    assert _one_id(app, "SELECT count(*) FROM employer WHERE id=?", linked_id) == 1


def test_current_assignment_query_filters_and_overlap_flags(client, app):
    eid, pid, cid, _case_id = _setup_case(client, app)
    other_resp = client.post("/employers/new", data=_employer("ОБЕКТНА ФИРМА ООД"))
    client_id = _id_from(other_resp)
    conn = _db(app)
    current = conn.execute(
        "INSERT INTO a2_assignment (candidate_id, employer_id, client_employer_id, start_date, end_date)"
        " VALUES (?,?,?,?,NULL)", (cid, eid, client_id, "2026-01-01")).lastrowid
    overlap = conn.execute(
        "INSERT INTO a2_assignment (candidate_id, employer_id, client_employer_id, start_date, end_date)"
        " VALUES (?,?,?,?,NULL)", (cid, eid, eid, "2026-06-01")).lastrowid
    conn.execute("INSERT INTO a2_assignment (candidate_id, employer_id, start_date, end_date) VALUES (?,?,?,?)",
                 (cid, eid, "2025-01-01", "2025-12-31"))
    conn.execute("INSERT INTO a2_assignment (candidate_id, employer_id, start_date, end_date) VALUES (?,?,?,?)",
                 (cid, eid, "2027-01-01", "2027-12-31"))
    conn.commit()

    rows = assignment_rows(conn, on_date="2026-06-15")
    assert {r["id"] for r in rows} == {current, overlap}
    assert overlap_ids(rows) == {current, overlap}
    filtered = assignment_rows(conn, employer_id=client_id, on_date="2026-06-15")
    assert [r["id"] for r in filtered] == [current]
    assert assignment_rows(conn, employer_id=client_id, on_date="2026-06-15", firm_role="employer_of_record") == []
    assert [r["id"] for r in assignment_rows(conn, employer_id=client_id, on_date="2026-06-15",
                                             firm_role="client")] == [current]
    worker_rows = assignment_rows(conn, worker_id=cid, include_all=True)
    assert len(worker_rows) == 4
    conn.close()

    board = client.get("/assignments").data.decode()
    assert "припокриване" in board and "overlap-row" in board

    filtered_board = client.get(f"/assignments?employer={client_id}").data.decode()
    assert "ОБЕКТНА ФИРМА ООД" in filtered_board
    assert filtered_board.count('class="overlap-row"') == 1
    assert "припокриване" in filtered_board
