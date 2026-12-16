"""One work address („Адрес на месторабота“) for every worker of one employer, by ЕИК.

Written for a client order (Стаф Мениджмънт, 03.12.2026: „адрес на месторабота на всички …“), but nothing about that
client is in the code: the employer and the address come from the command line.

    python -m docautomate.set_workplace --database data/docautomate.db --eik <ЕИК> \
        --address '<адресът, на който работят работниците>' [--seat '<седалището по Търговския регистър>'] [--dry-run]

--address is the place of work; --seat is the registered seat. They are usually different texts: passing the seat as
--address would make the seat every worker's place of work.

What it does, all in one transaction:
- the address goes FIRST in the employer's address list; the other addresses stay as further options. First matters:
  a worker with no address of their own gets the employer's first address in the documents, and it is the first
  choice for new workers;
- every worker of the employer gets the address as their own „Адрес на месторабота“ (no stale copies left);
- with --seat, the employer's „Седалище и адрес на управление“ is set to that text too;
- each changed worker and the seat are written to „История на промените“ under TOOL_USER (no person);
- --dry-run prints what would change and writes nothing; running it again changes nothing.
It touches no other employer, no case, no generated document (documents made earlier stay as they were).
"""
from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

TOOL_USER = "поправка: общ адрес на месторабота"


def _one_line(text) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _audit(conn, entity, entity_id, label, field, old, new) -> None:
    conn.execute(
        "INSERT INTO audit_log (user_id, username, action, entity, entity_id, label, field, old_value, new_value)"
        " VALUES (NULL,?,?,?,?,?,?,?,?)", (TOOL_USER, "update", entity, entity_id, label, field, old or "", new or ""))


def _label(row, name_key) -> str:
    return f"№ {row['ref_no'] or ''} {row[name_key] or ''}".strip()


def _workers_word(n: int) -> str:
    return "работник" if n == 1 else "работници"


def run(conn: sqlite3.Connection, eik: str, address: str, seat: str | None = None) -> dict:
    """Apply the change on `conn` (the caller commits or rolls back). Raises LookupError when the ЕИК does not
    name exactly one employer, ValueError for an empty address."""
    address = _one_line(address)
    seat = _one_line(seat) if seat else None
    if not address:
        raise ValueError("Адресът е празен.")
    key = re.sub(r"\s+", "", eik or "")
    emps = [e for e in conn.execute("SELECT * FROM employer") if re.sub(r"\s+", "", e["eik"] or "") == key]
    if len(emps) != 1:
        raise LookupError(f"ЕИК {eik}: намерени {len(emps)} работодатели, трябва точно един.")
    emp = emps[0]
    out = {"employer": emp["name"], "eik": emp["eik"], "before": Counter(), "workers": 0,
           "list_changed": False, "seat_changed": False}

    have = [r["address"] for r in conn.execute(
        "SELECT address FROM employer_address WHERE employer_id=? ORDER BY sort_order, id", (emp["id"],))]
    want = [address] + [a for a in have if _one_line(a) != address]
    if have != want:
        conn.execute("DELETE FROM employer_address WHERE employer_id=?", (emp["id"],))
        for i, a in enumerate(want):
            conn.execute("INSERT INTO employer_address (employer_id, address, sort_order) VALUES (?,?,?)",
                         (emp["id"], a, i))
        out["list_changed"] = True

    if seat and _one_line(emp["address"]) != seat:
        conn.execute("UPDATE employer SET address=?, updated_at=datetime('now','localtime') WHERE id=?",
                     (seat, emp["id"]))
        _audit(conn, "employer", emp["id"], _label(emp, "name"), "address", emp["address"], seat)
        out["seat_changed"] = True

    for w in conn.execute("SELECT id, ref_no, name_cyr, name_lat, workplace_address FROM candidate"
                          " WHERE employer_id=? ORDER BY id", (emp["id"],)).fetchall():
        old = w["workplace_address"] or ""
        out["before"][old or "(празно – документите взимат първия адрес на работодателя)"] += 1
        if old != address:
            conn.execute("UPDATE candidate SET workplace_address=?, updated_at=datetime('now','localtime')"
                         " WHERE id=?", (address, w["id"]))
            _audit(conn, "candidate", w["id"], _label(w, "name_cyr") if w["name_cyr"] else _label(w, "name_lat"),
                   "workplace_address", old, address)
            out["workers"] += 1
    return out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Един адрес на месторабота за всички работници на един работодател.")
    p.add_argument("--database", required=True, type=Path, help="път към docautomate.db")
    p.add_argument("--eik", required=True, help="ЕИК на работодателя")
    p.add_argument("--address", required=True, help="адресът на месторабота, точно както да излиза в документите")
    p.add_argument("--seat", help="по желание: и седалището на работодателя да е този текст")
    p.add_argument("--dry-run", action="store_true", help="само показва какво ще се смени, нищо не записва")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not args.database.is_file():
        print(f"Грешка: няма база {args.database}", file=sys.stderr)
        return 2
    conn = sqlite3.connect(str(args.database))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        try:
            res = run(conn, args.eik, args.address, args.seat)
        except (LookupError, ValueError) as exc:
            conn.rollback()
            print(f"Грешка: {exc}", file=sys.stderr)
            return 2
        print(f"Работодател: {res['employer']} (ЕИК {res['eik']})")
        print("Адрес на месторабота при работниците преди:")
        for text, n in res["before"].most_common():
            print(f"  {n:>4} × {text}")
        print("Адресът е първи в списъка на работодателя: " + ("сега" if res["list_changed"] else "вече беше"))
        if args.seat:
            print("Седалище: " + ("сменено" if res["seat_changed"] else "без промяна"))
        print(f"Сменен адрес на месторабота: {res['workers']} {_workers_word(res['workers'])}")
        if args.dry_run:
            conn.rollback()
            print("Проба: нищо не е записано.")
        else:
            conn.commit()
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
