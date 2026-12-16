"""Tests for canonical employer upsert and idempotent Staff Management worker batch import."""
import csv
import json
from pathlib import Path

import pytest

from docautomate import sm_import
from docautomate.context import build_context
from docautomate.db import connect

SPEC = sm_import.EmployerSpec(
    name="Тест Логистикс ЕООД",
    eik="201234567",
    address='гр. София (1000), р-н Средец, "Примерна" 12',
    rep_name="Иван Петров Георгиев",
    rep_egn="9001011234",
    rep_role="управител",
    rep_gender="M",
)


# the Стаф Мениджмънт import runs on the Стаф Мениджмънт database, which holds only its own case types
pytestmark = pytest.mark.usefixtures("sm_instance")


def _db(app):
    return connect(Path(app.config["DATABASE"]))


def _write_csv(path: Path, rows: list[dict]) -> Path:
    fields = ["Име", "Статус", "Паспорт и свидетелство", "Име лат.", "Дата на раждане",
              "Номер паспорт", "Дата апостил", "Invitation letter", "Документи"]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for row in rows:
            w.writerow({k: row.get(k, "") for k in fields})
    return path


SAMPLE_ROWS = [
    {"Име": "Рана Бикас", "Статус": "Нов", "Име лат.": "Rana Bikas",
     "Дата на раждане": "6/25/1993", "Номер паспорт": "PA1000001"},
    {"Име": "Тапа Суман", "Статус": "Подаден за апостил", "Име лат.": "Thapa Suman",
     "Дата на раждане": "12/14/1989", "Номер паспорт": "РА1000002", "Дата апостил": "11/27/2026"},
    {"Име": "Гурунг Бимал", "Статус": "Изпратен легализация", "Име лат.": "Gurung Bimal",
     "Дата на раждане": "5/13/2004", "Номер паспорт": "PA1000003"},
]


