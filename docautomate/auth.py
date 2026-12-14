"""Users, login and the change history (задание раздел 05).

Every active user may view and edit the three bases, create workers and employers, handle documents and
pick the Assigned person. Only a super user may delete a worker or employer, see the change history and
manage users. The very first start asks for the first super user instead of shipping a default password.
"""
from __future__ import annotations

import hashlib
import json
import math
import secrets
import sqlite3
import time
from datetime import timedelta
from functools import wraps
from urllib.parse import urlsplit

from flask import abort, current_app, flash, g, redirect, render_template, request, session, url_for
from itsdangerous import BadData, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

from . import lease_db, portal
from .db import get_db

SCHEMA = """
CREATE TABLE IF NOT EXISTS app_user (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    full_name TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    is_super INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- Who changed what and when, in the three bases. Rows stay after the record is deleted.
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    user_id INTEGER,
    username TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,                  -- create | update | delete
    entity TEXT NOT NULL,                  -- candidate | employer | position | case | attachment | a2 rows
    entity_id INTEGER,
    label TEXT NOT NULL DEFAULT '',        -- name/number of the record at the time
    field TEXT NOT NULL DEFAULT '',
    old_value TEXT NOT NULL DEFAULT '',
    new_value TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_audit_entity ON audit_log(entity, entity_id);
CREATE INDEX IF NOT EXISTS ix_audit_at ON audit_log(at);

-- Signed-in browsers. The cookie carries a random token; only its hash is kept here. Signing out removes the row,
-- a new password removes the user's other rows, so a copied cookie stops working (the cookie alone is not enough).
CREATE TABLE IF NOT EXISTS app_session (
    sid_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_app_session_user ON app_session(user_id);

-- Sign-in attempts, per user name at one visitor address (kind 'user', key 'name|address'), per visitor address
-- (kind 'ip') and per user name from anywhere (kind 'acct', never a lock: a slow path for unknown browsers).
-- Only a failed check writes here (failures, last_at, the lock). A good sign-in clears its name|address row and
-- leaves the other two as it found them.
CREATE TABLE IF NOT EXISTS login_throttle (
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    failures INTEGER NOT NULL DEFAULT 0,    -- failed attempts (forgotten FORGET_AFTER after last_at)
    last_at REAL NOT NULL DEFAULT 0,        -- unix time of the last failure
    locked_until REAL NOT NULL DEFAULT 0,   -- unix time; no sign-in for this name/address before it
    PRIMARY KEY (kind, key)
);
-- Attempts counted before their password check and not settled yet, one row per attempt and counter, each with its
-- own time: a check that never ends (its process died) goes stale on its own, whatever comes after it at the key.
CREATE TABLE IF NOT EXISTS login_attempt (
    rid TEXT NOT NULL,                      -- one per attempt
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    at REAL NOT NULL,                       -- unix time it was counted
    PRIMARY KEY (rid, kind, key)
);
CREATE INDEX IF NOT EXISTS ix_login_attempt_key ON login_attempt(kind, key);
CREATE INDEX IF NOT EXISTS ix_login_attempt_at ON login_attempt(at);
"""

