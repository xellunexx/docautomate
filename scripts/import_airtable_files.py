"""Copy the workers' files from Airtable into Docautomate, once, so the record card shows them even after
Airtable is no longer used.

    python scripts/import_airtable_files.py [--fields passport] [--dry-run]

Only READS from Airtable (record list + file downloads); nothing is written there (the operator's rule).
Each Airtable attachment becomes a worker attachment in the matching category; the stored file name carries
the Airtable attachment id, so running again skips what was already copied. The worker is found by the
Airtable record id (candidate.airtable_id, or sync_state for a person who is twice in Airtable).
Every copied file is written to the change history.
"""
from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from docautomate import importer  # noqa: E402
from docautomate.ai_text import load_dotenv  # noqa: E402

# Airtable field -> worker attachment category (db.WORKER_ATTACHMENTS)
FIELD_CATEGORY = {
    "Паспорт и свидетелство": "passport",
    "Документи": "documents",
    "Invitation Letter": "invitation",
    "Разрешение": "permit",
    "Мед.застраховка": "insurance",
    "Интервю виза": "visa_interview",
    "НАП": "nap",
}
LABELS = {"passport": "Паспорт и свидетелство за съдимост", "documents": "Документи", "invitation": "Invitation Letter",
          "permit": "Разрешение Миграция", "insurance": "Медицинска застраховка",
          "visa_interview": "Документи интервю виза", "nap": "НАП"}
IMPORT_USER = "импорт файлове Airtable"


def _safe_ext(name: str) -> str:
    return re.sub(r"[^a-z0-9.]", "", Path(name).suffix.lower())[:10]


def import_files(conn, records, data_dir: Path, categories: set[str], session, dry_run=False, pause=0.0) -> dict:
    stats = {"copied": 0, "skipped_existing": 0, "no_worker": 0, "failed": 0, "bytes": 0}
    folder = data_dir / "attachments"
    folder.mkdir(parents=True, exist_ok=True)
    for rec in records:
        aid = rec.get("_id")
        row = conn.execute("SELECT id, ref_no, name_cyr FROM candidate WHERE airtable_id=?", (aid,)).fetchone() or \
            conn.execute("SELECT ca.id, ca.ref_no, ca.name_cyr FROM sync_state s JOIN candidate ca ON ca.id=s.candidate_id"
                         " WHERE s.airtable_id=?", (aid,)).fetchone()
        for field, category in FIELD_CATEGORY.items():
            if category not in categories:
                continue
            for att in rec.get(field) or []:
                if not isinstance(att, dict) or not att.get("url") or not att.get("id"):
                    continue
                if row is None:
                    stats["no_worker"] += 1
                    continue
                original = Path(str(att.get("filename") or "файл").replace("\\", "/")).name[:200] or "файл"
                stored = f"worker-{row['id']}-at-{att['id']}{_safe_ext(original)}"
                if conn.execute("SELECT 1 FROM attachment WHERE stored_name=?", (stored,)).fetchone():
                    stats["skipped_existing"] += 1
                    continue
                if dry_run:
                    stats["copied"] += 1
                    stats["bytes"] += att.get("size") or 0
                    continue
                try:
                    r = session.get(att["url"], timeout=120)          # read only
                    r.raise_for_status()
                    target = folder / stored
                    target.write_bytes(r.content)
                    conn.execute("INSERT INTO attachment (owner_type, owner_id, category, stored_name, original_name)"
                                 " VALUES ('worker', ?, ?, ?, ?)", (row["id"], category, stored, original))
                    conn.execute("INSERT INTO audit_log (user_id, username, action, entity, entity_id, label, field,"
                                 " old_value, new_value) VALUES (NULL, ?, 'create', 'attachment', ?, ?, ?, '', ?)",
                                 (IMPORT_USER, row["id"], f"№ {row['ref_no']} {row['name_cyr']}", LABELS[category],
                                  original))
                    conn.commit()
                    stats["copied"] += 1
                    stats["bytes"] += len(r.content)
                except Exception as exc:  # noqa: BLE001 - one bad file must not stop the rest; reported
                    stats["failed"] += 1
                    print(f"  failed: № {row['ref_no']} {original}: {exc}", file=sys.stderr)
                if pause:
                    time.sleep(pause)
    return stats


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Копира файловете на работниците от Airtable (само четене)")
    p.add_argument("--fields", default="passport",
                   help="категории, разделени със запетая (passport, documents, invitation, permit, insurance,"
                        " visa_interview, nap) или all. По подразбиране: passport")
    p.add_argument("--dry-run", action="store_true", help="само брои какво ще се копира")
    p.add_argument("--data-dir", type=Path, default=None)
    args = p.parse_args(argv)
    load_dotenv(ROOT / ".env")
    token = os.environ.get("AIRTABLE_TOKEN", "").strip()
    if not token:
        print("Няма AIRTABLE_TOKEN в .env", file=sys.stderr)
        return 2
    cats = set(FIELD_CATEGORY.values()) if args.fields == "all" else {c.strip() for c in args.fields.split(",")}
    unknown = cats - set(FIELD_CATEGORY.values())
    if unknown:
        print("Непознати категории: " + ", ".join(sorted(unknown)), file=sys.stderr)
        return 2
    import requests
    from docautomate.app import default_data_dir
    data_dir = args.data_dir or default_data_dir()
    conn = sqlite3.connect(data_dir / "docautomate.db")
    conn.row_factory = sqlite3.Row
    records = importer.fetch_airtable(token)                  # read only (GET)
    st = import_files(conn, records, data_dir, cats, requests.Session(), dry_run=args.dry_run, pause=0.05)
    print(f"Записи в Airtable: {len(records)}; копирани файлове: {st['copied']} ({st['bytes'] / 1e6:.1f} MB);"
          f" вече копирани: {st['skipped_existing']}; без работник в програмата: {st['no_worker']};"
          f" грешки: {st['failed']}" + ("  (ПРОБА – нищо не е записано)" if args.dry_run else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