def test_import_creates_canonical_employer_workers_and_sm_cases_and_is_idempotent(app, tmp_path, capsys):
    db_path = Path(app.config["DATABASE"])
    csv_path = _write_csv(tmp_path / "batch.csv", SAMPLE_ROWS)
    emp_json = tmp_path / "emp.json"
    emp_json.write_text(json.dumps({
        "name": SPEC.name, "eik": SPEC.eik, "address": SPEC.address,
        "rep_name": SPEC.rep_name, "rep_egn": SPEC.rep_egn,
        "rep_role": SPEC.rep_role, "rep_gender": SPEC.rep_gender,
    }, ensure_ascii=False), encoding="utf-8")

    # Dry run uses an in-memory copy, leaves the disk DB untouched, verifies invariants, and never leaks EGN
    before_bytes = db_path.read_bytes()
    rc = sm_import.main(["--database", str(db_path), "--csv", str(csv_path),
                         "--employer-json", str(emp_json), "--dry-run", "--verify"])
    out = capsys.readouterr().out
    assert rc == 0 and "ПРОБА" in out and SPEC.rep_egn not in out
    assert '"ok": true' in out and '"employer_rep_egn_masked": "******1234"' in out
    assert db_path.read_bytes() == before_bytes
    conn = _db(app)
    assert conn.execute("SELECT count(*) FROM employer").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM candidate").fetchone()[0] == 0
    conn.close()

    # First live run
    rc = sm_import.main(["--database", str(db_path), "--csv", str(csv_path),
                         "--employer-json", str(emp_json), "--verify"])
    out = capsys.readouterr().out
    assert rc == 0 and SPEC.rep_egn not in out
    assert "Работници: 3 нови, 0 свързани" in out and "SM случаи: 3 нови, 0 съществуващи" in out

    conn = _db(app)
    emps = conn.execute("SELECT * FROM employer").fetchall()
    assert len(emps) == 1
    emp = emps[0]
    assert (emp["name"], emp["eik"], emp["address"], emp["rep_name"], emp["rep_egn"], emp["rep_role"], emp["rep_gender"]) == (
        SPEC.name, SPEC.eik, SPEC.address, SPEC.rep_name, SPEC.rep_egn, SPEC.rep_role, SPEC.rep_gender
    )
    workers = conn.execute("SELECT * FROM candidate WHERE employer_id=? ORDER BY id", (emp["id"],)).fetchall()
    assert len(workers) == 3
    # Apostille status is recovered in a1_case_progress while candidate status stays valid SC status
    stages = {
        r["name_cyr"]: r["sm_status"]
        for r in conn.execute(
            'SELECT ca.name_cyr, p.status AS sm_status FROM "case" c'
            " JOIN candidate ca ON ca.id=c.candidate_id"
            " JOIN a1_case_progress p ON p.case_id=c.id"
            " WHERE c.employer_id=?", (emp["id"],)
        )
    }
    assert stages == {"Рана Бикас": "Нов", "Тапа Суман": "Подаден за апостил", "Гурунг Бимал": "Нов"}
    # Audit log never stores full EGN
    audit_dump = " ".join(
        f"{r['old_value']} {r['new_value']}"
        for r in conn.execute("SELECT old_value, new_value FROM audit_log")
    )
    assert SPEC.rep_egn not in audit_dump
    # Document context resolves canonical employer facts from the single employer record
    case_id = conn.execute('SELECT id FROM "case" WHERE employer_id=? LIMIT 1', (emp["id"],)).fetchone()[0]
    ctx = build_context(conn, case_id)
    assert ctx["employer"]["name"] == SPEC.name
    assert ctx["employer"]["eik"] == SPEC.eik
    assert ctx["employer"]["address"] == SPEC.address
    assert ctx["employer"]["rep_name"] == SPEC.rep_name
    assert ctx["employer"]["rep_egn"] == SPEC.rep_egn
    conn.close()

    # Second run is strictly idempotent: zero duplicates, zero changes
    rc = sm_import.main(["--database", str(db_path), "--csv", str(csv_path),
                         "--employer-json", str(emp_json), "--verify"])
    out = capsys.readouterr().out
    assert rc == 0 and SPEC.rep_egn not in out
    assert "Работници: 0 нови, 0 свързани" in out and "3 без промяна" in out
    assert "SM случаи: 0 нови, 3 съществуващи" in out
    conn = _db(app)
    assert conn.execute("SELECT count(*) FROM employer").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM candidate").fetchone()[0] == 3
    assert conn.execute('SELECT count(*) FROM "case"').fetchone()[0] == 3
    conn.close()


def test_import_links_existing_unlinked_workers_and_handles_cyrillic_passport_lookalikes(app):
    conn = _db(app)
    # Pre-existing bare workers (as on a database where table2 was previously imported without employer)
    cid1 = conn.execute(
        "INSERT INTO candidate (name_cyr, name_lat, birth_date, passport_no, status)"
        " VALUES ('Рана Бикас', 'Rana Bikas', '1993-06-25', 'PA1000001', 'Нов')"
    ).lastrowid
    # Stored with Latin PA while CSV has Cyrillic РА — must match, not duplicate
    cid2 = conn.execute(
        "INSERT INTO candidate (name_cyr, name_lat, birth_date, passport_no, status, notes)"
        " VALUES ('Тапа Суман', 'Thapa Suman', '1989-12-14', 'PA1000002', 'Нов', 'Статус в Airtable: Подаден за апостил')"
    ).lastrowid
    # Unrelated worker must remain completely untouched
    unrelated = conn.execute(
        "INSERT INTO candidate (name_cyr, passport_no, status) VALUES ('Чужд Работник', 'ZZ9999999', 'Нов')"
    ).lastrowid
    conn.commit()

    stats = sm_import.import_sm_batch(conn, SAMPLE_ROWS, SPEC)
    assert stats.workers_created == 1 and stats.workers_linked == 2 and stats.workers_unchanged == 0
    assert stats.cases_created == 3
    assert conn.execute("SELECT count(*) FROM candidate").fetchone()[0] == 4
    assert conn.execute("SELECT employer_id FROM candidate WHERE id=?", (cid1,)).fetchone()[0] == stats.employer_id
    assert conn.execute("SELECT employer_id FROM candidate WHERE id=?", (cid2,)).fetchone()[0] == stats.employer_id
    assert conn.execute("SELECT employer_id FROM candidate WHERE id=?", (unrelated,)).fetchone()[0] is None
    # Notes were not duplicated
    notes2 = conn.execute("SELECT notes FROM candidate WHERE id=?", (cid2,)).fetchone()[0]
    assert notes2.count("Статус в Airtable: Подаден за апостил") == 1
    assert sm_import.verify_sm_batch(conn, SPEC, SAMPLE_ROWS)["ok"] is True
    conn.close()


