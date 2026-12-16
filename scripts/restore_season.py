"""Rebuild a worker's closed season from a backup, as „+ Нов случай“ now does it (app._close_season).

    python scripts/restore_season.py --backup-db <backup docautomate.db> --files-dir <backup files folder> \
        --ref 1314 --ref 1345 [--database data/docautomate.db] [--apply]

Why (client, 16.12.2026): before the season close existed, a new case for a returning worker overwrote the old
season, and staff then cleared its dates and deleted its files by hand. The backup still has them. For each worker
this makes one closed case holding the backup's status and График values, and puts back the season's files that are
missing now (all but „Паспорт и свидетелство за съдимост“) into that case. The worker's current values are not
touched: they are the new season. Read-only without --apply. A worker that already has a closed season is skipped,
so a second run changes nothing. The backup database is opened read-only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from docautomate import case_pipeline, schedule as sched  # noqa: E402
from docautomate.app import default_data_dir  # noqa: E402
from docautomate.db import connect  # noqa: E402

KEEP = ("passport",)           # stays with the worker (app.SEASON_KEEP_CATEGORIES)
BY = "възстановяване от резервно копие"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _find(files_dir: Path, stored: str) -> Path | None:
    return next(iter(sorted(files_dir.rglob(stored))), None)


def plan(live, bak, ref: int, files_dir: Path) -> dict:
    w = live.execute("SELECT * FROM candidate WHERE ref_no=?", (ref,)).fetchone()
    b = bak.execute("SELECT * FROM candidate WHERE ref_no=?", (ref,)).fetchone()
    if w is None or b is None:
        raise SystemExit(f"№ {ref}: not in {'the database' if w is None else 'the backup'}")
    if w["id"] != b["id"] or (w["passport_no"] or "") != (b["passport_no"] or ""):
        raise SystemExit(f"№ {ref}: the backup's worker is not the same person (id or passport differ)")
    if live.execute('SELECT 1 FROM "case" WHERE candidate_id=? AND season_closed_at IS NOT NULL', (w["id"],)).fetchone():
        return {"ref": ref, "skip": "already has a closed season"}
    have = {r[0] for r in live.execute("SELECT stored_name FROM attachment")}
    marks = ",".join("?" * len(KEEP))
    files = []
    for a in bak.execute("SELECT * FROM attachment WHERE owner_type='worker' AND owner_id=?"
                         f" AND category NOT IN ({marks}) ORDER BY uploaded_at, id", (w["id"], *KEEP)):
        if a["stored_name"] in have:
            continue
        src = _find(files_dir, a["stored_name"])
        if src is None:
            raise SystemExit(f"№ {ref}: file {a['stored_name']} ({a['original_name']}) is not in {files_dir}")
        files.append((dict(a), src))
    status = b["status"] or ""
    season = {"status": status if status in sched.EXTRA_STATUSES else "Приключил договор", "last_status": status,
              "visa_type": b["visa_type"] or "", "in_no": b["in_no"] or "", "contact": b["contact"] or "",
              "dates": {k: b[k] for k, _ in sched.date_fields() if b[k]}}
    return {"ref": ref, "worker": dict(w), "backup": dict(b), "season": season, "files": files}


def apply(live, p: dict, attachments_dir: Path) -> int:
    w, b, season = p["worker"], p["backup"], p["season"]
    visa = b["visa_type"] or ""
    ct = live.execute("SELECT id FROM case_type WHERE (?='Удължаване' AND is_extension=1)"
                      " OR (?<>'Удължаване' AND is_extension=0 AND residence_period=?)"
                      " ORDER BY sort_order LIMIT 1", (visa,) * 3).fetchone()
    employer_id = b["employer_id"] or w["employer_id"]
    if not ct or not employer_id:
        raise SystemExit(f"№ {p['ref']}: no case type for visa „{visa}“ or no employer")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    vals = {**case_pipeline.case_defaults(visa), "candidate_id": w["id"], "employer_id": employer_id,
            "position_id": b["position_id"], "case_type_id": ct["id"],
            "notes": "Предишен сезон – възстановен от резервното копие (данните и файловете от преди новия случай).",
            "created_at": b["filed_date"] or b["created_at"], "season": json.dumps(season, ensure_ascii=False),
            "season_closed_at": now}
    case_id = live.execute(f'INSERT INTO "case" ({", ".join(vals)}) VALUES ({", ".join("?" * len(vals))})',
                           list(vals.values())).lastrowid
    label = f"№ {w['ref_no']} {w['name_cyr']}"
    log = ("INSERT INTO audit_log (user_id, username, action, entity, entity_id, label, field, old_value, new_value)"
           " VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?)")
    live.execute(log, (BY, "create", "case", case_id, label, "season_closed_at", "", now))
    copied = []
    try:
        for a, src in p["files"]:
            dest = attachments_dir / a["stored_name"]
            if dest.exists() and _sha(dest) != _sha(src):
                raise SystemExit(f"{dest} exists with other content - nothing changed")
            if not dest.exists():
                shutil.copy2(src, dest)
                copied.append(dest)
            taken = live.execute("SELECT 1 FROM attachment WHERE id=?", (a["id"],)).fetchone()
            aid = live.execute("INSERT INTO attachment (id, owner_type, owner_id, category, stored_name, original_name,"
                               " uploaded_at, case_id) VALUES (?,?,?,?,?,?,?,?)",
                               (None if taken else a["id"], "worker", w["id"], a["category"], a["stored_name"],
                                a["original_name"], a["uploaded_at"], case_id)).lastrowid
            live.execute(log, (BY, "create", "attachment", aid, label, a["category"], "",
                               f"{a['original_name']} → случай №{case_id}"))
        live.commit()
    except BaseException:
        live.rollback()
        for f in copied:                 # a failed run leaves no stray copied file behind
            f.unlink(missing_ok=True)
        raise
    return case_id


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--backup-db", required=True, type=Path)
    ap.add_argument("--files-dir", required=True, type=Path)
    ap.add_argument("--ref", required=True, type=int, action="append")
    ap.add_argument("--database", type=Path, default=None)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    db = a.database or (default_data_dir() / "docautomate.db")
    live = connect(db)
    bak = sqlite3.connect(f"file:{a.backup_db.as_posix()}?mode=ro", uri=True)
    bak.row_factory = sqlite3.Row
    plans = [plan(live, bak, r, a.files_dir) for r in a.ref]
    for p in plans:
        if "skip" in p:
            print(f"№ {p['ref']}: skipped - {p['skip']}")
            continue
        s = p["season"]
        print(f"№ {p['ref']} {p['worker']['name_cyr']}: season status „{s['status']}“ (was „{s['last_status']}“), "
              f"входящ № {s['in_no'] or '—'}, {len(s['dates'])} dates, {len(p['files'])} files to restore")
        for f, _ in p["files"]:
            print(f"    {f['category']}: {f['original_name']}")
    if not a.apply:
        print("dry run - nothing changed (add --apply)")
        return 0
    for p in plans:
        if "skip" not in p:
            print(f"№ {p['ref']}: closed season restored as case №{apply(live, p, db.parent / 'attachments')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
