"""Flask web app: candidates, employers, positions, cases, templates, PDF generation."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import secrets
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from flask import (Flask, abort, jsonify, redirect, render_template, request,
                   send_file, session, url_for)
from flask import flash as _flask_flash
from werkzeug.exceptions import HTTPException
from werkzeug.utils import secure_filename

from . import db as dbm
from . import ai_text, airtable_files, airtable_sync, auth, case_pipeline, crossorigin, dashboard, forms, mailer, mrz, pipeline, portal, profiles, render
from . import lease_admin, lease_db, lease_intake, lease_portal  # a3: leasing (Staff Management instance only)
from . import schedule as sched
from . import help as help_
from . import communications, insurance
from .grammar import days_bg, months_bg, parse_date, years_bg
from .context import LIST_FIELDS, PLACEHOLDERS, build_context, flatten, missing_fields, text_missing
from .db import get_db
from . import pdf_overlay

ROOT = Path(__file__).resolve().parent.parent
# A flash message travels in the signed session cookie, and the browser drops a cookie over ~4 KB - with the
# message in it, so the user sees nothing. Error texts reach flashes one per template (a template's own error is
# up to render.MAX_ERROR_TEXT characters): a list of them is summed up by _issues (the first FLASH_ISSUES, each
# cut to FLASH_ISSUE_CHARS, and how many more; the full texts stay in the generation history), and no flash of
# this module is longer than MAX_FLASH characters. Cyrillic that does not compress takes ~1.6 cookie bytes a
# character (measured: 2000 characters, a 3112-byte cookie), so two capped flashes still fit.
MAX_FLASH = 800
FLASH_ISSUES = 3
FLASH_ISSUE_CHARS = 200


def flash(message, category="message"):
    """flask.flash, the message cut to MAX_FLASH characters."""
    text = str(message)
    _flask_flash(text if len(text) <= MAX_FLASH else text[:MAX_FLASH - 1] + "…", category)


def _issues(errors) -> str:
    """A list of error texts for a flash: the first FLASH_ISSUES (each at most FLASH_ISSUE_CHARS characters) and
    the number of the others."""
    shown = [e if len(e) <= FLASH_ISSUE_CHARS else e[:FLASH_ISSUE_CHARS - 1] + "…"
             for e in map(str, errors[:FLASH_ISSUES])]
    more = len(errors) - len(shown)
    return "; ".join(shown) + (f"; … и още {more} (подробностите са в историята на генерираните документи)"
                               if more > 0 else "")


# Starting values of a new case (contract terms): one source in case_pipeline, shared with sm_import and sm_seed.
CASE_DEFAULTS = case_pipeline.CASE_DEFAULTS
CONTRACT_MONTHS = case_pipeline.CONTRACT_MONTHS
EDITABLE_TEXT = {k for k, _ in sched.TEXT_FIELDS}
EDITABLE_DATES = {k for k, _ in sched.DATE_FIELDS}
MASTERS_DIR = ROOT / "masters"


def default_data_dir() -> Path:
    return Path(os.environ.get("DOCAUTOMATE_DATA", ROOT / "data"))


def create_app(data_dir: Path | None = None, testing: bool = False) -> Flask:
    app = Flask(__name__)
    data_dir = Path(data_dir or default_data_dir())
    for sub in ("templates", "generated", "scans", "attachments"):
        (data_dir / sub).mkdir(parents=True, exist_ok=True)
    app.config.update(
        DATA_DIR=str(data_dir),
        DATABASE=str(data_dir / "docautomate.db"),
        SECRET_KEY=_secret_key(data_dir),
        SESSION_COOKIE_NAME=os.environ.get("DOCAUTOMATE_SESSION_COOKIE", "session").strip() or "session",
        SESSION_COOKIE_SAMESITE="Lax",  # front-door rule: posts from other sites carry no sign-in cookie
        MAX_CONTENT_LENGTH=30 * 1024 * 1024,
        TESTING=testing,
        LEASING=lease_db.enabled(),  # a3: on in the Staff Management instance (docs/leasing.md, D1)
    )
    conn = dbm.connect(Path(app.config["DATABASE"]))
    dbm.init_db(conn)
    auth.init(conn)
    mailer.init(conn)
    airtable_files.init(conn)
    communications.init(conn)
    if app.config["LEASING"]:
        lease_db.init(conn)
    conn.commit()
    install_masters(conn, data_dir / "templates")
    conn.close()
    app.teardown_appcontext(dbm.close_db)
    crossorigin.register(app)  # first: posts caused by another site are refused, also before the gateway relays them
    portal.register(app)  # before auth: Synchro requests are passed on without Docautomate's login
    auth.register(app)
    dashboard.register(app)
    help_.register(app)   # Помощ: panel, tour, „Какво е това?“, search, /help
    profiles.register(app)  # a2: worker profile pages and the employment chain
    if app.config["LEASING"]:
        lease_portal.register(app)  # a3: employer portal /naem (own cookie, no staff login)
        lease_admin.register(app)   # a3: leasing for staff /leasing
        lease_intake.register(app)  # a3: candidate self-intake questionnaire /intake/<token>
    insurance.register(app)  # Застраховки (Стаф Консултинг only; the operator presses „Изпрати“)
    communications.register(app)
    _register(app)
    if not testing and not os.environ.get("DOCAUTOMATE_NO_MAILER"):
        mailer.start_scheduler(app, lambda: dbm.connect(Path(app.config["DATABASE"])))
    if not testing and not os.environ.get("DOCAUTOMATE_NO_AIRTABLE"):
        airtable_sync.start(app)  # no-op without AIRTABLE_TOKEN
    return app


def _secret_key(data_dir: Path) -> str:
    p = data_dir / ".secret_key"
    if not p.exists():
        p.write_text(secrets.token_hex(32))
    return p.read_text().strip()


def install_masters(conn, templates_dir: Path) -> None:
    """Copy the shipped master templates into data/templates once and link them to case types."""
    manifest = MASTERS_DIR / "manifest.json"
    if not manifest.exists():
        return
    items = json.loads(manifest.read_text(encoding="utf-8"))
    # master_key never changes, even after staff replace the file, so a master is installed only once.
    # Rows from before master_key existed are matched once by their original file name or name.
    for item in items:
        fname = item["file"]
        conn.execute("UPDATE doc_template SET master_key=? WHERE id=(SELECT id FROM doc_template WHERE is_master=1"
                     " AND master_key IS NULL AND (filename=? OR name=?) ORDER BY id LIMIT 1)"
                     " AND NOT EXISTS (SELECT 1 FROM doc_template WHERE master_key=?)",
                     (fname, fname, item["name"], fname))
    # An old master whose file AND name were both changed cannot be matched. Rather than risk a second
    # active copy, nothing more is installed while such a row exists (staff can upload a master by hand).
    legacy_unmatched = conn.execute(
        "SELECT count(*) FROM doc_template WHERE is_master=1 AND master_key IS NULL").fetchone()[0]
    sm_mode = portal.instance_key() == "stafconsult"
    for i, item in enumerate(items):
        fname = item["file"]
        if pdf_overlay.is_overlay_master(fname) and (templates_dir / fname).exists() and (MASTERS_DIR / fname).exists():
            # the field map ships with the code: refresh it on every start, so a corrected map reaches an
            # installed PDF master (staff cannot edit a map; the PDF itself is not touched)
            used = pdf_overlay.install_map(MASTERS_DIR / fname, templates_dir)
            conn.execute("UPDATE doc_template SET placeholders=? WHERE master_key=? AND filename=?",
                         (",".join(sorted(used)), fname, fname))
        if conn.execute("SELECT 1 FROM doc_template WHERE master_key=?", (fname,)).fetchone():
            continue
        if legacy_unmatched:
            continue
        sm_src = MASTERS_DIR / "sm" / fname
        src = sm_src if (sm_mode and sm_src.exists()) else (MASTERS_DIR / fname)
        if not src.exists():
            continue
        shutil.copy2(src, templates_dir / fname)
        # a PDF overlay master brings its field map; its placeholders are the keys the map reads
        used = (pdf_overlay.install_map(src, templates_dir) if pdf_overlay.is_overlay_master(src)
                else render.check_template(src, test_fill=False).used)
        tid = conn.execute(
            "INSERT INTO doc_template (name, filename, is_master, master_key, sort_order, placeholders,"
            " countries, exclude_countries, for_interview) VALUES (?,?,?,?,?,?,?,?,?)",
            (item["name"], fname, 1, fname, (i + 1) * 10, ",".join(sorted(used)),
             item.get("countries", ""), item.get("exclude_countries", ""), 1 if item.get("for_interview") else 0),
        ).lastrowid
        _link_case_types(conn, tid, item)
    # One time (client, 03.12.2026): install the official Staff Management Word templates
    # (aligned BG/EN contract, standard ДХ, standard Обосновка) on the isolated Staff Management instance.
    if sm_mode and not dbm.step_done(conn, "sm_official_templates_2026_12"):
        sm_dir = MASTERS_DIR / "sm"
        if sm_dir.is_dir():
            for sm_file in sorted(sm_dir.glob("*.docx")):
                t = conn.execute("SELECT id, filename FROM doc_template WHERE master_key=?",
                                 (sm_file.name,)).fetchone()
                if not t:
                    continue
                dst = templates_dir / t["filename"]
                shutil.copy2(sm_file, dst)
                chk = render.check_template(dst, test_fill=False)
                conn.execute("UPDATE doc_template SET placeholders=? WHERE id=?",
                             (",".join(sorted(chk.used)), t["id"]))
    # One time (a1): databases that already passed the older template-set migration still need the
    # master links of the newly seeded SM mirror types. Only mirror links are added; SC customisations
    # and later operator detaches are not rewritten.
    if not dbm.step_done(conn, "a1_sm_master_template_links"):
        for item in items:
            t = conn.execute("SELECT id FROM doc_template WHERE master_key=?", (item["file"],)).fetchone()
            if t:
                for ct_name in item.get("case_types", []):
                    _link_sm_mirror(conn, t["id"], ct_name)
    # One time: bring masters installed by older versions to the sets of the задание (раздел 04).
    if not dbm.step_done(conn, "zadanie_template_sets"):
        for i, item in enumerate(items):
            t = conn.execute("SELECT id, countries, exclude_countries FROM doc_template WHERE master_key=?",
                             (item["file"],)).fetchone()
            if not t:
                continue
            conn.execute("DELETE FROM case_type_template WHERE template_id=?", (t["id"],))
            _link_case_types(conn, t["id"], item)
            conn.execute("UPDATE doc_template SET sort_order=?, countries=?, exclude_countries=? WHERE id=?",
                         ((i + 1) * 10, t["countries"] or item.get("countries", ""),
                          t["exclude_countries"] or item.get("exclude_countries", ""), t["id"]))
    # One time (client, 29.11.2026): the masters marked "for_interview" in the manifest move to the
    # visa-interview button. Staff can change the mark later in Бланки.
    if not dbm.step_done(conn, "interview_templates"):
        for item in items:
            if item.get("for_interview"):
                conn.execute("UPDATE doc_template SET for_interview=1 WHERE master_key=?", (item["file"],))
    _refresh_untouched_masters(conn, templates_dir, sm_mode)
    conn.commit()


def _superseded_masters() -> dict[str, set[str]]:
    """{manifest file name: SHA-256 of every earlier shipped version}. masters/superseded.json lists every released
    version of every master ("released", oldest first); the version that is the master file now is left out - so a
    master changed without a new entry still replaces its last listed version. A masters/sm/ version counts for the
    same file name (it is installed under that name on the Staff Management instance)."""
    p = MASTERS_DIR / "superseded.json"
    if not p.exists():
        return {}
    out: dict[str, set[str]] = {}
    for rel, hashes in json.loads(p.read_text(encoding="utf-8")).get("released", {}).items():
        src = MASTERS_DIR / rel
        now = hashlib.sha256(src.read_bytes()).hexdigest() if src.is_file() else None
        older = set(hashes) - {now}
        if older:
            out.setdefault(Path(rel).name, set()).update(older)
    return out


def _refresh_untouched_masters(conn, templates_dir: Path, sm_mode: bool) -> None:
    """A corrected master reaches an installation that already has it (install_masters copies a master only
    once): an installed copy that is byte for byte an earlier shipped version is replaced by the current master
    (from masters/sm/ on the Staff Management instance, as at install) and its placeholder list is re-read. A copy
    staff uploaded in Бланки matches no shipped version and is never touched."""
    for fname, hashes in _superseded_masters().items():
        sm_src = MASTERS_DIR / "sm" / fname
        src = sm_src if (sm_mode and sm_src.exists()) else (MASTERS_DIR / fname)
        if not src.exists():
            continue
        for t in conn.execute("SELECT id, filename FROM doc_template WHERE master_key=?", (fname,)).fetchall():
            dst = templates_dir / t["filename"]
            if not dst.is_file() or hashlib.sha256(dst.read_bytes()).hexdigest() not in hashes:
                continue
            shutil.copy2(src, dst)
            conn.execute("UPDATE doc_template SET placeholders=? WHERE id=?",
                         (",".join(sorted(render.check_template(dst).used)), t["id"]))


def _link_sm_mirror(conn, template_id, sc_case_type_name):
    ct = conn.execute("SELECT id FROM case_type WHERE name=?",
                      (dbm.A1_SM_TYPE_PREFIX + sc_case_type_name,)).fetchone()
    if ct:
        conn.execute("INSERT OR IGNORE INTO case_type_template VALUES (?,?)", (ct["id"], template_id))


def _link_case_types(conn, template_id, item):
    for ct_name in item.get("case_types", []):
        ct = conn.execute("SELECT id FROM case_type WHERE name=?", (ct_name,)).fetchone()
        if ct:
            conn.execute("INSERT OR IGNORE INTO case_type_template VALUES (?,?)", (ct["id"], template_id))
        # a1: the shipped masters are employer-neutral, so a seeded SM mirror starts with the same master.
        _link_sm_mirror(conn, template_id, ct_name)


# ---------------------------------------------------------------- helpers

# the contract terms of a case that forms.check_case judges, and the placeholders that print them (the field
# itself or a form of it: case.probation_months, case.probation_words_ru, case.contract_term, ...)
CASE_TERM_FIELDS = ("contract_months", "probation_months", "notice_months", "leave_days", "extra_leave_days")
_TERM_PLACEHOLDER = re.compile(r"case\.(%s)_(?:months|days|term|unit|words)" % "|".join(
    re.escape(re.sub(r"_(?:months|days)$", "", f)) for f in CASE_TERM_FIELDS))


def uses_contract_terms(placeholders) -> bool:
    """A template set prints a contract term when any of its placeholders is one (REV-RECORDS-5a)."""
    return any(_TERM_PLACEHOLDER.match(p or "") for p in placeholders)


def same_person_passport(holder, citizenship_id) -> bool:
    """A passport number is unique only within the country that issued it: the same number is surely the same
    passport when the citizenship matches, or when one side has none to tell them apart (RECORDS-6)."""
    return not holder["citizenship_id"] or not citizenship_id or holder["citizenship_id"] == citizenship_id


def passport_clash(holders, citizenship_id):
    """(kind, worker) for a passport number already held by `holders` (every other worker with it, oldest first):
    ("same", the first holder that is the same passport) if any is; ("other", the first holder) when all are
    another country's; (None, None) when nobody holds it (REV-RECORDS-6a)."""
    same = next((h for h in holders if same_person_passport(h, citizenship_id)), None)
    if same is not None:
        return "same", same
    return ("other", holders[0]) if holders else (None, None)


def _one(sql, *args):
    row = get_db().execute(sql, args).fetchone()
    if row is None:
        abort(404)
    return row


def _insert(table, values: dict) -> int:
    cols = ", ".join(values)
    q = ", ".join("?" * len(values))
    d = get_db()
    cur = d.execute(f'INSERT INTO "{table}" ({cols}) VALUES ({q})', list(values.values()))
    if table in auth.AUDITED:
        row = d.execute(f'SELECT * FROM "{table}" WHERE id=?', (cur.lastrowid,)).fetchone()
        auth.log("create", table, cur.lastrowid, auth.record_label(table, row))
    d.commit()
    return cur.lastrowid


def _update(table, row_id, values: dict, touch=True) -> None:
    """Every edit of the bases goes through here, so the change history sees each changed field."""
    d = get_db()
    before = d.execute(f'SELECT * FROM "{table}" WHERE id=?', (row_id,)).fetchone() if table in auth.AUDITED else None
    sets = ", ".join(f"{k}=?" for k in values)
    if touch:
        sets += ", updated_at=datetime('now','localtime')"
    d.execute(f'UPDATE "{table}" SET {sets} WHERE id=?', [*values.values(), row_id])
    if table in auth.AUDITED:
        auth.log_changes(table, row_id, before, values)
    d.commit()


def _countries():
    return get_db().execute("SELECT * FROM country ORDER BY name").fetchall()


# a Word template as uploaded: its zip parts together, unpacked, and how many parts (see _docx_unpacked_too_big)
TEMPLATE_UNZIPPED_MAX = 64 * 1024 * 1024
TEMPLATE_PARTS_MAX = 2000


def _safe_name(text: str) -> str:
    text = re.sub(r'[\\/:*?"<>|\r\n]+', " ", text or "").strip()
    return re.sub(r"\s+", " ", text)[:80] or "документ"


def _iso_set(text) -> set[str]:
    return {x.strip().upper() for x in (text or "").replace(";", ",").split(",") if x.strip()}


def template_applies(t, iso3) -> bool:
    """Country rule of a template (задание 04): RU contract for UZB/KGZ, EN for the rest, letter for IND/NPL."""
    only, exclude = _iso_set(t["countries"]), _iso_set(t["exclude_countries"])
    iso3 = (iso3 or "").upper()
    if only and iso3 not in only:
        return False
    return not (exclude and iso3 in exclude)


