"""Battery group „records“: sm_import and sm_seed.

S7-01: impossible birth dates were imported. S7-03: „Дата апостил“ was validated, then dropped into the notes.
S7-05: a re-import overwrote the employer seat a person had set. S7-06: ambiguous dates were read day-first silently.
S7-07 / S7-10: the CSV's Фирма / Държава were ignored, and a name + birth date match with another passport merged two
records. S7-08 / S8-F5: imported and seeded SM cases had no position and none of the case defaults. S7-12: ЕИК / ЕГН
check digits. S7-14: sm_seed --dry-run migrated the database file."""
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from docautomate import sm_import, sm_seed
from docautomate.context import build_context
from docautomate.db import connect

SPEC = sm_import.EmployerSpec(name="Тест Логистикс ЕООД", eik="208552561", address="гр. София, ул. Седалищна 2",
                              rep_name="Иван Петров Георгиев", rep_egn="", rep_role="управител", rep_gender="M")
ROW = {"Име": "Рана Бикас", "Статус": "Нов", "Име лат.": "Rana Bikas", "Дата на раждане": "6/25/1993",
       "Номер паспорт": "PA1000001"}


# the Стаф Мениджмънт import runs on the Стаф Мениджмънт database, which holds only its own case types
pytestmark = pytest.mark.usefixtures("sm_instance")


def _db(app):
    return connect(Path(app.config["DATABASE"]))


def _bad(conn, rows, **kw):
    with pytest.raises(sm_import.BatchImportError) as exc:
        sm_import.import_sm_batch(conn, rows, SPEC, **kw)
    return exc.value


def test_future_or_child_birth_dates_and_future_apostille_dates_are_bad_rows(app):
    conn = _db(app)
    y = date.today().year
    err = _bad(conn, [ROW,
                      {**ROW, "Име": "Бъдещ", "Номер паспорт": "PA1000002", "Дата на раждане": f"3/15/{y + 5}"},
                      {**ROW, "Име": "Дете", "Номер паспорт": "PA1000003", "Дата на раждане": f"3/15/{y - 4}"},
                      {**ROW, "Име": "Апостил", "Номер паспорт": "PA1000004", "Дата апостил": f"1/1/{y + 73}"}])
    text = " ".join(err.bad_rows)
    assert len(err.bad_rows) == 3 and "в бъдещето" in text and "под 18" in text
    assert conn.execute("SELECT count(*) FROM candidate").fetchone()[0] == 0
    conn.close()


def test_the_apostille_date_goes_to_its_column_not_to_the_notes(app):
    conn = _db(app)
    stats = sm_import.import_sm_batch(conn, [{**ROW, "Статус": "Подаден за апостил", "Дата апостил": "11/27/2026"}],
                                      SPEC, today=date(2026, 12, 14))
    assert stats.workers_created == 1
    row = conn.execute("SELECT apostille_date, notes FROM candidate").fetchone()
    assert row["apostille_date"] == "2026-11-27" and "Дата апостил" not in (row["notes"] or "")
    conn.close()


def test_dates_that_read_both_ways_stop_the_import_until_the_format_is_given(app):
    conn = _db(app)
    rows = [{**ROW, "Дата на раждане": "3/4/1990"}]
    err = _bad(conn, rows)
    assert "--date-format" in str(err)
    sm_import.import_sm_batch(conn, rows, SPEC, date_format="mdy")
    assert conn.execute("SELECT birth_date FROM candidate").fetchone()[0] == "1990-03-04"
    conn.close()


def test_a_stored_employer_fact_is_not_overwritten_without_update_employer(app):
    conn = _db(app)
    sm_import.import_sm_batch(conn, [ROW], SPEC)
    conn.execute("UPDATE employer SET address='гр. София, бул. Обектен 117'")   # e.g. set_workplace --seat
    conn.commit()
    err = _bad(conn, [ROW])
    assert "--update-employer" in str(err) and any("address" in b for b in err.bad_rows)
    assert conn.execute("SELECT address FROM employer").fetchone()[0] == "гр. София, бул. Обектен 117"
    stats = sm_import.import_sm_batch(conn, [ROW], SPEC, update_employer=True)
    assert stats.employer_action == "updated"
    assert conn.execute("SELECT address FROM employer").fetchone()[0] == SPEC.address
    conn.close()


