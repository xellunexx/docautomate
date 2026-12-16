"""Copy files from the client's Airtable into Docautomate. READ ONLY: record lists and file downloads (GET);
nothing is ever written to Airtable (operator's rule, see airtable_sync).

Workers: each attachment cell of „Candidates“ becomes a worker attachment in the matching group.
Employers: the table Airtable calls „Positions“ is the list of the employers' requests (firm in „Job Title“,
position in „Department“, the request file in „ЗАЯВКА“). Its files go to the employer's „Заявки“ and a
position missing under that employer is added. A firm that matches no employer here is only reported:
employers are not created from the requests list.

Every Airtable file is copied once per worker (or employer): the pair is remembered in airtable_file, so
running again (the 5-minute read does) copies only new files, and a file that staff delete here is not copied
back to that worker. One Airtable file can belong to several people (a group permit, a shared document): each
of them gets a copy.
Every copied file is written to the change history.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from . import importer

# Airtable field of „Candidates“ -> worker attachment group (db.WORKER_ATTACHMENTS)
FIELD_CATEGORY = {
    "Паспорт и свидетелство": "passport",
    "Документи": "documents",
    "Invitation Letter": "invitation",
    "Разрешение": "permit",
    "Мед.застраховка": "insurance",
    "Интервю виза": "visa_interview",
    "НАП": "nap",
    "Application form": "documents",    # the Формуляр column is not in the График any more (client, 29.11.2026)
}
REQUESTS_TABLE = "tblHUWN4hEFkanhgZ"    # „Positions“ in Airtable: the employers' requests
REQ_FIRM, REQ_POSITION, REQ_FILES = "Job Title", "Department", "ЗАЯВКА"
IMPORT_USER = "импорт файлове Airtable"

SCHEMA = """
CREATE TABLE IF NOT EXISTS airtable_file (
    att_id TEXT NOT NULL,                  -- Airtable attachment id
    owner_type TEXT NOT NULL,
    owner_id INTEGER NOT NULL,             -- copied once to this owner, never again
    copied_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    PRIMARY KEY (att_id, owner_type, owner_id)
);
"""
_AT_NAME = re.compile(r"^(worker|employer)-(\d+)-at-(att[A-Za-z0-9]+)")
_AT_ID = re.compile(r"att[A-Za-z0-9]+")      # an Airtable attachment id: the only shape put into a file name
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def clean_file_name(name) -> str:
    """The last part of an uploaded or copied file name, without control characters (a CR/LF would break the
    download header), at most 200 characters."""
    text = _CONTROL.sub("", str(name or "")).replace("\\", "/")
    return Path(text).name.strip()[:200] or "файл"


def init(conn) -> None:
    # the first version remembered a file per Airtable id only (one owner per file): widen the key, keep the rows
    pk = [r[1] for r in conn.execute("PRAGMA table_info(airtable_file)") if r[5]]
    if pk == ["att_id"]:
        conn.execute("ALTER TABLE airtable_file RENAME TO airtable_file_v1")
        conn.executescript(SCHEMA)
        conn.execute("INSERT OR IGNORE INTO airtable_file (att_id, owner_type, owner_id, copied_at)"
                     " SELECT att_id, owner_type, owner_id, copied_at FROM airtable_file_v1")
        conn.execute("DROP TABLE airtable_file_v1")
    conn.executescript(SCHEMA)
    # files copied before this table existed carry the Airtable id in their stored name
    for r in conn.execute("SELECT stored_name FROM attachment WHERE stored_name LIKE '%-at-att%'").fetchall():
        m = _AT_NAME.match(r[0])
        if m:
            conn.execute("INSERT OR IGNORE INTO airtable_file (att_id, owner_type, owner_id) VALUES (?,?,?)",
                         (m.group(3), m.group(1), int(m.group(2))))
    conn.commit()


def data_dir_of(conn) -> Path:
    """The data folder is the database's folder (the background read has no Flask application context)."""
    db_file = next((r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main"), "")
    return Path(db_file).parent


def _safe_ext(name: str) -> str:
    return re.sub(r"[^a-z0-9.]", "", Path(name).suffix.lower())[:10]


def _label(conn, owner_type, owner_id) -> str:
    if owner_type == "worker":
        r = conn.execute("SELECT ref_no, name_cyr FROM candidate WHERE id=?", (owner_id,)).fetchone()
        return f"№ {r[0]} {r[1]}" if r else ""
    r = conn.execute("SELECT ref_no, name FROM employer WHERE id=?", (owner_id,)).fetchone()
    return f"№ {r[0]} {r[1]}" if r else ""


def _copy(conn, session, folder, owner_type, owner_id, category, group_label, att, stats, dry_run, pause):
    if not isinstance(att, dict) or not att.get("url") or not att.get("id"):
        return
    original = clean_file_name(att.get("filename"))
    if not isinstance(att["id"], str) or not _AT_ID.fullmatch(att["id"]):
        # the id goes into the file name on disk: anything but Airtable's own shape (a path part, a
        # separator) is refused, so a bad answer can never write outside data/attachments
        stats["failed"] += 1
        stats.setdefault("errors", []).append(f"{original}: непознат вид Airtable id на файла"[:200])
        return
    if conn.execute("SELECT 1 FROM airtable_file WHERE att_id=? AND owner_type=? AND owner_id=?",
                    (att["id"], owner_type, owner_id)).fetchone():
        stats["skipped_existing"] += 1
        return
    if dry_run:
        stats["copied"] += 1
        stats["bytes"] += att.get("size") or 0
        return
    stored = f"{owner_type}-{owner_id}-at-{att['id']}{_safe_ext(original)}"
    try:
        r = session.get(att["url"], timeout=120)          # read only
        r.raise_for_status()
        (folder / stored).write_bytes(r.content)
        aid = conn.execute("INSERT INTO attachment (owner_type, owner_id, category, stored_name, original_name)"
                           " VALUES (?, ?, ?, ?, ?)", (owner_type, owner_id, category, stored, original)).lastrowid
        conn.execute("INSERT OR IGNORE INTO airtable_file (att_id, owner_type, owner_id) VALUES (?,?,?)",
                     (att["id"], owner_type, owner_id))
        conn.execute("INSERT INTO audit_log (user_id, username, action, entity, entity_id, label, field,"
                     " old_value, new_value) VALUES (NULL, ?, 'create', 'attachment', ?, ?, ?, '', ?)",
                     (IMPORT_USER, aid, _label(conn, owner_type, owner_id), group_label, original))
        conn.commit()
        stats["copied"] += 1
        stats["bytes"] += len(r.content)
    except Exception as exc:  # noqa: BLE001 - one bad file must not stop the rest; counted and reported
        conn.rollback()
        stats["failed"] += 1
        stats.setdefault("errors", []).append(f"{original}: {exc}"[:200])
    if pause:
        time.sleep(pause)


def _stats() -> dict:
    return {"copied": 0, "skipped_existing": 0, "no_worker": 0, "failed": 0, "bytes": 0}


def copy_worker_files(conn, records, data_dir: Path, session, categories=None, dry_run=False, pause=0.0) -> dict:
    """Copy the attachment cells of the „Candidates“ records to the workers they belong to."""
    from .db import WORKER_ATTACHMENTS
    labels = dict(WORKER_ATTACHMENTS)
    stats = _stats()
    folder = Path(data_dir) / "attachments"
    folder.mkdir(parents=True, exist_ok=True)
    for rec in records:
        aid = rec.get("_id")
        row = conn.execute("SELECT id FROM candidate WHERE airtable_id=?", (aid,)).fetchone() or \
            conn.execute("SELECT ca.id FROM sync_state s JOIN candidate ca ON ca.id=s.candidate_id"
                         " WHERE s.airtable_id=?", (aid,)).fetchone()
        for field, category in FIELD_CATEGORY.items():
            if categories is not None and category not in categories:
                continue
            for att in rec.get(field) or []:
                if row is None:
                    stats["no_worker"] += 1
                    continue
                _copy(conn, session, folder, "worker", row[0], category, labels[category], att, stats,
                      dry_run, pause)
    return stats


def fetch_requests(token: str, session=None) -> list[dict]:
    """The employers' requests table (GET only)."""
    return importer.fetch_airtable(token, importer.DEFAULT_BASE, REQUESTS_TABLE, session=session)


def copy_requests(conn, records, data_dir: Path, session, dry_run=False, pause=0.0) -> dict:
    """Request files to the employer's „Заявки“, and the requested position when the employer lacks it."""
    from . import airtable_sync
    from .db import EMPLOYER_ATTACHMENTS
    label = dict(EMPLOYER_ATTACHMENTS)["requests"]
    stats = {**_stats(), "positions_new": 0, "unmatched": []}
    folder = Path(data_dir) / "attachments"
    folder.mkdir(parents=True, exist_ok=True)
    employers = [(e[0], e[1]) for e in conn.execute("SELECT id, name FROM employer")]
    for rec in records:
        firm = str(rec.get(REQ_FIRM) or "").strip()
        if not firm:
            continue
        key = importer.name_key(firm)
        eid = airtable_sync._FIRMA_ALIAS_ID.get(key)          # the operator's mapping first, as the sync does
        if eid is None:
            key = airtable_sync._FIRMA_ALIAS.get(key, key)
            eid = next((i for i, n in employers if importer.name_key(n) == key), None)
        if eid is None:
            if firm not in stats["unmatched"]:
                stats["unmatched"].append(firm)
            continue
        title = str(rec.get(REQ_POSITION) or "").strip()
        if title and not dry_run:
            known = {r[0] for r in conn.execute("SELECT id FROM position WHERE employer_id=?", (eid,))}
            pid = importer._position_for(conn, eid, title, airtable_sync._NullStats())   # same name key = same
            if pid not in known:
                stats["positions_new"] += 1
                conn.execute("INSERT INTO audit_log (user_id, username, action, entity, entity_id, label, field,"
                             " old_value, new_value) VALUES (NULL, ?, 'create', 'position', ?, ?, '', '', ?)",
                             (IMPORT_USER, pid, _label(conn, "employer", eid), title))
            conn.commit()
        for att in rec.get(REQ_FILES) or []:
            _copy(conn, session, folder, "employer", eid, "requests", label, att, stats, dry_run, pause)
    return stats