# Sign-in throttling: after USER_FAILS attempts at one name from one address, or IP_FAILS from one address (any
# names, against spraying), each further attempt makes the wait longer: LOCK_BASE seconds, doubled per attempt, at
# most LOCK_MAX. The name lock is per address, so a stranger guessing a name locks only their own address, never the
# owner signing in elsewhere. Attempts are forgotten after FORGET_AFTER seconds without a new one. A good sign-in
# clears its name|address counter and takes back only its own attempt from the address counter, so one known account
# cannot reset the count for guessing the others; it puts that counter back as it found it (no new lock, the forget
# window not renewed).
# Guessing one name from many addresses: past ACCT_FAILS attempts at that name (from anywhere, within FORGET_AFTER), a
# browser that has not signed in to that user before waits ACCT_DELAY seconds after the last attempt at the name. It
# is never a lock: a browser a good sign-in marked (KNOWN_DAYS, signed cookie) goes straight on. The mark holds the
# user id and a digest of the password hash and the active flag, so a new password or stopping the user voids it.
# An attempt is counted (login_attempt) before its password check and settled after it: a failure writes failures,
# last_at and the lock, a good sign-in only removes its own row. An attempt arriving while counted attempts are still
# being checked, whose failure would lock (or start the slow path), waits (reading only, no write lock) for them to
# end and is then judged by what they turned out to be. Such attempts go through one at a time, so the k-th of N
# arriving together waits about k-1 check times; past PENDING_WAIT seconds it is refused (429, "1 s"). A settlement
# that cannot write is retried (SETTLE_TRIES, backoff); if it still fails, its own row is removed in a separate short
# write. An attempt row older than PENDING_STALE (a process that died mid-check) is dropped, uncounted: its outcome
# is unknown, and a good sign-in must not become a failure that locks the office.
USER_FAILS, IP_FAILS = 5, 20
PENDING_WAIT, PENDING_POLL, PENDING_STALE = 5.0, 0.02, 120
SETTLE_TRIES, SETTLE_BACKOFF = 3, 0.1
LOCK_BASE, LOCK_MAX, FORGET_AFTER = 30, 15 * 60, 60 * 60
ACCT_FAILS, ACCT_DELAY, KNOWN_DAYS = 30, 30, 180
SESSION_MAX_DAYS = 30  # a sign-in older than this ends even if the browser kept using it (checked in _load_user)

ENTITY_LABELS = {"candidate": "Работник", "employer": "Работодател", "position": "Длъжност", "case": "Случай",
                 "attachment": "Прикачен файл", "a2_employment_history": "Предишна работа",
                 "a2_assignment": "Разпределение"}
ENTITY_LABELS.update(lease_db.ENTITY_LABELS)  # a3: leasing rows in the same История на промените
AUDITED = set(ENTITY_LABELS)
# Columns not worth a history line (bookkeeping, set by the program).
SKIP_FIELDS = {"updated_at", "created_at", "status_changed_at", "ref_no", "airtable_id", "passport_scan"}

PUBLIC_ENDPOINTS = {"login", "setup", "static", "logout"}
# a3: the employer portal has its own link + e-mail code + cookie (lease_portal.py); never a staff login
PUBLIC_PREFIXES = ("lease_portal.", "lease_intake.")


def init(conn) -> None:
    conn.executescript(SCHEMA)
    have = {r[1] for r in conn.execute("PRAGMA table_info(candidate)")}
    if "assigned_user_id" not in have:
        conn.execute("ALTER TABLE candidate ADD COLUMN assigned_user_id INTEGER REFERENCES app_user(id)"
                     " ON DELETE SET NULL")


def current_user():
    return getattr(g, "user", None)


def safe_next(value: str | None) -> str | None:
    """The sign-in return address, only when it is a path on this site; else None (the caller goes home).
    A browser drops TAB and NEWLINE from an address and reads a backslash as a slash, so "/<TAB>/x" and "/\\x" would
    lead to another site: any control character or backslash rules the value out. Never raises."""
    if not value or "\\" in value or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme or parts.netloc or not value.startswith("/") or value[1:2] == "/":
        return None
    return value


def _now() -> float:
    return time.time()


_DUMMY_HASH: str | None = None


def _dummy_hash() -> str:
    """A hash no password matches, checked when the name is unknown, so an unknown name takes as long as a known."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = generate_password_hash(secrets.token_hex(16))
    return _DUMMY_HASH


def _sid_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _start_session(d, uid: int) -> None:
    """Sign this browser in: a fresh token in the cookie, its hash in app_session."""
    token = secrets.token_urlsafe(32)
    d.execute("INSERT INTO app_session (sid_hash, user_id) VALUES (?,?)", (_sid_hash(token), uid))
    d.execute("DELETE FROM app_session WHERE created_at < datetime('now','localtime',?)", (f"-{SESSION_MAX_DAYS} days",))
    d.commit()
    session.clear()
    session.permanent = True
    session["uid"] = uid
    session["sid"] = token


def _end_other_sessions(d, uid: int) -> None:
    """Every sign-in of `uid` except this browser's (after a new password, or when the user is stopped)."""
    d.execute("DELETE FROM app_session WHERE user_id=? AND sid_hash<>?", (uid, _sid_hash(session.get("sid") or "")))


