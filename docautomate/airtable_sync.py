"""Two-way sync between the local database and the client's Airtable "Candidates" table.

Truth rule (operator decision 2026-11-29): Airtable's value is the truth, except a value a PERSON typed
in the program after the worker was linked to the Airtable record (the change history shows who) - that
one is kept, and when Airtable changed the same field too it is written to sync_log as a conflict for
the График banner. A difference nobody typed here (left over from an import, or typed before the first
Airtable read) is not a change of the program: the next read takes Airtable's value. Reading never
erases: when Airtable is empty and never had the program's value, the program keeps it.
A worker who is twice in Airtable keeps the plain three-way rule, so the two records cannot overwrite
each other on every read. Deletes never propagate to Airtable.

The token is read from the AIRTABLE_TOKEN environment variable (.env is auto-loaded by
ai_text.load_dotenv) and is never written to the repository.

WRITES ARE LOCKED (operator decision, 2026-11-29: no write to Airtable under any
circumstances for now). The sync only READS from Airtable; push_record never sends a
request. The lock is a code constant on purpose, not a setting or environment variable:
lifting it needs a code change approved by the operator.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import sqlite3
import threading
import time

from . import importer

log = logging.getLogger(__name__)

AIRTABLE_WRITES_ALLOWED = False   # see module docstring: read-only until the operator lifts it in code
PULL_INTERVAL = 300          # seconds between background pulls
_PUSH_DELAY = 0.25           # stay well under the 5 req/s Airtable limit
_QUEUE_WAIT = 5              # seconds the background loop waits for a push before looking at the pull clock
_ERROR_BACKOFF = 30          # seconds the background loop rests after a failed round before the next one
# One Airtable read at a time in this process: the background read and the manual button (or two presses)
# would otherwise merge the same records side by side and report false errors.
_pull_lock = threading.Lock()

# Airtable field -> local candidate column for the simple two-way fields.
TEXT_FIELDS = {
    "Име": "name_cyr",
    "Име лат": "name_lat",
    "Номер паспорт": "passport_no",
    "Контакт": "contact",
    "Вх.номер": "in_no",
}
DATE_FIELDS = {
    "Дата на раждане": "birth_date",
    "Дата на входиране": "filed_date",
    "Получено разрешение на": "permit_date",
    "Интервю": "visa_interview_date",
    "Билет": "ticket_date",
    "Срок": "residence_until",
}
SELECT_FIELDS = {"Статус": "status", "Тип виза": "visa_type"}
# select fields resolved through another table, pushed with typecast
LOOKUP_FIELDS = {"Фирма": "employer", "Позиция": "position", "Държава": "citizenship"}
# read-only in the app: pulled into candidate.airtable_extra, never pushed
EXTRA_FIELDS = ("Резюме", "Заглавие", "Структура Интервю виза",
                "Паспорт и свидетелство", "Документи", "Invitation Letter", "Разрешение",
                "Мед.застраховка", "Интервю виза", "НАП", "Application form")

# Airtable field -> further program columns it also fills, each with the same truth rule as a synced field
# (operator decision 2026-12-15: Airtable's „Билет“ is the day the worker arrives, so it fills „Пристигане“ as
# well as „Самолетен билет“). The name labels the pair in the sync log and the differences banner.
ALSO_FILLS = {"Билет": (("arrival_date", "Пристигане"),)}

SYNCED = {**TEXT_FIELDS, **DATE_FIELDS, **SELECT_FIELDS, **LOOKUP_FIELDS}
# the candidate column behind each field, as the change history (audit_log.field) names it
LOOKUP_COLUMN = {"Фирма": "employer_id", "Позиция": "position_id", "Държава": "citizenship_id"}
COLUMN = {**TEXT_FIELDS, **DATE_FIELDS, **SELECT_FIELDS, **LOOKUP_COLUMN}

_queue: queue.Queue = queue.Queue()
_worker_started = False


def _token() -> str:
    if os.environ.get("DOCAUTOMATE_NO_AIRTABLE", "").strip().lower() in ("1", "true", "yes"):
        return ""
    return os.environ.get("AIRTABLE_TOKEN", "").strip()


def enabled() -> bool:
    return bool(_token())


def _norm(v):
    """One canonical shape for comparing values from the two sides."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, list):
        return ", ".join(str(x.get("filename", x) if isinstance(x, dict) else x) for x in v)
    return str(v)


