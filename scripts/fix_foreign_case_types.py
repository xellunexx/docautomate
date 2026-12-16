"""Move the cases a database holds on the other program's case types to this program's own types.

    python scripts/fix_foreign_case_types.py --program sm|sc [--database <docautomate.db>] [--apply]

Why (client, 16.12.2026): the two programs have separate databases, and each holds and uses only its own case types.
Until then both sets were seeded into every database, and „Генерирай документи“ in Стаф Мениджмънт picked the Стаф
Консултинг type „Единно разрешение – 3 години“ and opened a second case on it. For each case on a foreign type:

- the worker also has a case of this program's type: the foreign case's generated sets move to that case (their
  files stay where they are), that case's empty fields take the foreign case's values (the contract terms the
  documents were printed with; nothing filled is overwritten), and the foreign case is deleted;
- the worker has no such case: the case changes to this program's type for the same residence period; in Стаф
  Мениджмънт it also gets its stage, the worker's current status.

Then the foreign types with no case left are deleted, as every start of the program does (db.init_db). Every change
is written to the history. Read-only without --apply; a second run finds nothing to do.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from docautomate import case_pipeline, pipeline, schedule as sched  # noqa: E402
from docautomate.app import default_data_dir  # noqa: E402
from docautomate.db import connect  # noqa: E402

BY = "поправка: вид случай на другата програма"
# never copied between cases: who and what the case is, and its own bookkeeping
KEEP = {"id", "candidate_id", "employer_id", "position_id", "case_type_id", "copied_from_id", "airtable_id",
        "created_at", "updated_at", "season", "season_closed_at", "status"}
LOG = ("INSERT INTO audit_log (user_id, username, action, entity, entity_id, label, field, old_value, new_value)"
       " VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?)")


def _empty(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _own_type(conn, foreign, program):
    return conn.execute("SELECT * FROM case_type WHERE pipeline_family=? AND is_extension=? AND residence_period=?"
                        " ORDER BY sort_order, id LIMIT 1",
                        (program, foreign["is_extension"], foreign["residence_period"])).fetchone()


def plan(conn, program: str) -> list[dict]:
    out = []
    for k in conn.execute('SELECT k.*, ca.ref_no, ca.name_cyr, ca.status AS worker_status FROM "case" k'
                          " JOIN case_type ct ON ct.id=k.case_type_id JOIN candidate ca ON ca.id=k.candidate_id"
                          " WHERE ct.pipeline_family<>? ORDER BY k.id", (program,)).fetchall():
        foreign = conn.execute("SELECT * FROM case_type WHERE id=?", (k["case_type_id"],)).fetchone()
        own = conn.execute('SELECT k.* FROM "case" k JOIN case_type ct ON ct.id=k.case_type_id'
                           " WHERE ct.pipeline_family=? AND k.candidate_id=?"
                           " ORDER BY k.season_closed_at IS NOT NULL, k.created_at DESC, k.id DESC LIMIT 1",
                           (program, k["candidate_id"])).fetchone()
        p = {"case": k, "label": f"№ {k['ref_no']} {k['name_cyr']}",
             "gens": [r[0] for r in conn.execute("SELECT id FROM generation WHERE case_id=? ORDER BY id", (k["id"],))]}
        if own:
            p["into"] = own
            p["fill"] = {c: k[c] for c in k.keys() if c in own.keys() and c not in KEEP
                         and _empty(own[c]) and not _empty(k[c])}
        else:
            t = _own_type(conn, foreign, program)
            if t is None:
                raise SystemExit(f"{p['label']}: this program has no case type for „{foreign['name']}“ - nothing changed")
            p["retype"] = t
        out.append(p)
    return out


def apply(conn, plans: list[dict], program: str) -> None:
    try:
        for p in plans:
            k, label = p["case"], p["label"]
            if "into" in p:
                into = p["into"]["id"]
                for col, val in p["fill"].items():
                    conn.execute(f'UPDATE "case" SET "{col}"=? WHERE id=?', (val, into))
                    conn.execute(LOG, (BY, "update", "case", into, label, col, "", str(val)))
                for g in p["gens"]:
                    conn.execute("UPDATE generation SET case_id=? WHERE id=?", (into, g))
                    conn.execute(LOG, (BY, "update", "generation", g, label, "case_id", str(k["id"]), str(into)))
                conn.execute('UPDATE "case" SET copied_from_id=? WHERE copied_from_id=?', (into, k["id"]))
                conn.execute('DELETE FROM "case" WHERE id=?', (k["id"],))
                conn.execute(LOG, (BY, "delete", "case", k["id"], label, "", f"случай {k['id']}",
                                   f"слят в случай {into}"))
            else:
                t = p["retype"]
                conn.execute('UPDATE "case" SET case_type_id=? WHERE id=?', (t["id"], k["id"]))
                conn.execute(LOG, (BY, "update", "case", k["id"], label, "case_type_id", str(k["case_type_id"]),
                                   str(t["id"])))
                if program == pipeline.FAMILY_SM:
                    status = k["worker_status"] or ""
                    path = pipeline.path_for(case_pipeline.visa_type_for(t), family=program)
                    case_pipeline.ensure_progress(conn, k["id"], status if status in path
                                                  or status in sched.EXTRA_STATUSES else "Нов")
        for t in conn.execute('SELECT id, name FROM case_type WHERE pipeline_family<>? AND NOT EXISTS'
                              ' (SELECT 1 FROM "case" c WHERE c.case_type_id=case_type.id)', (program,)).fetchall():
            conn.execute("DELETE FROM case_type WHERE id=?", (t["id"],))
            conn.execute(LOG, (BY, "delete", "case_type", t["id"], t["name"], "", t["name"], ""))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--program", required=True, choices=(pipeline.FAMILY_SM, pipeline.FAMILY_SC))
    ap.add_argument("--database", type=Path, default=None)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    conn = connect(a.database or (default_data_dir() / "docautomate.db"))
    plans = plan(conn, a.program)
    merged = [p for p in plans if "into" in p]
    print(f"{len(plans)} cases on the other program's types: {len(merged)} merge into the worker's own case, "
          f"{len(plans) - len(merged)} change type; {sum(len(p['gens']) for p in merged)} generated sets move")
    for p in plans:
        if "into" in p:
            print(f"  {p['label']}: case {p['case']['id']} -> case {p['into']['id']}, {len(p['gens'])} sets,"
                  f" fills {sorted(p['fill']) or 'nothing'}")
        else:
            print(f"  {p['label']}: case {p['case']['id']} type {p['case']['case_type_id']} -> {p['retype']['id']}"
                  f" ({p['retype']['name']})")
    if not a.apply:
        print("dry run - nothing changed (add --apply)")
        return 0
    apply(conn, plans, a.program)
    left = conn.execute('SELECT count(*) FROM "case" k JOIN case_type ct ON ct.id=k.case_type_id'
                        " WHERE ct.pipeline_family<>?", (a.program,)).fetchone()[0]
    print(f"done - cases on the other program's types left: {left}")
    conn.close()
    return 0 if left == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