def _throttle_keys(name: str) -> list[tuple[str, str]]:
    """The counters one password check at `name` touches: name at this address, this address, the name anywhere."""
    ip = portal.visitor_ip()[:64]
    acct = name.lower()[:128]
    return [("user", f"{acct}|{ip}"), ("ip", ip), ("acct", acct)]


def _known_name() -> str:
    return current_app.config["SESSION_COOKIE_NAME"] + portal.KNOWN_SUFFIX


def _known_signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt="docautomate-known-browser")


def _known_stamp(u) -> list:
    """What the mark is signed for: the user and the state of the account it was earned on. A new password hash or a
    change of the active flag gives another digest, so every mark made before no longer matches."""
    digest = hashlib.sha256(f"{u['password_hash']}|{int(bool(u['is_active']))}".encode()).hexdigest()[:16]
    return [u["id"], digest]


def _known_browser(u) -> bool:
    """This browser signed in as `u`, in the account's present state, before (the signed cookie a good sign-in leaves,
    at most KNOWN_DAYS old)."""
    raw = request.cookies.get(_known_name())
    if not u or not raw:
        return False
    try:
        return _known_signer().loads(raw, max_age=KNOWN_DAYS * 86400) == _known_stamp(u)
    except BadData:
        return False


def _mark_known(resp, u):
    resp.set_cookie(_known_name(), _known_signer().dumps(_known_stamp(u)), max_age=KNOWN_DAYS * 86400, httponly=True,
                    samesite="Lax", secure=portal.https_visitor())
    return resp


def _limit(kind: str) -> int:
    return {"user": USER_FAILS, "ip": IP_FAILS}.get(kind, ACCT_FAILS)


def _settled(row, now: float) -> int:
    """The failures of a (failures, last_at, locked_until) row that are not yet forgotten."""
    if not row or not row[0] or now - row[1] > FORGET_AFTER:
        return 0
    return row[0]


def _row(d, kind: str, key: str):
    return d.execute("SELECT failures, last_at, locked_until FROM login_throttle WHERE kind=? AND key=?",
                     (kind, key)).fetchone()


def _in_flight(d, kind: str, key: str, now: float) -> int:
    """Attempts counted at (kind, key) whose check has not ended, stale ones (PENDING_STALE) left out."""
    return d.execute("SELECT count(*) FROM login_attempt WHERE kind=? AND key=? AND at>=?",
                     (kind, key, now - PENDING_STALE)).fetchone()[0]


def _wait_seconds(d, keys, now: float, known: bool = False) -> int:
    """The wait the failures already over impose (the locks, the slow path); attempts still being checked impose none."""
    wait = 0.0
    for kind, key in keys:
        row = _row(d, kind, key)
        if not row:
            continue
        if kind == "acct":  # never a lock: only unknown browsers, only past the ceiling, a fixed wait
            if not known and _settled(row, now) >= ACCT_FAILS:
                wait = max(wait, row[1] + ACCT_DELAY - now)
        else:
            wait = max(wait, row[2] - now)
    return math.ceil(wait) if wait > 0 else 0


def _undecided(d, keys, now: float, known: bool = False) -> bool:
    """Attempts still being checked would, if they fail, lock a counter this attempt goes through (or start the slow
    path for an unknown browser): this attempt may not be counted until they have ended."""
    for kind, key in keys:
        if kind == "acct" and known:
            continue
        flying = _in_flight(d, kind, key, now)
        if flying and _settled(_row(d, kind, key), now) + flying >= _limit(kind):
            return True
    return False


