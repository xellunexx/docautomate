"""Case-centred Staff Management pipeline state.

Staff Consulting remains worker-centred. Staff Management cases keep their stage and schedule in
`a1_case_progress`, so this module is the only write/read path for that state outside the web routes.
"""
from __future__ import annotations

import sqlite3

from . import pipeline, portal


def instance_family() -> str:
    """The program this database belongs to. The two programs have separate databases, and each holds and uses only
    its own case types (client, 16.12.2026: Мениджмънт не пише в Консулт и обратното)."""
    return pipeline.FAMILY_SM if portal.instance_key() == "stafconsult" else pipeline.FAMILY_SC


def case_type_for_visa(conn: sqlite3.Connection, visa_type: str):
    """This program's case type for a worker's „Тип виза“: „Удължаване“ gets the first extension type, any other the
    first non-extension type with that residence period. None when this program has no such type."""
    fam = instance_family()
    if visa_type == "Удължаване":
        return conn.execute("SELECT * FROM case_type WHERE is_extension=1 AND pipeline_family=?"
                            " ORDER BY sort_order, id LIMIT 1", (fam,)).fetchone()
    return conn.execute("SELECT * FROM case_type WHERE is_extension=0 AND residence_period=? AND pipeline_family=?"
                        " ORDER BY sort_order, id LIMIT 1", (visa_type, fam)).fetchone()

PROGRESS_FIELDS = (
    "in_no", "filed_date", "permit_date", "visa_interview_date", "visa_date", "ticket_date",
    "arrival_date", "migration_reg_date", "lk_submit_date", "lk_pickup_date", "residence_until",
)
DATE_FIELDS = tuple(k for k in PROGRESS_FIELDS if k != "in_no")

# Starting values of a new case (contract terms), whichever path opens it: the case form, the worker's „Генерирай“,
# the Airtable importer, sm_import and sm_seed – always through case_defaults(visa_type): per visa type the
# contract length differs (CONTRACT_MONTHS), and the probation is within the Labour Code limit for it
# (forms.max_probation; forms.check_case refuses more).
CASE_DEFAULTS = {"contract_months": 36, "probation_months": 6, "currency": "евро", "pay_day": "30",
                 "leave_days": 20, "extra_leave_days": 0, "notice_months": 3,
                 "working_time": "пълно работно време по график на смени при условията на сумирано "
                                 "изчисляване на работното време /СИРВ/",
                 "doc_city": "София"}
CONTRACT_MONTHS = {"3 години": 36, "Удължаване": 12, "3 месеца": 3, "1 година": 12}
# audit_log field of the SM stage (a1_case_progress.status); forms.column_labels names it
STAGE_FIELD = "stage"


def case_defaults(visa_type: str = "") -> dict:
    """The contract terms a new case starts with, for this visa type. The probation is the longest the Labour
    Code allows for that contract length (forms.max_probation, чл. 70: a „3 месеца“ contract starts with 1 month,
    not 3 or 6) and the notice is capped at the contract length, so the defaults always pass forms.check_case."""
    from .forms import max_probation
    months = CONTRACT_MONTHS.get(visa_type or "", CASE_DEFAULTS["contract_months"])
    return {**CASE_DEFAULTS, "contract_months": months,
            "probation_months": min(CASE_DEFAULTS["probation_months"], max_probation(months)),
            "notice_months": min(CASE_DEFAULTS["notice_months"], months)}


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


def case_type_of(conn: sqlite3.Connection, case_id: int):
    return conn.execute('SELECT ct.* FROM case_type ct JOIN "case" c ON c.case_type_id=ct.id WHERE c.id=?',
                        (case_id,)).fetchone()


def _audit(conn: sqlite3.Connection, case_id: int, changes: list, by: str = "") -> None:
    """One „История на промените“ row per changed field of the case's SM state, written through the caller's
    connection so it lands in the same transaction as the change. changes: [(field, old, new)]."""
    if not changes:
        return
    user = None
    name = by
    try:
        from flask import has_request_context
        if has_request_context():
            from . import auth
            user = auth.current_user()
            name = by or auth.username()
    except ImportError:  # pragma: no cover - flask is a dependency of the app
        pass
    for field, old, new in changes:
        conn.execute("INSERT INTO audit_log (user_id, username, action, entity, entity_id, label, field, old_value,"
                     " new_value) VALUES (?,?,?,?,?,?,?,?,?)",
                     (user["id"] if user else None, name or "", "update", "case", case_id, f"случай {case_id}",
                      field, "" if old is None else str(old), "" if new is None else str(new)))


def set_status(conn: sqlite3.Connection, case_id: int, new_status: str, *, by: str = "") -> bool:
    """Manual transition of a case-centred pipeline, with its own history and a „История на промените“ row.
    Raises ValueError when the stage is not on the path of the case's type."""
    ct = case_type_of(conn, case_id)
    if ct is not None:
        validate_status(ct, new_status)
    progress = ensure_progress(conn, case_id)
    if new_status == progress["status"]:
        return False
    conn.execute("UPDATE a1_case_progress SET status=?, status_changed_at=datetime('now','localtime'),"
                 " updated_at=datetime('now','localtime') WHERE case_id=?", (new_status, case_id))
    conn.execute("INSERT INTO a1_case_status_history (case_id, old_status, new_status, changed_by)"
                 " VALUES (?,?,?,?)", (case_id, progress["status"], new_status, by))
    _audit(conn, case_id, [(STAGE_FIELD, progress["status"], new_status)], by)
    if new_status == pipeline.APOSTILLE_STATUS:
        # the single store of the date is the worker (candidate.apostille_date); an existing date stays
        from .apostille import fill_date
        case = conn.execute('SELECT candidate_id FROM "case" WHERE id=?', (case_id,)).fetchone()
        fill_date(conn, case["candidate_id"] if case else None, by)
    return True


def update_schedule(conn: sqlite3.Connection, case_id: int, values: dict, *, by: str = "") -> None:
    """Replace editable case schedule fields. `values` must already contain ISO dates or empty strings.
    Each changed field gets a „История на промените“ row (old → new), like a worker's schedule edit."""
    if not values:
        return
    unknown = set(values) - set(PROGRESS_FIELDS)
    if unknown:
        raise ValueError(f"Непознати полета на графика: {', '.join(sorted(unknown))}")
    before = ensure_progress(conn, case_id)
    sets = ", ".join(f"{k}=?" for k in values)
    conn.execute(f"UPDATE a1_case_progress SET {sets}, updated_at=datetime('now','localtime') WHERE case_id=?",
                 [*values.values(), case_id])
    _audit(conn, case_id, [(k, before[k], v) for k, v in values.items() if (before[k] or "") != (v or "")], by)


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
