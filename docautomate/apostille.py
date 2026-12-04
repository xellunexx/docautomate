"""Стаф Мениджмънт: „Дата апостил“ is filled with today's date when a worker reaches „Подаден за апостил“.

One store: candidate.apostille_date. Every path that sets the status (the worker's set_status in app.py and the
SM case stage in case_pipeline.set_status) calls fill_date. An existing date is never overwritten."""
from __future__ import annotations

import sqlite3

FIELD = "apostille_date"


def fill_date(conn: sqlite3.Connection, candidate_id, by: str = "") -> bool:
    """SM only: write today's Bulgarian date into an empty candidate.apostille_date, with an audit row.
    True if written."""
    from . import schedule as sched
    # SM only, whatever the caller: SM-family case types exist in every instance, and Стаф Консултинг
    # must not get the date or a „Дата апостил“ row in its change history
    if not candidate_id or not sched.sm_instance():
        return False
    row = conn.execute("SELECT * FROM candidate WHERE id=?", (candidate_id,)).fetchone()
    if row is None or FIELD not in row.keys() or (row[FIELD] or "").strip():
        return False
    # the program's clock is Bulgarian time (see docautomate/__init__.py), the same as the history stamps
    today = conn.execute("SELECT date('now','localtime')").fetchone()[0]
    conn.execute(f"UPDATE candidate SET {FIELD}=?, updated_at=datetime('now','localtime') WHERE id=?",
                 (today, candidate_id))
    from flask import has_request_context

    from . import auth
    # the audit row goes through the same connection, so it lands in the same transaction as the date
    user = auth.current_user() if has_request_context() else None
    name = by or (auth.username() if has_request_context() else "")
    conn.execute("INSERT INTO audit_log (user_id, username, action, entity, entity_id, label, field, old_value,"
                 " new_value) VALUES (?,?,?,?,?,?,?,?,?)",
                 (user["id"] if user else None, name, "update", "candidate", candidate_id,
                  auth.record_label("candidate", row), FIELD, "", today))
    return True