def test_import_rejects_bad_rows_duplicates_and_foreign_employer_conflict(app):
    conn = _db(app)
    bad_rows = [
        {"Име": "Без Паспорт", "Име лат.": "No Passport", "Дата на раждане": "6/25/1993", "Номер паспорт": ""},
        {"Име": "Лоша Дата", "Име лат.": "Bad Date", "Дата на раждане": "99/99/1999", "Номер паспорт": "PA5555555"},
    ]
    with pytest.raises(sm_import.BatchImportError) as exc:
        sm_import.import_sm_batch(conn, bad_rows, SPEC)
    assert len(exc.value.bad_rows) == 2
    assert conn.execute("SELECT count(*) FROM employer").fetchone()[0] == 0

    dup_csv = [
        {"Име": "Първи", "Име лат.": "First", "Дата на раждане": "6/25/1993", "Номер паспорт": "PA7777777"},
        {"Име": "Втори", "Име лат.": "Second", "Дата на раждане": "5/13/2004", "Номер паспорт": "РА7777777"},
    ]
    with pytest.raises(sm_import.BatchImportError) as exc2:
        sm_import.import_sm_batch(conn, dup_csv, SPEC)
    assert "дублиран паспорт" in exc2.value.bad_rows[0]

    # Foreign employer conflict aborts without overwriting
    other_eid = conn.execute("INSERT INTO employer (name, eik) VALUES ('ДРУГА ФИРМА ООД', '111222333')").lastrowid
    conn.execute(
        "INSERT INTO candidate (name_cyr, passport_no, employer_id) VALUES ('Рана Бикас', 'PA1000001', ?)",
        (other_eid,),
    )
    conn.commit()
    with pytest.raises(sm_import.BatchImportError, match="друг работодател"):
        sm_import.import_sm_batch(conn, SAMPLE_ROWS, SPEC)
    assert conn.execute("SELECT employer_id FROM candidate WHERE passport_no='PA1000001'").fetchone()[0] == other_eid
    conn.close()


def test_ui_displays_canonical_employer_facts_and_linked_workers(client, app):
    conn = _db(app)
    stats = sm_import.import_sm_batch(conn, SAMPLE_ROWS, SPEC)
    eid = stats.employer_id
    conn.close()

    emp_page = client.get(f"/employers/{eid}").data.decode()
    assert SPEC.name in emp_page and SPEC.eik in emp_page and SPEC.rep_name in emp_page
    assert "Работници при фирмата (3)" in emp_page and "Рана Бикас" in emp_page

    cands_page = client.get(f"/candidates?employer={eid}").data.decode()
    assert "Показани: 3" in cands_page and "Рана Бикас" in cands_page and "Тапа Суман" in cands_page

    sched_page = client.get(f"/schedule?employer={eid}").data.decode()
    assert SPEC.name in sched_page and "Рана Бикас" in sched_page

    cases_page = client.get("/cases").data.decode()
    assert "Стаф Мениджмънт – Единно разрешение – 3 години (чл. 24и)" in cases_page
    assert cases_page.count(SPEC.name) >= 3