LATIN_FIELDS = {"Име лат", "Номер паспорт"}
_LOOKALIKE = str.maketrans("АаВЕеКМНОоРрСсТХхуІі", "AaBEeKMHOoPpCcTXxyIi")
_INVISIBLE = dict.fromkeys(map(ord, "​‌‍‎‏‪‫‬‭‮⁦⁧⁨⁩﻿"))


def _cmp(field, v) -> str:
    """Comparison form: the same value typed differently compares equal.
    Names of employers, positions and countries use the importer's name key (capitals, punctuation,
    spaces and alphabet ignored: ALFA OOD = АЛФА ООД); other text ignores invisible marks and
    differences in spacing (a non-breaking space equals a space)."""
    s = _norm(v).translate(_INVISIBLE).replace("\xa0", " ")
    s = " ".join(s.split())
    if field in LATIN_FIELDS:
        s = s.translate(_LOOKALIKE)    # a Cyrillic "с" typed into a Latin name is the same letter on paper
    if field == "Номер паспорт":
        s = s.replace(" ", "")         # FA 0608954 = FA0608954: a passport number has no spaces
    if field in LOOKUP_FIELDS:
        k = importer.name_key(s)
        return _FIRMA_ALIAS.get(k, k) if field == "Фирма" else k
    return s


# Airtable employer names the operator has declared to be an existing employer (the same mapping file the
# importer uses, data/import-map.json): name key of the Airtable spelling -> name key of the local employer.
_FIRMA_ALIAS: dict = {}
_FIRMA_ALIAS_ID: dict = {}   # the same decisions as employer ids: assignment uses the exact employer chosen
MAP_FILE = "import-map.json"