def test_firm_country_and_position_columns_are_compared_kept_or_mapped(app):
    conn = _db(app)
    kgz = conn.execute("SELECT name FROM country WHERE iso3='KGZ'").fetchone()[0]
    stats = sm_import.import_sm_batch(conn, [{**ROW, "Фирма": "Друга Фирма ООД", "Позиция": "Готвач",
                                              "Държава": kgz}], SPEC)
    assert any("Друга Фирма ООД" in w for w in stats.warnings)
    row = conn.execute("SELECT notes, citizenship_id FROM candidate").fetchone()
    assert "Фирма в източника: Друга Фирма ООД" in row["notes"] and "Позиция в източника: Готвач" in row["notes"]
    assert row["citizenship_id"] == conn.execute("SELECT id FROM country WHERE iso3='KGZ'").fetchone()[0]
    conn.close()


def test_a_name_and_birth_date_match_with_another_passport_is_refused(app):
    conn = _db(app)
    conn.execute("INSERT INTO candidate (name_cyr, birth_date, passport_no) VALUES ('Рана Бикас', '1993-06-25',"
                 " 'PA2000003')")
    conn.commit()
    err = _bad(conn, [{**ROW, "Номер паспорт": "ZZ9999999"}])
    assert "друг номер на паспорт" in str(err)
    assert conn.execute("SELECT passport_no FROM candidate").fetchall()[0][0] == "PA2000003"
    conn.close()


def test_imported_sm_cases_get_the_case_defaults_and_the_employers_only_position(app):
    conn = _db(app)
    eid = conn.execute("INSERT INTO employer (name, eik, address, rep_name, rep_gender) VALUES (?,?,?,?,?)",
                       (SPEC.name, SPEC.eik, SPEC.address, SPEC.rep_name, "M")).lastrowid
    pid = conn.execute("INSERT INTO position (employer_id, title, nkpd, salary) VALUES (?, 'Общ работник',"
                       " '96220001', '660')", (eid,)).lastrowid
    conn.commit()
    sm_import.import_sm_batch(conn, [ROW], SPEC)
    case = conn.execute('SELECT * FROM "case"').fetchone()
    assert case["position_id"] == pid
    assert (case["probation_months"], case["notice_months"], case["leave_days"], case["doc_city"]) == (6, 3, 20, "София")
    ctx = build_context(conn, case["id"])
    assert ctx["case"]["salary"] == "660.00" and ctx["position"]["nkpd"] == "96220001"
    conn.close()


def test_employer_check_digits_are_reported():
    assert sm_import.eik_valid("208552561") and not sm_import.eik_valid("208552562")
    assert sm_import.egn_valid("7501010010") and sm_import.egn_gender("7501010010") == "F"
    assert not sm_import.egn_valid("9913991234")
    spec = sm_import.EmployerSpec(name="Х", eik="208552562", address="а", rep_name="б", rep_egn="7501010010",
                                  rep_gender="M")
    warns = spec.warnings()
    assert any("ЕИК" in w for w in warns) and any("пол" in w for w in warns)
    assert SPEC.warnings() == []


def test_sm_seed_dry_run_changes_no_byte_and_seeded_cases_get_the_defaults(app, capsys):
    db_path = Path(app.config["DATABASE"])
    conn = _db(app)
    eid = conn.execute("INSERT INTO employer (name, eik, address) VALUES ('СМ ЕООД', '208552561', 'гр. София')"
                       ).lastrowid
    pid = conn.execute("INSERT INTO position (employer_id, title) VALUES (?, 'Общ работник')", (eid,)).lastrowid
    conn.execute("INSERT INTO candidate (name_cyr, passport_no) VALUES ('Без Случай', 'PA3000001')")
    ct = conn.execute("SELECT id FROM case_type WHERE pipeline_family='sm' ORDER BY sort_order, id LIMIT 1"
                      ).fetchone()[0]
    conn.commit()
    conn.close()
    sqlite3.connect(str(db_path)).execute("PRAGMA user_version=777").connection.commit()  # marker of the file
    before = db_path.read_bytes()
    args = ["--database", str(db_path), "--employer-id", str(eid), "--case-type-id", str(ct), "--all-caseless"]
    assert sm_seed.main([*args, "--dry-run"]) == 0
    assert db_path.read_bytes() == before
    assert sm_seed.main(args) == 0
    conn = _db(app)
    case = conn.execute('SELECT * FROM "case"').fetchone()
    assert case["position_id"] == pid and case["probation_months"] == 6 and case["leave_days"] == 20
    conn.close()
