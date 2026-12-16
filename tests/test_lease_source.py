"""Leasing D1: one database, one reader. lease_source.py is the only leasing module that reads the worker tables;
no leasing module writes them; a new worker in the base appears in leasing at once."""
import re
from pathlib import Path

from test_lease_portal import db, lapp, seed, staff  # noqa: F401  (fixtures)

PKG = Path(__file__).resolve().parent.parent / "docautomate"
# the base's personal data about a worker
WORKER_TABLES = ("candidate", "country", "attachment", "a1_case_progress", "a2_employment_history", "status_history",
                 "sync_state")


def _sql(text: str) -> str:
    """The SQL in a module: string literals only (comments and docstrings may name tables)."""
    return " ".join(re.findall(r'"((?:[^"\\]|\\.)*)"', text))


def test_only_lease_source_reads_the_worker_tables_and_no_leasing_module_writes_them():
    problems = []
    for f in sorted(PKG.glob("lease_*.py")):
        sql = _sql(f.read_text(encoding="utf-8"))
        for t in WORKER_TABLES:
            if re.search(rf"\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+\"?{t}\b", sql, re.I):
                problems.append(f"{f.name} writes {t}")
            if f.name != "lease_source.py" and re.search(rf"\b(FROM|JOIN)\s+\"?{t}\b", sql, re.I):
                problems.append(f"{f.name} reads {t}")
    assert not problems, problems


def test_a_new_worker_in_the_base_appears_in_leasing_at_once(lapp, staff):  # noqa: F811
    seed(lapp)
    conn = db(lapp)
    cid = conn.execute("INSERT INTO candidate (name_lat, name_cyr, status) VALUES ('Dipak Gurung', 'Дипак Гурунг', 'Изпратен легализация')").lastrowid
    conn.commit()
    conn.close()
    page = staff.get("/leasing/workers").get_data(as_text=True)
    assert "Dipak Gurung" in page and "Подготовка документи" in page
    assert staff.get(f"/leasing/workers/{cid}").status_code == 200


def test_the_documents_stage_of_a_staff_management_case_wins_over_the_worker_status(lapp):  # noqa: F811
    from docautomate import lease_source
    ns = seed(lapp)
    conn = db(lapp)
    # the leasing test app is a Стаф Консултинг database, which holds no Стаф Мениджмънт type of its own
    ct = conn.execute("INSERT INTO case_type (name, residence_period, pipeline_family) VALUES"
                      " ('СМ вид', '3 години', 'sm')").lastrowid
    case_id = conn.execute('INSERT INTO "case" (candidate_id, employer_id, case_type_id) VALUES (?,?,?)',
                           (ns.ramesh, ns.eor, ct)).lastrowid
    conn.execute("INSERT INTO a1_case_progress (case_id, status, arrival_date, residence_until) VALUES (?,?,?,?)",
                 (case_id, "Получена виза", "2027-02-01", "2029-02-01"))
    conn.commit()
    w = lease_source.worker(conn, ns.ramesh)
    assert (w.stage, w.arrival_date, w.residence_until) == ("Получена виза", "2027-02-01", "2029-02-01")
    assert lease_source.worker(conn, ns.sunita).stage == "Работещ"     # no SM case: the worker's own status
    fields = set(w.__dataclass_fields__)
    assert not fields & {"passport_no", "phone", "address_bg", "lnch", "residence_address", "notes"}
    conn.close()


def test_the_cv_leaves_out_the_free_text_notes(lapp):  # noqa: F811
    from docautomate import lease_source
    ns = seed(lapp)
    conn = db(lapp)
    conn.execute("INSERT INTO a2_employment_history (candidate_id, employer_name, position_title, location, description,"
                 " source) VALUES (?, 'Ресторант в Катманду', 'готвач', 'Катманду', 'напуснал заради заплатата', 'разговор')",
                 (ns.ramesh,))
    conn.commit()
    cv = lease_source.cv(conn, ns.ramesh)
    assert cv == [{"employer_name": "Ресторант в Катманду", "position_title": "готвач", "location": "Катманду",
                   "start_date": None, "end_date": None}]
    conn.close()