def load_employer_aliases(conn, mapping: dict | None = None) -> dict:
    """Read the operator's employer decisions (from `mapping`, else data/import-map.json) into _FIRMA_ALIAS."""
    global _FIRMA_ALIAS, _FIRMA_ALIAS_ID
    if mapping is None:
        # the map file sits next to the database; found through the connection itself, because the
        # background sync thread has no Flask application context
        from pathlib import Path
        db_file = next((r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main"), "")
        p = Path(db_file).parent / MAP_FILE if db_file else None
        mapping = json.loads(p.read_text(encoding="utf-8")) if p and p.exists() else {}
    out, ids = {}, {}
    for at_name, eid in (mapping.get("employers") or {}).items():
        if eid == "new":
            continue
        row = conn.execute("SELECT name FROM employer WHERE id=?", (int(eid),)).fetchone()
        if row:
            out[importer.name_key(at_name)] = importer.name_key(row["name"])
            ids[importer.name_key(at_name)] = int(eid)
    _FIRMA_ALIAS, _FIRMA_ALIAS_ID = out, ids
    return out


def local_fields(conn, cand) -> dict:
    """The candidate row expressed in Airtable field names (only the two-way fields)."""
    out = {a: _norm(cand[col]) for a, col in TEXT_FIELDS.items()}
    out.update({a: _norm(cand[col]) for a, col in DATE_FIELDS.items()})
    out.update({a: _norm(cand[col]) for a, col in SELECT_FIELDS.items()})
    for a, kind in LOOKUP_FIELDS.items():
        if kind == "employer" and cand["employer_id"]:
            out[a] = _norm(conn.execute("SELECT name FROM employer WHERE id=?",
                                        (cand["employer_id"],)).fetchone()["name"])
        elif kind == "position" and cand["position_id"]:
            out[a] = _norm(conn.execute("SELECT title FROM position WHERE id=?",
                                        (cand["position_id"],)).fetchone()["title"])
        elif kind == "citizenship" and cand["citizenship_id"]:
            out[a] = _norm(conn.execute("SELECT name FROM country WHERE id=?",
                                        (cand["citizenship_id"],)).fetchone()["name"])
        else:
            out[a] = ""
    return out


def _snapshot(conn, airtable_id) -> dict:
    row = conn.execute("SELECT snapshot FROM sync_state WHERE airtable_id=?", (airtable_id,)).fetchone()
    return json.loads(row["snapshot"]) if row else {}


def _save_snapshot(conn, airtable_id, cid, fields: dict):
    # linked_at: the first merge of this record, set once (the update below leaves it)
    conn.execute(
        "INSERT INTO sync_state (airtable_id, candidate_id, snapshot, synced_at, linked_at)"
        " VALUES (?,?,?,datetime('now','localtime'),datetime('now','localtime'))"
        " ON CONFLICT(airtable_id) DO UPDATE SET candidate_id=excluded.candidate_id,"
        " snapshot=excluded.snapshot, synced_at=excluded.synced_at",
        (airtable_id, cid, json.dumps(fields, ensure_ascii=False)))


def _person_changed(conn, cid, column, since) -> bool:
    """Did a person change this field of the worker in the program since `since` (when the worker was linked
    to the Airtable record)? Every edit in the program goes through app._update or the status change and is
    written to the change history with the logged-in user; imports, data fixes and this sync write with no
    user. Before the first merge (`since` empty) nothing counts: the record has no baseline yet."""
    if not since:
        return False
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit_log'").fetchone():
        return False   # a database without the change history (bare test databases) has no person edits
    return conn.execute(
        "SELECT 1 FROM audit_log WHERE entity='candidate' AND entity_id=? AND field=? AND user_id IS NOT NULL"
        " AND at>=? LIMIT 1", (cid, column, since)).fetchone() is not None


def _log(conn, direction, cid, aid, field="", local="", remote="", message=""):
    conn.execute(
        "INSERT INTO sync_log (direction, candidate_id, airtable_id, field, local_val, remote_val, message)"
        " VALUES (?,?,?,?,?,?,?)", (direction, cid, aid, field, _norm(local), _norm(remote), message))


def _merge_also(conn, cid, aid, a, remote_val, snap_val, twice, since, stats) -> list:
    """The further program columns Airtable field `a` also fills (ALSO_FILLS). Each follows the field's truth
    rule against the field's last read (the snapshot): Airtable's value is taken unless a person typed the
    column here after the link (then it is kept, and shown as a difference when Airtable changed too); reading
    never erases a value Airtable never had. A person twice in Airtable: an empty column is filled once and a
    filled one is then left alone, so the two records cannot overwrite each other on every read.
    Returns the labels whose column now equals Airtable (their difference lines leave the banner)."""
    same = []
    for col, name in ALSO_FILLS.get(a, ()):
        label = f"{a} → {name}"
        l = _norm(conn.execute(f"SELECT {col} FROM candidate WHERE id=?", (cid,)).fetchone()[0])
        rk, lk, sk = _cmp(a, remote_val), _cmp(a, l), _cmp(a, snap_val)
        if rk == lk:
            same.append(label)
            continue
        r_ch = rk != sk
        l_ch = lk != sk and (_person_changed(conn, cid, col, since) or (twice and bool(lk)))
        if l_ch:
            if r_ch:
                stats["conflicts"] += 1
                _log(conn, "conflict", cid, aid, label, l, remote_val,
                     "И двете страни са променени – пазена е стойността, въведена в програмата")
            continue
        if not rk and lk != sk:
            continue   # Airtable is empty and never had this value: reading does not erase it here
        apply_remote(conn, cid, col, remote_val)
        stats["applied"] += 1
        _log(conn, "pull", cid, aid, label, l, remote_val, "Получено от Airtable" if r_ch else
             "Взето от Airtable – стойността тук не е въведена от служител")
        same.append(label)
    return same


def apply_remote(conn, cid, col, value):
    """Write one pulled value into the local row. A status change also restarts the status clock and is
    written to the status history, exactly as a change made in the app (the grid counts days in status)."""
    if col == "status":
        old = conn.execute("SELECT status FROM candidate WHERE id=?", (cid,)).fetchone()["status"]
        if old == value:
            return
        conn.execute("UPDATE candidate SET status=?, status_changed_at=datetime('now','localtime'),"
                     " updated_at=datetime('now','localtime') WHERE id=?", (value, cid))
        conn.execute("INSERT INTO status_history (candidate_id, old_status, new_status, changed_by)"
                     " VALUES (?,?,?,?)", (cid, old, value, "Airtable"))
        return
    conn.execute(f"UPDATE candidate SET {col}=?, updated_at=datetime('now','localtime') WHERE id=?",
                 (value, cid))


def _employer_by_name(conn, name):
    """The employer an Airtable name means: the operator's mapping first, then the name key, else a new one."""
    key = importer.name_key(name)
    if key in _FIRMA_ALIAS_ID:
        return _FIRMA_ALIAS_ID[key]          # the operator chose this exact employer
    key = _FIRMA_ALIAS.get(key, key)
    eid = next((e["id"] for e in conn.execute("SELECT id, name FROM employer")
                if importer.name_key(e["name"]) == key), None)
    return eid if eid is not None else importer._get_or_create_employer(conn, name, _NullStats())


def _fit_to_employer(conn, cid, title):
    """After an employer change: the position and the chosen workplace must belong to the new employer.
    The position is looked up (or added) by the same title under the new employer; a workplace address
    of the old employer is cleared so the documents fall back to the new employer's addresses."""
    w = conn.execute("SELECT employer_id, position_id, workplace_address FROM candidate WHERE id=?",
                     (cid,)).fetchone()
    eid = w["employer_id"]
    if w["position_id"]:
        owner = conn.execute("SELECT employer_id FROM position WHERE id=?", (w["position_id"],)).fetchone()
        if not owner or owner["employer_id"] != eid:
            pid = importer._position_for(conn, eid, title, _NullStats()) if eid and title else None
            apply_remote(conn, cid, "position_id", pid)
    addr = (w["workplace_address"] or "").strip()
    if addr and not (eid and conn.execute("SELECT 1 FROM employer_address WHERE employer_id=? AND address=?",
                                          (eid, addr)).fetchone()):
        apply_remote(conn, cid, "workplace_address", "")


def forget_deleted(conn, cid, label=""):
    """The worker is being deleted here: remember every Airtable record linked to them, so the next read
    does not create them again, and drop their snapshots (nothing is sent to Airtable)."""
    aids = {r["airtable_id"] for r in conn.execute("SELECT airtable_id FROM sync_state WHERE candidate_id=?", (cid,))}
    own = conn.execute("SELECT airtable_id FROM candidate WHERE id=?", (cid,)).fetchone()
    if own and own["airtable_id"]:
        aids.add(own["airtable_id"])
    for aid in aids:
        conn.execute("INSERT OR IGNORE INTO sync_deleted (airtable_id, label) VALUES (?,?)", (aid, label))
    conn.execute("DELETE FROM sync_state WHERE candidate_id=?", (cid,))
    return len(aids)


def _keep_creation_day(conn, cid, created_time):
    """The worker was entered in Airtable before reaching this program: their creation day is Airtable's
    (createdTime, UTC), not the import day. Only moves the day back; „Нов“ counts its delay from it."""
    if not created_time:
        return
    from datetime import datetime
    try:
        local = datetime.fromisoformat(str(created_time).replace("Z", "+00:00")).astimezone()
    except ValueError:
        return
    day = local.strftime("%Y-%m-%d %H:%M:%S")
    conn.execute("UPDATE candidate SET created_at=? WHERE id=? AND (created_at IS NULL OR created_at > ?)",
                 (day, cid, day))


def _pull_record(conn, rec, stats):
    """Merge one Airtable record into the local database."""
    aid = rec["_id"]
    if conn.execute("SELECT 1 FROM sync_deleted WHERE airtable_id=?", (aid,)).fetchone():
        return  # the worker was deleted here on purpose: reading Airtable does not bring them back
    remote = {a: _norm(rec.get(a)) for a in SYNCED}
    cand = conn.execute("SELECT * FROM candidate WHERE airtable_id=?", (aid,)).fetchone()
    if cand is None:
        # a person who is twice in Airtable has one worker here: the second record is known through
        # sync_state, so it is not linked again (and the worker's airtable_id is not flipped) on every read
        cand = conn.execute("SELECT ca.* FROM sync_state s JOIN candidate ca ON ca.id=s.candidate_id"
                            " WHERE s.airtable_id=?", (aid,)).fetchone()
    if cand is None and not (remote.get("Име") or remote.get("Име лат") or remote.get("Номер паспорт")):
        return  # an empty Airtable row is not a worker (same rule as the importer)
    if cand is None:
        # link to a local record that looks like the same person, else create a new worker
        cand = importer._find_candidate(
            conn, None, remote.get("Номер паспорт") or None,
            remote.get("Име") or None, remote.get("Дата на раждане") or None,
            remote.get("Име лат") or "")
        if cand is None:
            cols = {col: remote[a] for a, col in TEXT_FIELDS.items() if remote[a]}
            for a, col in DATE_FIELDS.items():
                if remote[a]:
                    cols[col] = remote[a]
            for a, col in SELECT_FIELDS.items():
                if remote[a]:
                    cols[col] = remote[a]
            cols["airtable_id"] = aid
            cid = conn.execute(
                f"INSERT INTO candidate ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                list(cols.values())).lastrowid
            _log(conn, "pull", cid, aid, message="Нов работник, дошъл от Airtable")
            stats["created"] += 1
            cand = conn.execute("SELECT * FROM candidate WHERE id=?", (cid,)).fetchone()
            # no return here: the merge below (empty snapshot) resolves Фирма, Позиция and Държава
        else:
            if not cand["airtable_id"]:
                conn.execute("UPDATE candidate SET airtable_id=? WHERE id=?", (aid, cand["id"]))
            _log(conn, "pull", cand["id"], aid, message="Свързан със съществуващ запис")

    cid = cand["id"]
    _keep_creation_day(conn, cid, rec.get("_createdTime"))
    snap = _snapshot(conn, aid)
    local = local_fields(conn, cand)
    row = conn.execute("SELECT linked_at FROM sync_state WHERE airtable_id=?", (aid,)).fetchone()
    since = row["linked_at"] if row else None
    # a person twice in Airtable: each record has its own snapshot, and only the plain three-way rule keeps
    # the two from overwriting each other on every read
    twice = conn.execute("SELECT 1 FROM sync_state WHERE candidate_id=? AND airtable_id<>? LIMIT 1",
                         (cid, aid)).fetchone() is not None
    dirty_remote = False
    take = set()   # fields whose Airtable value is taken
    for a in SYNCED:
        r, l, s = remote[a], local[a], snap.get(a, "")
        rk, lk, sk = _cmp(a, r), _cmp(a, l), _cmp(a, s)   # compare by meaning, not by spelling
        if rk == lk:
            continue
        r_ch = rk != sk
        # the program's own change: different from the last read AND typed by a person since the link
        l_ch = lk != sk and (twice or _person_changed(conn, cid, COLUMN[a], since))
        if l_ch:
            dirty_remote = True   # kept here: a person typed it (Airtable is never written to)
            if r_ch:
                stats["conflicts"] += 1
                _log(conn, "conflict", cid, aid, a, l, r,
                     "И двете страни са променени – пазена е стойността, въведена в програмата")
            continue
        if not rk and lk != sk:
            continue   # Airtable is empty and never had this value: reading does not erase it here
        take.add(a)
        if a in LOOKUP_FIELDS:
            continue   # resolved through another table below; never a direct column write
        apply_remote(conn, cid, SYNCED[a], r)
        stats["applied"] += 1
        _log(conn, "pull", cid, aid, a, l, r, "Получено от Airtable" if r_ch else
             "Взето от Airtable – стойността тук не е въведена от служител")
    also_same = []   # the further columns a field fills (ALSO_FILLS), each by the same rule
    for a in ALSO_FILLS:
        also_same += _merge_also(conn, cid, aid, a, remote[a], snap.get(a, ""), twice, since, stats)
    # employer / position / country selects: apply pulled names the way the importer does
    employer_changed = False
    for a, kind in LOOKUP_FIELDS.items():
        if a not in take:
            continue
        name = remote.get(a, "")
        if not name:
            # cleared in Airtable and unchanged here: clear it here too, like any other field
            apply_remote(conn, cid, {"employer": "employer_id", "position": "position_id",
                                     "citizenship": "citizenship_id"}[kind], None)
            employer_changed |= kind == "employer"
            stats["applied"] += 1
            _log(conn, "pull", cid, aid, a, local.get(a), "", "Изчистено в Airtable")
            continue
        done = False
        if kind == "employer":
            apply_remote(conn, cid, "employer_id", _employer_by_name(conn, name))
            employer_changed = done = True
        elif kind == "position":
            eid = conn.execute("SELECT employer_id FROM candidate WHERE id=?", (cid,)).fetchone()["employer_id"]
            if eid:
                pid = importer._position_for(conn, eid, name, _NullStats())
                apply_remote(conn, cid, "position_id", pid)
                done = True
        elif kind == "citizenship":
            from .db import find_country
            c = find_country(conn, name)
            if c:   # a country name the program does not know (a typo in Airtable) leaves the program's
                apply_remote(conn, cid, "citizenship_id", c["id"])
                done = True
        if done:
            stats["applied"] += 1
            _log(conn, "pull", cid, aid, a, local.get(a), name, "Получено от Airtable")
    if employer_changed:
        _fit_to_employer(conn, cid, remote.get("Позиция") or local.get("Позиция", ""))
    cand = conn.execute("SELECT * FROM candidate WHERE id=?", (cid,)).fetchone()
    # a difference that is gone (taken from Airtable, or Airtable now says the same) leaves the banner
    now = local_fields(conn, cand)
    same = [a for a in SYNCED if _cmp(a, now[a]) == _cmp(a, remote[a])] + also_same
    if same:
        conn.execute(f"UPDATE sync_log SET seen=1 WHERE direction='conflict' AND seen=0 AND candidate_id=?"
                     f" AND airtable_id=? AND field IN ({','.join('?' * len(same))})", (cid, aid, *same))
    _pull_extra(conn, cand, rec)
    # snapshot = what Airtable holds now: pulled values match local; a value a person typed here stays
    # "locally changed" (and is kept on the next read), any other difference is taken from Airtable
    _save_snapshot(conn, aid, cid, remote)
    if dirty_remote and AIRTABLE_WRITES_ALLOWED:
        _queue.put(cid)


def _pull_extra(conn, cand, rec):
    """Cache the read-only Airtable columns (AI texts, attachment cells) for the grid."""
    extra = {}
    for a in EXTRA_FIELDS:
        v = rec.get(a)
        if isinstance(v, list):
            extra[a] = [x.get("filename", "") if isinstance(x, dict) else str(x) for x in v]
        elif v is not None:
            extra[a] = str(v)
    conn.execute("UPDATE candidate SET airtable_extra=? WHERE id=?",
                 (json.dumps(extra, ensure_ascii=False), cand["id"]))


class _NullStats:
    """importer._get_or_create_* bump counters on a stats object; pull doesn't need them."""
    employers_new = positions_new = 0


def _rollback(conn):
    try:
        conn.rollback()
    except Exception:  # noqa: BLE001 - nothing more can be undone; the caller reports the original error
        pass


def _log_error(conn, cid, aid, message) -> bool:
    """An error line for the banner, committed at once. Best effort: the database itself may be what fails
    (e.g. „database is locked“), and then the line goes to the service log instead of being lost silently."""
    try:
        _log(conn, "error", cid, aid, message=message)
        conn.commit()
        return True
    except Exception as exc:  # noqa: BLE001
        _rollback(conn)
        log.error("Airtable sync: %s (not written to sync_log: %s)", message, exc)
        return False


def pull(conn, files=True) -> dict:
    """One full Airtable -> app merge. Returns small stats. files=True (the 5-minute background read) also
    copies the files added in Airtable since the last read: workers' attachment cells and the employers'
    request files (airtable_files; read only, each file once).
    Only one read runs at a time in the process: when another is running this returns at once with
    stats["busy"] = True and reads nothing."""
    stats = {"applied": 0, "conflicts": 0, "created": 0, "errors": 0}
    if not _pull_lock.acquire(blocking=False):
        stats["busy"] = True
        return stats
    try:
        _pull(conn, files, stats)
    finally:
        _pull_lock.release()
    return stats


def _pull(conn, files, stats):
    try:
        load_employer_aliases(conn)
    except Exception as exc:  # noqa: BLE001 – a broken map file must not stop the read; logged
        _log_error(conn, None, None, f"import-map.json: {exc}")   # committed now: no record rollback loses it
    try:
        records = importer.fetch_airtable(_token(), importer.DEFAULT_BASE, importer.DEFAULT_TABLE)
    except Exception as exc:  # noqa: BLE001 – logged, banner shows it
        _log_error(conn, None, None, f"Airtable четене: {exc}")
        stats["errors"] += 1
        return
    for rec in records:
        one = dict.fromkeys(("applied", "conflicts", "created"), 0)
        try:
            if conn.in_transaction:
                conn.commit()
            # one record = one write transaction, taken BEFORE the record is read: worker, lookups, extras and
            # snapshot together, and a person's edit cannot land between the read and the write (it waits)
            conn.execute("BEGIN IMMEDIATE")
            _pull_record(conn, rec, one)
            conn.commit()
        except Exception as exc:  # noqa: BLE001
            _rollback(conn)
            _log_error(conn, None, rec.get("_id"), f"pull запис: {exc}")
            stats["errors"] += 1
            continue
        for k, v in one.items():   # counted only once the record's work is committed
            stats[k] += v
    if files:
        _pull_files(conn, records, stats)


def _pull_files(conn, records, stats):
    """New Airtable files for workers and employers. A failure is logged and never stops the read."""
    import requests
    from . import airtable_files
    session = requests.Session()
    data_dir = airtable_files.data_dir_of(conn)
    try:
        st = airtable_files.copy_worker_files(conn, records, data_dir, session)
        rq = airtable_files.copy_requests(conn, airtable_files.fetch_requests(_token(), session), data_dir, session)
        stats["files"] = st["copied"] + rq["copied"]
        for e in (st.get("errors", []) + rq.get("errors", []))[:20]:
            _log(conn, "error", None, None, message=f"файл от Airtable: {e}")
        conn.commit()
    except Exception as exc:  # noqa: BLE001 – logged, the banner shows it
        _rollback(conn)
        _log_error(conn, None, None, f"файлове от Airtable: {exc}")
        stats["errors"] += 1


def push_record(conn, cid, session=None) -> bool:
    """PATCH one local row into Airtable. Creates the record when it has no airtable_id.
    Locked: returns False without any request while AIRTABLE_WRITES_ALLOWED is False."""
    if not AIRTABLE_WRITES_ALLOWED:
        return False
    import requests
    s = session or requests.Session()
    cand = conn.execute("SELECT * FROM candidate WHERE id=?", (cid,)).fetchone()
    if cand is None:
        return False
    aid = cand["airtable_id"]
    fields = local_fields(conn, cand)
    snap = _snapshot(conn, aid) if aid else {}
    changed = {a: v for a, v in fields.items() if v != snap.get(a, "")}
    if not aid:
        changed = {a: v for a, v in fields.items() if v}
        if not changed:
            return False
    if not changed:
        return True
    url = f"https://api.airtable.com/v0/{importer.DEFAULT_BASE}/{importer.DEFAULT_TABLE}"
    headers = {"Authorization": f"Bearer {_token()}", "Content-Type": "application/json"}
    try:
        if aid:
            r = s.patch(f"{url}/{aid}", headers=headers, timeout=30,
                        json={"fields": changed, "typecast": True})
        else:
            r = s.post(url, headers=headers, timeout=30,
                       json={"fields": changed, "typecast": True})
        if r.status_code == 429:
            time.sleep(30)
            r = s.request("PATCH" if aid else "POST", f"{url}/{aid}" if aid else url,
                          headers=headers, timeout=30,
                          json={"fields": changed, "typecast": True})
        if r.status_code in (401, 403):
            _log(conn, "error", cid, aid, message="Airtable отказа запис – проверете токена (data.records:write)")
            conn.commit()
            return False
        r.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        _log(conn, "error", cid, aid, message=f"push: {exc}")
        conn.commit()
        return False
    if not aid:
        aid = r.json().get("id")
        conn.execute("UPDATE candidate SET airtable_id=? WHERE id=?", (aid, cid))
        _log(conn, "create", cid, aid, message="Нов запис в Airtable")
    else:
        _log(conn, "push", cid, aid, message="Изпратени полета: " + ", ".join(changed))
    _save_snapshot(conn, aid, cid, fields)
    conn.commit()
    return True


def enqueue(cid):
    """Mark a locally edited worker for push; harmless when the worker is not running."""
    if enabled() and AIRTABLE_WRITES_ALLOWED:
        _queue.put(cid)


def pending_conflicts(conn) -> list:
    return conn.execute(
        "SELECT sl.*, ca.name_cyr FROM sync_log sl LEFT JOIN candidate ca ON ca.id=sl.candidate_id"
        " WHERE sl.direction='conflict' AND sl.seen=0 ORDER BY sl.id DESC").fetchall()


def ack_conflicts(conn):
    conn.execute("UPDATE sync_log SET seen=1 WHERE direction='conflict'")
    conn.commit()


def last_sync(conn):
    row = conn.execute("SELECT max(synced_at) AS t, count(*) AS n FROM sync_state").fetchone()
    return row["t"], row["n"]


def _worker(app):
    """Background loop: drain the push queue, then pull every PULL_INTERVAL seconds. A failed round (e.g.
    „database is locked“ while another writer holds the database) is logged and the loop goes on: the
    thread must never die silently while the banner still says the sync is on."""
    state = {"last_pull": 0.0}
    while True:
        try:
            _worker_round(app, state)
        except Exception as exc:  # noqa: BLE001 - the loop must outlive any single failure
            log.exception("Airtable sync round failed; next try in %s s", _ERROR_BACKOFF)
            _record_failure(app, exc)
            time.sleep(_ERROR_BACKOFF)


def _worker_round(app, state):
    from .db import connect
    from pathlib import Path
    try:
        cid = _queue.get(timeout=_QUEUE_WAIT)
    except queue.Empty:
        cid = None
    conn = connect(Path(app.config["DATABASE"]))
    try:
        batch = set()
        while cid is not None:
            batch.add(cid)
            try:
                cid = _queue.get_nowait()
            except queue.Empty:
                cid = None
        for b in batch:
            push_record(conn, b)
            time.sleep(_PUSH_DELAY)
        if time.time() - state["last_pull"] >= PULL_INTERVAL:
            try:
                pull(conn)
            finally:
                state["last_pull"] = time.time()   # a failed read is retried at the next interval
    finally:
        conn.close()


def _record_failure(app, exc):
    """Write the failed round to sync_log with a fresh connection, so the banner can show it."""
    from .db import connect
    from pathlib import Path
    try:
        conn = connect(Path(app.config["DATABASE"]))
    except Exception:  # noqa: BLE001 - already in the service log
        return
    try:
        _log_error(conn, None, None, f"Фоновото четене от Airtable спря с грешка и ще опита отново: {exc}")
    finally:
        conn.close()


def start(app):
    """Start the daemon sync worker once (called by the run entrypoint, not in tests)."""
    global _worker_started
    if _worker_started or not enabled():
        return False
    _worker_started = True
    threading.Thread(target=_worker, args=(app,), daemon=True, name="airtable-sync").start()
    return True
