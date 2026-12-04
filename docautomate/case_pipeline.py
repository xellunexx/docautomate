"""Case-centred Staff Management pipeline state.

Staff Consulting remains worker-centred. Staff Management cases keep their stage and schedule in
`a1_case_progress`, so this module is the only write/read path for that state outside the web routes.
"""
from __future__ import annotations

import sqlite3

from . import pipeline

PROGRESS_FIELDS = (
    "in_no", "filed_date", "permit_date", "visa_interview_date", "visa_date", "ticket_date",
    "arrival_date", "migration_reg_date", "lk_submit_date", "lk_pickup_date", "residence_until",
)
DATE_FIELDS = tuple(k for k in PROGRESS_FIELDS if k != "in_no")


def family_of(case_type) -> str:
    return pipeline.family_key((case_type or {}).get("pipeline_family") if isinstance(case_type, dict)
                               else (case_type["pipeline_family"] if case_type and "pipeline_family" in case_type.keys() else ""))


def visa_type_for(case_type) -> str:
    if not case_type:
        return ""
    if case_type["is_extension"]:
        return "Удължаване"
    for v in ("1 година", "3 години", "3 месеца"):
        if v in (case_type["residence_period"] or "") or v in (case_type["name"] or ""):
            return v
    return ""


def ensure_progress(conn: sqlite3.Connection, case_id: int, status: str = "Нов"):
    row = conn.execute("SELECT * FROM a1_case_progress WHERE case_id=?", (case_id,)).fetchone()
    if row:
        return row
    # First opening of the case copies the schedule facts already imported on the worker. After that the
    # case row is authoritative: later edits here never write back to the worker profile (A2's lane).
    cand = conn.execute('SELECT ca.* FROM candidate ca JOIN "case" c ON c.candidate_id=ca.id WHERE c.id=?',
                        (case_id,)).fetchone()
    cols, vals = ["case_id", "status"], [case_id, status or "Нов"]
    if cand:
        for key in PROGRESS_FIELDS:
            cols.append(key)
            vals.append(cand[key] if key in cand.keys() else None)
    marks = ",".join("?" * len(cols))
    conn.execute(f"INSERT INTO a1_case_progress ({','.join(cols)}) VALUES ({marks})", vals)
    return conn.execute("SELECT * FROM a1_case_progress WHERE case_id=?", (case_id,)).fetchone()


def case_state(conn: sqlite3.Connection, case_row, case_type, candidate) -> dict:
    """The row-shaped mapping the pure pipeline functions expect, built from case + case progress."""
    progress = ensure_progress(conn, case_row["id"])
    w = {**dict(candidate), **dict(case_row), **dict(progress)}
    w["visa_type"] = visa_type_for(case_type)
    return w


def validate_status(case_type, status: str) -> None:
    family = family_of(case_type)
    if status not in pipeline.path_for(visa_type_for(case_type), family):
        raise ValueError(f"„{status}“ не е етап от този вид случай")


def set_status(conn: sqlite3.Connection, case_id: int, new_status: str, *, by: str = "") -> bool:
    """Manual transition of a case-centred pipeline, with its own history."""
    progress = ensure_progress(conn, case_id)
    if new_status == progress["status"]:
        return False
    conn.execute("UPDATE a1_case_progress SET status=?, status_changed_at=datetime('now','localtime'),"
                 " updated_at=datetime('now','localtime') WHERE case_id=?", (new_status, case_id))
    conn.execute("INSERT INTO a1_case_status_history (case_id, old_status, new_status, changed_by)"
                 " VALUES (?,?,?,?)", (case_id, progress["status"], new_status, by))
    if new_status == pipeline.APOSTILLE_STATUS:
        # the single store of the date is the worker (candidate.apostille_date); an existing date stays
        from .apostille import fill_date
        case = conn.execute('SELECT candidate_id FROM "case" WHERE id=?', (case_id,)).fetchone()
        fill_date(conn, case["candidate_id"] if case else None, by)
    return True


def update_schedule(conn: sqlite3.Connection, case_id: int, values: dict) -> None:
    """Replace editable case schedule fields. `values` must already contain ISO dates or empty strings."""
    if not values:
        return
    ensure_progress(conn, case_id)
    sets = ", ".join(f"{k}=?" for k in values)
    conn.execute(f"UPDATE a1_case_progress SET {sets}, updated_at=datetime('now','localtime') WHERE case_id=?",
                 [*values.values(), case_id])


def history(conn: sqlite3.Connection, case_id: int):
    return conn.execute("SELECT * FROM a1_case_status_history WHERE case_id=? ORDER BY id DESC", (case_id,)).fetchall()


def employer_links(conn: sqlite3.Connection, case_id: int):
    return conn.execute(
        "SELECT l.*, e.name AS employer, r.label AS role FROM a1_case_employer l"
        " JOIN employer e ON e.id=l.employer_id JOIN a1_employer_role r ON r.code=l.role_code"
        " WHERE l.case_id=? ORDER BY r.sort_order, e.name", (case_id,)).fetchall()


def add_employer_link(conn: sqlite3.Connection, case_id: int, employer_id: int, role_code: str, notes: str = "") -> int:
    cur = conn.execute(
        "INSERT INTO a1_case_employer (case_id, employer_id, role_code, notes) VALUES (?,?,?,?)",
        (case_id, employer_id, role_code, notes.strip()))
    return cur.lastrowid


def copy_template_links(conn: sqlite3.Connection, source_case_type_id: int, target_case_type_id: int) -> int:
    """Copy the template set of one case type to another; returns how many new links were added."""
    rows = conn.execute("SELECT template_id FROM case_type_template WHERE case_type_id=?",
                        (source_case_type_id,)).fetchall()
    n = 0
    for row in rows:
        cur = conn.execute("INSERT OR IGNORE INTO case_type_template (case_type_id, template_id) VALUES (?,?)",
                           (target_case_type_id, row["template_id"]))
        n += cur.rowcount
    return n
