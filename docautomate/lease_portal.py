"""The employer portal (spec 4): a personal link, an e-mail code on every new device, the catalogue (variant A
cards / variant B table), the worker's profile, reservations and „Моите резервации“.

Security (docs/leasing.md §5): the link token and the session cookie are kept only as SHA-256; the session is
the portal's own cookie (`naem_sid`, path /naem) and the portal never touches Flask's `session`, so it can
never become a staff login and staff pages never read it; every query carries the link's employer; forms carry
a CSRF token; state changes are POST only.
"""
from __future__ import annotations

import hashlib
import io
import hmac
import re
import secrets
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, urlsplit

from flask import (Blueprint, abort, current_app, g, make_response, redirect, render_template, request,
                   send_from_directory, url_for)

from . import (lease_calc, lease_db, lease_notify, lease_ops, lease_reserve, lease_source, lease_status,
               lease_video, lease_workers)
from .db import get_db
from .portal import LEASE_COOKIE, LEASE_PREFIX

bp = Blueprint("lease_portal", __name__, url_prefix=LEASE_PREFIX)
COOKIE = LEASE_COOKIE          # the main instance passes only this cookie through (portal.py)
COOKIE_PATH = LEASE_PREFIX     # the browser sends it only to portal pages: staff pages never even see it
STATIC = Path(__file__).resolve().parent / "static"
STATIC_FILES = {
    "style.css", "lease.css", "brand-sm.css", "help.js", "lease-runway.css", "lease-runway.js",
    "brand/staff-management-light.svg", "brand/staff-management-dark.svg", "brand/staff-management-white.svg",
}
OPEN_ENDPOINTS = {"lease_portal.enter", "lease_portal.asset"}
UNVERIFIED_OK = {"lease_portal.code", "lease_portal.code_send", "lease_portal.logout"}
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
       "font-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'; object-src 'none'")

# The worker card's video (operator 2026-12-05: the card plays it). A YouTube address plays in YouTube's privacy
# player, a link to a video file in the browser's own player; anything else stays a button to the address. The
# card's page then allows exactly that one player or server (video_embed's "origin"), nothing more.
YOUTUBE_PLAYER = "https://www.youtube-nocookie.com"
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "youtube-nocookie.com",
                 "www.youtube-nocookie.com"}
VIDEO_FILES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".ogv": "video/ogg", ".ogg": "video/ogg"}
_YOUTUBE_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_HOST = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")


def video_link(url: str | None) -> str:
    """The address as the card may link it: https, a plain host name, no user name or password; otherwise ''.
    The office form already asks for https (lease_admin); this also covers a row written any other way."""
    url = (url or "").strip()
    try:
        u = urlsplit(url)
        u.port
    except ValueError:
        return ""
    if u.scheme != "https" or u.username or u.password or not _HOST.fullmatch(u.hostname or ""):
        return ""
    return url


def video_embed(url: str | None) -> dict | None:
    """{"kind": "youtube"|"file", "src", "origin"[, "type"]} when the card can play the video itself, else None."""
    url = video_link(url)
    if not url:
        return None
    u = urlsplit(url)
    host = u.hostname
    if host in YOUTUBE_HOSTS:
        parts = [p for p in u.path.split("/") if p]
        if host == "youtu.be":
            vid = parts[0] if parts else ""
        elif parts[:1] == ["watch"]:
            vid = parse_qs(u.query).get("v", [""])[0]
        else:
            vid = parts[1] if len(parts) >= 2 and parts[0] in ("shorts", "embed", "live") else ""
        if not _YOUTUBE_ID.fullmatch(vid):
            return None
        return {"kind": "youtube", "src": f"{YOUTUBE_PLAYER}/embed/{vid}", "origin": YOUTUBE_PLAYER}
    kind = VIDEO_FILES.get(PurePosixPath(u.path).suffix.lower())
    if kind is None:
        return None
    return {"kind": "file", "src": url, "type": kind, "origin": f"https://{host}" + (f":{u.port}" if u.port else "")}

SESSION_SQL = """
SELECT s.*, l.employer_id, l.contract_id, l.active AS link_active, l.valid_until, l.contact_email, l.visibility,
       c.status AS contract_status, c.number AS contract_number, e.name AS employer_name,
       (p.link_id IS NOT NULL) AS is_preview
FROM a3_portal_session s
JOIN a3_link l ON l.id = s.link_id
JOIN a3_contract c ON c.id = l.contract_id
JOIN employer e ON e.id = l.employer_id
LEFT JOIN a3_link_preview p ON p.link_id = l.id
WHERE s.sid_hash = ? AND s.expires_at > ?
"""
# A preview session (docs/leasing.md §10) reaches only these; every other portal page answers 403, so a page added
# later is closed to previews until it is put here. With the full card the photo and the CV join them.
PREVIEW_OK = {"lease_portal.home", "lease_portal.worker", "lease_portal.code", "lease_portal.code_send",
              "lease_portal.logout"}
PREVIEW_FULL_CARD = {"lease_portal.photo", "lease_portal.video", "lease_portal.subtitles",
                     "lease_portal.cv", "lease_portal.cv_view"}
