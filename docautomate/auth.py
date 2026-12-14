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
-- Attempts are counted before the password check; a good sign-in removes its name|address row and takes back its
-- own count from the other two.
CREATE TABLE IF NOT EXISTS login_throttle (
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    failures INTEGER NOT NULL DEFAULT 0,
    last_at REAL NOT NULL DEFAULT 0,        -- unix time of the last failure
    locked_until REAL NOT NULL DEFAULT 0,   -- unix time; no sign-in for this name/address before it
    PRIMARY KEY (kind, key)
);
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
USER_FAILS, IP_FAILS = 5, 20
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


def _wait_seconds(d, keys, now: float, known: bool = False) -> int:
    wait = 0.0
    for kind, key in keys:
        row = d.execute("SELECT failures, last_at, locked_until FROM login_throttle WHERE kind=? AND key=?",
                        (kind, key)).fetchone()
        if not row:
            continue
        if kind == "acct":  # never a lock: only unknown browsers, only past the ceiling, a fixed wait
            if not known and row[0] >= ACCT_FAILS and now - row[1] <= FORGET_AFTER:
                wait = max(wait, row[1] + ACCT_DELAY - now)
        else:
            wait = max(wait, row[2] - now)
    return math.ceil(wait) if wait > 0 else 0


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


def _reserve_attempt(d, keys, known: bool = False) -> tuple[int, dict]:
    """Before the password check: (the seconds still to wait, {}), or (0, what was counted) after counting this
    attempt as a failure. What was counted, per counter: the row before (or None) and the row this attempt left, so
    a good sign-in can put the counter back as it found it (_forgive).
    A refused attempt only reads (no write lock: a flood of refused attempts does not hold up the staff's saves).
    Otherwise check and count happen in one write transaction, so requests arriving together cannot all pass the
    check before any of them is counted."""
    now = _now()
    wait = _wait_seconds(d, keys, now, known)
    if wait:
        if d.in_transaction:
            d.commit()
        return wait, {}
    _begin_write(d)
    try:
        wait = _wait_seconds(d, keys, now, known)
        if wait:
            d.commit()
            return wait, {}
        counted = {}
        for kind, key in keys:
            row = d.execute("SELECT failures, last_at, locked_until FROM login_throttle WHERE kind=? AND key=?",
                            (kind, key)).fetchone()
            fresh = row is None or now - row[1] > FORGET_AFTER
            n = 1 if fresh else row[0] + 1
            counted[(kind, key)] = (None if fresh else tuple(row), (n, now))
            d.execute("INSERT INTO login_throttle (kind, key, failures, last_at, locked_until) VALUES (?,?,?,?,?)"
                      " ON CONFLICT(kind, key) DO UPDATE SET failures=excluded.failures, last_at=excluded.last_at,"
                      " locked_until=excluded.locked_until", (kind, key, n, now, _lock_for(kind, n, now)))
            if kind == "acct" and n == ACCT_FAILS:
                current_app.logger.warning("login: %s attempts at user=%r within %ss, unknown browsers now wait %ss"
                                           " per attempt", n, key, FORGET_AFTER, ACCT_DELAY)
        d.commit()
        return 0, counted
    except BaseException:
        d.rollback()
        raise


def _forgive(d, counted: dict) -> None:
    """After a good password: the name|address counter goes; the address and the name-anywhere counters lose only
    this attempt's own count, so a good sign-in never wipes what others' guessing added there.
    Nothing counted there since this attempt: the counter goes back exactly as this attempt found it (the same
    failures, last_at and lock; no row if it made the row), so a good sign-in neither locks anyone nor renews the
    forget window. Another attempt counted meanwhile: that one keeps its count, time and the lock it earned."""
    _begin_write(d)
    try:
        for (kind, key), (before, mine) in counted.items():
            if kind == "user":
                d.execute("DELETE FROM login_throttle WHERE kind=? AND key=?", (kind, key))
                continue
            row = d.execute("SELECT failures, last_at FROM login_throttle WHERE kind=? AND key=?", (kind, key)).fetchone()
            if row is None:
                continue
            if tuple(row) == mine:
                if before is None:
                    d.execute("DELETE FROM login_throttle WHERE kind=? AND key=?", (kind, key))
                else:
                    d.execute("UPDATE login_throttle SET failures=?, last_at=?, locked_until=? WHERE kind=? AND key=?",
                              (*before, kind, key))
            else:
                n = max(0, row[0] - 1)
                d.execute("UPDATE login_throttle SET failures=?, locked_until=? WHERE kind=? AND key=?",
                          (n, _lock_for(kind, n, row[1]), kind, key))
        d.commit()
    except BaseException:
        d.rollback()
        raise


def _password_attempt(d, name: str, u, password: str) -> tuple[int, bool, list]:
    """Every password check (sign-in, the current password on /account) goes through here: counted in advance and
    refused while a wait is on. Returns (seconds to wait, good, the counters). Good only for an active user with the
    right password; then this attempt's count is taken back."""
    keys = _throttle_keys(name)
    wait, counted = _reserve_attempt(d, keys, known=_known_browser(u))
    if wait:
        return wait, False, keys
    # always one password check, also for an unknown or stopped name: the answer time tells nothing
    ok = check_password_hash(u["password_hash"] if u else _dummy_hash(), password)
    good = bool(u and u["is_active"] and ok)
    if good:
        _forgive(d, counted)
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