def case_type_has_interview(ct) -> bool:
    """Does the path of this case type go through „Интервю за виза“? (Удължаване does not.)"""
    visa = "Удължаване" if ct["is_extension"] else (ct["residence_period"] or "")
    return "Интервю за виза" in pipeline.path_for(visa)


def _templates_for_case_type(case_type_id, iso3=None, by_country=True, stage=None):
    """Active templates of the case type. stage "main": the set of „Генерирай документи“; "interview": the
    visa-interview documents. Templates marked for the interview belong to the interview only on a path that
    has the interview; on the others (Удължаване) they stay in the main set. stage None: all of them."""
    d = get_db()
    rows = d.execute(
        "SELECT t.* FROM doc_template t JOIN case_type_template ct ON ct.template_id=t.id"
        " WHERE ct.case_type_id=? AND t.is_active=1 ORDER BY t.sort_order, t.name",
        (case_type_id,),
    ).fetchall()
    if stage:
        ct = d.execute("SELECT * FROM case_type WHERE id=?", (case_type_id,)).fetchone()
        split = bool(ct) and case_type_has_interview(ct)
        rows = [t for t in rows if (split and t["for_interview"]) == (stage == "interview")]
    return [t for t in rows if template_applies(t, iso3)] if by_country else rows


def _case_iso3(case_id):
    r = get_db().execute('SELECT co.iso3 FROM "case" c JOIN candidate ca ON ca.id=c.candidate_id'
                         " LEFT JOIN country co ON co.id=ca.citizenship_id WHERE c.id=?", (case_id,)).fetchone()
    return r["iso3"] if r else None


def _template_path(t) -> Path:
    return Path(dbm.data_dir()) / "templates" / t["filename"]


def _integrity_message(exc) -> str:
    msg = str(exc)
    if "UNIQUE" in msg and "employer.name" in msg:
        return "Вече има работодател с това име."
    if "UNIQUE" in msg and "position" in msg:
        return "Този работодател вече има такава длъжност."
    if "UNIQUE" in msg and "country" in msg:
        return "Вече има държава с това име или код."
    if "FOREIGN KEY" in msg:
        return "Записът се използва другаде и не може да бъде изтрит."
    return "Записът не е приет, защото противоречи на друг запис. Нищо не е записано. Проверете полетата и опитайте пак."


# ---------------------------------------------------------------- routes