def _begin_write(d) -> None:
    """Take SQLite's write lock now, so a check and the write after it cannot interleave with another request."""
    if d.in_transaction:
        d.commit()
    d.execute("BEGIN IMMEDIATE")


def _lock_for(kind: str, n: int, at: float) -> float:
    if kind == "acct":
        return 0
    limit = USER_FAILS if kind == "user" else IP_FAILS
    return at + min(LOCK_MAX, LOCK_BASE * 2 ** (n - limit)) if n >= limit else 0


def _fail_one(d, kind: str, key: str, at: float) -> None:
    """Inside a write: one counted attempt at (kind, key), counted at `at`, ended in a failure: one more failure (the
    earlier ones unless forgotten), last_at and the lock follow it."""
    row = _row(d, kind, key)
    kept = _settled(row, at)
    n = kept + 1
    last = max(row[1], at) if kept else at
    lock = max(row[2] if kept else 0, _lock_for(kind, n, last))
    d.execute("INSERT INTO login_throttle (kind, key, failures, last_at, locked_until) VALUES (?,?,?,?,?)"
              " ON CONFLICT(kind, key) DO UPDATE SET failures=excluded.failures, last_at=excluded.last_at,"
              " locked_until=excluded.locked_until", (kind, key, n, last, lock))
    if kind == "acct" and n == ACCT_FAILS:
        current_app.logger.warning("login: %s attempts at user=%r within %ss, unknown browsers now wait %ss"
                                   " per attempt", n, key, FORGET_AFTER, ACCT_DELAY)


def _drop_stale(d, now: float) -> None:
    """Inside a write: attempt rows older than PENDING_STALE belong to checks that never ended (a process died, or
    a settlement and its clean-up both failed). Their outcome is unknown: they are dropped, uncounted."""
    gone = d.execute("DELETE FROM login_attempt WHERE at<?", (now - PENDING_STALE,)).rowcount
    if gone:
        current_app.logger.warning("login: %s attempt(s) still unsettled after %ss dropped (a check never ended)",
                                   gone, PENDING_STALE)


def _reserve_attempt(d, keys, known: bool = False) -> tuple[int, tuple]:
    """Before the password check: (the seconds still to wait, ()), or (0, (attempt id, {(kind, key): time})) after
    counting this attempt in flight. Nothing about failures, the lock or last_at is written here: only the outcome
    of the check does that (_settle_attempt).
    A refused attempt and an attempt waiting for others only read: no write lock is held while waiting, so neither a
    flood of refused attempts nor a queue of waiting colleagues holds up the staff's saves. The write lock is taken
    once, to check again and count; so requests arriving together cannot all pass the check before any of them is
    counted. One arriving while counted attempts whose failure would lock are still being checked waits for their
    outcome (_undecided): a burst still gets no more checks than the limit, and a colleague's good sign-in is not
    refused for a lock that never comes. Those attempts go one at a time: the k-th of N waits about k-1 check times,
    and one still waiting after PENDING_WAIT seconds is refused with a 1 s wait."""
    deadline = time.monotonic() + PENDING_WAIT
    while True:
        if d.in_transaction:
            d.commit()
        now = _now()
        wait = _wait_seconds(d, keys, now, known)
        if wait:
            return wait, ()
        if not _undecided(d, keys, now, known):
            _begin_write(d)
            try:
                _drop_stale(d, now)
                wait = _wait_seconds(d, keys, now, known)
                if wait:
                    d.commit()
                    return wait, ()
                if not _undecided(d, keys, now, known):
                    rid = secrets.token_hex(8)
                    d.executemany("INSERT INTO login_attempt (rid, kind, key, at) VALUES (?,?,?,?)",
                                  [(rid, kind, key, now) for kind, key in keys])
                    d.commit()
                    return 0, (rid, {k: now for k in keys})
                d.commit()  # another attempt was counted between the read and the write: wait for it too
            except BaseException:
                d.rollback()
                raise
        if time.monotonic() >= deadline:
            return 1, ()
        time.sleep(PENDING_POLL)


