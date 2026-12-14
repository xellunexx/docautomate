"""CLI: open Staff Management cases for existing bare candidates.

The command never names a batch or a firm: the operator chooses the employer of record, the SM case type
and the candidates. Use --dry-run first: it works on an in-memory copy, so not a byte of the database file changes
(not even the schema migration). Example:
python -m docautomate.sm_seed --database data/docautomate.db --employer-id 5 --case-type-id 8 --all-caseless --limit 10 --dry-run

New cases get the same starting contract terms as a case made in the web form (case_pipeline.case_defaults) and the
position given with --position-id, else the employer's only position (with more or none it says so).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from . import case_pipeline, pipeline
from .db import connect, init_db

CONTRACT_MONTHS = case_pipeline.CONTRACT_MONTHS
NOTE_STATUS = re.compile(r"(?:Статус в Airtable|Стар статус):\s*([^\r\n]+)")


def _ids(values) -> list[int]:
    out = []
    for value in values or []:
        for part in str(value).split(","):
            part = part.strip()
            if part.isdigit() and int(part) not in out:
                out.append(int(part))
    return out


def inferred_status(candidate, path: tuple, forced: str = "") -> tuple[str, str]:
    """(initial SM stage, where it came from). Unknown source text is never guessed."""
    if forced:
        return forced, "зададен от командата"
    current = (candidate["status"] or "").strip()
    if current in path and current != "Нов":
        return current, "статус на профила"
    match = NOTE_STATUS.search(candidate["notes"] or "")
    if match:
        found = match.group(1).strip()
        if found in path:
            return found, "запазен текст в бележките"
    return "Нов", "по подразбиране"


def seed(conn, *, employer_id: int, case_type_id: int, candidate_ids=None, all_caseless=False,
         limit=None, position_id=None, status="", client_ids=None, copy_templates_from=None,
         dry_run=False, out=None) -> int:
    """Open the cases. Returns 0 on a valid run, 2 on invalid input; dry-run rolls back its rows."""
    out = out or sys.stdout  # resolve at call time: pytest/CLI wrappers replace sys.stdout
    ct = conn.execute("SELECT * FROM case_type WHERE id=?", (case_type_id,)).fetchone()
    if not ct or pipeline.family_key(ct["pipeline_family"]) != pipeline.FAMILY_SM:
        print("Грешка: изберете съществуващ вид случай от процес „Стаф Мениджмънт“.", file=out)
        return 2
    if not conn.execute("SELECT 1 FROM employer WHERE id=?", (employer_id,)).fetchone():
        print("Грешка: няма такъв работодател (employer of record).", file=out)
        return 2
    if position_id:
        pos = conn.execute("SELECT employer_id FROM position WHERE id=?", (position_id,)).fetchone()
        if not pos or pos["employer_id"] != employer_id:
            print("Грешка: длъжността трябва да е на избрания преходен работодател.", file=out)
            return 2
    else:
        positions = conn.execute("SELECT id FROM position WHERE employer_id=? ORDER BY id", (employer_id,)).fetchall()
        if len(positions) == 1:
            position_id = positions[0]["id"]
        else:
            print("Внимание: случаите се отварят без длъжност (работодателят има "
                  + (f"{len(positions)} длъжности" if positions else "няма длъжност")
                  + "); изберете с --position-id. Без длъжност договорът взема минималната заплата и празно НКПД.",
                  file=out)
    visa = case_pipeline.visa_type_for(ct)
    path = pipeline.path_for(visa, pipeline.FAMILY_SM)
    if status and status not in path:
        print(f"Грешка: „{status}“ не е етап от този вид случай.", file=out)
        return 2

    selected, skipped_existing, missing = [], 0, []
    ids = _ids(candidate_ids)
    if ids:
        marks = ",".join("?" * len(ids))
        rows = conn.execute(
            f"SELECT * FROM candidate WHERE id IN ({marks}) ORDER BY id", ids).fetchall()
        found = {r["id"]: r for r in rows}
        missing = [i for i in ids if i not in found]
        for cid in ids:
            if cid not in found:
                continue
            if conn.execute('SELECT 1 FROM "case" WHERE candidate_id=? LIMIT 1', (cid,)).fetchone():
                skipped_existing += 1
            else:
                selected.append(found[cid])
    elif all_caseless:
        sql = ('SELECT ca.* FROM candidate ca WHERE NOT EXISTS'
               ' (SELECT 1 FROM "case" c WHERE c.candidate_id=ca.id) ORDER BY ca.id')
        args = []
        if limit:
            sql += " LIMIT ?"
            args.append(limit)
        selected = conn.execute(sql, args).fetchall()
    else:
        print("Грешка: изберете кандидати с --candidate-id или разрешете --all-caseless.", file=out)
        return 2
    if ids and limit:
        selected = selected[:limit]

    copied_templates = 0
    if copy_templates_from:
        src = conn.execute("SELECT * FROM case_type WHERE id=?", (copy_templates_from,)).fetchone()
        if not src:
            print("Грешка: няма вид случай, от който да се копират бланките.", file=out)
            return 2
        copied_templates = case_pipeline.copy_template_links(conn, copy_templates_from, case_type_id)

    opened, initial_counts = [], {}
    for cand in selected:
        initial, source = inferred_status(cand, path, status)
        cols = {"candidate_id": cand["id"], "employer_id": employer_id, "position_id": position_id,
                "case_type_id": case_type_id, **case_pipeline.case_defaults(visa)}
        cur = conn.execute(f'INSERT INTO "case" ({", ".join(cols)}) VALUES ({", ".join("?" * len(cols))})',
                           list(cols.values()))
        case_id = cur.lastrowid
        case_pipeline.ensure_progress(conn, case_id, initial)
        for client_id in _ids(client_ids):
            if client_id != employer_id and conn.execute("SELECT 1 FROM employer WHERE id=?", (client_id,)).fetchone():
                conn.execute("INSERT OR IGNORE INTO a1_case_employer (case_id, employer_id, role_code)"
                             " VALUES (?,?, 'client')", (case_id, client_id))
        opened.append((cand["id"], case_id, initial, source))
        initial_counts[initial] = initial_counts.get(initial, 0) + 1

    mode = "проба (dry-run; нищо не остава записано)" if dry_run else "запис"
    print(f"Готово — {mode}: отворени: {len(opened)}; пропуснати (вече имат случай): {skipped_existing};"
          f" липсващи кандидати: {len(missing)}", file=out)
    if copied_templates:
        print(f"Копирани връзки с бланки към SM вида: {copied_templates}", file=out)
    if initial_counts:
        print("Начални етапи: " + ", ".join(f"{k}: {v}" for k, v in sorted(initial_counts.items())), file=out)
    for cand_id, case_id, initial, source in opened[:20]:
        print(f"  кандидат {cand_id} → случай {case_id}, етап „{initial}“ ({source})", file=out)
    if len(opened) > 20:
        print(f"  … и още {len(opened) - 20}", file=out)
    if missing:
        print("Липсващи номера на кандидати: " + ", ".join(map(str, missing)), file=out)
    if dry_run:
        conn.rollback()
    else:
        conn.commit()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Отваря SM случаи за съществуващи кандидати без нито един случай.")
    p.add_argument("--database", required=True,
                   help="път към docautomate.db; първо пуснете с --dry-run (работи върху копие в паметта)")
    p.add_argument("--employer-id", required=True, type=int, help="преходен работодател / employer of record")
    p.add_argument("--case-type-id", required=True, type=int, help="SM вид случай")
    p.add_argument("--candidate-id", action="append", help="номер на кандидат; повторете или разделете със запетаи")
    p.add_argument("--all-caseless", action="store_true", help="избери всички кандидати без нито един случай")
    p.add_argument("--limit", type=int, help="ограничи броя избрани кандидати")
    p.add_argument("--position-id", type=int, help="длъжност при преходния работодател (по избор)")
    p.add_argument("--status", default="", help="начален SM етап за всички (по избор)")
    p.add_argument("--client-id", action="append", help="клиентска фирма за връзка към новите случаи")
    p.add_argument("--copy-templates-from", type=int, help="копирай връзките с бланки от този вид случай")
    p.add_argument("--dry-run", action="store_true", help="покажи какво ще се отвори и върни всичко назад")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    path = Path(args.database)
    if not path.exists():
        print(f"Грешка: базата не съществува: {path}.")
        return 2
    if args.dry_run:
        from .sm_import import _open_dry_run_copy   # in-memory copy: the dry run writes nothing to disk
        conn = _open_dry_run_copy(path)
    else:
        conn = connect(path)
    try:
        init_db(conn)  # additive schema/seed migration before the transactional seed work
        return seed(conn, employer_id=args.employer_id, case_type_id=args.case_type_id,
                    candidate_ids=args.candidate_id, all_caseless=args.all_caseless, limit=args.limit,
                    position_id=args.position_id, status=args.status.strip(), client_ids=args.client_id,
                    copy_templates_from=args.copy_templates_from, dry_run=args.dry_run)
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