def _register(app: Flask) -> None:  # noqa: C901  (one place for all routes keeps it easy to follow)
    import sqlite3

    def brand_logo(key: str) -> str | None:
        """A program's logo, found by its portal key: static/brand/<key>.svg (a path for url_for('static')).
        None when there is no such file: the letter mark from DOCAUTOMATE_APP_MARK is shown instead.
        A logo for a program is one file; no setting and no code names it."""
        if not re.fullmatch(r"[a-z0-9_-]+", key or ""):
            return None
        return f"brand/{key}.svg" if os.path.isfile(os.path.join(app.static_folder, "brand", f"{key}.svg")) else None

    @app.context_processor
    def _globals():
        pkey = portal.instance_key()
        return {
            "GENDER": dict(forms.GENDER),
            "now": datetime.now(),
            "VISA_TYPES": dbm.VISA_TYPES,
            "brand_logo": brand_logo,
            "app_brand": {
                "name": os.environ.get("DOCAUTOMATE_APP_NAME", "Docautomate").strip() or "Docautomate",
                "subtitle": os.environ.get("DOCAUTOMATE_APP_SUBTITLE", "Документи за чужденци").strip() or "Документи за чужденци",
                "mark": os.environ.get("DOCAUTOMATE_APP_MARK", "D").strip() or "D",
                "logo": brand_logo(pkey),
                "portal_key": pkey,
                "has_stafconsult": bool(portal.stafconsult_url()) or pkey == "stafconsult",
            },
        }

    @app.template_filter("chip")
    def _chip(value, kind=""):
        """style="..." for a coloured chip (Airtable-like select colours)."""
        from markupsafe import Markup
        bg = sched.chip_color(value, kind)
        return Markup(f'style="background:{bg};color:{sched.chip_ink(bg)}"') if bg else ""

    # the unit word after a count („1 ден“ / „2 дни“): {{ n }} {{ n|days_bg }} (R4-RECORDS-N1)
    app.add_template_filter(months_bg, "months_bg")
    app.add_template_filter(days_bg, "days_bg")
    app.add_template_filter(years_bg, "years_bg")

    @app.template_filter("bgdate")
    def _bgdate(v):
        from .grammar import fmt_date
        return fmt_date(v)

    # Flask's own error pages are in English: every error the user can meet gets a Bulgarian page
    ERRORS = {
        404: ("Няма такава страница", "Адресът е грешен или записът е изтрит. Върнете се назад или отворете таблото."),
        405: ("Тази страница не се отваря така", "Опитайте пак от бутона в програмата, не от адреса."),
        413: ("Файлът е твърде голям", "Наведнъж може да се качат файлове до 30 MB общо. Качете ги на части "
                                       "или намалете снимките."),
        500: ("Нещо се обърка", "Програмата срещна грешка и действието не е завършено. Опитайте пак; ако се "
                                "повтаря, кажете на супер юзъра какво натиснахте."),
    }

    def _error_page(exc):
        code = getattr(exc, "code", 500) or 500
        heading, text = ERRORS.get(code, ERRORS[500])
        return render_template("error.html", heading=heading, text=text), code

    for _code in ERRORS:
        app.register_error_handler(_code, _error_page)

    @app.errorhandler(sqlite3.IntegrityError)
    def _integrity(exc):
        flash(_integrity_message(exc), "error")
        return redirect(_same_site_back())

    def _same_site_back():
        """Back to the page the form was on: only the Referer's path and query on this address, never its
        host (a Referer of another site must not send the user there). Home when there is no usable path."""
        try:
            parts = urlsplit(request.referrer or "")
        except ValueError:
            return url_for("home")
        path = parts.path
        if not path.startswith("/") or path.startswith("//") or "\\" in path:
            return url_for("home")
        return path + (f"?{parts.query}" if parts.query else "")

    # ------------------------------------------------------------ home
    # ------------------------------------------------------------ candidates
    @app.get("/candidates")
    def candidates():
        """База Работници: table with search, filters (employer, country, visa type) and grouping."""
        d = get_db()
        q = request.args.get("q", "").strip()
        f_emp = request.args.get("employer", type=int)
        f_country = request.args.get("country", type=int)
        f_visa = request.args.get("visa", "").strip()
        group = request.args.get("group") == "employer"
        sql = ("SELECT ca.*, co.name AS citizenship, e.name AS employer, p.title AS position FROM candidate ca"
               " LEFT JOIN country co ON co.id=ca.citizenship_id LEFT JOIN employer e ON e.id=ca.employer_id"
               " LEFT JOIN position p ON p.id=ca.position_id")
        where, args = [], []
        if q:
            where.append("(ca.name_cyr LIKE ? OR ca.name_lat LIKE ? OR ca.passport_no LIKE ? OR ca.phone LIKE ?"
                         " OR CAST(ca.ref_no AS TEXT)=?)")
            args += [f"%{q}%"] * 4 + [q]
        if f_emp:
            where.append("ca.employer_id=?")
            args.append(f_emp)
        if f_country:
            where.append("ca.citizenship_id=?")
            args.append(f_country)
        if f_visa == "-":
            where.append("ca.visa_type=''")
        elif f_visa:
            where.append("ca.visa_type=?")
            args.append(f_visa)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY e.name IS NULL, e.name, ca.name_cyr" if group else " ORDER BY ca.updated_at DESC"
        rows = d.execute(sql + " LIMIT 1000", args).fetchall()
        groups = []
        if group:
            for r in rows:
                key = r["employer"] or "Без работодател"
                if not groups or groups[-1][0] != key:
                    groups.append((key, []))
                groups[-1][1].append(r)
        return render_template(
            "candidates.html", rows=rows, groups=groups, q=q, group=group,
            f_emp=f_emp, f_country=f_country, f_visa=f_visa,
            employers=d.execute("SELECT id, name FROM employer ORDER BY name").fetchall(),
            countries=d.execute("SELECT DISTINCT co.id, co.name FROM candidate ca JOIN country co"
                                " ON co.id=ca.citizenship_id ORDER BY co.name").fetchall())

    def _same_passports(passport_no, cid=None) -> list:
        """Every other worker with the same passport number (lookalike Cyrillic/Latin letters and spaces ignored,
        the same key sm_import matches on), oldest first."""
        from .sm_import import norm_passport
        key = norm_passport(passport_no)
        if not key:
            return []
        return [r for r in get_db().execute("SELECT id, ref_no, name_cyr, name_lat, passport_no, citizenship_id"
                                            " FROM candidate WHERE id<>? ORDER BY id", (cid or 0,))
                if norm_passport(r["passport_no"]) == key]

    def _passport_verdict(kind, dup, kept, errs) -> tuple[bool, str | None]:
        """What the worker form does with a passport_clash: (offer the „Друг човек“ box, warning to show after the
        save). One rule for the first check and the re-check under the lock (RECORDS-6, RECORDS-8)."""
        if dup is None:
            return False, None
        if kept:
            # a record that already shares its unchanged number (an old duplicate) can still be edited; the page
            # links the other record so a person can resolve it
            return False, (f"Внимание: работник № {dup['ref_no'] or ''} има същия номер на паспорт – вероятно е "
                           "същият човек, записан два пъти.")
        if "passport_no" in errs:
            return False, None
        name = f"№ {dup['ref_no'] or ''} {dup['name_cyr'] or dup['name_lat'] or ''}".rstrip()
        if kind == "same":
            errs["passport_no"] = (f"Номер на паспорт: вече има работник с този паспорт – {name}. Отворете него, "
                                   "вместо да създавате втори запис.")
            return False, None
        if request.form.get("passport_dup_ok"):
            # only other countries hold the number, and the person confirmed another person: saved, flagged
            return False, (f"Внимание: работник № {dup['ref_no'] or ''} от друга държава има същия номер на "
                           "паспорт. Записано след потвърждение, че е друг човек.")
        errs["passport_no"] = (f"Номер на паспорт: работник {name} от друга държава има същия номер. Ако е друг "
                               "човек, отметнете „Друг човек със същия номер“ до бутона и запишете отново.")
        return True, None

    @app.route("/candidates/new", methods=["GET", "POST"])
    @app.route("/candidates/<int:cid>", methods=["GET", "POST"])
    def candidate(cid=None):
        d = get_db()
        row = _one("SELECT * FROM candidate WHERE id=?", cid) if cid else None
        values = dict(row) if row else {"employer_id": request.args.get("employer_id", type=int)}
        errors, dup, dup_confirm = {}, None, False
        if request.method == "POST":
            write_lock = False
            try:
                if not row:
                    # check and insert of a new worker are one step: BEGIN IMMEDIATE takes the write lock before
                    # the duplicate check, so a second submit of the same worker (double click, two people) waits
                    # and then sees the first one (RECORDS-8). Released by the commit of _insert or the rollback.
                    if d.in_transaction:
                        d.commit()
                    d.execute("BEGIN IMMEDIATE")
                    write_lock = True
                data, errs = {}, {}
                try:
                    data = forms.parse_form(forms.CANDIDATE, request.form)
                except forms.FormError as exc:
                    errs.update(exc.errors)
                # dates that cannot be true (born in the future, passport expiring before issue) stop the save
                errs.update({k: v for k, v in forms.check_candidate(data).items() if k not in errs})
                # a new worker, or a passport number changed into one another worker has, is checked against every
                # holder of the number: refused if any is the same passport, the box offered if all are another
                # country's (passport_clash)
                from .sm_import import norm_passport
                kept = row is not None and norm_passport(row["passport_no"]) == norm_passport(data.get("passport_no"))
                kind, dup = passport_clash(_same_passports(data.get("passport_no"), cid), data.get("citizenship_id"))
                dup_confirm, dup_warning = _passport_verdict(kind, dup, kept, errs)
                data.update(_worker_links(request.form, errs, row))
                if write_lock and not d.in_transaction and not errs:
                    # _worker_links saved a new position, and its commit ended the lock: take it again and look
                    # once more, with the same rule – a worker with this passport may have been saved meanwhile
                    d.execute("BEGIN IMMEDIATE")
                    late_kind, late = passport_clash(_same_passports(data.get("passport_no"), cid),
                                                     data.get("citizenship_id"))
                    if late is not None and (dup is None or late["id"] != dup["id"] or late_kind != kind):
                        dup = late
                        dup_confirm, dup_warning = _passport_verdict(late_kind, late, kept, errs)
                if errs:
                    raise forms.FormError(errs)
                if row:
                    _update("candidate", cid, data)
                else:
                    cid = _insert("candidate", data)
                # a new worker's passport, chosen once at the bottom of the form: it becomes an attachment
                passports = [f for f in request.files.getlist("passport_files") if f and f.filename]
                if passports and not row:
                    _save_uploads("worker", cid, "passport", passports)
                airtable_sync.enqueue(cid)
                flash("Работникът е записан.", "ok")
                if dup_warning:
                    flash(dup_warning, "warn")
                for w in forms.candidate_warnings(data):
                    flash("Проверете: " + w, "warn")
                return redirect(url_for("candidate", cid=cid))
            except forms.FormError as exc:
                errors = exc.errors
                values = {**values, **request.form.to_dict()}
            finally:
                if write_lock and d.in_transaction:   # refused (or failed) before the insert: free the write lock
                    d.rollback()
        cases = d.execute(
            'SELECT c.*, e.name AS employer, ct.name AS ctype FROM "case" c JOIN employer e ON e.id=c.employer_id'
            " JOIN case_type ct ON ct.id=c.case_type_id WHERE c.candidate_id=? ORDER BY c.created_at DESC",
            (cid or 0,)).fetchall()
        return render_template("candidate.html", row=row, values=values, errors=errors, dup=dup,
                               dup_confirm=dup_confirm,
                               fields=forms.CANDIDATE, countries=_countries(), cases=cases,
                               ocr=mrz.ocr_available(), attach_groups=dbm.WORKER_ATTACHMENTS,
                               files=_attachments("worker", cid) if cid else {}, **_worker_choices(),
                               info=sched.addition_info(_info_row(cid)) if row else None,
                               statuses=sched.worker_statuses(), sched_text=sched.TEXT_FIELDS,
                               sched_dates=sched.DATE_FIELDS, sm_dates=dict(sched.date_fields()[len(sched.DATE_FIELDS):]),
                               history=d.execute("SELECT * FROM status_history WHERE candidate_id=?"
                                                 " AND deleted_at IS NULL ORDER BY id DESC", (cid or 0,)).fetchall(),
                               plan=worker_doc_plan(cid) if row else None,
                               iplan=worker_doc_plan(cid, stage="interview") if row else None, users=auth.active_users([row["assigned_user_id"]] if row else []),
                               gens=_worker_generations(cid) if row else ([], {}), pdf=render.converter_name(),
                               step=worker_step(cid) if row else None, run=_pop_run(cid))

    def _info_row(cid):
        """The worker row with `status_entered_at`, for addition_info (REP-3: grid, profile and dashboard agree)."""
        return get_db().execute("SELECT ca.*, " + sched.STATUS_ENTERED_SQL + " FROM candidate ca WHERE ca.id=?",
                                (cid,)).fetchone()

    # ------------------------------------------------------------ Справки (График)
    sort_fields = {k for k, _ in sched.DATE_FIELDS + sched.SM_DATE_FIELDS} | {"created_at"}

    def _schedule_rows(d):
        """Filtered, sorted, grouped rows for the grid and its exports."""
        f_emps = [int(x) for x in request.args.getlist("employer") if x.isdigit()]
        f_visa = request.args.get("visa", "").strip()
        f_status = request.args.get("status", "").strip()
        f_delay = request.args.get("delay", "").strip()
        f_assigned = request.args.get("assigned", "").strip()
        # like the client's Airtable view: grouped by status unless the user chose otherwise ("none" = flat)
        group = request.args.get("group", "status")
        sort = request.args.get("sort", "")
        desc = request.args.get("dir") == "desc"
        sql = ("SELECT ca.*, co.name AS citizenship, e.name AS employer, p.title AS position, "
               + sched.STATUS_ENTERED_SQL + ","   # REP-3: a return to „Нов“ counts as on the dashboard
               " coalesce(nullif(u.full_name, ''), u.username, 'Без отговорник') AS assigned FROM candidate ca"
               " LEFT JOIN country co ON co.id=ca.citizenship_id LEFT JOIN employer e ON e.id=ca.employer_id"
               " LEFT JOIN position p ON p.id=ca.position_id"
               " LEFT JOIN app_user u ON u.id=ca.assigned_user_id")
        where, args = [], []
        if f_assigned == "-":
            where.append("ca.assigned_user_id IS NULL")
        elif f_assigned.isdigit():
            where.append("ca.assigned_user_id=?")
            args.append(int(f_assigned))
        if f_emps:
            where.append(f"ca.employer_id IN ({','.join('?' * len(f_emps))})")
            args += f_emps
        if f_visa:
            where.append("ca.visa_type=?")
            args.append(f_visa)
        if f_status:
            where.append("ca.status=?")
            args.append(f_status)
        if where:
            sql += " WHERE " + " AND ".join(where)
        rows = [{"r": r, "info": sched.addition_info(r)} for r in d.execute(sql, args).fetchall()]
        if f_delay in ("red", "orange"):
            rows = [x for x in rows if x["info"]["delay"] == f_delay]
        if sort in sort_fields:
            # empty dates always go last, whichever direction
            filled = sorted((x for x in rows if x["r"][sort]), key=lambda x: x["r"][sort], reverse=desc)
            rows = filled + [x for x in rows if not x["r"][sort]]
        else:
            rows.sort(key=lambda x: x["r"]["ref_no"] or 0)
        group_keys = {"status": "status", "visa": "visa_type", "employer": "employer", "contact": "contact",
                      "assigned": "assigned"}
        groups = []
        if group in group_keys:
            col = group_keys[group]
            order = {s: i for i, s in enumerate(sched.worker_statuses())} if group == "status" else None
            def gkey(x):
                v = x["r"][col] or ""
                return (order.get(v, 99), v) if order else (v == "", v)
            for x in sorted(rows, key=gkey):
                label = x["r"][col] or "(празно)"
                if not groups or groups[-1][0] != label:
                    groups.append((label, []))
                groups[-1][1].append(x)
        return (rows, groups), (f_emps, f_visa, f_status, f_delay, f_assigned, group, sort, desc)

    def _worker_files(d):
        """Attachment chips for the grid: {worker_id: {category: [original_name]}}."""
        out = {}
        for a in d.execute("SELECT owner_id, category, original_name FROM attachment"
                           " WHERE owner_type='worker' AND case_id IS NULL ORDER BY uploaded_at, id"):
            out.setdefault(a["owner_id"], {}).setdefault(a["category"], []).append(a["original_name"])
        return out

    @app.get("/schedule")
    def schedule():
        """The Airtable-style working grid: the same columns as the client's base, editable."""
        d = get_db()
        (rows, groups), (f_emps, f_visa, f_status, f_delay, f_assigned, group, sort, desc) = _schedule_rows(d)
        return render_template(
            "schedule.html", rows=rows, groups=groups, group=group, sort=sort, desc=desc,
            f_emps=f_emps, f_visa=f_visa, f_status=f_status, f_delay=f_delay, f_assigned=f_assigned,
            users=auth.active_users({x["r"]["assigned_user_id"] for x in rows}),
            employers=d.execute("SELECT id, name FROM employer ORDER BY name").fetchall(),
            statuses=sched.worker_statuses(), main_statuses=sched.main_statuses(), date_fields=sched.date_fields(),
            chip_colors={"status": {v: sched.chip_color(v, "status") for v in sched.worker_statuses()},
                         "visa": {v: sched.chip_color(v, "visa") for v in dbm.VISA_TYPES}},
            attach_groups=dbm.WORKER_ATTACHMENTS, files=_worker_files(d),
            visa_types=dbm.VISA_TYPES, grid_cols=sched.grid_columns(), app_only=sched.APP_ONLY,
            sync_on=airtable_sync.enabled(), sync_conflicts=airtable_sync.pending_conflicts(d),
            last_sync=airtable_sync.last_sync(d))

    @app.post("/schedule/sync")
    @auth.super_required
    def schedule_sync_now():
        """Manual two-way sync: pull Airtable changes, then push every dirty local row."""
        if not airtable_sync.enabled():
            flash("Връзката с Airtable не е настроена на сървъра – четенето не е включено.", "error")
            return redirect(url_for("schedule", **request.args.to_dict()))
        d = get_db()
        stats = airtable_sync.pull(d, files=False)
        if stats.get("busy"):
            flash("Четенето от Airtable вече тече (автоматичното или друго ръчно). Опитайте отново след малко.",
                  "error")
            return redirect(url_for("schedule"))
        pushed = 0
        if airtable_sync.AIRTABLE_WRITES_ALLOWED:
            for (cid,) in d.execute("SELECT id FROM candidate").fetchall():
                pushed += airtable_sync.push_record(d, cid)
        sent = (f"изпратени записи: {pushed}" if airtable_sync.AIRTABLE_WRITES_ALLOWED
                else "към Airtable не се изпраща нищо (само четене)")
        flash(f"Четене от Airtable – нови стойности: {stats['applied']}, нови работници: {stats['created']},"
              f" разлики: {stats['conflicts']}, грешки: {stats['errors']}; {sent}.", "ok")
        return redirect(url_for("schedule"))

    @app.post("/schedule/sync/ack")
    @auth.super_required
    def schedule_sync_ack():
        airtable_sync.ack_conflicts(get_db())
        return redirect(url_for("schedule"))

    # ------------------------------------------------------------ Консултант (agency constants)
    AGENCY_KEYS = forms.AGENCY

    @app.route("/agency", methods=["GET", "POST"])
    def agency():
        """The consulting firm's constants: values that are always the same in the documents."""
        d = get_db()
        if request.method == "POST":
            for k, _, _ in AGENCY_KEYS:
                d.execute("INSERT INTO settings (key, value) VALUES (?,?)"
                          " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                          (k, request.form.get(k, "").strip()))
            d.commit()
            flash("Данните на консултанта са записани. Влизат в документите от следващото генериране.", "ok")
            return redirect(url_for("agency"))
        vals = {r["key"]: r["value"] for r in
                d.execute("SELECT key, value FROM settings WHERE key LIKE 'agency.%'")}
        return render_template("agency.html", keys=AGENCY_KEYS, vals=vals)

    # ------------------------------------------------------------ grid exports
    def _grid_cols():
        """The export columns: the grid's columns in the grid's order (schedule.GRID_COLUMNS), without the
        ones hidden on the page (?hide=…, sent by the export links)."""
        hidden = set(request.args.getlist("hide")) - {"name_cyr"}
        return [("ref_no", "№", "plain")] + [(k, label, kind) for k, label, kind, _ in sched.grid_columns()
                                              if k not in hidden]

    def _grid_value(x, key, kind, files):
        """(value, is_date) of one export cell, the same thing the grid shows."""
        r, i = x["r"], x["info"]
        if kind == "days":
            return ("" if i["days_in_status"] is None else i["days_in_status"]), False
        if kind == "delay":
            return {"red": "червено", "orange": "оранжево"}.get(i["delay"], ""), False
        if kind == "res":
            return ("" if i["residence_days"] is None else i["residence_days"]), False
        if kind == "att":
            return "\n".join(files.get(r["id"], {}).get(key[4:], [])), False
        v = r[key] if r[key] is not None else ""
        return v, kind in ("date", "plain_date")

    def _xl_write(ws, i, j, v, fmt):
        # text is always text: "=..." or "{=...}" typed into a field must never become a formula
        if isinstance(v, str):
            ws.write_string(i, j, v, fmt)
        else:
            ws.write(i, j, v, fmt)

    def _ordered_export_rows(rows, groups):
        """Preserve the exact on-screen sequence of people (grouped order, plus optional ?ids= from the grid)."""
        ordered = [x for _, items in groups for x in items] if groups else list(rows)
        raw_ids = request.args.get("ids", "").strip()
        if raw_ids:
            seen, req_ids = set(), []
            for part in raw_ids.split(","):
                if part.isdigit():
                    cid = int(part)
                    if cid not in seen:
                        seen.add(cid)
                        req_ids.append(cid)
            if req_ids:
                by_id = {x["r"]["id"]: x for x in ordered}
                picked = [by_id[cid] for cid in req_ids if cid in by_id]
                if picked:
                    return picked
        return ordered

    @app.get("/schedule.xlsx")
    def schedule_xlsx():
        """Excel export of the currently filtered grid (xlsxwriter)."""
        import xlsxwriter
        d = get_db()
        (rows, groups), _f = _schedule_rows(d)
        rows = _ordered_export_rows(rows, groups)
        cols = _grid_cols()
        files = _worker_files(d)
        out = io.BytesIO()
        wb = xlsxwriter.Workbook(out, {"default_date_format": "dd.mm.yyyy"})
        ws = wb.add_worksheet("Справки")
        head = wb.add_format({"bold": True, "bg_color": "#F0F1F5", "border": 1, "valign": "vcenter"})
        cell = wb.add_format({"border": 1, "valign": "top", "text_wrap": True})
        date_cell = wb.add_format({"border": 1, "valign": "top", "num_format": "dd.mm.yyyy"})
        for j, (_, label, _k) in enumerate(cols):
            ws.write(0, j, label, head)
            ws.set_column(j, j, 4 if label == "№" else 16)
        for i, x in enumerate(rows, 1):
            for j, (key, _, kind) in enumerate(cols):
                v, is_date = _grid_value(x, key, kind, files)
                if is_date and v:
                    # a real Excel date (sorts and filters as a date), shown dd.mm.yyyy
                    try:
                        ws.write_datetime(i, j, datetime.strptime(str(v)[:10], "%Y-%m-%d"), date_cell)
                    except ValueError:
                        _xl_write(ws, i, j, v, cell)
                    continue
                _xl_write(ws, i, j, v, cell)
        ws.freeze_panes(1, 2)
        wb.close()
        out.seek(0)
        return send_file(out, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                         as_attachment=True, download_name="spravki-grafik.xlsx")

    @app.get("/schedule.pdf")
    def schedule_pdf():
        """PDF export of the grid (reportlab, landscape)."""
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A3, landscape
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle
        from xml.sax.saxutils import escape as xml_escape
        font = "Helvetica"
        for cand_font in ("C:/Windows/Fonts/calibri.ttf", "C:/Windows/Fonts/arial.ttf",
                          "C:/Windows/Fonts/segoeui.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
            if Path(cand_font).exists():
                pdfmetrics.registerFont(TTFont("GridFont", cand_font))
                font = "GridFont"
                break
        d = get_db()
        (rows, groups), _f = _schedule_rows(d)
        rows = _ordered_export_rows(rows, groups)
        cols = _grid_cols()
        files = _worker_files(d)
        st = ParagraphStyle("cell", fontName=font, fontSize=7, leading=8.5)
        sty = ParagraphStyle("head", parent=st, fontSize=7.5, textColor=colors.HexColor("#333333"))
        data = [[Paragraph(c[1], sty) for c in cols]]
        for x in rows:
            line = []
            for key, _, kind in cols:
                v, is_date = _grid_value(x, key, kind, files)
                if is_date:
                    v = _iso_to_bg(v) if v else ""
                line.append(Paragraph(xml_escape(str(v)).replace("\n", "<br/>"), st))
            data.append(line)
        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=landscape(A3), leftMargin=8 * mm, rightMargin=8 * mm,
                                topMargin=8 * mm, bottomMargin=8 * mm, title="Справки (График)")
        # every column gets a share of the page; № is narrow (up to 32 columns fit an A3 landscape page)
        unit = doc.width / (len(cols) - 0.6)
        # splitInRow: a cell taller than a page (a long note) continues on the next page instead of a LayoutError
        t = Table(data, repeatRows=1, splitInRow=1, colWidths=[unit * 0.4] + [unit] * (len(cols) - 1))
        t.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#C9CDD8")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F0F1F5")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ]))
        doc.build([t])
        buf.seek(0)
        return send_file(buf, mimetype="application/pdf", as_attachment=True,
                         download_name="spravki-grafik.pdf")

    def status_changes(row, new_status) -> bool:
        """False if the status stays; True if it moves to an allowed status; ValueError otherwise."""
        # unchanged first: the worker-page form always posts the current status, which may be an old value
        # that is not in the list – the rest of the form must still save
        if new_status == row["status"]:
            return False
        if new_status not in sched.worker_statuses():
            raise ValueError("невалиден статус")
        return True

    def set_status(cid, new_status, by=None):
        """Manual status change: the only way a status moves. Writes the history row."""
        d = get_db()
        by = auth.username() if by is None else by
        row = _one("SELECT * FROM candidate WHERE id=?", cid)
        if not status_changes(row, new_status):
            return False
        d.execute("UPDATE candidate SET status=?, status_changed_at=datetime('now','localtime'),"
                  " updated_at=datetime('now','localtime') WHERE id=?", (new_status, cid))
        d.execute("INSERT INTO status_history (candidate_id, old_status, new_status, changed_by) VALUES (?,?,?,?)",
                  (cid, row["status"], new_status, by))
        auth.log("update", "candidate", cid, auth.record_label("candidate", row), "status", row["status"], new_status)
        if new_status == sched.APOSTILLE_STATUS:
            from .apostille import fill_date
            fill_date(d, cid, by)
        d.commit()
        return True

    # ------------------------------------------------------------ a returning worker: one season per case
    # Client, 16.12.2026: a worker who worked a season (contract ended) comes back the next year and gets a new
    # case. The worker's status, the График fields and the files of a season live on the worker, so before this a
    # new case overwrote the old season and staff deleted its files by hand. Now the old season is closed into a
    # case first: it keeps the status, Входящ номер, the dates and the files; the worker starts clean. Only the
    # passport + criminal record files and Контакт go on to the new season.
    SEASON_KEEP_CATEGORIES = ("passport",)        # „Паспорт и свидетелство за съдимост“
    CLOSED_STATUS = "Приключил договор"

    def _season_summary(cid):
        """What the worker's current season holds, for the „close the previous season“ box on a new case."""
        d = get_db()
        w = d.execute("SELECT * FROM candidate WHERE id=?", (cid or 0,)).fetchone()
        if w is None:
            return None
        marks = ",".join("?" * len(SEASON_KEEP_CATEGORIES))
        files = d.execute("SELECT count(*) FROM attachment WHERE owner_type='worker' AND owner_id=? AND case_id IS NULL"
                          f" AND category NOT IN ({marks})", (cid, *SEASON_KEEP_CATEGORIES)).fetchone()[0]
        dates = sum(1 for k, _ in sched.date_fields() if w[k])
        status = w["status"] or ""
        return {"status": status, "in_no": (w["in_no"] or "").strip(), "dates": dates, "files": files,
                "has": status not in ("", "Нов") or bool((w["in_no"] or "").strip()) or dates > 0 or files > 0}

    def _close_season(cid, fallback_employer_id, fallback_case_type_id):
        """Close the worker's current season into a case (the latest open one, or a new one when the season never
        had a case, e.g. it came from Airtable). No commit: the caller saves the new case in the same transaction.
        Every change is written to the history under the person who saves, so the Airtable read keeps them."""
        d = get_db()
        w = d.execute("SELECT * FROM candidate WHERE id=?", (cid,)).fetchone()
        old = d.execute('SELECT * FROM "case" WHERE candidate_id=? AND season_closed_at IS NULL'
                        " ORDER BY created_at DESC, id DESC LIMIT 1", (cid,)).fetchone()
        if old is None:
            visa = w["visa_type"] or ""
            ct = d.execute("SELECT id FROM case_type WHERE (?='Удължаване' AND is_extension=1)"
                           " OR (?<>'Удължаване' AND is_extension=0 AND residence_period=?)"
                           " ORDER BY sort_order LIMIT 1", (visa,) * 3).fetchone() if visa else None
            employer_id = w["employer_id"] or fallback_employer_id
            vals = {**CASE_DEFAULTS, **case_pipeline.case_defaults(visa),
                    "candidate_id": cid, "employer_id": employer_id,
                    "position_id": w["position_id"] if w["employer_id"] == employer_id else None,
                    "case_type_id": ct["id"] if ct else fallback_case_type_id,
                    "notes": "Предишен сезон – записан автоматично, когато е отворен нов случай за работника.",
                    # the season began with its filing; without one, when the worker came into the program
                    "created_at": w["filed_date"] or w["created_at"]}
            cur = d.execute(f'INSERT INTO "case" ({", ".join(vals)}) VALUES ({", ".join("?" * len(vals))})',
                            list(vals.values()))
            old = d.execute('SELECT * FROM "case" WHERE id=?', (cur.lastrowid,)).fetchone()
            auth.log("create", "case", old["id"], auth.record_label("case", old))
        status = w["status"] or ""
        season = {"status": status if status in sched.EXTRA_STATUSES else CLOSED_STATUS, "last_status": status,
                  "visa_type": w["visa_type"] or "", "in_no": w["in_no"] or "", "contact": w["contact"] or "",
                  "dates": {k: w[k] for k, _ in sched.date_fields() if w[k]}}
        closed_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        d.execute('UPDATE "case" SET season=?, season_closed_at=? WHERE id=?',
                  (json.dumps(season, ensure_ascii=False), closed_at, old["id"]))
        auth.log("update", "case", old["id"], auth.record_label("case", old), "season_closed_at", "", closed_at)
        marks = ",".join("?" * len(SEASON_KEEP_CATEGORIES))
        for a in d.execute("SELECT * FROM attachment WHERE owner_type='worker' AND owner_id=? AND case_id IS NULL"
                           f" AND category NOT IN ({marks})", (cid, *SEASON_KEEP_CATEGORIES)).fetchall():
            d.execute("UPDATE attachment SET case_id=? WHERE id=?", (old["id"], a["id"]))
            auth.log("update", "attachment", a["id"], _owner_label("worker", cid),
                     attach_categories["worker"].get(a["category"], a["category"]), a["original_name"],
                     f"{a['original_name']} → случай №{old['id']}")
        clear = {"in_no": "", **{k: None for k, _ in sched.date_fields()}}
        d.execute(f"UPDATE candidate SET {', '.join(f'{k}=?' for k in clear)}, updated_at=datetime('now','localtime')"
                  " WHERE id=?", [*clear.values(), cid])
        auth.log_changes("candidate", cid, w, clear)
        return old["id"]

    THUMB_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".pdf"}

    @app.get("/schedule/<int:cid>/card")
    def schedule_card(cid):
        """The record card of the grid (⤢): main data and the worker's files, passport photos first."""
        d = get_db()
        r = _one("SELECT ca.*, co.name AS citizenship, e.name AS employer, p.title AS position FROM candidate ca"
                 " LEFT JOIN country co ON co.id=ca.citizenship_id LEFT JOIN employer e ON e.id=ca.employer_id"
                 " LEFT JOIN position p ON p.id=ca.position_id WHERE ca.id=?", cid)
        files = {}
        for a in d.execute("SELECT id, category, original_name FROM attachment WHERE owner_type='worker'"
                           " AND owner_id=? AND case_id IS NULL ORDER BY uploaded_at, id", (cid,)):
            files.setdefault(a["category"], []).append(
                {"id": a["id"], "original_name": a["original_name"],
                 "thumb": Path(a["original_name"]).suffix.lower() in THUMB_EXT})
        return render_template("_card.html", r=r, files=files, categories=dbm.WORKER_ATTACHMENTS)

    @app.post("/schedule/<int:cid>")
    def schedule_update(cid):
        """Save one or more График fields (inline table edit sends JSON; the profile sends a form).
        Dates and the incoming number never change the status (задание 03)."""
        _one("SELECT id FROM candidate WHERE id=?", cid)
        data = request.get_json(silent=True) or request.form.to_dict()
        values, errors = {}, {}
        date_labels = dict(sched.date_fields())     # SM also accepts „Дата апостил“
        if "assigned_user_id" in data:
            current_assigned = get_db().execute("SELECT assigned_user_id FROM candidate WHERE id=?",
                                                (cid,)).fetchone()[0]
            raw = str(data["assigned_user_id"] or "").strip()
            if raw == "":
                values["assigned_user_id"] = None
            elif raw.isdigit() and (any(u["id"] == int(raw) for u in auth.active_users())
                                    or int(raw) == current_assigned):   # unchanged: may be inactive by now
                values["assigned_user_id"] = int(raw)
            else:
                errors["assigned_user_id"] = "Отговорник: изберете активен потребител"
        for k, v in data.items():
            if k in EDITABLE_TEXT:
                values[k] = str(v).strip()
            elif k == "visa_type":
                if str(v).strip() in ("",) + dbm.VISA_TYPES:
                    values["visa_type"] = str(v).strip()
                else:
                    errors["visa_type"] = "Тип виза: невалиден избор"
            elif k in date_labels:
                try:
                    values[k] = parse_date(str(v).strip())
                except ValueError as exc:
                    errors[k] = f"{date_labels[k]}: {exc}"
        new_status = str(data["status"]).strip() if "status" in data else None
        if new_status is not None and not errors:
            try:
                status_changes(_one("SELECT * FROM candidate WHERE id=?", cid), new_status)
            except ValueError as exc:
                errors["status"] = f"Статус: {exc}"
        # the fields first, the status last: what the status change fills in (e.g. today's „Дата апостил“)
        # is not wiped by an empty input of the same form, and a date typed in the form is kept
        if values and not errors:
            _update("candidate", cid, values)
        if new_status is not None and not errors:
            set_status(cid, new_status)
        if not errors:
            airtable_sync.enqueue(cid)
        row = _info_row(cid)
        info = sched.addition_info(row)
        if request.is_json:
            reported = ((set(values) | (set(data) & (EDITABLE_TEXT | set(date_labels) | {"status", "visa_type"})))
                        - {"assigned_user_id"})
            return jsonify(ok=not errors, errors=errors, status=row["status"], delay=info["delay"],
                           assigned_user_id=row["assigned_user_id"],
                           days_in_status=info["days_in_status"], days_word=days_bg(info["days_in_status"]),
                           residence_days=info["residence_days"],
                           residence_band=info["residence_band"],
                           values={k: (_iso_to_bg(row[k]) if k in date_labels else row[k]) for k in reported}), \
                (200 if not errors else 422)
        for e in errors.values():
            flash(e, "error")
        if not errors:
            flash("Данните от графика са записани.", "ok")
        return redirect(url_for("candidate", cid=cid) + "#schedule")

    # ------------------------------------------------------------ documents from the worker profile
    def _case_type_for_visa(visa_type):
        d = get_db()
        if visa_type == "Удължаване":
            return d.execute("SELECT * FROM case_type WHERE is_extension=1 ORDER BY sort_order LIMIT 1").fetchone()
        return d.execute("SELECT * FROM case_type WHERE is_extension=0 AND residence_period=? ORDER BY sort_order"
                         " LIMIT 1", (visa_type,)).fetchone()

    def worker_doc_plan(cid, stage="main"):
        """What „Генерирай документи“ would do now: the case type from „Тип виза“, the existing case (if any),
        and each template of the set with its missing fields (задание 04, стъпки 01-03)."""
        d = get_db()
        w = _one("SELECT ca.*, co.iso3 FROM candidate ca LEFT JOIN country co ON co.id=ca.citizenship_id"
                 " WHERE ca.id=?", cid)
        plan = {"error": "", "case_type": None, "case_id": None, "templates": [],
                "stale_workplace": _stale_workplace(w["workplace_address"], w["employer_id"])}
        if not w["visa_type"]:
            plan["error"] = "Изберете „Тип виза“ в профила. Той определя кои бланки се генерират."
            return plan
        ct = _case_type_for_visa(w["visa_type"])
        if not ct:
            plan["error"] = (f"За тип виза „{w['visa_type']}“ няма вид случай. В „Видове случаи“ добавете вид със "
                             f"„Срок на пребиваване“ точно „{w['visa_type']}“ и отметнете бланките му в „Бланки“.")
            return plan
        plan["case_type"] = ct
        case = d.execute('SELECT id FROM "case" WHERE candidate_id=? AND case_type_id=? ORDER BY id DESC LIMIT 1',
                         (cid, ct["id"])).fetchone()
        if case:
            plan["case_id"] = case["id"]
        if not w["employer_id"]:
            plan["error"] = "Изберете работодател в профила."
            return plan
        # the profile is the source of truth for employer and position; the case keeps the contract terms
        case_row = d.execute('SELECT * FROM "case" WHERE id=?', (case["id"],)).fetchone() if case else None
        ctx = _worker_context(d, w, ct, dict(case_row) if case_row else None)
        for t in _templates_for_case_type(ct["id"], w["iso3"], stage=stage):
            used = set(filter(None, t["placeholders"].split(",")))
            miss = missing_fields(ctx, used)
            plan["templates"].append({"t": t, "missing": [(k, PLACEHOLDERS[k][0]) for k in miss],
                                      "no_text": text_missing(used, miss)})
        plan["has_interview"] = case_type_has_interview(ct)
        plan["salary"] = (str(ctx["case"]["salary"]), str(ctx["case"]["currency"] or ""),
                          str(ctx["case"]["salary_source"] or ""))
        plan["position_title"] = str(ctx["position"]["title"] or "")
        plan["position_nkpd"] = str(ctx["position"]["nkpd"] or "")
        return plan

    def _worker_context(d, w, ct, case):
        """Preview context from the worker profile (employer, position) and the case terms; when the worker
        has no case yet, the defaults a new case would get. Writes nothing."""
        from .context import agency_settings, assemble, housing_workers
        emp = d.execute("SELECT * FROM employer WHERE id=?", (w["employer_id"],)).fetchone()
        pos = d.execute("SELECT * FROM position WHERE id=?", (w["position_id"],)).fetchone() if w["position_id"] else None

        def country(i):
            return d.execute("SELECT * FROM country WHERE id=?", (i,)).fetchone() if i else None
        case = case or case_pipeline.case_defaults(w["visa_type"])
        ctx = assemble(dict(w), dict(emp), dict(pos) if pos else {}, case, dict(ct),
                       country(w["citizenship_id"]), country(w["birth_country_id"]), agency=agency_settings(d))
        ctx["housing_workers"] = housing_workers(d, w)
        return ctx

    def _case_for_worker(cid, plan):
        """The worker's case of the plan's case type, following the profile's employer and position (a change
        is written to the history); a new case when there is none."""
        d = get_db()
        w = d.execute("SELECT * FROM candidate WHERE id=?", (cid,)).fetchone()
        case_id = plan["case_id"]
        if case_id:
            # the case follows the worker's employer and position; a change is written to the history,
            # like any other edit (the page tells the user that this button does it)
            old = d.execute('SELECT * FROM "case" WHERE id=?', (case_id,)).fetchone()
            label = auth.record_label("case", old)
            for col in ("employer_id", "position_id"):
                if old[col] != w[col]:
                    auth.log("update", "case", case_id, label, col, "" if old[col] is None else str(old[col]),
                             "" if w[col] is None else str(w[col]))
            d.execute('UPDATE "case" SET employer_id=?, position_id=?, updated_at=datetime(\'now\',\'localtime\')'
                      " WHERE id=?", (w["employer_id"], w["position_id"], case_id))
            d.commit()
            return case_id
        return _insert("case", {**case_pipeline.case_defaults(w["visa_type"]), "candidate_id": cid, "employer_id": w["employer_id"],
                                "position_id": w["position_id"], "case_type_id": plan["case_type"]["id"]})

    def _generate_for_worker(cid):
        """Pick the set by visa type, create or update the worker's case, fill the set.
        Returns (ok, message) for a flash; ok is False when nothing usable was generated."""
        plan = worker_doc_plan(cid)
        if plan["error"]:
            return False, plan["error"]
        case_id = _case_for_worker(cid, plan)
        gen_id, errors, skipped = generate_case(case_id)
        missing = sum(1 for t in plan["templates"] if t["missing"] and not t["no_text"])
        if gen_id is None:
            return False, errors[0] if errors else "Нищо не е генерирано."
        if errors:
            return False, f"Част от документите не са готови ({len(errors)}): " + _issues(errors)
        msg = (f"Документите са генерирани ({len(plan['templates']) - len(skipped)}). "
               "Свалете ги в „Документи за Миграция“.")
        if missing:
            msg += f" В {missing} от тях има празни полета (излизат като „……“)."
        if skipped:
            msg += (" Не са генерирани, защото няма текст: " + ", ".join(skipped) +
                    ". Текстът се пише при длъжността (бутон „Текст на обосновката и ДХ“).")
        return True, msg

    def _generate_interview_for_worker(cid):
        """„Генерирай документи интервю за виза“ (client, 29.11.2026): fill the templates marked for the visa
        interview and attach the files to the worker's „Интервю виза“ group, so they show in that column of
        the График. The set also stays in the generation history like any other. Returns (ok, message)."""
        d = get_db()
        plan = worker_doc_plan(cid, stage="interview")
        if plan["error"]:
            return False, plan["error"]
        if not plan["has_interview"]:
            return False, f"Тип виза „{plan['case_type']['name']}“ няма интервю за виза."
        if not plan["templates"]:
            return False, ("За този работник няма бланки за интервю за виза (меню Бланки, колона „За интервю“;"
                           " Invitation Letter е само за Индия и Непал).")
        case_id = _case_for_worker(cid, plan)
        gen_id, errors, _skipped = generate_case(case_id, stage="interview")
        if gen_id is None:
            return False, errors[0] if errors else "Нищо не е генерирано."
        g = d.execute("SELECT folder FROM generation WHERE id=?", (gen_id,)).fetchone()
        folder = Path(dbm.data_dir()) / "generated" / g["folder"]
        target_dir = Path(dbm.data_dir()) / "attachments"
        target_dir.mkdir(parents=True, exist_ok=True)
        attached, copied = [], []
        try:
            for n, f in enumerate(d.execute("SELECT * FROM generated_file WHERE generation_id=? ORDER BY id",
                                            (gen_id,)).fetchall(), 1):
                name = f["pdf_name"] or f["docx_name"]          # the PDF to print; Word when there is no PDF
                if not name:
                    continue
                src = folder / name
                stored = f"worker-{cid}-gen-{gen_id}-{n}{src.suffix.lower()}"
                shutil.copy2(src, target_dir / stored)
                copied.append(target_dir / stored)
                aid = d.execute("INSERT INTO attachment (owner_type, owner_id, category, stored_name, original_name)"
                                " VALUES ('worker', ?, 'visa_interview', ?, ?)", (cid, stored, src.name)).lastrowid
                auth.log("create", "attachment", aid, _owner_label("worker", cid), "Документи интервю виза", "",
                         src.name)
                attached.append(src.name)
            d.commit()
        except BaseException:
            # the attachment rows are rolled back: the copies made so far must not stay behind untracked
            try:
                if d.in_transaction:
                    d.rollback()
            except Exception:  # noqa: BLE001 - the original error is the one to report
                pass
            for p in copied:
                p.unlink(missing_ok=True)
            raise
        if not attached:
            return False, "Нищо не е генерирано: " + _issues(errors)
        msg = f"Документите за интервю за виза са генерирани и прикачени в „Интервю виза“ ({len(attached)})."
        if errors:
            msg += " Проблеми: " + _issues(errors)
        return not errors, msg

    @app.post("/candidates/<int:cid>/generate")
    def worker_generate(cid):
        """„Генерирай документи“ from the worker profile."""
        _one("SELECT id FROM candidate WHERE id=?", cid)
        ok, msg = _generate_for_worker(cid)
        flash(msg, "ok" if ok else "error")
        return redirect(url_for("candidate", cid=cid) + "#documents")

    @app.post("/candidates/<int:cid>/interview-docs")
    def worker_interview_docs(cid):
        """„Генерирай документи интервю за виза“ from the profile or from the График cell."""
        _one("SELECT id FROM candidate WHERE id=?", cid)
        ok, msg = _generate_interview_for_worker(cid)
        flash(msg, "ok" if ok else "error")
        nxt = request.form.get("next", "")
        if nxt.startswith("/schedule") and "//" not in nxt:     # back to the same view of the График
            return redirect(nxt)
        return redirect(url_for("candidate", cid=cid) + "#attachments")

    # ------------------------------------------------------------ pipeline: „Следваща стъпка“
    def _pop_run(cid):
        r = session.get("pipeline_run")
        if r and cid and r.get("cid") == cid:
            session.pop("pipeline_run")
            return r
        return None

    def worker_step(cid):
        d = get_db()
        w = _one("SELECT ca.*, co.iso3, " + sched.STATUS_ENTERED_SQL + " FROM candidate ca"
                 " LEFT JOIN country co ON co.id=ca.citizenship_id WHERE ca.id=?", cid)
        pos = d.execute("SELECT * FROM position WHERE id=?", (w["position_id"],)).fetchone() if w["position_id"] else None
        cats = {r["category"] for r in d.execute("SELECT DISTINCT category FROM attachment WHERE owner_type='worker'"
                                                 " AND owner_id=? AND case_id IS NULL", (cid,))}
        # REP-1: the same per-worker path family as the dashboard's „Без движение“ list
        family = pipeline.family_for(w["status"], w["visa_type"])
        nxt = pipeline.next_status(w["status"], w["visa_type"], family)
        step = pipeline.plan_step(dict(w), attachments=cats, position=dict(pos) if pos else None,
                                  doc_plan=worker_doc_plan(cid) if nxt == "Готови документи" else None,
                                  iso3=w["iso3"] or "", family=family)
        pos_url = url_for("position", pid=w["position_id"]) + "#ai-panel" if w["position_id"] else "#cand-form"
        for c in step.checks:
            if c.link == "position-ai":
                c.link = pos_url
        return step, pipeline.deadlines(dict(w), family=family)

    @app.post("/candidates/<int:cid>/next-step")
    def worker_next_step(cid):
        """Move the worker to the next status of the visa type's path, after the checks (задание 03:
        the status still changes only on this manual click). Generates the documents where the step says so."""
        back = url_for("candidate", cid=cid) + "#pipeline"
        step, _ = worker_step(cid)
        expected = request.form.get("expected", "")
        if expected and expected != step.next:
            flash("Статусът е сменен междувременно. Прегледайте стъпката отново.", "error")
            return redirect(back)
        if not step.next:
            flash(step.note or "Няма следваща стъпка.", "error")
            return redirect(back)
        if step.blocked:
            missing = [c.label for c in step.checks if not c.ok and c.hard]
            flash(f"Към „{step.next}“ още не може да се премине: " + "; ".join(missing), "error")
            return redirect(back)
        if step.generate:
            ok, msg = _generate_for_worker(cid)
            if not ok:
                flash(f"Статусът остава „{step.current}“, защото документите не се генерираха: {msg}", "error")
                return redirect(back)
            flash(msg, "ok")
        set_status(cid, step.next)
        text = f"Статус: „{step.current}“ → „{step.next}“."
        short = [c.label for c in step.warnings if not c.blank]
        if short:
            text += " Препоръчително: " + "; ".join(short) + "."
        flash(text, "ok")
        return redirect(back)

    def _ai_texts_for(cid, w):
        """Before „Готови документи“: write the missing justification and job description with AI.
        Fills only empty fields of the position and saves them. Returns lines for the run summary."""
        if not w["position_id"]:
            return []
        d = get_db()
        pos = dict(d.execute("SELECT * FROM position WHERE id=?", (w["position_id"],)).fetchone())
        kinds = []
        if w["visa_type"] == "Удължаване":
            if not (pos.get("obosnovka_ext") or pos.get("obosnovka") or "").strip():
                kinds.append("obosnovka_ext")
        elif w["visa_type"] != "3 месеца" and not (pos.get("obosnovka") or "").strip():
            kinds.append("obosnovka")
        if not (pos.get("dh_duties") or "").strip():
            kinds.append("dh")
        if not kinds:
            return []
        if not ai_text.ai_available():
            return ["AI не е включен на сървъра, затова обосновката и ДХ не са написани автоматично. Напишете ги в длъжността."]
        emp = dict(d.execute("SELECT * FROM employer WHERE id=?", (w["employer_id"],)).fetchone() or {})
        out, names = [], {"obosnovka": "Обосновката", "obosnovka_ext": "Обосновката за удължаване",
                          "dh": "Длъжностната характеристика"}
        for kind in kinds:
            dr = ai_text.draft(kind, pos, emp)
            if dr.source != "ai":  # never save the fallback sentences with their [placeholders]
                out.append(f"{names[kind]} не е написана: " + " ".join(dr.warnings[-1:]))
                continue
            fields = {k: v for k, v in dr.fields.items() if not (pos.get(k) or "").strip()}
            if fields:
                _update("position", pos["id"], fields)
                pos.update(fields)
                out.append(f"{names[kind]} е написана с AI и записана в длъжността. Прегледайте я.")
        return out

    def run_pipeline(cid):
        """„Пусни процеса“: walk the worker along the path of the visa type as far as the data allows.
        Each move is the same manual status change as the step button (checks, documents, history)."""
        done, notes, stop = [], [], None
        for _ in range(len(sched.STATUSES) + 1):
            step, _ = worker_step(cid)
            if not step.next:
                stop = {"kind": "end", "text": step.note or "Няма следваща стъпка.", "items": []}
                break
            if step.next == "Готови документи":
                w = _one("SELECT * FROM candidate WHERE id=?", cid)
                ai_lines = _ai_texts_for(cid, w)
                notes += ai_lines
                if ai_lines:
                    step, _ = worker_step(cid)
            blockers = step.run_blockers
            if blockers:
                stop = {"kind": "blocked", "text": f"Спря преди „{step.next}“. Попълнете:",
                        "items": [[c.label, c.link] for c in blockers]}
                break
            if step.manual:
                stop = {"kind": "manual", "text": step.manual, "items": []}
                break
            if step.generate:
                ok, msg = _generate_for_worker(cid)
                if not ok:
                    stop = {"kind": "error", "text": f"Спря на „{step.current}“: документите не се генерираха. {msg}",
                            "items": [["Документи за Миграция", "#documents"]]}
                    break
                notes.append(f"При „{step.next}“: {msg}")
            set_status(cid, step.next)
            done.append([step.current, step.next])
        return {"done": done, "notes": notes, "stop": stop}

    @app.post("/candidates/<int:cid>/run")
    def worker_run(cid):
        """„Пусни процеса“ from the profile or the workers list."""
        _one("SELECT id FROM candidate WHERE id=?", cid)
        session["pipeline_run"] = {"cid": cid, **run_pipeline(cid)}
        return redirect(url_for("candidate", cid=cid) + "#pipeline")

    def _worker_generations(cid):
        d = get_db()
        gens = d.execute('SELECT g.*, ct.name AS ctype FROM generation g JOIN "case" c ON c.id=g.case_id'
                         " JOIN case_type ct ON ct.id=c.case_type_id WHERE c.candidate_id=?"
                         " ORDER BY g.created_at DESC, g.id DESC LIMIT 20", (cid,)).fetchall()
        files = {g["id"]: d.execute("SELECT * FROM generated_file WHERE generation_id=? ORDER BY id",
                                    (g["id"],)).fetchall() for g in gens}
        return gens, files

    def _worker_choices():
        d = get_db()
        return {
            "employers": d.execute("SELECT id, name FROM employer ORDER BY name").fetchall(),
            "positions": d.execute("SELECT id, employer_id, title, nkpd, occupation_class FROM position ORDER BY title").fetchall(),
            "addresses": d.execute("SELECT id, employer_id, address FROM employer_address"
                                   " ORDER BY employer_id, sort_order, id").fetchall(),
        }

    def _worker_links(form, errs, row=None) -> dict:
        """Employer (required, must exist), position (employer's list or typed new), work address.
        The worker's saved address stays valid when sent back unchanged, even if the employer has since
        removed it (the page shows it marked); only a newly chosen address must be in the employer's list."""
        d = get_db()
        out = {"employer_id": None, "position_id": None, "workplace_address": ""}
        raw = form.get("employer_id", "").strip()
        emp = d.execute("SELECT id FROM employer WHERE id=?", (int(raw),)).fetchone() if raw.isdigit() else None
        if not emp:
            errs["employer_id"] = "Работодател: изберете работодател от списъка"
            return out
        eid = out["employer_id"] = emp["id"]
        new_title = re.sub(r"\s+", " ", form.get("position_new", "")).strip()
        pos_nkpd = re.sub(r"\s+", "", form.get("position_nkpd", ""))
        pos_class = form.get("position_class", "").strip()
        new_nkpd = re.sub(r"\s+", "", form.get("position_new_nkpd", "")) or pos_nkpd
        new_salary = form.get("position_new_salary", "").strip()
        praw = form.get("position_id", "").strip()

        def nkpd_ok(key, value, stored=None):
            # battery D6-09: an НКПД code typed here is written into the position, so it is the 8 digits the
            # position form requires; a value already stored (shown again unchanged) never blocks the worker
            if value and value != (stored or "").strip():
                bad = forms.check_position({"nkpd": value})
                if bad:
                    errs[key] = bad["nkpd"]

        if new_title:
            # SQLite lower() knows only Latin letters, so compare in Python (Готвач = готвач)
            p = next((r for r in d.execute("SELECT id, title, nkpd, occupation_class, salary FROM position WHERE employer_id=?", (eid,))
                      if r["title"].casefold() == new_title.casefold()), None)
            if not p or not (p["nkpd"] or "").strip():
                nkpd_ok("position_new_nkpd", new_nkpd)
            if p:
                out["position_id"] = p["id"]
                if not errs:
                    fill = {}
                    if new_nkpd and not (p["nkpd"] or "").strip():
                        fill["nkpd"] = new_nkpd
                    if pos_class and not (p["occupation_class"] or "").strip():
                        fill["occupation_class"] = pos_class
                    if new_salary and not (p["salary"] or "").strip():
                        fill["salary"] = new_salary
                    if fill:
                        _update("position", p["id"], fill)
            elif not errs:  # create the new position only when the whole form is valid
                out["position_id"] = _insert(
                    "position",
                    {"employer_id": eid, "title": new_title, "nkpd": new_nkpd,
                     "occupation_class": pos_class, "salary": new_salary},
                )
        elif praw.isdigit():
            p = d.execute("SELECT id, employer_id, nkpd, occupation_class FROM position WHERE id=?", (int(praw),)).fetchone()
            if not p or p["employer_id"] != eid:
                errs["position_id"] = "Длъжност: не е на избрания работодател"
            else:
                out["position_id"] = p["id"]
                nkpd_ok("position_nkpd", pos_nkpd, p["nkpd"])
                if not errs:
                    fill = {}
                    if pos_nkpd and pos_nkpd != (p["nkpd"] or "").strip():
                        fill["nkpd"] = pos_nkpd
                    if pos_class and pos_class != (p["occupation_class"] or "").strip():
                        fill["occupation_class"] = pos_class
                    if fill:
                        _update("position", p["id"], fill)
        else:
            # nothing chosen: when the employer has exactly one position, that is the worker's position
            only = d.execute("SELECT id, nkpd, occupation_class FROM position WHERE employer_id=?", (eid,)).fetchall()
            if len(only) == 1:
                p = only[0]
                out["position_id"] = p["id"]
                nkpd_ok("position_nkpd", pos_nkpd, p["nkpd"])
                if not errs:
                    fill = {}
                    if pos_nkpd and pos_nkpd != (p["nkpd"] or "").strip():
                        fill["nkpd"] = pos_nkpd
                    if pos_class and pos_class != (p["occupation_class"] or "").strip():
                        fill["occupation_class"] = pos_class
                    if fill:
                        _update("position", p["id"], fill)
        addr = form.get("workplace_address", "").strip()
        if addr:
            unchanged = row is not None and addr == (row["workplace_address"] or "").strip()                 and row["employer_id"] == eid
            if not unchanged and not d.execute("SELECT 1 FROM employer_address WHERE employer_id=? AND address=?",
                                               (eid, addr)).fetchone():
                errs["workplace_address"] = "Адрес на месторабота: не е от адресите на избрания работодател"
            out["workplace_address"] = addr
        return out

    @app.post("/mrz")
    def mrz_read():
        """Return MRZ data as JSON for the candidate form: from pasted lines, from a worker's stored passport
        file (attachment_id) or from a file chosen on the new-worker form."""
        text = request.form.get("mrz_text", "").strip()
        aid = request.form.get("attachment_id", type=int)
        try:
            if text:
                res = mrz.parse_mrz(text)
            elif aid:
                a = _one("SELECT * FROM attachment WHERE id=? AND owner_type='worker'", aid)
                res = mrz.read_mrz_from_file(Path(dbm.data_dir()) / "attachments" / a["stored_name"])
            else:
                upload = request.files.get("scan")
                if not upload or not upload.filename:
                    return jsonify(error="Изберете скан на паспорта или поставете двата реда с <<<."), 400
                suffix = re.sub(r"[^a-z0-9.]", "", Path(upload.filename).suffix.lower())[:10] or ".jpg"
                # a passport scan: removed even when Windows still holds the file for a moment
                with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                    p = Path(tmp) / f"scan{suffix}"
                    upload.save(p)
                    res = mrz.read_mrz_from_file(p)
        except HTTPException:
            raise                     # an unknown attachment stays a 404
        except mrz.MrzError as exc:   # OCR missing, unreadable or oversized picture: text written for staff
            return jsonify(error=str(exc)), 422
        except Exception:  # noqa: BLE001 - details go to the log, never to the browser (server paths)
            app.logger.exception("MRZ read failed")
            return jsonify(error="Паспортът не може да се прочете от този файл. Въведете данните ръчно."), 422
        country = dbm.find_country(get_db(), res.nationality)
        issuer = dbm.find_country(get_db(), res.issuing_country)
        return jsonify(
            valid=res.valid, warnings=res.warnings, raw=res.raw,
            fields={
                "name_lat": res.name_lat,
                "passport_no": res.passport_no,
                "gender": res.gender,
                "birth_date": _iso_to_bg(res.birth_date),
                "passport_expiry": _iso_to_bg(res.expiry_date),
                "citizenship_id": country["id"] if country else "",
                "passport_issued_by": (issuer["name_official"] or issuer["name"]) if issuer else "",
            },
            nationality=res.nationality,
        )

    # ------------------------------------------------------------ employers & positions
    @app.get("/employers")
    def employers():
        q = request.args.get("q", "").strip()
        sql = ("SELECT e.*, (SELECT count(*) FROM position p WHERE p.employer_id=e.id) AS npos,"
               " (SELECT count(*) FROM candidate ca WHERE ca.employer_id=e.id) AS nworkers,"
               " (SELECT count(*) FROM employer_address a WHERE a.employer_id=e.id) AS naddr FROM employer e")
        args = []
        if q:
            sql += " WHERE e.name LIKE ? OR e.eik LIKE ? OR e.rep_name LIKE ? OR CAST(e.ref_no AS TEXT)=?"
            args = [f"%{q}%"] * 3 + [q]
        rows = get_db().execute(sql + " ORDER BY e.name", args).fetchall()
        required = [f.name for f in forms.EMPLOYER if f.required]
        incomplete = {r["id"] for r in rows if not all((r[k] or "").strip() for k in required)}
        return render_template("employers.html", rows=rows, q=q, incomplete=incomplete)

    @app.route("/employers/new", methods=["GET", "POST"])
    @app.route("/employers/<int:eid>", methods=["GET", "POST"])
    def employer(eid=None):
        d = get_db()
        row = _one("SELECT * FROM employer WHERE id=?", eid) if eid else None
        values, errors = (dict(row) if row else {"rep_role": "управител"}), {}
        # (address, the text the row was loaded with): the second tells an edited address from a new one
        addresses = [(r["address"], r["address"]) for r in d.execute(
            "SELECT address FROM employer_address WHERE employer_id=? ORDER BY sort_order, id", (eid or 0,))]
        if request.method == "POST":
            rows = _address_rows(request.form)
            new_addresses = []
            for a, _orig in rows:
                if a and a not in new_addresses:
                    new_addresses.append(a)
            try:
                data = forms.parse_form(forms.EMPLOYER, request.form)
                bad, warnings = forms.check_employer(data, row)   # ЕИК / ЕГН check digits; spaces taken out
                if bad:
                    raise forms.FormError(bad)
                if row:
                    _update("employer", eid, data)
                else:
                    eid = _insert("employer", data)
                _save_addresses(eid, new_addresses)
                moved = _follow_address_edits(eid, rows, new_addresses) if row else 0
                new_files = [f for f in request.files.getlist("company_files") if f and f.filename]
                if new_files:
                    _save_uploads("employer", eid, "company", new_files)
                flash("Работодателят е записан." + (f" Поправеният адрес е сменен и при {moved} "
                                                    f"{'работник' if moved == 1 else 'работници'}." if moved else ""),
                      "ok")
                for w in warnings:
                    flash(w, "warn")
                return redirect(url_for("employer", eid=eid))
            except forms.FormError as exc:
                errors, values = exc.errors, {**values, **request.form.to_dict()}
                addresses = [r for r in rows if r[0] or r[1]]
        positions = d.execute("SELECT * FROM position WHERE employer_id=? ORDER BY title", (eid or 0,)).fetchall()
        workers = d.execute("SELECT id, ref_no, name_cyr, name_lat, visa_type FROM candidate WHERE employer_id=?"
                            " ORDER BY name_cyr", (eid or 0,)).fetchall()
        return render_template("employer.html", row=row, values=values, errors=errors,
                               fields=forms.EMPLOYER, positions=positions, addresses=addresses, workers=workers,
                               attach_groups=dbm.EMPLOYER_ATTACHMENTS,
                               files=_attachments("employer", eid) if eid else {})

    def _save_addresses(eid, new_addresses):
        """Replace the employer's address list. An edited address is carried into the workers by
        _follow_address_edits; a removed one stays with its workers (flagged before generating)."""
        d = get_db()
        d.execute("DELETE FROM employer_address WHERE employer_id=?", (eid,))
        for i, a in enumerate(new_addresses):
            d.execute("INSERT INTO employer_address (employer_id, address, sort_order) VALUES (?,?,?)", (eid, a, i))
        d.commit()

    def _address_rows(form):
        """(address, text the row was loaded with) for each address row of the employer form, spaces normalised.
        A form without the originals (a page opened before they existed) gives empty originals: nothing is then
        taken for an edit, which is how saving behaved before."""
        news = [_one_line(a) for a in form.getlist("addresses")]
        origs = [_one_line(a) for a in form.getlist("addresses_orig")]
        if len(origs) != len(news):
            origs = [""] * len(news)
        return list(zip(news, origs))

    def _one_line(text):
        return re.sub(r"\s+", " ", text or "").strip()

    def _follow_address_edits(eid, rows, new_addresses) -> int:
        """Client, 03.12.2026: a worker stores the TEXT of the address chosen from the employer's list, so after the
        employer's address was corrected the workers who had chosen it kept the old text and their documents went
        out with it. An address whose row now holds other text (and whose old text is no longer in the list) is an
        edit: every worker of this employer with the old text gets the new one, through _update, so „История на
        промените“ shows it under the person who saved the employer. Returns how many workers changed."""
        kept = set(new_addresses)
        edits = {orig: new for new, orig in rows if orig and new and new != orig and orig not in kept}
        if not edits:
            return 0
        moves = [(w["id"], edits[_one_line(w["workplace_address"])]) for w in get_db().execute(
            "SELECT id, workplace_address FROM candidate WHERE employer_id=?", (eid,))
            if _one_line(w["workplace_address"]) in edits]
        for wid, new in moves:
            _update("candidate", wid, {"workplace_address": new})
        return len(moves)

    def _stale_workplace(addr, employer_id) -> str:
        """The worker's chosen work address when the employer no longer lists it, else ''. It still goes into the
        documents (it is what was chosen), so the documents panel says so before „Генерирай документи“."""
        addr = _one_line(addr)
        if not addr or not employer_id:
            return ""
        known = {_one_line(r["address"]) for r in get_db().execute(
            "SELECT address FROM employer_address WHERE employer_id=?", (employer_id,))}
        return "" if addr in known else addr

    # ------------------------------------------------------------ attachments
    def _attachments(owner_type, owner_id):
        out = {}
        # a closed season's files belong to its case (_close_season) and are listed there
        for a in get_db().execute("SELECT * FROM attachment WHERE owner_type=? AND owner_id=? AND case_id IS NULL"
                                  " ORDER BY uploaded_at, id", (owner_type, owner_id)):
            out.setdefault(a["category"], []).append(a)
        return out

    attach_categories = {"worker": dict(dbm.WORKER_ATTACHMENTS), "employer": dict(dbm.EMPLOYER_ATTACHMENTS)}
    owner_page = {"worker": ("candidate", "cid", "candidate"), "employer": ("employer", "eid", "employer")}

    def _save_uploads(owner_type, owner_id, category, files):
        """Store uploaded files under data/attachments and write the attachment rows."""
        d = get_db()
        folder = Path(dbm.data_dir()) / "attachments"
        n = 0
        for f in files:
            original = airtable_files.clean_file_name(f.filename)
            ext = re.sub(r"[^a-z0-9.]", "", Path(original).suffix.lower())[:10]
            stored = f"{owner_type}-{owner_id}-{datetime.now():%Y%m%d%H%M%S}-{secrets.token_hex(4)}{ext}"
            f.save(folder / stored)
            aid = d.execute("INSERT INTO attachment (owner_type, owner_id, category, stored_name, original_name)"
                            " VALUES (?,?,?,?,?)", (owner_type, owner_id, category, stored, original)).lastrowid
            auth.log("create", "attachment", aid, _owner_label(owner_type, owner_id),
                     attach_categories[owner_type][category], "", original)
            n += 1
        d.commit()
        return n

    @app.post("/attachments/<owner_type>/<int:owner_id>/<category>")
    def attachment_upload(owner_type, owner_id, category):
        if category not in attach_categories.get(owner_type, {}):
            abort(404)
        endpoint, arg, table = owner_page[owner_type]
        _one(f"SELECT id FROM {table} WHERE id=?", owner_id)
        files = [f for f in request.files.getlist("files") if f and f.filename]
        back = url_for(endpoint, **{arg: owner_id}) + "#attachments"
        if not files:
            flash("Изберете поне един файл.", "error")
            return redirect(back)
        n = _save_uploads(owner_type, owner_id, category, files)
        flash(f"Качени файлове: {n} в „{attach_categories[owner_type][category]}“.", "ok")
        return redirect(back)

    def _owner_label(owner_type, owner_id):
        table = "candidate" if owner_type == "worker" else "employer"
        row = get_db().execute(f"SELECT * FROM {table} WHERE id=?", (owner_id,)).fetchone()
        return auth.record_label(table, row)

    # ------------------------------------------------------------ deleting (super user only)
    @app.post("/candidates/<int:cid>/delete")
    @auth.super_required
    def candidate_delete(cid):
        """Deletes the worker, the worker's cases, generated documents and attachments. The change history
        and the status history keep the record."""
        d = get_db()
        row = _one("SELECT * FROM candidate WHERE id=?", cid)
        if app.config.get("LEASING"):   # a3: checked before any file is removed; hours and invoices are kept
            from . import lease_ops
            why = lease_ops.delete_refusal(d, [r[0] for r in d.execute(
                "SELECT id FROM a2_assignment WHERE candidate_id=?", (cid,))], worker=True)
            if why:
                flash(why, "error")
                return redirect(url_for("worker_profile", cid=cid))
        label = auth.record_label("candidate", row)
        for c in d.execute('SELECT id FROM "case" WHERE candidate_id=?', (cid,)).fetchall():
            for g_ in d.execute("SELECT folder FROM generation WHERE case_id=?", (c["id"],)).fetchall():
                shutil.rmtree(Path(dbm.data_dir()) / "generated" / g_["folder"], ignore_errors=True)
            d.execute('DELETE FROM "case" WHERE id=?', (c["id"],))
        for a in d.execute("SELECT * FROM attachment WHERE owner_type='worker' AND owner_id=?", (cid,)).fetchall():
            (Path(dbm.data_dir()) / "attachments" / a["stored_name"]).unlink(missing_ok=True)
            _drop_thumbs(a)
        d.execute("DELETE FROM attachment WHERE owner_type='worker' AND owner_id=?", (cid,))
        airtable_sync.forget_deleted(d, cid, label)   # else the next Airtable read adds the worker again
        dbm.retire_status_history(d, cid)   # REPORTS-1: SQLite reuses the id for the next new worker
        d.execute("DELETE FROM candidate WHERE id=?", (cid,))
        auth.log("delete", "candidate", cid, label, "", json.dumps(dict(row), ensure_ascii=False, default=str), "")
        d.commit()
        flash(f"Работникът {label} е изтрит заедно със случаите, документите и файловете си. Записът остава в "
              "историята на промените. Ако е в Airtable, четенето от Airtable няма да го добави отново.", "ok")
        return redirect(url_for("candidates"))

    @app.post("/employers/<int:eid>/delete")
    @auth.super_required
    def employer_delete(eid):
        d = get_db()
        row = _one("SELECT * FROM employer WHERE id=?", eid)
        label = auth.record_label("employer", row)
        n = d.execute("SELECT count(*) FROM candidate WHERE employer_id=?", (eid,)).fetchone()[0]
        n += d.execute('SELECT count(*) FROM "case" WHERE employer_id=?', (eid,)).fetchone()[0]
        assignment_count = d.execute(
            "SELECT count(DISTINCT id) FROM a2_assignment WHERE employer_id=? OR client_employer_id=?",
            (eid, eid)).fetchone()[0]
        case_link_count = d.execute("SELECT count(*) FROM a1_case_employer WHERE employer_id=?", (eid,)).fetchone()[0]
        blockers = []
        if n:
            blockers.append("работници или случаи")
        if assignment_count:
            blockers.append("разпределения")
        if case_link_count:
            blockers.append("фирмени роли по случаи")
        if blockers:
            flash("Работодателят не се изтрива, докато има " + " или ".join(blockers) + " при него. "
                  "Преместете или изтрийте първо тях.", "error")
            return redirect(url_for("employer", eid=eid))
        for a in d.execute("SELECT * FROM attachment WHERE owner_type='employer' AND owner_id=?", (eid,)).fetchall():
            (Path(dbm.data_dir()) / "attachments" / a["stored_name"]).unlink(missing_ok=True)
            _drop_thumbs(a)
        d.execute("DELETE FROM attachment WHERE owner_type='employer' AND owner_id=?", (eid,))
        d.execute("DELETE FROM position WHERE employer_id=?", (eid,))
        d.execute("DELETE FROM employer WHERE id=?", (eid,))
        auth.log("delete", "employer", eid, label, "", json.dumps(dict(row), ensure_ascii=False, default=str), "")
        d.commit()
        flash(f"Работодателят {label} е изтрит. Записът остава в историята на промените.", "ok")
        return redirect(url_for("employers"))

    # files the browser may show in place; anything else (HTML, SVG, Office...) is downloaded, so an uploaded
    # file can never run as a page on this address
    INLINE_TYPES = {".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".txt"}

    @app.get("/attachments/<int:aid>")
    def attachment_get(aid):
        a = _one("SELECT * FROM attachment WHERE id=?", aid)
        inline = Path(a["original_name"]).suffix.lower() in INLINE_TYPES and request.args.get("dl") != "1"
        # names saved before control characters were dropped on upload would break the header
        resp = send_file(Path(dbm.data_dir()) / "attachments" / a["stored_name"],
                         download_name=airtable_files.clean_file_name(a["original_name"]), as_attachment=not inline)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    def _thumb_path(a):
        """The cached preview belongs to the stored file, not to the row id: ids are reused after a delete
        (attachment.id has no AUTOINCREMENT), stored names never are."""
        return Path(dbm.data_dir()) / "thumbs" / (Path(a["stored_name"]).name + ".jpg")

    def _drop_thumbs(a):
        """Remove an attachment's cached preview, and the copy of the old id-named cache if there is one."""
        _thumb_path(a).unlink(missing_ok=True)
        (Path(dbm.data_dir()) / "thumbs" / f"{a['id']}.jpg").unlink(missing_ok=True)

    @app.get("/attachments/<int:aid>/thumb")
    def attachment_thumb(aid):
        """Small preview for the record card: photos scaled down, PDFs from their first page. Cached."""
        a = _one("SELECT * FROM attachment WHERE id=?", aid)
        src = Path(dbm.data_dir()) / "attachments" / a["stored_name"]
        cache = _thumb_path(a)
        if not cache.exists() or (src.exists() and cache.stat().st_mtime < src.stat().st_mtime):
            ext = Path(a["original_name"]).suffix.lower()
            (Path(dbm.data_dir()) / "thumbs" / f"{aid}.jpg").unlink(missing_ok=True)   # old id-keyed cache
            try:
                # decoded in a bounded child process (mrz.open_image): never in the web process
                if ext == ".pdf":
                    img = mrz.open_pdf_page(src, 480)
                elif ext in THUMB_EXT:
                    img = mrz.open_image(src, 480)      # picture formats only, pixel cap, file closed
                else:
                    abort(404)
                img = img.convert("RGB")
                img.thumbnail((480, 480))
                cache.parent.mkdir(parents=True, exist_ok=True)
                img.save(cache, "JPEG", quality=80)
            except Exception:  # noqa: BLE001 - a file that cannot be previewed just shows its name
                abort(404)
        resp = send_file(cache, mimetype="image/jpeg")
        resp.headers["Cache-Control"] = "no-store"  # passport previews: no browser/proxy copy after logout
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    @app.post("/attachments/<int:aid>/delete")
    def attachment_delete(aid):
        a = _one("SELECT * FROM attachment WHERE id=?", aid)
        get_db().execute("DELETE FROM attachment WHERE id=?", (aid,))
        auth.log("delete", "attachment", aid, _owner_label(a["owner_type"], a["owner_id"]),
                 attach_categories.get(a["owner_type"], {}).get(a["category"], a["category"]), a["original_name"], "")
        get_db().commit()
        (Path(dbm.data_dir()) / "attachments" / a["stored_name"]).unlink(missing_ok=True)
        _drop_thumbs(a)
        endpoint, arg, _ = owner_page[a["owner_type"]]
        flash(f"Файлът „{a['original_name']}“ е изтрит.", "ok")
        return redirect(url_for(endpoint, **{arg: a["owner_id"]}) + "#attachments")

    @app.route("/employers/<int:eid>/positions/new", methods=["GET", "POST"])
    @app.route("/positions/<int:pid>", methods=["GET", "POST"])
    def position(eid=None, pid=None):
        row = _one("SELECT * FROM position WHERE id=?", pid) if pid else None
        eid = row["employer_id"] if row else eid
        emp = _one("SELECT * FROM employer WHERE id=?", eid)
        values, errors = (dict(row) if row else {}), {}
        copy_from = request.args.get("copy", type=int)
        if not row and copy_from:
            src = _one("SELECT * FROM position WHERE id=?", copy_from)
            values = {k: src[k] for k in src.keys() if k not in ("id", "employer_id", "created_at", "updated_at")}
        if request.method == "POST":
            try:
                data = forms.parse_form(forms.POSITION, request.form)
                bad = forms.check_position(data, row)   # НКПД: 8 digits
                if bad:
                    raise forms.FormError(bad)
                if row:
                    _update("position", pid, data)
                else:
                    pid = _insert("position", {**data, "employer_id": eid})
                flash("Длъжността е записана.", "ok")
                return redirect(url_for("position", pid=pid))
            except forms.FormError as exc:
                errors, values = exc.errors, {**values, **request.form.to_dict()}
        others = get_db().execute(
            "SELECT p.id, p.title, e.name AS employer FROM position p JOIN employer e ON e.id=p.employer_id"
            " WHERE p.obosnovka<>'' OR p.dh_duties<>'' ORDER BY p.title").fetchall()
        return render_template("position.html", row=row, emp=emp, values=values, errors=errors,
                               fields=forms.POSITION, others=others,
                               ai_on=ai_text.ai_available())

    @app.post("/employers/<int:eid>/positions/ai-draft")
    def position_ai_draft(eid):
        """Return a draft of the justification or the job description as JSON (fills the form, saves nothing)."""
        emp = dict(_one("SELECT * FROM employer WHERE id=?", eid))
        kind = request.form.get("kind", "")
        if kind not in ("obosnovka", "obosnovka_ext", "dh"):
            return jsonify(error="Непознат вид текст."), 400
        pos = {f.name: request.form.get(f.name, "") for f in forms.POSITION}
        d = ai_text.draft(kind, pos, emp, hint=request.form.get("ai_hint", ""),
                          recruitment_confirmed=request.form.get("ai_recruit") == "1",
                          template=request.form.get("template") == "1")
        return jsonify(fields=d.fields, source=d.source, warnings=d.warnings)

    # ------------------------------------------------------------ cases
    @app.get("/cases")
    def cases():
        q = request.args.get("q", "").strip()
        sql = ('SELECT c.*, ca.name_cyr, ca.passport_no, e.name AS employer, p.title AS position,'
               ' ct.name AS ctype, (SELECT max(created_at) FROM generation g WHERE g.case_id=c.id) AS last_gen'
               ' FROM "case" c JOIN candidate ca ON ca.id=c.candidate_id JOIN employer e ON e.id=c.employer_id'
               " LEFT JOIN position p ON p.id=c.position_id JOIN case_type ct ON ct.id=c.case_type_id")
        args = []
        if q:
            sql += " WHERE ca.name_cyr LIKE ? OR ca.name_lat LIKE ? OR e.name LIKE ? OR ca.passport_no LIKE ?"
            args = [f"%{q}%"] * 4
        sql += " ORDER BY c.updated_at DESC LIMIT 500"
        return render_template("cases.html", rows=get_db().execute(sql, args).fetchall(), q=q)

    CASE_LINKS = ("candidate_id", "employer_id", "position_id", "case_type_id")
    # the numeric contract terms check_case rules on (the salary is a text the person types, checked on the form)
    # the terms a new case gets from its case type when the form still holds the generic ones (RECORDS-3)
    TYPE_TERM_FIELDS = ("contract_months", "probation_months", "notice_months")

    def _type_terms(ct) -> dict:
        """The contract terms of a case type: case_defaults of its visa type, restricted to TYPE_TERM_FIELDS."""
        terms = case_pipeline.case_defaults(case_pipeline.visa_type_for(ct))
        return {k: terms[k] for k in TYPE_TERM_FIELDS}

    def _case_warnings(links, ct, data) -> list[str]:
        """What a person should look at after saving a case, without stopping the save: the worker's profile says
        another employer or visa type than the case, or the contract term does not fit the case type."""
        out = []
        w = get_db().execute("SELECT employer_id, visa_type FROM candidate WHERE id=?",
                             (links["candidate_id"],)).fetchone()
        if w and w["employer_id"] and links["employer_id"] and w["employer_id"] != links["employer_id"]:
            out.append("в профила на работника е избран друг работодател. Мястото на работа в документите се "
                       "взема от длъжността или от адресите на работодателя на случая, не от профила.")
        visa = case_pipeline.visa_type_for(ct)
        if w and w["visa_type"] and visa and w["visa_type"] != visa:
            out.append(f"типът виза в профила на работника е „{w['visa_type']}“, а видът случай е за „{visa}“.")
        expected = CONTRACT_MONTHS.get(visa) if visa and visa != "Удължаване" else None
        if expected and data.get("contract_months") and data["contract_months"] != expected:
            got = data["contract_months"]
            out.append(f"срокът на договора е {got} {months_bg(got)}, а видът случай „{ct['name']}“ е за "
                       f"{expected} {months_bg(expected)}.")
        return out

    @app.route("/cases/new", methods=["GET", "POST"])
    @app.route("/cases/<int:case_id>/edit", methods=["GET", "POST"])
    def case_edit(case_id=None):
        d = get_db()
        row = _one('SELECT * FROM "case" WHERE id=?', case_id) if case_id else None
        copy_id = request.args.get("copy", type=int)
        # Opened from a worker's page („+ Нов случай за работника“, „Копирай като нов случай“): the case is for THAT
        # worker, with the employer and position of the profile, and nothing on the form can switch them. Client,
        # 03.12.2026: the quick search of the worker list selects the first match while typing, and a case meant for
        # № 1345 was saved for the first worker of the list.
        locked = None
        if not row and request.args.get("candidate_id", type=int):
            locked = _one("SELECT ca.id, ca.ref_no, ca.name_cyr, ca.name_lat, ca.passport_no, ca.employer_id,"
                          " ca.position_id, e.name AS employer, p.title AS position FROM candidate ca"
                          " LEFT JOIN employer e ON e.id=ca.employer_id LEFT JOIN position p ON p.id=ca.position_id"
                          " WHERE ca.id=?", request.args.get("candidate_id", type=int))
        if row:
            values = dict(row)
        elif copy_id:
            src = _one('SELECT * FROM "case" WHERE id=?', copy_id)
            values = {k: src[k] for k in src.keys()
                      if k not in ("id", "created_at", "updated_at", "airtable_id", "reg_no", "reg_date",
                                   "contract_no", "status")}
            values["copied_from_id"] = copy_id
            values["candidate_id"] = request.args.get("candidate_id", type=int)
        else:
            values = {**CASE_DEFAULTS,
                      "candidate_id": request.args.get("candidate_id", type=int),
                      "employer_id": request.args.get("employer_id", type=int)}
            w = d.execute("SELECT employer_id, position_id, visa_type FROM candidate WHERE id=?",
                          (values["candidate_id"] or 0,)).fetchone()
            if w:  # the worker profile already knows the employer, position and visa type
                values.update(case_pipeline.case_defaults(w["visa_type"]))   # the visa type's contract terms
                values["employer_id"] = values["employer_id"] or w["employer_id"]
                if values["employer_id"] == w["employer_id"]:
                    values["position_id"] = w["position_id"]
                ct = d.execute(
                    "SELECT id FROM case_type WHERE (?='Удължаване' AND is_extension=1)"
                    " OR (?<>'Удължаване' AND is_extension=0 AND residence_period=?)"
                    " ORDER BY sort_order LIMIT 1", (w["visa_type"],) * 3).fetchone()
                if ct and w["visa_type"]:
                    values["case_type_id"] = ct["id"]
        if locked:
            values.update(candidate_id=locked["id"], employer_id=locked["employer_id"], position_id=locked["position_id"])
        # an existing case keeps its worker: the worker is chosen once, when the case is made (client, 03.12.2026:
        # a list search that picks for you put a case on the wrong person). Another worker = a new case.
        case_worker = None
        if row:
            case_worker = _one("SELECT id, ref_no, name_cyr, name_lat, passport_no FROM candidate WHERE id=?",
                               row["candidate_id"])
        errors = {}
        if request.method == "POST":
            try:
                data = forms.parse_form(forms.CASE, request.form)
                term_errors = forms.check_case(data)   # contract terms that cannot go into a contract
                if term_errors:
                    raise forms.FormError(term_errors)
                links = {}
                for k in CASE_LINKS:
                    v = request.form.get(k, "").strip()
                    links[k] = int(v) if v.isdigit() else None
                if locked:   # the profile decides, whatever the browser sent
                    if not locked["employer_id"]:
                        raise forms.FormError({"Работодател": "Работодател: изберете работодател в профила на "
                                                              "работника, после отворете случая оттам отново."})
                    links.update(candidate_id=locked["id"], employer_id=locked["employer_id"],
                                 position_id=locked["position_id"])
                if row:      # the case's worker, whatever the browser sent
                    links["candidate_id"] = row["candidate_id"]
                missing = [lbl for k, lbl in (("candidate_id", "Работник"), ("employer_id", "Работодател"),
                                              ("case_type_id", "Вид случай")) if not links[k]]
                if missing:
                    raise forms.FormError({k: f"{m}: задължително поле" for k, m in zip(missing, missing)})
                if links["position_id"]:
                    p = d.execute("SELECT employer_id FROM position WHERE id=?", (links["position_id"],)).fetchone()
                    if not p or p["employer_id"] != links["employer_id"]:
                        raise forms.FormError({"position_id": "Длъжността не е на избрания работодател."})
                new_ct = d.execute("SELECT * FROM case_type WHERE id=?", (links["case_type_id"],)).fetchone()
                if not new_ct:
                    raise forms.FormError({"Вид случай": "Вид случай: няма такъв вид"})
                if row and new_ct["id"] != row["case_type_id"] and \
                        case_pipeline.family_of(new_ct) == pipeline.FAMILY_SM:
                    # a Стаф Мениджмънт case keeps its stage in the case: the new type must have that stage
                    prog = d.execute("SELECT status FROM a1_case_progress WHERE case_id=?", (case_id,)).fetchone()
                    if prog:
                        try:
                            case_pipeline.validate_status(new_ct, prog["status"])
                        except ValueError:
                            raise forms.FormError({"Вид случай": (
                                f"Вид случай: случаят е на етап „{prog['status']}“, а във вида „{new_ct['name']}“ "
                                "такъв етап няма. Видът не е сменен – отворете нов случай от този вид.")})
                msg = "Случаят е записан."
                generic = {k: CASE_DEFAULTS[k] for k in TYPE_TERM_FIELDS}
                if not row and not copy_id and {k: data.get(k) for k in TYPE_TERM_FIELDS} == generic:
                    # the form was not changed from the generic 36/6/3, but the chosen case type has its own terms
                    # (a „3 месеца“ case = 3-month contract, 1 month probation): the type decides, as on every
                    # other path that opens a case (case_pipeline.case_defaults)
                    typed = _type_terms(new_ct)
                    if typed != generic:
                        data.update(typed)
                        msg += (f" Условията са според вида случай: договор {typed['contract_months']} мес., "
                                f"изпитателен срок {typed['probation_months']} мес., предизвестие "
                                f"{typed['notice_months']} мес.")
                data.update(links)
                warnings = _case_warnings(links, new_ct, data)
                if row:
                    _update("case", case_id, data)
                else:
                    if copy_id:
                        data["copied_from_id"] = copy_id
                    closed_id = None
                    if case_pipeline.family_of(new_ct) != pipeline.FAMILY_SM and request.form.get("close_season") == "1":
                        season = _season_summary(links["candidate_id"])
                        if season and season["has"]:
                            # the old season goes into its case first; _insert below commits both together
                            closed_id = _close_season(links["candidate_id"], links["employer_id"], links["case_type_id"])
                    case_id = _insert("case", data)
                    ct = d.execute("SELECT * FROM case_type WHERE id=?", (links["case_type_id"],)).fetchone()
                    if ct and case_pipeline.family_of(ct) == pipeline.FAMILY_SM:
                        case_pipeline.ensure_progress(d, case_id)   # Стаф Мениджмънт: the stage lives in the case
                        d.commit()
                    elif set_status(links["candidate_id"], "Нов"):
                        # client, 03.12.2026: a new case starts the worker's process again (written to the status
                        # history under this person, so the Airtable read keeps it)
                        msg += " Работникът е в статус „Нов“."
                    if closed_id:
                        msg += (f" Предишният сезон е приключен в случай №{closed_id}: статусът, датите от графика и "
                                "файловете му са там; паспортът, свидетелството за съдимост и контактът остават.")
                flash(msg, "ok")
                for w in warnings:
                    flash("Проверете: " + w, "warn")
                return redirect(url_for("case_view", case_id=case_id))
            except forms.FormError as exc:
                errors, values = exc.errors, {**values, **request.form.to_dict()}
                if locked:
                    values.update(candidate_id=locked["id"], employer_id=locked["employer_id"],
                                  position_id=locked["position_id"])
        # a new case outside Стаф Мениджмънт may close the worker's previous season (_close_season)
        season_box = None
        if not row and portal.instance_key() != sched.SM_INSTANCE:
            season_box = {"summary": _season_summary(values.get("candidate_id")),
                          "checked": request.method != "POST" or request.form.get("close_season") == "1"}
        return render_template(
            "case_edit.html", row=row, values=values, errors=errors, fields=forms.CASE, copy_id=copy_id, locked=locked,
            case_worker=case_worker, season_box=season_box,
            candidates=d.execute("SELECT id, name_cyr, name_lat, passport_no FROM candidate ORDER BY name_cyr").fetchall(),
            employers=d.execute("SELECT id, name FROM employer ORDER BY name").fetchall(),
            positions=d.execute("SELECT id, employer_id, title, nkpd FROM position ORDER BY title").fetchall(),
            case_types=d.execute("SELECT * FROM case_type ORDER BY sort_order, name").fetchall(),
            type_terms=_type_terms, generic_terms={k: CASE_DEFAULTS[k] for k in TYPE_TERM_FIELDS},
        )

    def _case_tpls(case_id):
        """Templates of a case with their missing context fields (shared by the case page and SM step checks)."""
        ctx = build_context(get_db(), case_id)
        tpls = []
        for t in _templates_for_case_type(_one('SELECT case_type_id FROM "case" WHERE id=?', case_id)["case_type_id"],
                                          _case_iso3(case_id)):
            used = set(filter(None, t["placeholders"].split(",")))
            miss = missing_fields(ctx, used)
            tpls.append({"t": t, "missing": [(k, PLACEHOLDERS[k][0]) for k in miss],
                         "no_text": text_missing(used, miss)})
        return tpls

    def _sm_case_parts(case_id):
        """(case row, case type, candidate, pipeline-shaped state) or 404 when the case is not SM."""
        d = get_db()
        c = _one('SELECT c.*, ct.pipeline_family FROM "case" c JOIN case_type ct ON ct.id=c.case_type_id'
                 " WHERE c.id=?", case_id)
        if pipeline.family_key(c["pipeline_family"]) != pipeline.FAMILY_SM:
            abort(404)
        ct = d.execute("SELECT * FROM case_type WHERE id=?", (c["case_type_id"],)).fetchone()
        candidate = d.execute("SELECT * FROM candidate WHERE id=?", (c["candidate_id"],)).fetchone()
        return c, ct, candidate, case_pipeline.case_state(d, c, ct, candidate)

    def _sm_step(case_id, tpls=None):
        c, _ct, _candidate, w = _sm_case_parts(case_id)
        d = get_db()
        attachments = {r["category"] for r in d.execute(
            "SELECT DISTINCT category FROM attachment WHERE owner_type='worker' AND owner_id=? AND case_id IS NULL",
            (c["candidate_id"],))}
        position = d.execute("SELECT * FROM position WHERE id=?", (c["position_id"],)).fetchone() \
            if c["position_id"] else None
        return pipeline.plan_step(w, attachments=attachments,
                                  doc_plan={"error": "", "templates": _case_tpls(case_id) if tpls is None else tpls},
                                  position=dict(position) if position else None, iso3=_case_iso3(case_id),
                                  family=pipeline.FAMILY_SM)

    @app.get("/cases/<int:case_id>")
    def case_view(case_id):
        d = get_db()
        c = _one('SELECT c.*, ca.name_cyr, ca.name_lat, ca.ref_no, ca.status AS worker_status,'
                 ' e.name AS employer, p.title AS position, p.nkpd AS position_nkpd,'
                 ' ct.name AS ctype, ct.pipeline_family FROM "case" c JOIN candidate ca ON ca.id=c.candidate_id'
                 ' JOIN employer e ON e.id=c.employer_id'
                 " LEFT JOIN position p ON p.id=c.position_id JOIN case_type ct ON ct.id=c.case_type_id"
                 " WHERE c.id=?", case_id)
        # a closed season (_close_season): its own status, График values and files, not the worker's current ones
        season = json.loads(c["season"]) if c["season_closed_at"] and c["season"] else None
        season_files = d.execute("SELECT * FROM attachment WHERE case_id=? ORDER BY uploaded_at, id",
                                 (case_id,)).fetchall()
        ctx = build_context(d, case_id)
        salary_info = (str(ctx["case"]["salary"]), str(ctx["case"]["currency"] or ""),
                       str(ctx["case"]["salary_source"] or ""))
        # a template that is only the position's text is skipped when that text is empty: the list says so here,
        # like the worker page does, instead of counting it as a document that will be made
        tpls = _case_tpls(case_id)
        gens = d.execute("SELECT * FROM generation WHERE case_id=? ORDER BY created_at DESC, id DESC",
                         (case_id,)).fetchall()
        files = {g["id"]: d.execute("SELECT * FROM generated_file WHERE generation_id=? ORDER BY id",
                                    (g["id"],)).fetchall() for g in gens}
        sm = None
        if pipeline.family_key(c["pipeline_family"]) == pipeline.FAMILY_SM:
            ct = d.execute("SELECT * FROM case_type WHERE id=?", (c["case_type_id"],)).fetchone()
            candidate = d.execute("SELECT * FROM candidate WHERE id=?", (c["candidate_id"],)).fetchone()
            w = case_pipeline.case_state(d, c, ct, candidate)
            step = _sm_step(case_id, tpls)
            for chk in step.checks:
                if chk.link == "#attachments":
                    chk.link = url_for("candidate", cid=c["candidate_id"]) + "#attachments"
                elif chk.link == "#cand-form":
                    chk.link = url_for("case_edit", case_id=case_id)
                elif chk.link == "#schedule" or chk.link.startswith("#s-"):
                    chk.link = "#sm-schedule"
                elif chk.link == "position-ai" and c["position_id"]:
                    chk.link = url_for("position", pid=c["position_id"])
            deadlines = []
            for level, text, link in pipeline.deadlines(w, family=pipeline.FAMILY_SM):
                if link == "#pipeline":
                    link = "#sm-pipeline"
                elif link == "#schedule":
                    link = "#sm-schedule"
                elif link == "#cand-form":
                    link = url_for("candidate", cid=c["candidate_id"])
                deadlines.append((level, text, link))
            sm = {
                "progress": case_pipeline.ensure_progress(d, case_id),
                "worker": w,
                "step": step,
                "deadlines": deadlines,
                "history": case_pipeline.history(d, case_id),
                "employer_links": case_pipeline.employer_links(d, case_id),
                "roles": d.execute("SELECT * FROM a1_employer_role ORDER BY sort_order, label").fetchall(),
                "employers": d.execute("SELECT id, name FROM employer ORDER BY name").fetchall(),
                "date_fields": [(k, dict(sched.DATE_FIELDS).get(k, k)) for k in case_pipeline.DATE_FIELDS],
            }
        case_route = None
        if not sm and not season:
            w_step, _ = worker_step(c["candidate_id"])
            w_info = sched.addition_info(_info_row(c["candidate_id"]))
            w_hist = d.execute(
                "SELECT * FROM status_history WHERE candidate_id=? AND deleted_at IS NULL ORDER BY id DESC",
                (c["candidate_id"],),
            ).fetchall()
            case_route = {"step": w_step, "info": w_info, "history": w_hist}
        cand_addr = d.execute("SELECT workplace_address FROM candidate WHERE id=?", (c["candidate_id"],)).fetchone()
        return render_template("case_view.html", c=c, tpls=tpls, gens=gens, files=files,
                               pdf=render.converter_name(), sm=sm, case_route=case_route,
                               salary_info=salary_info, season=season, season_files=season_files,
                               season_dates=dict(sched.DATE_FIELDS + sched.SM_DATE_FIELDS),
                               attach_labels=dict(dbm.WORKER_ATTACHMENTS),
                               stale_workplace=_stale_workplace(cand_addr["workplace_address"], c["employer_id"]))

    @app.post("/cases/<int:case_id>/next-step")
    def sm_next_step(case_id):
        """Manual transition of a Staff Management case after the same class of checks as the worker pipeline."""
        back = url_for("case_view", case_id=case_id) + "#sm-pipeline"
        _sm_case_parts(case_id)
        step = _sm_step(case_id)
        expected = request.form.get("expected", "")
        if expected and expected != step.next:
            flash("Етапът е сменен междувременно. Прегледайте стъпката отново.", "error")
            return redirect(back)
        if not step.next:
            flash(step.note or "Няма следваща стъпка.", "error")
            return redirect(back)
        if step.blocked:
            missing = [chk.label for chk in step.checks if not chk.ok and chk.hard]
            flash(f"Към „{step.next}“ още не може да се премине: " + "; ".join(missing), "error")
            return redirect(back)
        if step.generate:
            gen_id, errors, skipped = generate_case(case_id)
            if gen_id is None or errors:
                msg = _issues(errors) if errors else "няма бланки за този вид случай"
                flash(f"Етапът остава „{step.current}“, защото документите не се генерираха: {msg}", "error")
                return redirect(back)
            if skipped:
                flash("Не са генерирани, защото няма текст при длъжността: " + ", ".join(skipped) + ".", "error")
        d = get_db()
        try:
            case_pipeline.set_status(d, case_id, step.next, by=auth.username())   # checks the stage is on the path
        except ValueError as exc:
            d.rollback()
            flash(f"Етапът не е сменен: {exc}", "error")
            return redirect(back)
        d.commit()
        text = f"Статус: „{step.current}“ → „{step.next}“."
        short = [chk.label for chk in step.warnings if not chk.blank]
        if short:
            text += " Препоръчително: " + "; ".join(short) + "."
        flash(text, "ok")
        return redirect(back)

    @app.post("/cases/<int:case_id>/progress")
    def sm_progress(case_id):
        """Edit the schedule dates of a Staff Management case (dates never move the stage by themselves)."""
        back = url_for("case_view", case_id=case_id) + "#sm-schedule"
        _sm_case_parts(case_id)
        values, errors = {}, []
        if "in_no" in request.form:
            values["in_no"] = request.form.get("in_no", "").strip()
        for key in case_pipeline.DATE_FIELDS:
            if key in request.form:
                try:
                    values[key] = parse_date(request.form.get(key, ""))
                except ValueError as exc:
                    errors.append(f"{dict(sched.DATE_FIELDS).get(key, key)}: {exc}")
        if errors:
            for e in errors:
                flash(e, "error")
            return redirect(back)
        d = get_db()
        case_pipeline.update_schedule(d, case_id, values, by=auth.username())   # each changed field is audited
        d.commit()
        flash("Графикът на случая е записан.", "ok")
        return redirect(back)

    @app.post("/cases/<int:case_id>/employer-links")
    def sm_employer_link_add(case_id):
        """Link an additional firm to an SM case in a typed role (client firm, future roles as data)."""
        back = url_for("case_view", case_id=case_id) + "#sm-employers"
        c, _ct, _candidate, _w = _sm_case_parts(case_id)
        employer_id = request.form.get("employer_id", type=int)
        role_code = request.form.get("role_code", "").strip()
        notes = request.form.get("notes", "")
        d = get_db()
        if not employer_id or not d.execute("SELECT 1 FROM employer WHERE id=?", (employer_id,)).fetchone():
            flash("Изберете фирма за връзката.", "error")
            return redirect(back)
        if not d.execute("SELECT 1 FROM a1_employer_role WHERE code=?", (role_code,)).fetchone():
            flash("Изберете валидна роля на фирмата.", "error")
            return redirect(back)
        if employer_id == c["employer_id"]:
            flash("Тази фирма вече е основният работодател на случая.", "error")
            return redirect(back)
        if d.execute("SELECT 1 FROM a1_case_employer WHERE case_id=? AND employer_id=? AND role_code=?",
                     (case_id, employer_id, role_code)).fetchone():
            flash("Тази фирма вече е свързана със случая в същата роля.", "error")
            return redirect(back)
        case_pipeline.add_employer_link(d, case_id, employer_id, role_code, notes)
        d.commit()
        flash("Фирмата е свързана със случая.", "ok")
        return redirect(back)

    @app.post("/cases/<int:case_id>/employer-links/<int:link_id>/delete")
    def sm_employer_link_delete(case_id, link_id):
        back = url_for("case_view", case_id=case_id) + "#sm-employers"
        _sm_case_parts(case_id)
        d = get_db()
        row = d.execute("SELECT * FROM a1_case_employer WHERE id=? AND case_id=?", (link_id, case_id)).fetchone()
        if not row:
            abort(404)
        d.execute("DELETE FROM a1_case_employer WHERE id=?", (link_id,))
        d.commit()
        flash("Фирмената връзка е премахната.", "ok")
        return redirect(back)

    @app.post("/cases/<int:case_id>/delete")
    @auth.super_required
    def case_delete(case_id):
        row = _one('SELECT * FROM "case" WHERE id=?', case_id)
        if get_db().execute("SELECT 1 FROM generation WHERE case_id=?", (case_id,)).fetchone():
            flash("Случаят не се изтрива, защото има генерирани документи. Историята се пази.", "error")
            return redirect(url_for("case_view", case_id=case_id))
        get_db().execute('DELETE FROM "case" WHERE id=?', (case_id,))
        auth.log("delete", "case", case_id, auth.record_label("case", row), "",
                 json.dumps(dict(row), ensure_ascii=False, default=str), "")
        get_db().commit()
        flash("Случаят е изтрит.", "ok")
        return redirect(url_for("cases"))

    @app.post("/cases/<int:case_id>/generate")
    def case_generate(case_id):
        gen_id, errors, skipped = generate_case(case_id)
        if skipped:
            flash("Не са генерирани, защото няма текст при длъжността: " + ", ".join(skipped) + ".", "error")
        if gen_id is None:
            flash(errors[0] if errors else "Нищо не е генерирано: няма бланки за този вид случай.", "error")
        elif errors:
            flash(f"Част от документите не са готови ({len(errors)}): " + _issues(errors), "error")
        else:
            flash("Документите са генерирани. Отворете ги по-долу, в „История на генерираните документи“.", "ok")
        return redirect(url_for("case_view", case_id=case_id))

    def generate_case(case_id, stage="main"):
        """Fill the active templates of the case type (the main set, or the visa-interview documents), convert
        to PDF, keep it as a new history entry."""
        d = get_db()
        c = _one('SELECT c.*, ca.name_cyr FROM "case" c JOIN candidate ca ON ca.id=c.candidate_id WHERE c.id=?',
                 case_id)
        # the contract terms are checked again here, with the rules of the case form (forms.check_case): a case
        # saved before a rule existed (e.g. 6 months probation on a 3-month contract) must not print an unlawful
        # contract. Nothing is generated until the case is corrected.
        tpls = _templates_for_case_type(c["case_type_id"], _case_iso3(case_id), stage=stage)
        # The visa-interview set (declaration of housing, invitation letter, visa application) prints no contract
        # term, so the terms hold back only a set that prints one; an interview template that does is checked too.
        checks_terms = stage != "interview" or uses_contract_terms(
            p for t in tpls for p in (t["placeholders"] or "").split(","))
        term_errors = forms.check_case({k: c[k] for k in CASE_TERM_FIELDS}) if checks_terms else {}
        if term_errors:
            return None, [f"Случай № {case_id} ({c['name_cyr'] or ''}): документите не са генерирани – "
                          + "; ".join(term_errors.values()) + ". Поправете условията с „Редактирай случая“ "
                          "и генерирайте отново."], []
        if not tpls:
            if stage == "interview":
                return None, ["За този работник няма бланки за интервю за виза (меню Бланки, колона „За интервю“;"
                              " Invitation Letter е само за Индия и Непал)."], []
            return None, ["Няма избрани бланки за този вид случай (Бланки → отметнете вида случай)."], []
        ctx = build_context(d, case_id)
        # Filling and converting can take minutes (LibreOffice): no write transaction may stay open meanwhile,
        # or every other writer gets „database is locked“. A caller's pending edits are committed now (they
        # were committed together with the generation before); the rows of this set are written at the end,
        # in one short transaction.
        if d.in_transaction:
            d.commit()
        stamp = datetime.now()
        root = Path(dbm.data_dir()) / "generated"
        n = 1
        while True:
            # the folder is reserved by creating it (mkdir is atomic): two generations in the same second
            # cannot pick the same name
            rel = Path(str(case_id)) / (f"{stamp:%Y-%m-%d_%H%M%S}" + (f"-{n}" if n > 1 else ""))
            folder = root / rel
            try:
                folder.mkdir(parents=True)
                break
            except FileExistsError:
                n += 1
        try:
            (folder / "docx").mkdir()
            snapshot = {k: (list(v) if isinstance(v, list) else str(v) if not isinstance(v, bool) else v)
                        for k, v in flatten(ctx).items()}
            errors, made, used_names, skipped = [], [], set(), []
            rows = []   # (template_name, pdf_name, docx_name, error), written after the files are made
            made_pdf = False
            busy = None     # once a fill got no slot, the rest are not started: one wait per run, not per template
            for t in tpls:
                used = set(filter(None, (t["placeholders"] or "").split(",")))
                if text_missing(used, missing_fields(ctx, used)):
                    skipped.append(t["name"])
                    rows.append((t["name"], None, None, "не е генериран: няма текст (пише се при длъжността)"))
                    continue
                base = f"{_safe_name(t['name'])} - {_safe_name(c['name_cyr'])}"
                if base.lower() in used_names:  # two templates with the same (sanitised) name
                    base = f"{base} ({t['id']})"
                used_names.add(base.lower())
                if pdf_overlay.is_overlay_master(t["filename"]):
                    # a PDF overlay master: the form itself is filled; no Word file, no conversion
                    try:
                        pdf, overflow = pdf_overlay.fill_template(_template_path(t), ctx, folder / f"{base}.pdf")
                        warn = "; ".join(overflow)          # made, but text that does not fit is flagged
                        rows.append((t["name"], pdf.name, "", warn))
                        if warn:
                            errors.append(f"{t['name']}: {warn}")
                        made_pdf = True
                    except Exception as exc:  # noqa: BLE001 - one bad template must not lose the others
                        errors.append(f"{t['name']}: {exc}")
                        rows.append((t["name"], None, None, str(exc)))
                    continue
                out = folder / "docx" / f"{base}.docx"
                if busy is not None:
                    errors.append(f"{t['name']}: {busy}")
                    rows.append((t["name"], None, None, busy))
                    continue
                try:
                    # in a child process with a time (and on Linux memory) limit: the real data may reach a
                    # branch of an uploaded template that the upload check never filled
                    render.fill_docx_bounded(_template_path(t), ctx, out)
                    made.append((t, out))
                except render.FillBusy as exc:
                    busy = str(exc)
                    errors.append(f"{t['name']}: {exc}")
                    rows.append((t["name"], None, None, busy))
                except Exception as exc:
                    errors.append(f"{t['name']}: {exc}")
                    rows.append((t["name"], None, None, str(exc)))
            if not made and not made_pdf and not errors:
                # every template was skipped: no file came out, so this is not a success
                errors.append("няма генериран документ (всички бланки чакат текст при длъжността)")
            pdfs = {}
            if made:
                try:
                    pdfs = render.to_pdf([o for _, o in made], folder)  # may be partial
                except Exception as exc:
                    errors.append(f"PDF: {exc}")
                missing = [t["name"] for t, o in made if o not in pdfs]
                if pdfs and missing:
                    errors.append("няма PDF за: " + ", ".join(missing))
            for t, out in made:
                pdf = pdfs.get(out)
                rows.append((t["name"], pdf.name if pdf else "", f"docx/{out.name}", "" if pdf else "няма PDF"))
            # one short write transaction: the set and its files together, or nothing
            gen_id = d.execute("INSERT INTO generation (case_id, folder, snapshot) VALUES (?,?,?)",
                               (case_id, rel.as_posix(), json.dumps(snapshot, ensure_ascii=False))).lastrowid
            for name, pdf_name, docx_name, error in rows:
                if pdf_name is None:
                    d.execute("INSERT INTO generated_file (generation_id, template_name, error) VALUES (?,?,?)",
                              (gen_id, name, error))
                else:
                    d.execute("INSERT INTO generated_file (generation_id, template_name, pdf_name, docx_name, error)"
                              " VALUES (?,?,?,?,?)", (gen_id, name, pdf_name, docx_name, error))
            d.commit()
        except BaseException:
            # nothing was recorded: the files must not stay on disk outside the history (personal data)
            try:
                if d.in_transaction:
                    d.rollback()
            except Exception:  # noqa: BLE001 - the original error is the one to report
                pass
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return gen_id, errors, skipped

    app.generate_case = generate_case  # used by tests

    @app.get("/generated/<int:gen_id>/<path:name>")
    def generated_file(gen_id, name):
        g = _one("SELECT * FROM generation WHERE id=?", gen_id)
        allowed = {r["pdf_name"] for r in get_db().execute(
            "SELECT pdf_name, docx_name FROM generated_file WHERE generation_id=?", (gen_id,))}
        allowed |= {r["docx_name"] for r in get_db().execute(
            "SELECT docx_name FROM generated_file WHERE generation_id=?", (gen_id,))}
        if name not in allowed - {""}:
            abort(404)
        path = Path(dbm.data_dir()) / "generated" / g["folder"] / name
        return send_file(path, as_attachment=request.args.get("dl") == "1", download_name=Path(name).name)

    @app.get("/generated/<int:gen_id>.zip")
    def generated_zip(gen_id):
        g = _one("SELECT * FROM generation WHERE id=?", gen_id)
        base = Path(dbm.data_dir()) / "generated" / g["folder"]
        buf = io.BytesIO()
        col = "docx_name" if request.args.get("kind") == "docx" else "pdf_name"
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for r in get_db().execute(f"SELECT {col} FROM generated_file WHERE generation_id=? AND {col}<>''",
                                      (gen_id,)):
                z.write(base / r[col], Path(r[col]).name)
        buf.seek(0)
        kind = "word" if col == "docx_name" else "pdf"
        return send_file(buf, mimetype="application/zip", as_attachment=True,
                         download_name=f"dokumenti-{kind}-{g['case_id']}-{Path(g['folder']).name}.zip")

    # ------------------------------------------------------------ templates
    @app.get("/templates")
    def templates():
        d = get_db()
        rows = d.execute("SELECT * FROM doc_template ORDER BY is_active DESC, sort_order, name").fetchall()
        types = d.execute("SELECT * FROM case_type ORDER BY sort_order, name").fetchall()
        links = {(r["case_type_id"], r["template_id"]) for r in d.execute("SELECT * FROM case_type_template")}
        return render_template("templates.html", rows=rows, types=types, links=links)

    def _case_type_ids(values):
        """The ticked case types that exist: anything else in the form (not a number, an unknown id) is left out."""
        known = {r[0] for r in get_db().execute("SELECT id FROM case_type")}
        ids = set()
        for v in values:
            s = str(v).strip()
            if s.isascii() and s.isdigit() and int(s) in known:   # '²' is isdigit() but int() refuses it
                ids.add(int(s))
        return sorted(ids)

    def _docx_unpacked_too_big(path):
        """A .docx is a zip: refuse one whose parts unpack past TEMPLATE_UNZIPPED_MAX before any part is read
        (a small upload can unpack to gigabytes). The sizes are the ones the zip declares; Python's zip reader
        stops at the declared size, so a part can not unpack to more. None when the file may go on."""
        try:
            with zipfile.ZipFile(path) as z:
                infos = z.infolist()
        except (zipfile.BadZipFile, OSError):
            return None                     # not a zip: check_template says what is wrong with it
        total = sum(i.file_size for i in infos)
        if len(infos) > TEMPLATE_PARTS_MAX or total > TEMPLATE_UNZIPPED_MAX:
            return (f"Бланката не е приета: след разархивиране е над {TEMPLATE_UNZIPPED_MAX // (1024 * 1024)} MB "
                    f"или има над {TEMPLATE_PARTS_MAX} части. Отворете я в Word, запишете я отново като .docx "
                    "и я качете пак.")
        return None

    @app.post("/templates/upload")
    def template_upload():
        upload = request.files.get("file")
        name = request.form.get("name", "").strip()
        replace_id = request.form.get("replace_id", type=int)
        if not upload or not upload.filename:
            flash("Изберете Word файл (.docx).", "error")
            return redirect(url_for("templates"))
        if replace_id and pdf_overlay.is_overlay_master(_one("SELECT filename FROM doc_template WHERE id=?",
                                                            replace_id)["filename"]):
            flash("Тази бланка е официален PDF формуляр, попълван по карта на полетата. Не може да се замени с "
                  "Word файл – качете Word файла като нова бланка.", "error")
            return redirect(url_for("templates"))
        if Path(upload.filename).suffix.lower() != ".docx":
            flash("Бланката трябва да е .docx. Стар .doc файл отворете в Word и запишете като .docx.", "error")
            return redirect(url_for("templates"))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "upload.docx"
            upload.save(p)
            too_big = _docx_unpacked_too_big(p)
            if too_big:
                flash(too_big, "error")
                return redirect(url_for("templates"))
            check = render.check_template(p)
            if not check.ok:
                return render_template("template_check.html", check=check, filename=upload.filename,
                                       placeholders=PLACEHOLDERS), 422
            # everything that can refuse the upload runs before the file is copied in
            old = _one("SELECT * FROM doc_template WHERE id=?", replace_id) if replace_id else None
            case_type_ids = [] if replace_id else _case_type_ids(request.form.getlist("case_types"))
            stem = secure_filename(Path(upload.filename).stem) or "blanka"
            fname = f"{datetime.now():%Y%m%d%H%M%S}-{secrets.token_hex(4)}-{stem}.docx"
            dest = Path(dbm.data_dir()) / "templates" / fname
            # exclusive create: never overwrite an existing template file
            with open(p, "rb") as src, open(dest, "xb") as dst:
                shutil.copyfileobj(src, dst)
        d = get_db()
        try:
            if replace_id:
                # keep the old file on disk (history); point the record to the new one
                d.execute("UPDATE doc_template SET filename=?, placeholders=?, uploaded_at=datetime('now','localtime'),"
                          " name=? WHERE id=?", (fname, ",".join(sorted(check.used)), name or old["name"], replace_id))
            else:
                tid = d.execute("INSERT INTO doc_template (name, filename, placeholders) VALUES (?,?,?)",
                                (name or Path(upload.filename).stem, fname, ",".join(sorted(check.used)))).lastrowid
                for ct in case_type_ids:
                    d.execute("INSERT OR IGNORE INTO case_type_template VALUES (?,?)", (ct, tid))
            d.commit()
        except BaseException:
            d.rollback()                    # no record points to the new file: do not leave it behind
            dest.unlink(missing_ok=True)
            raise
        flash(f"Бланката е качена. Намерени полета: {len(check.used)}.", "ok")
        return redirect(url_for("templates"))

    @app.post("/templates/<int:tid>/settings")
    def template_settings(tid):
        d = get_db()
        _one("SELECT id FROM doc_template WHERE id=?", tid)
        iso = lambda k: ",".join(sorted(_iso_set(request.form.get(k, ""))))  # noqa: E731
        d.execute("UPDATE doc_template SET name=?, is_active=?, sort_order=?, countries=?, exclude_countries=?,"
                  " for_interview=? WHERE id=?",
                  (request.form.get("name", "").strip() or "Бланка", 1 if request.form.get("is_active") else 0,
                   request.form.get("sort_order", type=int) or 100, iso("countries"), iso("exclude_countries"),
                   1 if request.form.get("for_interview") else 0, tid))
        d.execute("DELETE FROM case_type_template WHERE template_id=?", (tid,))
        for ct in _case_type_ids(request.form.getlist("case_types")):
            d.execute("INSERT OR IGNORE INTO case_type_template VALUES (?,?)", (ct, tid))
        d.commit()
        flash("Настройките на бланката са записани.", "ok")
        return redirect(url_for("templates"))

    @app.get("/templates/<int:tid>/download")
    def template_download(tid):
        t = _one("SELECT * FROM doc_template WHERE id=?", tid)
        ext = Path(t["filename"]).suffix.lower() or ".docx"     # a PDF overlay master downloads as the PDF
        return send_file(_template_path(t), as_attachment=True, download_name=f"{_safe_name(t['name'])}{ext}",
                         mimetype="application/pdf" if ext == ".pdf" else None)

    @app.get("/placeholders")
    def placeholders():
        return render_template("placeholders.html", placeholders=PLACEHOLDERS, list_fields=LIST_FIELDS)

    # ------------------------------------------------------------ case types & countries
    @app.route("/case-types", methods=["GET", "POST"])
    def case_types():
        d = get_db()
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            if name:
                family = request.form.get("pipeline_family", pipeline.FAMILY_SC)
                if family not in pipeline.FAMILY_LABELS:
                    family = pipeline.FAMILY_SC
                d.execute("INSERT INTO case_type (name, legal_ground, residence_period, is_extension, sort_order,"
                          " pipeline_family) VALUES (?,?,?,?,?,?)",
                          (name, request.form.get("legal_ground", "").strip(),
                           request.form.get("residence_period", "").strip(),
                           1 if request.form.get("is_extension") else 0, 100, family))
                d.commit()
                flash("Видът случай е добавен.", "ok")
            return redirect(url_for("case_types"))
        return render_template("case_types.html",
                               rows=d.execute("SELECT * FROM case_type ORDER BY sort_order, name").fetchall(),
                               families=pipeline.FAMILY_LABELS)

    @app.post("/case-types/<int:ctid>")
    def case_type_save(ctid):
        _one("SELECT id FROM case_type WHERE id=?", ctid)
        family = request.form.get("pipeline_family", pipeline.FAMILY_SC)
        _update("case_type", ctid, {
            "name": request.form.get("name", "").strip() or "Без име",
            "legal_ground": request.form.get("legal_ground", "").strip(),
            "residence_period": request.form.get("residence_period", "").strip(),
            "is_extension": 1 if request.form.get("is_extension") else 0,
            "pipeline_family": family if family in pipeline.FAMILY_LABELS else pipeline.FAMILY_SC,
        }, touch=False)
        flash("Видът случай е записан.", "ok")
        return redirect(url_for("case_types"))

    @app.route("/countries", methods=["GET", "POST"])
    def countries():
        if request.method == "POST":
            try:
                data = forms.parse_form(forms.COUNTRY, request.form)
                data["iso3"] = data["iso3"].upper() or None
                cid = request.form.get("id", type=int)
                if cid:
                    _update("country", cid, data, touch=False)
                else:
                    _insert("country", data)
                flash("Държавата е записана.", "ok")
            except forms.FormError as exc:
                flash(str(exc), "error")
            return redirect(url_for("countries"))
        return render_template("countries.html", rows=_countries(), fields=forms.COUNTRY)

    # ------------------------------------------------------------ import
    @app.route("/import", methods=["GET", "POST"])
    def import_page():
        from . import importer
        summary = None
        date_format = request.form.get("date_format", "") if request.method == "POST" else ""
        if date_format not in importer.DATE_FORMATS:
            date_format = ""
        if request.method == "POST":
            upload = request.files.get("file")
            if not upload or not upload.filename.lower().endswith(".csv"):
                flash("Изберете CSV файл, свален от Airtable.", "error")
            else:
                with tempfile.TemporaryDirectory() as tmp:
                    p = Path(tmp) / "import.csv"
                    upload.save(p)
                    try:
                        records = importer.read_csv(p)
                        stats = importer.import_records(get_db(), records, date_format=date_format or None)
                        summary = f"Прочетени записи: {len(records)}\n" + stats.summary()
                    except (UnicodeDecodeError, Exception) as exc:  # bad encoding / not a CSV
                        get_db().rollback()
                        flash(f"Импортът не успя, нищо не е записано: {exc}", "error")
        return render_template("import.html", summary=summary, date_format=date_format)


def _iso_to_bg(iso):
    from .grammar import fmt_date
    return fmt_date(iso) if iso else ""