def _settle_once(d, rid: str, counted: dict, good: bool) -> None:
    """One write: this attempt's rows go; a failure: each counter gets one more failure, last_at and the lock follow it
    (_fail_one). A good password: the name|address counter loses its failures (the person is proven at this address;
    others' attempts still being checked keep their own rows); the address and the name-anywhere counters stay as
    they were. A good sign-in writes neither last_at nor the lock, so it never locks anyone nor renews the forget
    window, also when good sign-ins overlap."""
    _begin_write(d)
    try:
        d.execute("DELETE FROM login_attempt WHERE rid=?", (rid,))
        for (kind, key), at in counted.items():
            if not good:
                _fail_one(d, kind, key, at)
            elif kind == "user":
                d.execute("DELETE FROM login_throttle WHERE kind=? AND key=?", (kind, key))
        d.commit()
    except BaseException:
        d.rollback()
        raise


def _settle_attempt(d, reserved: tuple, good: bool) -> None:
    """After the password check. A settlement that cannot get the write lock (another writer held it past SQLite's busy
    timeout) is tried again, SETTLE_TRIES times in all with a growing pause. If it still fails, or fails for another
    reason, this attempt's own rows are removed in a separate short write (the attempt then counts for nothing) and
    the error goes on. Should that fail too, the rows go stale on their own after PENDING_STALE (_drop_stale)."""
    rid, counted = reserved
    try:
        for n in range(SETTLE_TRIES):
            try:
                return _settle_once(d, rid, counted, good)
            except sqlite3.OperationalError:
                if n == SETTLE_TRIES - 1:
                    raise
                time.sleep(SETTLE_BACKOFF * 2 ** n)
    except BaseException:
        current_app.logger.exception("login: settling a %s attempt failed; clearing its own count",
                                     "good" if good else "failed")
        try:
            _begin_write(d)
            d.execute("DELETE FROM login_attempt WHERE rid=?", (rid,))
            d.commit()
        except Exception:  # noqa: BLE001 - the rows go stale on their own; the first error is the one to raise
            try:
                d.rollback()
            except Exception:  # noqa: BLE001
                pass
            current_app.logger.exception("login: clearing the attempt's own count failed too; it goes stale in %ss",
                                         PENDING_STALE)
        raise


def _password_attempt(d, name: str, u, password: str) -> tuple[int, bool, list]:
    """Every password check (sign-in, the current password on /account) goes through here: counted in advance and
    refused while a wait is on. Returns (seconds to wait, good, the counters). Good only for an active user with the
    right password; then this attempt's count is taken back, else it is settled as a failure."""
    keys = _throttle_keys(name)
    wait, reserved = _reserve_attempt(d, keys, known=_known_browser(u))
    if wait:
        return wait, False, keys
    good = False
    try:
        # always one password check, also for an unknown or stopped name: the answer time tells nothing
        ok = check_password_hash(u["password_hash"] if u else _dummy_hash(), password)
        good = bool(u and u["is_active"] and ok)
    finally:  # a check that raised counts as a failure, never stays in flight
        _settle_attempt(d, reserved, good)
    return 0, good, keys


def _wait_text(wait: int) -> str:
    if wait < 60:
        return f"Твърде много неуспешни опити. Опитайте отново след {wait} сек."
    return f"Твърде много неуспешни опити. Опитайте отново след {math.ceil(wait / 60)} мин."


def username() -> str:
    u = current_user()
    return (u["full_name"] or u["username"]) if u else ""


def super_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        u = current_user()
        if not u or not u["is_super"]:
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def active_users(keep=()):
    """Active users for a choice list. `keep` adds users already chosen (e.g. a worker's Отговорник) even if
    they are inactive now, so the list shows the saved value and an unchanged save does not clear it;
    templates mark them with is_active=0."""
    keep = [int(k) for k in keep if k]
    q = "SELECT id, username, full_name, is_active FROM app_user WHERE is_active=1"
    if keep:
        q += f" OR id IN ({','.join('?' * len(keep))})"
    return get_db().execute(q + " ORDER BY full_name, username", keep).fetchall()


