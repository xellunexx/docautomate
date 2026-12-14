"""List (and, with --apply, correct) cases whose probation is longer than the Labour Code allows.

    python scripts/fix_probation.py [--data-dir DIR]            # dry run: lists the cases, changes nothing
    python scripts/fix_probation.py [--data-dir DIR] --apply    # sets probation_months to the limit

Кодекс на труда, чл. 70, ал. 1: the probation is at most 6 months, and at most 1 month when the contract is for
less than one year (forms.max_probation). Cases made before that rule (e.g. a „3 месеца“ case with 6 months
probation) are refused at generation until they are corrected; this tool corrects them all at once.
--apply runs in one transaction: every corrected case gets one change-history row (audit_log, user
„Система (поправка)“), or nothing is written. Nothing else is changed. Without --apply the database is opened
read-only and nothing is written (the change-history table is added, when missing, only by --apply).
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from docautomate import auth  # noqa: E402
from docautomate.forms import max_probation  # noqa: E402

FIX_USER = "Система (поправка)"


def over_limit(conn: sqlite3.Connection) -> list[dict]:
    """Cases whose stored probation exceeds max_probation(contract_months), oldest first."""
    rows = conn.execute('SELECT c.id, c.contract_months, c.probation_months, ca.ref_no, ca.name_cyr, ca.name_lat'
                        ' FROM "case" c LEFT JOIN candidate ca ON ca.id=c.candidate_id'
                        " WHERE c.probation_months IS NOT NULL ORDER BY c.id").fetchall()
    out = []
    for r in rows:
        limit = max_probation(r["contract_months"])
        if r["probation_months"] > limit:
            out.append({"id": r["id"], "contract_months": r["contract_months"], "probation_months": r["probation_months"],
                        "limit": limit, "worker": f"№ {r['ref_no'] or ''} {r['name_cyr'] or r['name_lat'] or ''}".strip()})
    return out


def apply_fix(conn: sqlite3.Connection, cases: list[dict]) -> int:
    """probation_months = the limit for each case, with one audit_log row per case; one transaction."""
    try:
        conn.execute("BEGIN IMMEDIATE")
        for c in cases:
            conn.execute('UPDATE "case" SET probation_months=?, updated_at=datetime(\'now\',\'localtime\') WHERE id=?',
                         (c["limit"], c["id"]))
            conn.execute("INSERT INTO audit_log (user_id, username, action, entity, entity_id, label, field,"
                         " old_value, new_value) VALUES (NULL,?,?,?,?,?,?,?,?)",
                         (FIX_USER, "update", "case", c["id"], c["worker"], "probation_months",
                          str(c["probation_months"]), str(c["limit"])))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return len(cases)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Изпитателен срок над позволения от КТ, чл. 70 (проба по подразбиране)")
    p.add_argument("--data-dir", type=Path, default=None, help="папката с docautomate.db (по подразбиране DOCAUTOMATE_DATA)")
    p.add_argument("--apply", action="store_true", help="поправя случаите (без него само показва)")
    args = p.parse_args(argv)
    data_dir = args.data_dir or Path(os.environ.get("DOCAUTOMATE_DATA", ROOT / "data"))
    db = data_dir / "docautomate.db"
    if not db.exists():
        print(f"Няма база: {db}", file=sys.stderr)
        return 2
    if args.apply:
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        auth.init(conn)   # the change history table (a database made by an old version may not have it yet)
        conn.commit()
    else:
        # the dry run opens the file read-only: it cannot write, not even the schema auth.init would add
        conn = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
    try:
        return _run(conn, args.apply)
    finally:
        conn.close()


def _run(conn: sqlite3.Connection, apply: bool) -> int:
    cases = over_limit(conn)
    for c in cases:
        print(f"Случай № {c['id']} ({c['worker']}): договор {c['contract_months']} мес., изпитателен срок "
              f"{c['probation_months']} мес. -> {c['limit']} мес.")
    if not apply:
        print(f"Проба: за поправка {len(cases)} случая. Нищо не е записано (пуснете с --apply).")
        return 0
    n = apply_fix(conn, cases) if cases else 0
    print(f"Поправени случаи: {n}. Записи в историята на промените: {n}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
