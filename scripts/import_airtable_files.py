"""Copy the workers' files and the employers' request files from Airtable into Docautomate now.

    python scripts/import_airtable_files.py [--fields all|passport,documents,...] [--no-requests] [--dry-run]

The program does the same by itself on its 5-minute Airtable read (new files only); this script is for the
first, large copy, so it can be measured with --dry-run and watched. Only READS from Airtable (record lists
and file downloads); nothing is written there (the operator's rule). The work is in
docautomate/airtable_files.py: each Airtable file is copied once (its id is remembered), the worker is found
by the Airtable record id, a request's firm by the same name matching the sync uses, and every copied file
is written to the change history.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from docautomate import airtable_files, airtable_sync, importer  # noqa: E402
from docautomate.ai_text import load_dotenv  # noqa: E402

FIELD_CATEGORY = airtable_files.FIELD_CATEGORY


def import_files(conn, records, data_dir: Path, categories: set[str], session, dry_run=False, pause=0.0) -> dict:
    """Worker files of the given groups (kept for the tests and older notes)."""
    airtable_files.init(conn)
    return airtable_files.copy_worker_files(conn, records, data_dir, session, categories, dry_run, pause)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Копира файловете от Airtable (само четене)")
    p.add_argument("--fields", default="all",
                   help="групи, разделени със запетая (passport, documents, invitation, permit, insurance,"
                        " visa_interview, nap) или all. По подразбиране: all")
    p.add_argument("--no-requests", action="store_true", help="без заявките на работодателите")
    p.add_argument("--dry-run", action="store_true", help="само брои какво ще се копира")
    p.add_argument("--data-dir", type=Path, default=None)
    args = p.parse_args(argv)
    load_dotenv(ROOT / ".env")
    token = os.environ.get("AIRTABLE_TOKEN", "").strip()
    if not token:
        print("Няма AIRTABLE_TOKEN в .env", file=sys.stderr)
        return 2
    groups = set(FIELD_CATEGORY.values())
    cats = groups if args.fields == "all" else {c.strip() for c in args.fields.split(",")}
    if cats - groups:
        print("Непознати групи: " + ", ".join(sorted(cats - groups)), file=sys.stderr)
        return 2
    import requests
    from docautomate.app import default_data_dir
    data_dir = args.data_dir or default_data_dir()
    conn = sqlite3.connect(data_dir / "docautomate.db")
    conn.row_factory = sqlite3.Row
    airtable_files.init(conn)
    airtable_sync.load_employer_aliases(conn)
    session = requests.Session()
    records = importer.fetch_airtable(token)                  # read only (GET)
    st = airtable_files.copy_worker_files(conn, records, data_dir, session, cats, args.dry_run, 0.05)
    tail = "  (ПРОБА – нищо не е записано)" if args.dry_run else ""
    print(f"Работници – записи в Airtable: {len(records)}; копирани файлове: {st['copied']}"
          f" ({st['bytes'] / 1e6:.1f} MB); вече копирани: {st['skipped_existing']};"
          f" без работник в програмата: {st['no_worker']}; грешки: {st['failed']}{tail}")
    for e in st.get("errors", [])[:20]:
        print("  грешка:", e, file=sys.stderr)
    if not args.no_requests:
        reqs = airtable_files.fetch_requests(token, session)     # read only (GET)
        rq = airtable_files.copy_requests(conn, reqs, data_dir, session, args.dry_run, 0.05)
        print(f"Заявки – записи: {len(reqs)}; копирани файлове: {rq['copied']} ({rq['bytes'] / 1e6:.1f} MB);"
              f" вече копирани: {rq['skipped_existing']}; нови длъжности: {rq['positions_new']};"
              f" фирми без работодател тук: {len(rq['unmatched'])}; грешки: {rq['failed']}{tail}")
        for name in rq["unmatched"]:
            print("  без работодател:", name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