# ---------------------------------------------------------------- change history

def _txt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def log(action, entity, entity_id, label="", field="", old="", new=""):
    if entity not in AUDITED:
        return
    u = current_user()
    get_db().execute(
        "INSERT INTO audit_log (user_id, username, action, entity, entity_id, label, field, old_value, new_value)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (u["id"] if u else None, username(), action, entity, entity_id, label, field, _txt(old), _txt(new)))


def record_label(entity, row) -> str:
    if row is None:
        return ""
    r = dict(row)
    if entity == "candidate":
        return f"№ {r.get('ref_no') or ''} {r.get('name_cyr') or r.get('name_lat') or ''}".strip()
    if entity == "employer":
        return f"№ {r.get('ref_no') or ''} {r.get('name') or ''}".strip()
    if entity == "position":
        return r.get("title") or ""
    if entity == "case":
        return f"случай {r.get('id')}"
    if entity in {"a2_employment_history", "a2_assignment"}:
        worker = ""
        if r.get("candidate_id"):
            w = get_db().execute("SELECT ref_no, name_cyr, name_lat FROM candidate WHERE id=?",
                                 (r.get("candidate_id"),)).fetchone()
            if w:
                worker = f"№ {w['ref_no'] or ''} {w['name_cyr'] or w['name_lat'] or ''}".strip()
        if entity == "a2_employment_history":
            what = r.get("employer_name") or r.get("position_title") or f"запис {r.get('id') or ''}".strip()
            return f"{worker} — предишна работа: {what}" if worker else f"предишна работа: {what}"
        period = f"{r.get('start_date') or '?'} – {r.get('end_date') or 'продължава'}"
        return f"{worker} — разпределение {period}" if worker else f"разпределение {period}"
    return ""


def log_changes(entity, entity_id, before, after: dict):
    """One history line per changed field."""
    if entity not in AUDITED:
        return
    b = dict(before) if before is not None else {}
    label = record_label(entity, {**b, **after, "id": entity_id})
    for k, v in after.items():
        if k in SKIP_FIELDS:
            continue
        if _txt(b.get(k)) != _txt(v):
            log("update", entity, entity_id, label, k, b.get(k), v)


# ---------------------------------------------------------------- routes

def register(app):
    app.permanent_session_lifetime = timedelta(hours=12)

    @app.before_request
    def _load_user():
        g.user = None
        uid, sid = session.get("uid"), session.get("sid")
        if uid:
            if sid:  # the signed cookie alone is not enough: the sign-in must still be on record (app_session)
                g.user = get_db().execute(
                    "SELECT u.* FROM app_user u JOIN app_session s ON s.user_id=u.id"
                    " WHERE u.id=? AND u.is_active=1 AND s.sid_hash=?"
                    " AND s.created_at >= datetime('now','localtime',?)",
                    (uid, _sid_hash(sid), f"-{SESSION_MAX_DAYS} days")).fetchone()
            if g.user is None:
                session.clear()
        if request.endpoint in PUBLIC_ENDPOINTS or request.endpoint is None or \
                request.endpoint.startswith(PUBLIC_PREFIXES):
            return None
        if g.user is None:
            if not get_db().execute("SELECT 1 FROM app_user").fetchone():
                return redirect(url_for("setup"))
            if request.is_json or request.path.startswith("/schedule/"):
                return {"ok": False, "errors": {"login": "Влезте отново в програмата."}}, 401
            return redirect(url_for("login", next=request.full_path if request.method == "GET" else None))
        return None

    @app.context_processor
    def _user_globals():
        return {"current_user": current_user()}

    @app.route("/setup", methods=["GET", "POST"])
    def setup():
        """First start only: create the first super user."""
        d = get_db()
        if d.execute("SELECT 1 FROM app_user").fetchone():
            return redirect(url_for("login"))
        errors = {}
        if request.method == "POST":
            # check and create in one write transaction: two first starts at once make one super user, not two
            _begin_write(d)
            try:
                if d.execute("SELECT 1 FROM app_user").fetchone():
                    d.rollback()
                    return redirect(url_for("login"))
                errors = _user_form_errors(request.form, new=True)
                if errors:
                    d.rollback()
                else:
                    uid = _create_user(request.form, is_super=True)  # commits
                    _start_session(d, uid)
                    flash("Създаден е първият потребител (супер юзър). Добавете колегите от меню „Потребители“.", "ok")
                    return redirect(url_for("home"))
            except BaseException:
                if d.in_transaction:
                    d.rollback()
                raise
        return render_template("setup.html", errors=errors, values=request.form)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        d = get_db()
        if not d.execute("SELECT 1 FROM app_user").fetchone():
            return redirect(url_for("setup"))
        error = ""
        if request.method == "POST":
            name = request.form.get("username", "").strip()
            u = d.execute("SELECT * FROM app_user WHERE username=?", (name,)).fetchone()
            wait, good, keys = _password_attempt(d, name, u, request.form.get("password", ""))
            if wait:
                current_app.logger.warning("login refused (throttled %ss) user=%r ip=%s", wait, name, keys[1][1])
                return render_template("login.html", error=_wait_text(wait)), 429
            if good:
                _start_session(d, u["id"])
                return _mark_known(redirect(safe_next(request.args.get("next")) or url_for("home")), u)
            current_app.logger.warning("login failed user=%r ip=%s", name, keys[1][1])
            error = "Грешно име или парола, или потребителят е спрян."
        return render_template("login.html", error=error)

    @app.post("/logout")
    def logout():
        if session.get("sid"):  # this sign-in is over on the server too: a copy of the cookie no longer works
            d = get_db()
            d.execute("DELETE FROM app_session WHERE sid_hash=?", (_sid_hash(session["sid"]),))
            d.commit()
        session.clear()
        flash("Излязохте от програмата.", "ok")
        return redirect(url_for("login"))

    @app.route("/users", methods=["GET", "POST"])
    @super_required
    def users():
        d = get_db()
        errors, values = {}, {}
        if request.method == "POST":
            errors = _user_form_errors(request.form, new=True)
            values = request.form
            if not errors:
                _create_user(request.form, is_super=bool(request.form.get("is_super")))
                flash("Потребителят е добавен.", "ok")
                return redirect(url_for("users"))
        rows = d.execute("SELECT u.*, (SELECT count(*) FROM candidate c WHERE c.assigned_user_id=u.id) AS nassigned"
                         " FROM app_user u ORDER BY u.is_active DESC, u.full_name, u.username").fetchall()
        return render_template("users.html", rows=rows, errors=errors, values=values)

    @app.post("/users/<int:uid>")
    @super_required
    def user_update(uid):
        d = get_db()
        u = d.execute("SELECT * FROM app_user WHERE id=?", (uid,)).fetchone()
        if u is None:
            abort(404)
        is_super = 1 if request.form.get("is_super") else 0
        is_active = 1 if request.form.get("is_active") else 0
        if uid == current_user()["id"] and (not is_super or not is_active):
            flash("Не можете да спрете собствения си достъп или да махнете собствените си права на супер юзър.", "error")
            return redirect(url_for("users"))
        d.execute("UPDATE app_user SET full_name=?, email=?, is_super=?, is_active=? WHERE id=?",
                  (request.form.get("full_name", "").strip(), request.form.get("email", "").strip(),
                   is_super, is_active, uid))
        if not is_active:
            _end_other_sessions(d, uid)
        pw = request.form.get("password", "")
        if pw:
            if len(pw) < 8:
                flash("Паролата трябва да е поне 8 знака. Другите промени са записани.", "error")
            else:
                d.execute("UPDATE app_user SET password_hash=? WHERE id=?", (generate_password_hash(pw), uid))
                _end_other_sessions(d, uid)  # whoever had the old password is out
        d.commit()
        flash(f"Потребителят „{u['username']}“ е записан.", "ok")
        return redirect(url_for("users"))

    @app.route("/account", methods=["GET", "POST"])
    def account():
        """Any user changes their own password."""
        u = current_user()
        if request.method == "POST":
            # the same counted check as the sign-in: a borrowed session is not a free way to guess the password
            wait, good, keys = _password_attempt(get_db(), u["username"], u, request.form.get("old_password", ""))
            if wait:
                current_app.logger.warning("account: password check refused (throttled %ss) user=%r ip=%s", wait,
                                           u["username"], keys[1][1])
                flash(_wait_text(wait), "error")
                return render_template("account.html"), 429
            if not good:
                current_app.logger.warning("account: wrong current password user=%r ip=%s", u["username"], keys[1][1])
                flash("Сегашната парола не е вярна.", "error")
            elif len(request.form.get("password", "")) < 8:
                flash("Новата парола трябва да е поне 8 знака.", "error")
            elif request.form.get("password") != request.form.get("password2"):
                flash("Двете нови пароли не съвпадат.", "error")
            else:
                get_db().execute("UPDATE app_user SET password_hash=? WHERE id=?",
                                 (generate_password_hash(request.form["password"]), u["id"]))
                _end_other_sessions(get_db(), u["id"])  # other browsers signed in as this user are out; this one stays
                get_db().commit()
                flash("Паролата е сменена.", "ok")
                # the new password voids every known-browser mark; this browser proved it and keeps its own
                fresh = get_db().execute("SELECT * FROM app_user WHERE id=?", (u["id"],)).fetchone()
                return _mark_known(redirect(url_for("home")), fresh)
        return render_template("account.html")

    @app.get("/history")
    @super_required
    def history():
        d = get_db()
        f_entity = request.args.get("entity", "")
        f_user = request.args.get("user", "")
        f_q = request.args.get("q", "").strip()
        sql, where, args = "SELECT * FROM audit_log", [], []
        if f_entity:
            where.append("entity=?")
            args.append(f_entity)
        if f_user:
            where.append("username=?")
            args.append(f_user)
        if f_q:
            where.append("(label LIKE ? OR old_value LIKE ? OR new_value LIKE ?)")
            args += [f"%{f_q}%"] * 3
        if request.args.get("record"):
            where.append("entity_id=?")
            args.append(request.args.get("record", type=int))
        if where:
            sql += " WHERE " + " AND ".join(where)
        rows = d.execute(sql + " ORDER BY id DESC LIMIT 500", args).fetchall()
        names = [r[0] for r in d.execute("SELECT DISTINCT username FROM audit_log WHERE username<>'' ORDER BY 1")]
        from . import forms
        return render_template("history.html", rows=rows, entities=ENTITY_LABELS, f_entity=f_entity,
                               f_user=f_user, f_q=f_q, names=names, labels=forms.column_labels())

    @app.errorhandler(403)
    def _forbidden(_exc):
        return render_template("forbidden.html"), 403


def _user_form_errors(form, new=False) -> dict:
    errors = {}
    name = form.get("username", "").strip()
    if new:
        if not name:
            errors["username"] = "Потребителско име: задължително поле"
        elif get_db().execute("SELECT 1 FROM app_user WHERE username=?", (name,)).fetchone():
            errors["username"] = "Вече има потребител с това име"
    if len(form.get("password", "")) < 8:
        errors["password"] = "Парола: поне 8 знака"
    elif form.get("password2") is not None and form.get("password") != form.get("password2"):
        errors["password2"] = "Двете пароли не съвпадат"
    return errors


def _create_user(form, is_super=False) -> int:
    d = get_db()
    uid = d.execute("INSERT INTO app_user (username, full_name, email, password_hash, is_super) VALUES (?,?,?,?,?)",
                    (form.get("username", "").strip(), form.get("full_name", "").strip(),
                     form.get("email", "").strip(), generate_password_hash(form["password"]),
                     1 if is_super else 0)).lastrowid
    d.commit()
    return uid