PREVIEW_CLOSED = ("Това е линк за преглед: в него се виждат само работниците. Резервация се прави след подписан "
                  "договор – свържете се с нас.")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def stamp(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def link_usable(row, today: date) -> bool:
    """The one rule for both kinds of link (docs/leasing.md §10). A full link works while its contract is signed; a
    preview link while its contract is a draft, and only up to its end date. The preview flag is read by name: a
    query that did not select it raises instead of treating a preview as a full link."""
    active = bool(row["link_active"] if "link_active" in row.keys() else row["active"])
    until = row["valid_until"]
    if row["is_preview"]:
        return active and row["contract_status"] == "draft" and bool(until) and until >= today.isoformat()
    return active and row["contract_status"] == "signed" and (not until or until >= today.isoformat())


def link_state(row, today: date) -> tuple[str, str]:
    """The one wording of a link's state for every staff page (docs/leasing.md §11): (tone, text), tone "ok" exactly
    when `link_usable` is true, "warn" when the link is on but does not work, "off" when staff stopped it."""
    active = bool(row["link_active"] if "link_active" in row.keys() else row["active"])
    until = row["valid_until"]
    usable = link_usable(row, today)
    if not active:
        tone, text = "off", "Спрян"
    elif usable:
        tone, text = "ok", f"Работи до {lease_status.bg(lease_status.d(until))}" if until else "Работи"
    elif row["contract_status"] != ("draft" if row["is_preview"] else "signed"):
        tone, text = "warn", f"Не работи: договорът е „{dict(lease_db.CONTRACT_STATUSES)[row['contract_status']]}“"
    elif until:
        tone, text = "warn", f"Изтекъл: важеше до {lease_status.bg(lease_status.d(until))}"
    else:
        tone, text = "warn", "Не работи: няма дата „Валиден до“"
    return tone, text


def preview_card(db) -> str:
    """The card a prospect sees: „short“ (default) or „full“ (setting preview_card)."""
    return "full" if lease_db.setting(db, "preview_card") == "full" else "short"


def _card_mode(db) -> str | None:
    return preview_card(db) if g.portal["is_preview"] else None


def who() -> str:
    return f"Работодател: {g.portal['employer_name']}" if g.get("portal") else "Работодател"


def _secure() -> bool:
    from . import portal
    return portal.https_visitor()


def _set_cookie(resp, sid: str, days: int):
    resp.set_cookie(COOKIE, sid, max_age=days * 86400, path=COOKIE_PATH, httponly=True, samesite="Lax",
                    secure=_secure())
    return resp


def _closed(status: int = 403, message: str = ""):
    db = get_db()
    resp = make_response(render_template("lease_portal_closed.html", message=message,
                                         brand=lease_db.portal_name(db)), status)
    if request.cookies.get(COOKIE) and not g.get("portal"):
        resp.delete_cookie(COOKIE, path=COOKIE_PATH)
    return resp


def _notice(text: str, level: str = "error") -> None:
    level = level if level in ("ok", "error") else "error"
    get_db().execute("UPDATE a3_portal_session SET notice=? WHERE id=?", (level + "\x1f" + text, g.portal["id"]))


ASSET_VERSIONS: dict[str, str] = {}


def asset_versions() -> dict[str, str]:
    """{file: short SHA-256 of its content} for the portal's static files, computed once at start-up (P-3). The
    pages ask for `?v=<hash>`, so the hour a browser or a shared cache may keep a file (D10-06) never serves an old
    script to a new page: a changed file is a new address."""
    return {name: hashlib.sha256((STATIC / name).read_bytes()).hexdigest()[:10]
            for name in sorted(STATIC_FILES) if (STATIC / name).is_file()}


def lp_asset(name: str) -> str:
    """The versioned address of a portal static file, for the templates."""
    return url_for("lease_portal.asset", name=name, v=ASSET_VERSIONS.get(name) or None)


def register(app) -> None:
    ASSET_VERSIONS.clear()
    ASSET_VERSIONS.update(asset_versions())
    app.jinja_env.globals["lp_asset"] = lp_asset
    app.register_blueprint(bp)


@bp.before_request
def _gate():
    g.portal = None
    if request.endpoint == "lease_portal.asset":
        return None
    db = get_db()
    sid = request.cookies.get(COOKIE, "")
    if sid and len(sid) < 200:
        row = db.execute(SESSION_SQL, (sha(sid), stamp(datetime.now()))).fetchone()
        if row is not None and link_usable(row, date.today()):
            g.portal = row
    if request.endpoint == "lease_portal.enter":
        return None
    if g.portal is None:
        return _closed()
    if g.portal["is_preview"] and request.endpoint not in (
            PREVIEW_OK | (PREVIEW_FULL_CARD if preview_card(db) == "full" else set())):
        return _closed(403, PREVIEW_CLOSED)
    if request.method == "POST" and not hmac.compare_digest(request.form.get("csrf", ""), g.portal["csrf"]):
        return _closed(400, "Формулярът е остарял. Отворете страницата отново и опитайте пак.")
    if g.portal["verified_at"] is None and request.endpoint not in UNVERIFIED_OK:
        return redirect(url_for(".code"))
    db.execute("UPDATE a3_portal_session SET last_seen=datetime('now','localtime') WHERE id=?", (g.portal["id"],))
    db.commit()
    return None


@bp.after_request
def _headers(resp):
    if request.endpoint != "lease_portal.asset" or resp.status_code not in (200, 304):
        # pages hold the employer's data: never cached. A static file keeps the 1 hour `asset` gives it (D10-06),
        # so a fix to the portal's script reaches every employer within the hour, as documented.
        resp.headers["Cache-Control"] = "no-store"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    if g.get("lp_frameable"):
        # the CV shown inside the worker's card: only the portal's own pages may frame it; a PDF runs no script
        resp.headers["X-Frame-Options"] = "SAMEORIGIN"
        resp.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
    else:
        resp.headers["X-Frame-Options"] = "DENY"
        extra = g.get("lp_csp") or {}
        resp.headers["Content-Security-Policy"] = CSP + "".join(f"; {k} {' '.join(v)}" for k, v in extra.items())
    return resp


@bp.context_processor
def _portal_help():
    """On every portal page: the help data holds only the portal's own menu entries (review #7); money is shown with
    lease_db.fmt_eur, never through float (review #8)."""
    from . import lease_help
    return {"portal_help_layout": lease_help.PORTAL_LAYOUT, "fmt_eur": lease_db.fmt_eur}


@bp.context_processor
def _portal_globals():
    if not g.get("portal"):
        return {}
    db = get_db()
    notice = g.portal["notice"]
    if notice and request.method == "GET":
        db.execute("UPDATE a3_portal_session SET notice='' WHERE id=?", (g.portal["id"],))
        db.commit()
    raw_notice = notice if request.method == "GET" else ""
    level, sep, notice_text = (raw_notice or "").partition("\x1f")
    if not sep:
        level, notice_text = "error", raw_notice
    preview = bool(g.portal["is_preview"])
    return {"P": {"employer": g.portal["employer_name"], "contract": g.portal["contract_number"],
                  "csrf": g.portal["csrf"], "notice": notice_text, "notice_level": level,
                  "brand": lease_db.portal_name(db), "verified": bool(g.portal["verified_at"]),
                  "preview": preview, "until": g.portal["valid_until"] if preview else "",
                  "contact": lease_db.setting(db, "portal_contact").strip() if preview else ""}}


# ---------------------------------------------------------------- entry and e-mail code

SESSIONS_PER_HOUR = 30   # new sessions one address may open for one link in an hour (S1-07)


@bp.route("/l/<token>", methods=["GET", "POST"])
def enter(token):
    db = get_db()
    today = date.today()
    link = db.execute("SELECT l.*, c.status AS contract_status, (p.link_id IS NOT NULL) AS is_preview FROM a3_link l"
                      " JOIN a3_contract c ON c.id=l.contract_id LEFT JOIN a3_link_preview p ON p.link_id=l.id"
                      " WHERE l.token_hash=?", (sha(token),)).fetchone() if len(token) < 200 else None
    if link is None or not link_usable(link, today):
        return _closed(404, "Този линк не е активен. Свържете се с нас за нов линк.")
    cur = g.get("portal")
    switching = False
    if cur is not None and cur["link_id"] == link["id"]:
        # this browser already has a session for this link: use it (a new one per click would only pile up rows)
        return redirect(url_for(".home") if cur["verified_at"] else url_for(".code"))
    if cur is not None and cur["verified_at"]:
        # signed in through ANOTHER link: opening a link (a GET anyone can trigger) never signs this browser out;
        # only the employer's own „Продължи“ (a POST with the current session's CSRF token) replaces the session
        if request.method != "POST":
            return render_template("lease_portal_switch.html", action=url_for(".enter", token=token))
        if not hmac.compare_digest(request.form.get("csrf", ""), cur["csrf"]):
            return _closed(400, "Формулярът е остарял. Отворете линка отново.")
        switching = True
    # count and insert in one write transaction (P-1), as code_send does: a parallel open waits here and then
    # sees this one's row, so a burst cannot pass the hourly limit. The switch's sign-out is in the same transaction
    # (LEASING-4): begin() commits whatever is open, so a DELETE before it would stay done when the limit says 429
    lease_reserve.begin(db)
    if switching:
        db.execute("DELETE FROM a3_portal_session WHERE id=?", (cur["id"],))   # „ще излезете от сегашния вход“
    recent = db.execute("SELECT count(*) FROM a3_portal_session WHERE link_id=? AND ip=? AND created_at>=?",
                        (link["id"], _ip(), stamp(datetime.now() - timedelta(hours=1)))).fetchone()[0]
    if recent >= SESSIONS_PER_HOUR:
        db.rollback()
        return _closed(429, "Линкът е отварян твърде много пъти. Опитайте пак след час.")
    db.execute("DELETE FROM a3_portal_session WHERE verified_at IS NULL AND created_at < ?",
               (stamp(datetime.now() - timedelta(days=1)),))
    sid, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    db.execute("INSERT INTO a3_portal_session (link_id, sid_hash, csrf, expires_at, ip) VALUES (?,?,?,?,?)",
               (link["id"], sha(sid), csrf, stamp(datetime.now() + timedelta(days=1)), _ip()))
    db.commit()
    return _set_cookie(redirect(url_for(".code")), sid, 1)


def _ip() -> str:
    """The visitor's address, for the journal and the per-address limits: portal.visitor_ip(), the one rule the
    staff login limits use too (battery S1-05). Behind the web server for a PORTAL_HOSTS address only the
    right-most X-Forwarded-For counts and a Cf-Connecting-Ip the browser sent is ignored; a Cf-Connecting-Ip is
    taken only on a loopback connection from the tunnel or the gateway in front (proxy() drops the browser's copy)."""
    from . import portal
    return portal.visitor_ip()[:64]


def _mask(email: str) -> str:
    name, _, domain = (email or "").partition("@")
    if not domain:
        return ""
    return (name[:1] + "***@" + domain) if name else "***@" + domain


@bp.route("/kod", methods=["GET", "POST"])
def code():
    db = get_db()
    s = g.portal
    if s["verified_at"]:
        return redirect(url_for(".home"))
    error = ""
    last = db.execute("SELECT * FROM a3_portal_code WHERE session_id=? AND used_at IS NULL ORDER BY id DESC LIMIT 1",
                      (s["id"],)).fetchone()
    max_attempts = lease_db.int_setting(db, "code_attempts")
    if request.method == "POST":
        entered = "".join(ch for ch in request.form.get("code", "") if ch.isdigit())[:6]
        # the attempt is counted BEFORE the comparison, in one statement that also checks the limit (S1-01): two
        # requests at the same moment can never both pass `attempts < limit` with the same count
        taken = last is not None and db.execute(
            "UPDATE a3_portal_code SET attempts=attempts+1 WHERE id=? AND attempts<? AND used_at IS NULL"
            " AND expires_at>=?", (last["id"], max_attempts, stamp(datetime.now()))).rowcount == 1
        db.commit()
        if not taken:
            error = "Кодът е изтекъл или е използван. Поискайте нов код."
        elif hmac.compare_digest(last["code_hash"], sha(f"{s['id']}:{entered}")) and db.execute(
                "UPDATE a3_portal_code SET used_at=datetime('now','localtime') WHERE id=? AND used_at IS NULL",
                (last["id"],)).rowcount == 1:
            sid = secrets.token_urlsafe(32)   # a new cookie value once confirmed: an earlier one is worthless
            days = lease_db.int_setting(db, "device_days")
            db.execute("UPDATE a3_portal_session SET sid_hash=?, verified_at=datetime('now','localtime'),"
                       " expires_at=? WHERE id=?", (sha(sid), stamp(datetime.now() + timedelta(days=days)), s["id"]))
            db.execute("UPDATE a3_link SET email_confirmed_at=coalesce(email_confirmed_at, datetime('now','localtime'))"
                       " WHERE id=?", (s["link_id"],))
            lease_db.journal(db, "update", "a3_portal", s["link_id"], f"линк {s['link_id']} — {s['employer_name']}",
                             "вход", "", f"потвърден имейл на ново устройство ({_ip()})", who=who())
            db.commit()
            return _set_cookie(redirect(url_for(".home")), sid, days)
        else:
            db.commit()
            left = max_attempts - db.execute("SELECT attempts FROM a3_portal_code WHERE id=?",
                                             (last["id"],)).fetchone()[0]
            error = f"Грешен код. Остават {left} опита." if left > 0 else "Грешен код. Поискайте нов код."
        last = db.execute("SELECT * FROM a3_portal_code WHERE id=?", (last["id"],)).fetchone() if last else None
    live = last is not None and last["expires_at"] >= stamp(datetime.now()) and last["attempts"] < max_attempts
    return render_template("lease_portal_code.html", error=error, live=live,
                           delivery=last["delivery"] if live else "", email=_mask(s["contact_email"]),
                           minutes=lease_db.int_setting(db, "code_minutes"))


@bp.post("/kod/izprati")
def code_send():
    db = get_db()
    s = g.portal
    if s["verified_at"]:
        return redirect(url_for(".home"))
    per_hour = lease_db.int_setting(db, "codes_per_hour")
    # count and insert in one write transaction (S1-02): a second request waits here and then sees the first
    # one's code, so a burst cannot pass the hourly limit
    lease_reserve.begin(db)
    sent = db.execute("SELECT count(*) FROM a3_portal_code WHERE link_id=? AND created_at>=?",
                      (s["link_id"], stamp(datetime.now() - timedelta(hours=1)))).fetchone()[0]
    if sent >= per_hour:
        _notice("Поискани са твърде много кодове. Опитайте пак след час.")
        db.commit()
        return redirect(url_for(".code"))
    code_value = f"{secrets.randbelow(10 ** 6):06d}"
    by_mail = lease_notify.mail_ready(db) and bool(s["contact_email"])
    minutes = lease_db.int_setting(db, "code_minutes")
    db.execute("UPDATE a3_portal_code SET used_at=datetime('now','localtime') WHERE session_id=? AND used_at IS NULL",
               (s["id"],))  # one live code per browser
    cid = db.execute(
        "INSERT INTO a3_portal_code (session_id, link_id, code_hash, code_plain, delivery, expires_at)"
        " VALUES (?,?,?,?,?,?)",
        (s["id"], s["link_id"], sha(f"{s['id']}:{code_value}"), "" if by_mail else code_value,
         "mail" if by_mail else "staff", stamp(datetime.now() + timedelta(minutes=minutes)))).lastrowid
    db.commit()
    if by_mail:
        def fallback(conn, ok):
            if not ok:   # the mail did not go: staff can still pass the code on by hand
                conn.execute("UPDATE a3_portal_code SET delivery='staff', code_plain=? WHERE id=?", (code_value, cid))
                conn.commit()
        lease_notify.send_later(f"Код за вход – {lease_db.portal_name(db)}", "lease_mail_code.html",
                                [s["contact_email"]], "lease_code", str(cid), on_result=fallback,
                                code=code_value, minutes=minutes, brand=lease_db.portal_name(db))
    return redirect(url_for(".code"))


@bp.post("/izhod")
def logout():
    db = get_db()
    db.execute("DELETE FROM a3_portal_session WHERE id=?", (g.portal["id"],))
    db.commit()
    g.portal = None
    resp = _closed(200, "Излязохте от портала на това устройство. За нов вход отворете личния си линк.")
    resp.delete_cookie(COOKIE, path=COOKIE_PATH)
    return resp


@bp.get("/static/<path:name>")
def asset(name):
    if name not in STATIC_FILES and not (name.startswith("fonts/") and name.endswith(".woff2") and ".." not in name):
        abort(404)
    return send_from_directory(STATIC, name, max_age=3600)


# ---------------------------------------------------------------- catalogue

def _visible(db, today: date, ids=None) -> dict:
    link = db.execute("SELECT * FROM a3_link WHERE id=?", (g.portal["link_id"],)).fetchone()
    return lease_workers.visible(db, link, lease_workers.states(db, today, ids))


def _price(db, profession: str):
    """The contract's regular billing rate for this position (what the employer pays per hour, without VAT)."""
    rate = lease_db.contract_rates(db, g.portal["contract_id"]).get((lease_db.position_key(profession), "regular"))
    return lease_db.money(rate) if rate else None


STATUS_FILTERS = [("", "Всички"), ("free", "Свободни"), ("soon", "Свободни до {n}"),
                  ("preparing", "Подготовка документи"), ("reserved", "Резервирани"), ("working", "На работа")]


@bp.get("/")
def home():
    db = get_db()
    today = date.today()
    soon_days = lease_db.int_setting(db, "soon_days")
    cards = lease_workers.portal_cards(db, _visible(db, today), today, preview=_card_mode(db))
    soon_until = today + timedelta(days=soon_days)
    for c in cards:   # a worker someone else holds cannot be reserved, so he is not „soon free“ either (S6-10)
        c["soon"] = c["status_key"] in ("working", "planned") and bool(c["reservable"]) and \
            c["free_from"] is not None and today < c["free_from"] <= soon_until
    # „свободни сега“ counts with the rule of the „Сега“ stop (S6-06): the same workers, the same number
    counts = {"free": sum(1 for c in cards if _can_start(c) is not None and _can_start(c) <= today),
              "soon": sum(1 for c in cards if c["soon"])}
    professions = sorted({c["profession"] for c in cards if c["profession"]})
    view = "b" if request.args.get("view") == "b" else "a"
    q = request.args.get("q", "").strip().lower()
    f_status = request.args.get("status", "")
    f_prof = request.args.get("prof", "")
    f_rated = request.args.get("rated") == "4"
    try:
        f_by = lease_status.d(request.args.get("by", "")) if request.args.get("by") else None
    except ValueError:
        f_by = None
    shown = [c for c in cards if _matches(c, q, f_prof, f_status, f_by, f_rated)]
    order = {"free": 0, "preparing": 1, "planned": 2, "working": 3, "reserved": 4}
    shown.sort(key=lambda c: (order.get(c["status_key"], 9), c["free_from"] or date.max, c["name"]))
    for c in shown:
        c["reserve_label"], c["avail"] = _reserve_label(c), _availability(c)
    # the runway's time scale (view a): each stop is the `by` filter, counted with the other filters as they are
    stops = [dict(key=k, label=label, by=by, count=sum(1 for c in cards if _matches(c, q, f_prof, f_status, by, f_rated)))
             for k, label, by in _when_stops(today)]
    stop_on = next((s["key"] for s in stops if s["by"] == f_by), None)
    filtered = bool(q or f_prof or f_status or f_by or f_rated)
    hold_days = lease_db.int_setting(db, "hold_working_days")
    has_local_video = any(bool(c.get("video_file")) for c in shown)
    if has_local_video:
        g.lp_csp = {"media-src": ["'self'"]}
    runway = None
    if view == "a":
        prices = {p: _price(db, p) for p in {c["profession"] for c in shown if c["profession"]}}
        runway = {"cards": [_runway_card(c) for c in shown], "partial": filtered, "total": len(cards),
                  "preview": bool(g.portal["is_preview"]), "hold_days": hold_days,
                  "prices": {p: lease_db.fmt_eur(v) for p, v in prices.items() if v is not None},
                  "stops": [{"key": s["key"], "by": s["by"].isoformat() if s["by"] else ""} for s in stops],
                  # the workers this employer holds now: the script drops them from „Избран екип“ (S10-05), and
                  # only them, so a refused reservation leaves the team as it was
                  "mine": sorted(r[0] for r in db.execute(
                      "SELECT DISTINCT candidate_id FROM a3_reservation WHERE employer_id=? AND status='pending'"
                      " AND hold_until>=?", (g.portal["employer_id"], today.isoformat())))}
    return render_template(
        "lease_portal_workers.html", cards=shown, counts=counts, professions=professions, view=view, q=q,
        f_status=f_status, f_prof=f_prof, f_by=f_by, f_rated=f_rated, soon_days=soon_days, today=today,
        status_filters=[(k, v.format(n=lease_ops.count_phrase(soon_days, "ден", "дни")))
                        for k, v in STATUS_FILTERS], total=len(cards), stops=stops, stop_on=stop_on,
        filtered=filtered, runway=runway,
        hold_days=hold_days, durations=lease_reserve.DURATIONS,
        duration_label=lease_reserve.duration_label, active="workers", start=today + timedelta(days=1))


def _matches(c, q, f_prof, f_status, f_by, f_rated) -> bool:
    """The catalogue filter. lease-runway.js repeats it rule for rule to filter without a reload."""
    if q and q not in c["name"].lower() and q not in c["profession"].lower():
        return False
    if f_prof and c["profession"] != f_prof:
        return False
    if f_status == "soon" and not c["soon"]:
        return False
    if f_status == "working" and c["status_key"] not in ("working", "planned"):
        return False
    if f_status and f_status not in ("soon", "working") and c["status_key"] != f_status:
        return False
    if f_by and (_can_start(c) is None or _can_start(c) > f_by):
        return False
    if f_rated and not (c["rating"] and c["rating"] >= 4):
        return False
    return True


def _can_start(c):
    """The first day the worker can start WORK, for „Кога ви трябва работник?“ and the date filter. Not
    `free_from`: a worker still preparing documents can be reserved today (a preliminary reservation, so
    `free_from` is today) but starts only on arrival; without an arrival date there is no day yet (None)."""
    if not c["reservable"]:
        return None
    if c["status_key"] == "preparing":
        return c["arrival"]
    return c["free_from"]


def start_default(cards, today: date) -> date:
    """The start the reservation form is filled in with (battery M-1/X2): the latest day any of these workers can
    start (`_can_start`: a preparing worker's arrival), never before tomorrow; then, if that day leaves no free week
    for all of them (one is booked again soon after), the first day that does (LEASING-2). lease-runway.js applies
    the same rule to the workers put in one form. The duration that goes with it: `form_defaults`."""
    days = [today + timedelta(days=1)]
    for c in cards:
        day = _can_start(c) if c["reservable"] else c["free_from"]
        if day is not None:
            days.append(day)
    start = max(days)
    return lease_status.first_fit([span for c in cards for span in c["busy"]], start) or start


DEFAULT_DURATION = ("months", 6)   # the form's usual period; _lease_portal_reserve_fields.html, lease-runway.js


def form_defaults(cards, today: date) -> dict:
    """What the reservation form is filled in with for these workers (battery LEASING-2): the start
    (`start_default`), the longest period up to the usual 6 months that ends before any of them is booked again,
    and for each worker booked again before the usual period would end, a line „свободен до …“. No period fits
    (`duration` None): the lines say why and the usual period stays selected, so the form never pretends."""
    start = start_default(cards, today)
    busy = [span for c in cards for span in c["busy"]]
    fit = lease_status.longest_fit(busy, start, lease_reserve.DURATIONS, DEFAULT_DURATION)
    usual_end = lease_status.end_of_period(start, DEFAULT_DURATION[1], DEFAULT_DURATION[0])
    limits = []
    for c in cards:
        last = lease_status.free_until(c["busy"], start)
        if last is not None and last < usual_end:
            limits.append(f"{c['name']}: свободен до {last:%d.%m.%Y}" if last >= start
                          else f"{c['name']}: зает от {last + timedelta(days=1):%d.%m.%Y}")
    unit, n = fit or DEFAULT_DURATION
    return {"start": start, "duration": f"{unit}:{n}", "fits": fit is not None, "limits": limits}


def _when_stops(today: date) -> list:
    """„Кога ви трябва работник?“: now, within 7 days, by the end of this month, any time (no `by`). In the last
    week of a month its end comes before „До 7 дни“: the third stop is then the end of the next month (S6-08), so
    the stops always get later from left to right."""
    def last_day(day: date) -> date:
        nxt = day.replace(day=28) + timedelta(days=4)
        return nxt - timedelta(days=nxt.day)
    week = today + timedelta(days=7)
    month = ("Този месец", last_day(today))
    if month[1] <= week:
        month = ("Следващия месец", last_day(month[1] + timedelta(days=1)))
    return [("now", "Сега", today), ("week", "До 7 дни", week), ("month", *month), ("later", "По-късно", None)]


def _reserve_label(c) -> str:
    """The card's reserve button text (both views)."""
    if not c["reservable"]:
        return "Зает"
    if c["preliminary"]:
        return "Предварителна резервация"
    if c["free_from"] and c["free_from"] > date.today():
        return f"Резервирай от {c['free_from']:%d.%m}"
    return "Резервирай"


def _availability(c) -> str:
    """One short, gender-neutral line under the status: when the worker can start (the day `_can_start` gives)."""
    if c["status_key"] == "preparing":    # starts on arrival: „свободен до“ counts from that day (REV-LEASING-4)
        return (_free_until_note(c, c["arrival"], f"Пристига ~{c['arrival']:%d.%m}") if c["arrival"]
                else "Подготвя документите")
    if not c["reservable"] or c["free_from"] is None:
        return "Не може да се резервира сега"
    if c["free_from"] <= date.today():
        return _free_until_note(c, c["free_from"], "Може да започне веднага")
    line = f"Може да започне от {c['free_from']:%d.%m}"
    return _free_until_note(c, c["free_from"], line)


def _free_until_note(c, start, line: str) -> str:
    """`line`, and when the worker is booked again later, „свободен до …“ (battery LEASING-6: a ticked row tells
    the employer how long a period can be)."""
    last = lease_status.free_until(c["busy"], start) if start else None
    return f"{line} · свободен до {last:%d.%m}" if last is not None and last >= start else line


RUNWAY_PREVIOUS = ("who", "position", "period", "stars", "comment", "hours")


def _runway_card(c) -> dict:
    """What the runway's script may read about a shown card: an allow-list (never the assignment id or the rater)."""
    return {
        "id": c["id"], "name": c["name"], "initials": c["initials"], "born": c["born"],
        "profession": c["profession"], "country": c["country"], "status_key": c["status_key"],
        "status_label": c["status_label"], "reservable": bool(c["reservable"]), "preliminary": bool(c["preliminary"]),
        "free_from": c["free_from"].isoformat() if c["free_from"] else "", "soon": bool(c["soon"]),
        "can_start": _can_start(c).isoformat() if _can_start(c) else "",
        "rating": round(c["rating"], 2) if c["rating"] else None, "employers_rated": c["employers_rated"],
        "docs_valid_to": c["docs_valid_to"], "experience": c["experience"], "languages": c["languages"],
        "in_bg_since": c["in_bg_since"], "arrival": c["arrival"].strftime("%d.%m.%Y") if c["arrival"] else "",
        "reserve_label": c["reserve_label"], "avail": c["avail"],
        "photo": url_for(".photo", cid=c["id"]) if c["photo"] else "", "url": url_for(".worker", cid=c["id"]),
        "previous": [{k: h.get(k) for k in RUNWAY_PREVIOUS} for h in c["previous"]],
        "first_in_bg": bool(c["first_in_bg"]),
        # the form's default period ends before the next booking (LEASING-2): dates only, "" = open-ended
        "busy": [[s.isoformat(), e.isoformat() if e else ""] for s, e in c["busy"]],
    }


@bp.get("/rabotnik/<int:cid>")
def worker(cid):
    db = get_db()
    today = date.today()
    vis = _visible(db, today, [cid])
    if cid not in vis:
        abort(404)
    card = lease_workers.portal_cards(db, vis, today, with_cv=True, preview=_card_mode(db))[0]
    form = form_defaults([card], today)
    if card.get("video_file"):
        video = {
            "kind": "file",
            "src": url_for(".video", cid=cid),
            "type": lease_video.video_mime(card["video_file"]),
            "subtitles": url_for(".subtitles", cid=cid) if card.get("video_subtitles_file") else "",
            "origin": "'self'",
        }
    else:
        video = video_embed(card["video_url"])
    if video:   # this page, and only it, may load the one player or video server the card needs
        origins = [video["origin"]] if video["origin"] != "'self'" else []
        g.lp_csp = {("frame-src" if video["kind"] == "youtube" else "media-src"): ["'self'", *origins]}
    return render_template(
        "lease_portal_worker.html", w=card, price=_price(db, card["profession"]), start=form["start"],
        duration=form["duration"], limits=form["limits"], fits=form["fits"],
        durations=lease_reserve.DURATIONS, duration_label=lease_reserve.duration_label,
        hold_days=lease_db.int_setting(db, "hold_working_days"), active="workers",
        video=video, video_link=video_link(card["video_url"]))


def _send_file(cid: int, column: str, download: bool, *, check_consent: bool = False,
               conditional: bool = False, mimetype: str | None = None):
    db = get_db()
    if cid not in _visible(db, date.today(), [cid]):
        abort(404)
    row = db.execute(f"SELECT {column}, media_consent_revoked_at FROM a3_worker WHERE candidate_id=?", (cid,)).fetchone()
    if not row or not row[0]:
        abort(404)
    if check_consent and (row["media_consent_revoked_at"] or "").strip():
        abort(404)
    from . import lease_admin
    root = lease_admin.files_dir()
    resolved = lease_video.clean_rel_path(root, row[0])
    if resolved is None:
        abort(404)
    kwargs = {"as_attachment": download, "conditional": conditional, "max_age": 0}
    if mimetype:
        kwargs["mimetype"] = mimetype
    resp = send_from_directory(root, resolved.relative_to(root.resolve()).as_posix(), **kwargs)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@bp.get("/rabotnik/<int:cid>/snimka")
def photo(cid):
    return _send_file(cid, "photo_file", False, check_consent=True)


@bp.get("/rabotnik/<int:cid>/video")
def video(cid):
    return _send_file(cid, "video_file", False, check_consent=True, conditional=True)


@bp.get("/rabotnik/<int:cid>/subtitles")
def subtitles(cid):
    return _send_file(cid, "video_subtitles_file", False, check_consent=True, conditional=True,
                      mimetype="text/vtt; charset=utf-8")


@bp.get("/rabotnik/<int:cid>/cv")
def cv(cid):
    return _send_file(cid, "cv_file", True)


@bp.get("/rabotnik/<int:cid>/cv/view")
def cv_view(cid):
    """The same CV, shown inside the worker's card (an iframe of the card's own page)."""
    g.lp_frameable = True
    return _send_file(cid, "cv_file", False)


@bp.post("/rezervacia")
def reserve():
    db = get_db()
    today = date.today()
    ids = []
    for raw in request.form.getlist("worker"):
        try:
            wid = int(raw)
        except ValueError:
            continue
        if 1 <= wid <= SQLITE_MAX_ID:   # an id SQLite cannot hold is no worker (S1-06), not a server error
            ids.append(wid)
    ids = list(dict.fromkeys(ids))
    back = _safe_back(request.form.get("back", ""))
    if not ids:
        _notice("Изберете поне един работник.")
        db.commit()
        return redirect(back)
    start = lease_status.d(request.form.get("start", ""))
    unit, _, n = request.form.get("duration", "").partition(":")
    try:
        n = int(n)
    except ValueError:
        n = 0
    if start is None or n <= 0:
        _notice("Попълнете желана начална дата и продължителност.")
        db.commit()
        return redirect(back)
    work_from, work_to = _hhmm(request.form.get("work_from", "")), _hhmm(request.form.get("work_to", ""))
    if work_from is None or work_to is None or bool(work_from) != bool(work_to) or (work_from and work_from == work_to):
        _notice("Работното време трябва да е във вида чч:мм, например 07:00 и 15:00.")
        db.commit()
        return redirect(back)
    note = request.form.get("note", "").strip()[:500]
    allowed = set(_visible(db, today))
    try:
        created, refused = lease_reserve.reserve(
            db, employer_id=g.portal["employer_id"], contract_id=g.portal["contract_id"],
            link_id=g.portal["link_id"], worker_ids=ids, start=start, n=n, unit=unit, work_from=work_from,
            work_to=work_to, note=note, today=today, who=who(), allowed_ids=allowed)
    except lease_reserve.Refused as exc:
        _notice(str(exc) + ".")
        db.commit()
        return redirect(back)
    names = {w.id: w.name_lat or "работник" for w in lease_source.workers(db, ids)}
    parts = []
    if created:
        hold = db.execute("SELECT hold_until FROM a3_reservation WHERE id=?", (created[0],)).fetchone()[0]
        parts.append(f"Резервирани: {len(created)}. Пазят се за вас до {lease_status.bg(lease_status.d(hold))}, "
                     "докато ги потвърдим.")
        _mail_staff(db, created)
    for wid, reason in refused.items():
        parts.append(f"{names.get(wid, 'Работникът')} {reason}.")
    _notice(" ".join(parts), "ok" if created and not refused else "error")
    db.commit()
    return redirect(url_for(".reservations") if created else back)


SQLITE_MAX_ID = 2 ** 63 - 1


def _safe_back(back: str) -> str:
    """Where a portal form returns: a portal path only (never another site, `//host` or `/\\host`), and nothing a
    header cannot carry (control characters); anything else is the catalogue."""
    if (back.startswith("/naem/") and not back.startswith("//") and "\\" not in back
            and not any(ord(ch) < 32 or ord(ch) == 127 for ch in back)):
        return back
    return url_for(".home")


def _hhmm(value: str) -> str | None:
    """'7:00' -> '07:00'; '' -> ''; anything else -> None."""
    v = (value or "").strip()
    if not v:
        return ""
    try:
        h, m = v.split(":")
        h, m = int(h), int(m)
    except ValueError:
        return None
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return None
    return f"{h:02d}:{m:02d}"


def _mail_staff(db, rids) -> None:
    rows = db.execute(f"SELECT * FROM a3_reservation WHERE id IN ({','.join('?' * len(rids))})", rids).fetchall()
    names = {w.id: w for w in lease_source.workers(db, [r["candidate_id"] for r in rows])}
    lease_notify.send_later(
        f"Нова резервация от {g.portal['employer_name']}", "lease_mail_reservation.html",
        lease_notify.staff_recipients(db), "lease_reservation", ",".join(map(str, rids)),
        rows=rows, names=names, employer=g.portal["employer_name"], base=lease_notify.base_url(db),
        duration_label=lease_reserve.duration_label)


# ---------------------------------------------------------------- my reservations

TABS = [("active", "Активни"), ("confirmed", "Потвърдени"), ("closed", "Изтекли и отказани")]


@bp.get("/rezervacii")
def reservations():
    db = get_db()
    today = date.today()
    tab = request.args.get("tab", "active")
    tab = tab if tab in dict(TABS) else "active"
    rows = db.execute("SELECT * FROM a3_reservation WHERE employer_id=? ORDER BY created_at DESC, id DESC",
                      (g.portal["employer_id"],)).fetchall()
    sts = lease_workers.states(db, today, [r["candidate_id"] for r in rows], with_holds=False) if rows else {}
    groups = {"active": [], "confirmed": [], "closed": []}
    for r in rows:
        shown = lease_reserve.shown_status(r, today)
        group = "active" if shown == "pending" else "confirmed" if shown == "confirmed" else "closed"
        st = sts.get(r["candidate_id"])
        groups[group].append({
            "r": r, "shown": shown, "label": lease_db.RESERVATION_STATUSES[shown],
            "name": st.w.name_lat if st else "—", "initials": lease_workers.initials(st.w.name_lat) if st else "?",
            "profession": st.profession if st else "",
            "free_from": st.status.free_from if st and st.status.key in ("working", "planned") else None,
            "arrival": st.status.arrival if st else None,
            "duration": lease_reserve.duration_label(r["duration_n"], r["duration_unit"]),
        })
    return render_template("lease_portal_reservations.html", tab=tab, tabs=TABS, groups=groups,
                           hold_days=lease_db.int_setting(db, "hold_working_days"), active="reservations")


@bp.post("/rezervacii/<int:rid>/otkaz")
def cancel(rid):
    db = get_db()
    err = lease_reserve.cancel(db, rid, employer_id=g.portal["employer_id"], today=date.today(), who=who())
    if err == "няма такава резервация":
        abort(404)
    _notice("Резервацията е отменена." if not err else err[:1].upper() + err[1:] + ".", "ok" if not err else "error")
    db.commit()
    return redirect(url_for(".reservations"))


# ---------------------------------------------------------------- Stage 2: „Работници при нас“, extension, rating

def _mine(db, aid: int, today: date) -> dict:
    """The employer's own leasing assignment, else 404 (another employer's id never answers)."""
    a = lease_ops.assignment(db, aid, today, client_id=g.portal["employer_id"])
    if a is None or not a["leasing"]:
        abort(404)
    return a


def _iso(value: str) -> date | None:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


@bp.get("/pri-nas")
def at_us():
    db = get_db()
    today = date.today()
    emp = g.portal["employer_id"]
    mine = lease_ops.assignments(db, today, client_id=emp, leasing_only=True)
    first, last = lease_ops.month_bounds(today.strftime("%Y-%m"))
    month_h: dict[int, Decimal] = {}
    for (aid, _d, _t), h in lease_ops.hours_of(db, [a["id"] for a in mine], first, last).items():
        month_h[aid] = month_h.get(aid, Decimal(0)) + h
    live = [a for a in mine if a["status"] in ("active", "planned")]
    done = sorted((a for a in mine if lease_ops.can_rate(a)), key=lambda a: a["eff_end"], reverse=True)
    ids = [a["id"] for a in mine] or [0]
    marks = ",".join("?" * len(ids))
    ratings = {r["assignment_id"]: r for r in db.execute(
        f"SELECT * FROM a3_rating WHERE assignment_id IN ({marks})", ids)}
    pending_x = {r["assignment_id"]: r for r in db.execute(
        "SELECT * FROM a3_extension WHERE employer_id=? AND status='pending'", (emp,))}
    soon = lease_db.int_setting(db, "notice_days")
    return render_template(
        "lease_portal_at_us.html", live=live, done=done, ratings=ratings, pending_x=pending_x, month_h=month_h,
        total_h={a["id"]: lease_ops.total_hours(db, a["id"]) for a in done}, soon=soon, active="at_us",
        working=sum(1 for a in live if a["status"] == "active"),
        ending=sum(1 for a in live if a["days_left"] is not None and a["days_left"] <= soon and a["status"] == "active"),
        min_end=lambda a: (a["end"] or today) + timedelta(days=1), fmt_h=lease_ops.fmt_h)


@bp.post("/naznachenie/<int:aid>/udalzhi")
def extend(aid):
    db = get_db()
    today = date.today()
    a = _mine(db, aid, today)
    new_end = _iso(request.form.get("new_end", ""))
    if new_end is None:
        _notice("Изберете новата крайна дата.")
    else:
        err = lease_ops.request_extension(db, aid, g.portal["employer_id"], new_end,
                                          request.form.get("note", "")[:500], today, who())
        if err:
            _notice(err[:1].upper() + err[1:] + ".")
        else:
            _notice(f"Заявката за удължаване на {a['name']} до {lease_status.bg(new_end)} е изпратена. "
                    f"{lease_db.portal_name(db)} ще я потвърди.", "ok")
            lease_notify.send_later(
                f"Заявка за удължаване от {g.portal['employer_name']}", "lease_mail_extension.html",
                lease_notify.staff_recipients(db), "lease_extension", str(aid), a=a, new_end=new_end,
                note=request.form.get("note", "")[:500], employer=g.portal["employer_name"],
                base=lease_notify.base_url(db))
    db.commit()
    return redirect(url_for(".at_us"))


@bp.post("/naznachenie/<int:aid>/otsenka")
def rate(aid):
    db = get_db()
    today = date.today()
    a = _mine(db, aid, today)
    err = lease_ops.rate(db, aid, g.portal["employer_id"], request.form.get("stars"),
                         request.form.get("comment", ""), today, who())
    _notice(err[:1].upper() + err[1:] + "." if err else f"Благодарим! Оценката за {a['name']} е записана.", "error" if err else "ok")
    db.commit()
    return redirect(url_for(".at_us") + "#done")


# ---------------------------------------------------------------- Stage 2: „Отработени часове“

@bp.get("/chasove")
def hours():
    db = get_db()
    today = date.today()
    default = lease_ops.shift_month(today.strftime("%Y-%m"), -1) if today.day <= 15 else today.strftime("%Y-%m")
    ym = lease_ops.month_of(request.args.get("m") or default, today)
    emp = g.portal["employer_id"]
    return render_template("lease_portal_hours.html", ym=ym, prev=lease_ops.shift_month(ym, -1),
                           next=lease_ops.shift_month(ym, 1), s=lease_ops.month_summary(db, emp, ym, today),
                           p=lease_ops.periods(db, emp, ym, today), fmt_h=lease_ops.fmt_h, active="hours")


def _period_args():
    kind = request.form.get("kind", "")
    start = _iso(request.form.get("start", ""))
    if kind not in lease_ops.PERIOD_KINDS or start is None:
        abort(400)
    return kind, start


@bp.post("/chasove/potvardi")
def hours_confirm():
    db = get_db()
    kind, start = _period_args()
    err = lease_ops.confirm_period(db, g.portal["employer_id"], kind, start, date.today(), who())
    _notice(err[:1].upper() + err[1:] + "." if err else "Часовете са потвърдени. По тях се издава фактурата.", "error" if err else "ok")
    db.commit()
    return redirect(url_for(".hours", m=start.strftime("%Y-%m")))


@bp.post("/chasove/nesaotvetstvie")
def hours_dispute():
    db = get_db()
    kind, start = _period_args()
    note = request.form.get("note", "")
    err = lease_ops.dispute_period(db, g.portal["employer_id"], kind, start, note, who())
    if not err:
        lease_notify.send_later(
            f"Несъответствие в часовете от {g.portal['employer_name']}", "lease_mail_dispute.html",
            lease_notify.staff_recipients(db), "lease_dispute", f"{kind}:{start.isoformat()}",
            employer=g.portal["employer_name"], period_kind=lease_ops.PERIOD_KINDS[kind],
            bounds=lease_ops.period_bounds(kind, start), note=note[:2000], base=lease_notify.base_url(db))
    _notice(err[:1].upper() + err[1:] + "." if err else f"Изпратено. {lease_db.portal_name(db)} ще провери часовете.", "error" if err else "ok")
    db.commit()
    return redirect(url_for(".hours", m=start.strftime("%Y-%m")))


@bp.route("/chasove/<int:aid>", methods=["GET", "POST"])
def hours_grid(aid):
    db = get_db()
    today = date.today()
    a = _mine(db, aid, today)
    ym = lease_ops.month_of(request.values.get("m"), today)
    errors = []
    if request.method == "POST":
        types = lease_db.hour_types(db)
        cells, errors = lease_ops.cells_from_form(request.form, a, ym, types)
        if not errors:
            n, errors = lease_ops.save_hours(db, [(a, cells)], staff=False, reason="", source="employer", who=who())
        if not errors:
            _notice(lease_ops.saved_days_text(n) if n else "Нищо не е променено.", "ok")
            db.commit()
            return redirect(url_for(".hours_grid", aid=aid, m=ym))
    return render_template("lease_portal_hours_grid.html", a=a, ym=ym, prev=lease_ops.shift_month(ym, -1),
                           next=lease_ops.shift_month(ym, 1), gr=lease_ops.grid(db, a, ym), errors=errors,
                           fmt_h=lease_ops.fmt_h, active="hours")


# ---------------------------------------------------------------- Stage 3: „Фактури“ (mockup 7)

@bp.get("/fakturi")
def invoices():
    from . import lease_pay
    db = get_db()
    today = date.today()
    rows = lease_pay.invoices(db, today, client_id=g.portal["employer_id"])
    open_ = [x for x in rows if x["pay"] and x["pay"]["state"] != "paid"]
    proforma = next((x for x in rows if x["r"]["status"] in ("proforma", "approved")), None)
    rates = db.execute("SELECT position, rate FROM a3_contract_rate WHERE contract_id=? AND hour_type='' ORDER BY position",
                       (g.portal["contract_id"],)).fetchall()
    return render_template(
        "lease_portal_invoices.html", rows=rows, proforma=proforma, rates=rates, active="invoices",
        to_pay=lease_calc.total(x["pay"]["left"] for x in open_),
        next_due=min(open_, key=lambda x: x["r"]["due_date"] or "9999") if open_ else None,
        fmt=lambda v: lease_db.fmt_eur(v) if v not in (None, "") else "0,00",
        fmt_h=lambda v: lease_ops.fmt_h(lease_db.money(v)))


def _my_invoice(iid: int):
    from . import lease_pay
    r = lease_pay.invoice_row(get_db(), iid, client_id=g.portal["employer_id"])
    if r is None or r["status"] == "cancelled":
        abort(404)
    return r


@bp.get("/fakturi/<int:iid>.pdf")
def invoice_pdf(iid):
    from flask import send_file

    from . import lease_pay
    r = _my_invoice(iid)
    return send_file(io.BytesIO(lease_pay.invoice_pdf(get_db(), r)), mimetype="application/pdf",
                     download_name=f"faktura-{r['period']}.pdf")


@bp.get("/fakturi/<int:iid>/chasove.pdf")
def invoice_annex(iid):
    from flask import send_file

    from . import lease_pay
    r = _my_invoice(iid)
    return send_file(io.BytesIO(lease_pay.annex_pdf(get_db(), r)), mimetype="application/pdf",
                     download_name=f"chasove-{r['period']}.pdf")
