"""Комуникация: масова и индивидуална имейл комуникация към работници и работодатели.

Работи еднакво в DocAutomate (Стаф Консултинг) и Стаф Мениджмънт (LEASING=True), като в Стаф Мениджмънт
добавя филтри за самопопълнен въпросник (intake), статус на наемане (резервации/разпределения) и медия
(видео/CV), както и персоналния шаблон {{intake_link}} за директни покани към /intake/<token>.
"""
from __future__ import annotations

import csv
import html
import io
import json
import mimetypes
import re
import sqlite3
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import (
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

from . import auth, db as dbm, mailer, portal
from . import schedule as sched
from .db import connect as db_connect, get_db, step_done
from .grammar import fmt_date
from .sm_import import norm_passport

SCHEMA = """
CREATE TABLE IF NOT EXISTS comm_template (
    id INTEGER PRIMARY KEY,
    key TEXT UNIQUE,
    name TEXT NOT NULL,
    audience TEXT NOT NULL DEFAULT 'all' CHECK (audience IN ('workers', 'employers', 'all')),
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS comm_campaign (
    id INTEGER PRIMARY KEY,
    audience TEXT NOT NULL CHECK (audience IN ('workers', 'employers')),
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    template_id INTEGER REFERENCES comm_template(id) ON DELETE SET NULL,
    filter_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'sending', 'done', 'partial', 'failed')),
    total_count INTEGER NOT NULL DEFAULT 0,
    sent_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    skipped_count INTEGER NOT NULL DEFAULT 0,
    created_by_id INTEGER,
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS comm_recipient (
    id INTEGER PRIMARY KEY,
    campaign_id INTEGER NOT NULL REFERENCES comm_campaign(id) ON DELETE CASCADE,
    entity_type TEXT NOT NULL CHECK (entity_type IN ('candidate', 'employer')),
    entity_id INTEGER NOT NULL,
    recipient_name TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    rendered_subject TEXT NOT NULL DEFAULT '',
    rendered_html TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'sent', 'failed', 'skipped')),
    error TEXT NOT NULL DEFAULT '',
    mail_log_id INTEGER,
    sent_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_comm_recipient_campaign ON comm_recipient(campaign_id, status);
CREATE INDEX IF NOT EXISTS ix_comm_recipient_entity ON comm_recipient(entity_type, entity_id, status, sent_at);

CREATE TABLE IF NOT EXISTS comm_attachment (
    id INTEGER PRIMARY KEY,
    campaign_id INTEGER NOT NULL REFERENCES comm_campaign(id) ON DELETE CASCADE,
    stored_name TEXT NOT NULL,
    original_name TEXT NOT NULL,
    mime TEXT NOT NULL DEFAULT 'application/octet-stream',
    size INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_comm_attachment_campaign ON comm_attachment(campaign_id);
"""

MAX_ATTACH_BYTES = 10 * 1024 * 1024
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
_URL_RE = re.compile(r"(https?://[^\s<>'\"]+)")
_CYR_TO_LAT = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ж": "zh", "з": "z",
    "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p",
    "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts", "ч": "ch",
    "ш": "sh", "щ": "sht", "ъ": "a", "ь": "", "ю": "yu", "я": "ya",
})


def _cyr_to_lat(text: str) -> str:
    return (text or "").casefold().translate(_CYR_TO_LAT)


def _matches_query(q: str, fields: list) -> bool:
    """Case-insensitive Unicode + Cyrillic->Latin token search across multiple row fields."""
    tokens = [t.strip() for t in (q or "").split() if t.strip()]
    if not tokens:
        return True
    hay_cf = " ".join(str(x or "") for x in fields).casefold()
    hay_lat = _cyr_to_lat(hay_cf)
    for tok in tokens:
        t_cf = tok.casefold()
        t_lat = _cyr_to_lat(t_cf)
        if t_cf not in hay_cf and (not t_lat or t_lat not in hay_lat):
            return False
    return True

STARTER_TEMPLATES = (
    (
        "worker_intake_invite",
        "Покана за профил и въпросник (CV)",
        "workers",
        "Профил и документи — {{name_lat}}",
        "Здравейте {{name_lat}},\n\n"
        "Моля, попълнете или проверете данните си за {{employer}} ({{position}}).\n"
        "Персонална връзка за въпросника:\n{{intake_link}}\n\n"
        "При въпроси пишете в отговор на това писмо.\nПоздрави",
    ),
    (
        "worker_visa_interview",
        "Напомняне за интервю за виза",
        "workers",
        "Напомняне за интервю за виза — {{name_lat}}",
        "Здравейте {{name_lat}},\n\n"
        "Датата за Вашето интервю за виза е {{interview_date}} "
        "(работодател: {{employer}}, текущ етап: {{status}}).\n"
        "Моля, подгответе всички оригинални документи.\n\nПоздрави",
    ),
    (
        "employer_status_update",
        "Справка до работодател за кандидати",
        "employers",
        "Справка за кандидати — {{employer}}",
        "Здравейте,\n\n"
        "Изпращаме актуална информация относно кандидатите за {{employer}}.\n"
        "При въпроси или нужда от допълнително съдействие оставаме на разположение.\n\nПоздрави",
    ),
)


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    if not step_done(conn, "comm_seed_templates_v1"):
        for key, name, audience, subject, body in STARTER_TEMPLATES:
            conn.execute(
                "INSERT OR IGNORE INTO comm_template (key, name, audience, subject, body, created_by)"
                " VALUES (?,?,?,?,?,'система')",
                (key, name, audience, subject, body),
            )


def _comm_dir() -> Path:
    p = Path(current_app.config["DATA_DIR"]) / "comm"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _is_leasing() -> bool:
    return bool(current_app.config.get("LEASING"))


def _valid_email(value: str | None) -> str:
    addr = (value or "").strip()
    return addr if _EMAIL_RE.match(addr) else ""


def _one_line(value: str | None) -> str:
    return " ".join(str(value or "").split())


def _safe_filename(name: str) -> str:
    base = Path(name or "file").name
    cleaned = re.sub(r"[^A-Za-z0-9._\-\u0400-\u04FF ]+", "_", base).strip()
    return cleaned or "attachment"


def _base_url(conn: sqlite3.Connection) -> str:
    u = (mailer.settings(conn).get("base_url") or "").strip().rstrip("/")
    if u:
        return u
    try:
        if request.host_url:
            return request.host_url.rstrip("/")
    except RuntimeError:
        pass
    return ""


def _render_text(template_str: str, ctx: dict[str, str]) -> str:
    def _sub(match: re.Match) -> str:
        key = match.group(1).strip()
        return ctx.get(key, "")

    return re.sub(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}", _sub, template_str or "")


def _body_to_html(text: str) -> str:
    escaped = html.escape(text or "")
    linked = _URL_RE.sub(lambda m: f'<a href="{m.group(1)}" style="color:#1b6ec2;">{m.group(1)}</a>', escaped)
    paras = [p.replace("\n", "<br>") for p in linked.split("\n\n")]
    return "".join(f'<p style="margin:0 0 12px;line-height:1.55;">{p}</p>' for p in paras if p.strip())


def _render_email_html(conn: sqlite3.Connection, subject: str, body_text: str) -> str:
    brand_name = "Стаф Мениджмънт" if _is_leasing() else "Стаф Консултинг"
    accent = "#C8102E" if _is_leasing() else "#1d4ed8"
    return render_template(
        "comm_mail.html",
        subject=subject,
        body_html=_body_to_html(body_text),
        brand_name=brand_name,
        accent=accent,
    )


def _worker_context(row: dict, intake_link: str = "") -> dict[str, str]:
    return {
        "name_lat": row.get("name_lat") or row.get("name_cyr") or "",
        "name_cyr": row.get("name_cyr") or row.get("name_lat") or "",
        "employer": row.get("employer_name") or "",
        "position": row.get("position_title") or "",
        "status": row.get("status") or "",
        "visa_type": row.get("visa_type") or "",
        "passport_no": row.get("passport_no") or "",
        "interview_date": fmt_date(row.get("visa_interview_date")) if row.get("visa_interview_date") else "",
        "residence_until": fmt_date(row.get("residence_until")) if row.get("residence_until") else "",
        "intake_link": intake_link,
    }


def _employer_context(row: dict) -> dict[str, str]:
    return {
        "name_lat": row.get("rep_name_en") or row.get("rep_name") or row.get("name") or "",
        "name_cyr": row.get("rep_name") or row.get("name") or "",
        "employer": row.get("name") or "",
        "position": "",
        "status": "",
        "visa_type": "",
        "passport_no": "",
        "interview_date": "",
        "residence_until": "",
        "intake_link": "",
    }


def _parse_multi_int(values: list[str]) -> tuple[list[int], bool]:
    ids: list[int] = []
    has_none = False
    for v in values:
        v = (v or "").strip()
        if not v:
            continue
        if v == "none":
            has_none = True
        elif v.isdigit():
            ids.append(int(v))
    return ids, has_none


def query_workers(conn: sqlite3.Connection, params, leasing: bool) -> tuple[list[dict], dict]:
    """Return matching workers plus current parsed filter dictionary."""
    f = {
        "country": [v for v in params.getlist("country") if v],
        "status": [v for v in params.getlist("status") if v],
        "exclude_new_refused": params.get("exclude_new_refused", "") == "1",
        "employer": [v for v in params.getlist("employer") if v],
        "position": [v for v in params.getlist("position") if v],
        "visa_type": [v for v in params.getlist("visa_type") if v],
        "contact": [v for v in params.getlist("contact") if v],
        "assigned": [v for v in params.getlist("assigned") if v],
        "gender": (params.get("gender") or "").strip(),
        "stage_preset": (params.get("stage_preset") or "").strip(),
        "email_state": (params.get("email_state") or "all").strip(),
        "q": (params.get("q") or "").strip(),
        "intake_status": (params.get("intake_status") or "").strip() if leasing else "",
        "lease_state": (params.get("lease_state") or "").strip() if leasing else "",
        "media_filter": (params.get("media_filter") or "").strip() if leasing else "",
    }

    where = ["1=1"]
    args: list = []

    c_ids, c_none = _parse_multi_int(f["country"])
    if c_ids or c_none:
        parts = []
        if c_ids:
            parts.append(f"c.citizenship_id IN ({','.join('?' * len(c_ids))})")
            args.extend(c_ids)
        if c_none:
            parts.append("c.citizenship_id IS NULL")
        where.append("(" + " OR ".join(parts) + ")")

    if f["status"]:
        where.append(f"c.status IN ({','.join('?' * len(f['status']))})")
        args.extend(f["status"])
    if f["exclude_new_refused"]:
        where.append("c.status NOT IN ('Нов', 'Отказ')")

    e_ids, e_none = _parse_multi_int(f["employer"])
    if e_ids or e_none:
        parts = []
        if e_ids:
            parts.append(f"c.employer_id IN ({','.join('?' * len(e_ids))})")
            args.extend(e_ids)
        if e_none:
            parts.append("c.employer_id IS NULL")
        where.append("(" + " OR ".join(parts) + ")")

    p_ids, p_none = _parse_multi_int(f["position"])
    if p_ids or p_none:
        parts = []
        if p_ids:
            parts.append(f"c.position_id IN ({','.join('?' * len(p_ids))})")
            args.extend(p_ids)
        if p_none:
            parts.append("c.position_id IS NULL")
        where.append("(" + " OR ".join(parts) + ")")

    if f["visa_type"]:
        where.append(f"c.visa_type IN ({','.join('?' * len(f['visa_type']))})")
        args.extend(f["visa_type"])

    if f["contact"]:
        where.append(f"trim(c.contact) IN ({','.join('?' * len(f['contact']))})")
        args.extend(f["contact"])

    u_ids, u_none = _parse_multi_int(f["assigned"])
    if u_ids or u_none:
        parts = []
        if u_ids:
            parts.append(f"c.assigned_user_id IN ({','.join('?' * len(u_ids))})")
            args.extend(u_ids)
        if u_none:
            parts.append("c.assigned_user_id IS NULL")
        where.append("(" + " OR ".join(parts) + ")")

    if f["gender"] in ("M", "F"):
        where.append("c.gender=?")
        args.append(f["gender"])

    today = date.today().isoformat()
    in_30 = (date.today() + timedelta(days=30)).isoformat()
    in_60 = (date.today() + timedelta(days=60)).isoformat()
    if f["stage_preset"] == "upcoming_interview":
        where.append("coalesce(c.visa_interview_date,'') >= ? AND c.visa_interview_date <= ?")
        args.extend([today, in_30])
    elif f["stage_preset"] == "expiring_residence":
        where.append("coalesce(c.residence_until,'') >= ? AND c.residence_until <= ?")
        args.extend([today, in_60])
    elif f["stage_preset"] == "arrived_no_lk":
        where.append("coalesce(c.arrival_date,'') <> '' AND coalesce(c.lk_pickup_date,'') = ''")
    elif f["stage_preset"] == "has_permit_no_visa":
        where.append("coalesce(c.permit_date,'') <> '' AND coalesce(c.visa_date,'') = ''")

    if f["email_state"] == "has":
        where.append("trim(coalesce(c.email,'')) <> ''")
    elif f["email_state"] == "missing":
        where.append("trim(coalesce(c.email,'')) = ''")

    sm_joins = ""
    sm_cols = ", '' AS intake_status, '' AS sm_video_file, '' AS sm_cv_file, 0 AS sm_inactive, 0 AS active_assigned, 0 AS pending_res"
    if leasing:
        sm_joins = (
            " LEFT JOIN a3_worker w ON w.candidate_id=c.id"
            " LEFT JOIN a3_worker_intake wi ON wi.id=("
            "   SELECT wi2.id FROM a3_worker_intake wi2 WHERE wi2.candidate_id=c.id ORDER BY wi2.id DESC LIMIT 1"
            " )"
        )
        sm_cols = (
            ", coalesce(wi.status,'') AS intake_status"
            ", coalesce(w.video_file,'') AS sm_video_file"
            ", coalesce(w.cv_file,'') AS sm_cv_file"
            ", coalesce(w.inactive,0) AS sm_inactive"
            ", EXISTS(SELECT 1 FROM a2_assignment a WHERE a.candidate_id=c.id"
            "         AND (a.end_date IS NULL OR a.end_date='' OR a.end_date >= date('now','localtime'))) AS active_assigned"
            ", EXISTS(SELECT 1 FROM a3_reservation r WHERE r.candidate_id=c.id AND r.status='pending') AS pending_res"
        )
        if f["intake_status"] == "none":
            where.append("wi.id IS NULL")
        elif f["intake_status"] in ("pending", "submitted", "approved", "rejected"):
            where.append("wi.status=?")
            args.append(f["intake_status"])

        if f["lease_state"] == "inactive":
            where.append("coalesce(w.inactive,0) = 1")
        elif f["lease_state"] == "reserved":
            where.append("EXISTS(SELECT 1 FROM a3_reservation r WHERE r.candidate_id=c.id AND r.status='pending')")
        elif f["lease_state"] == "assigned":
            where.append(
                "EXISTS(SELECT 1 FROM a2_assignment a WHERE a.candidate_id=c.id"
                " AND (a.end_date IS NULL OR a.end_date='' OR a.end_date >= date('now','localtime')))"
            )
        elif f["lease_state"] == "free":
            where.append(
                "coalesce(w.inactive,0)=0"
                " AND NOT EXISTS(SELECT 1 FROM a3_reservation r WHERE r.candidate_id=c.id AND r.status='pending')"
                " AND NOT EXISTS(SELECT 1 FROM a2_assignment a WHERE a.candidate_id=c.id"
                "                AND (a.end_date IS NULL OR a.end_date='' OR a.end_date >= date('now','localtime')))"
            )

        if f["media_filter"] == "has_video":
            where.append("(trim(coalesce(w.video_file,'')) <> '' OR trim(coalesce(w.video_url,'')) <> '')")
        elif f["media_filter"] == "no_video":
            where.append("trim(coalesce(w.video_file,'')) = '' AND trim(coalesce(w.video_url,'')) = ''")
        elif f["media_filter"] == "has_cv":
            where.append("trim(coalesce(w.cv_file,'')) <> ''")
        elif f["media_filter"] == "no_cv":
            where.append("trim(coalesce(w.cv_file,'')) = ''")

    sql = (
        "SELECT c.id, c.ref_no, c.name_cyr, c.name_lat, c.email, c.phone, c.passport_no, c.gender,"
        " c.status, c.visa_type, c.contact, c.visa_interview_date, c.residence_until,"
        " coalesce(co.name,'') AS country_name,"
        " coalesce(e.name,'') AS employer_name,"
        " coalesce(p.title,'') AS position_title,"
        " coalesce(u.full_name, u.username, '') AS assigned_name"
        f"{sm_cols}"
        " FROM candidate c"
        " LEFT JOIN country co ON co.id=c.citizenship_id"
        " LEFT JOIN employer e ON e.id=c.employer_id"
        " LEFT JOIN position p ON p.id=c.position_id"
        " LEFT JOIN app_user u ON u.id=c.assigned_user_id"
        f"{sm_joins}"
        f" WHERE {' AND '.join(where)}"
        " ORDER BY coalesce(nullif(trim(c.name_lat),''), c.name_cyr) COLLATE NOCASE, c.id"
    )
    rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
    if f["q"]:
        rows = [
            r for r in rows
            if _matches_query(f["q"], [
                r.get("name_cyr"), r.get("name_lat"), r.get("passport_no"), r.get("email"),
                r.get("phone"), r.get("employer_name"), r.get("position_title"),
                r.get("country_name"), r.get("status"), r.get("visa_type"), r.get("ref_no"),
            ])
        ]
    for r in rows:
        r["valid_email"] = _valid_email(r.get("email"))
    return rows, f


def query_employers(conn: sqlite3.Connection, params, leasing: bool) -> tuple[list[dict], dict]:
    f = {
        "emp_filter": (params.get("emp_filter") or "all").strip(),
        "email_state": (params.get("email_state") or "all").strip(),
        "q": (params.get("q") or "").strip(),
    }
    where = ["1=1"]
    args: list = []

    if f["emp_filter"] == "has_workers":
        where.append("EXISTS(SELECT 1 FROM candidate c WHERE c.employer_id=e.id)")
    elif f["emp_filter"] == "has_cases":
        where.append('EXISTS(SELECT 1 FROM "case" cs WHERE cs.employer_id=e.id)')
    elif leasing and f["emp_filter"] == "has_reservations":
        where.append("EXISTS(SELECT 1 FROM a3_reservation r WHERE r.employer_id=e.id AND r.status IN ('pending','confirmed'))")
    elif leasing and f["emp_filter"] == "unpaid_invoices":
        where.append(
            "EXISTS(SELECT 1 FROM a3_invoice inv WHERE inv.employer_id=e.id"
            " AND inv.status IN ('proforma','approved','issued')"
            " AND CAST(inv.gross AS REAL) > coalesce((SELECT sum(CAST(pay.amount AS REAL)) FROM a3_payment pay WHERE pay.invoice_id=inv.id), 0) + 0.005)"
        )

    if f["email_state"] == "has":
        where.append("trim(coalesce(e.email,'')) <> ''")
    elif f["email_state"] == "missing":
        where.append("trim(coalesce(e.email,'')) = ''")

    extra_cols = ""
    if leasing:
        extra_cols = (
            ", (SELECT count(*) FROM a3_reservation r WHERE r.employer_id=e.id AND r.status IN ('pending','confirmed')) AS res_count"
            ", (SELECT count(*) FROM a3_invoice inv WHERE inv.employer_id=e.id"
            "   AND inv.status IN ('proforma','approved','issued')"
            "   AND CAST(inv.gross AS REAL) > coalesce((SELECT sum(CAST(pay.amount AS REAL)) FROM a3_payment pay WHERE pay.invoice_id=inv.id), 0) + 0.005) AS unpaid_count"
        )
    else:
        extra_cols = ", 0 AS res_count, 0 AS unpaid_count"

    sql = (
        "SELECT e.id, e.ref_no, e.name, e.eik, e.rep_name, e.rep_name_en, e.phone, e.email,"
        " (SELECT count(*) FROM candidate c WHERE c.employer_id=e.id) AS worker_count,"
        ' (SELECT count(*) FROM "case" cs WHERE cs.employer_id=e.id) AS case_count'
        f"{extra_cols}"
        " FROM employer e"
        f" WHERE {' AND '.join(where)}"
        " ORDER BY e.name COLLATE NOCASE, e.id"
    )
    rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
    if f["q"]:
        rows = [
            r for r in rows
            if _matches_query(f["q"], [
                r.get("name"), r.get("eik"), r.get("email"), r.get("rep_name"),
                r.get("rep_name_en"), r.get("phone"), r.get("ref_no"),
            ])
        ]
    for r in rows:
        r["valid_email"] = _valid_email(r.get("email"))
    return rows, f


def _filter_choices(conn: sqlite3.Connection, leasing: bool) -> dict:
    countries = conn.execute("SELECT id, name FROM country ORDER BY name").fetchall()
    employers = conn.execute("SELECT id, name FROM employer ORDER BY name COLLATE NOCASE").fetchall()
    positions = conn.execute(
        "SELECT p.id, p.title, coalesce(e.name,'') AS employer_name"
        " FROM position p LEFT JOIN employer e ON e.id=p.employer_id"
        " ORDER BY p.title COLLATE NOCASE, e.name COLLATE NOCASE"
    ).fetchall()
    contacts = [
        r[0]
        for r in conn.execute("SELECT DISTINCT trim(contact) FROM candidate WHERE trim(contact)<>'' ORDER BY 1").fetchall()
    ]
    users = auth.active_users()
    statuses = sched.worker_statuses()
    extra_db_statuses = [
        r[0]
        for r in conn.execute("SELECT DISTINCT status FROM candidate WHERE status<>''").fetchall()
        if r[0] not in statuses
    ]
    all_statuses = list(statuses) + [s for s in sched.EXTRA_STATUSES if s not in statuses] + [
        s for s in extra_db_statuses if s not in sched.EXTRA_STATUSES
    ]
    return {
        "countries": countries,
        "employers": employers,
        "positions": positions,
        "contacts": contacts,
        "users": users,
        "statuses": all_statuses,
        "visa_types": dbm.VISA_TYPES,
        "leasing": leasing,
    }


def _load_target_rows(conn: sqlite3.Connection, audience: str, ids: list[int], leasing: bool) -> list[dict]:
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    if audience == "employers":
        rows = conn.execute(
            f"SELECT id, ref_no, name, eik, rep_name, rep_name_en, phone, email FROM employer WHERE id IN ({marks})"
            " ORDER BY name COLLATE NOCASE, id",
            ids,
        ).fetchall()
        out = [dict(r) for r in rows]
        for r in out:
            r["recipient_name"] = r["name"]
            r["valid_email"] = _valid_email(r["email"])
        return out

    rows = conn.execute(
        f"SELECT c.id, c.ref_no, c.name_cyr, c.name_lat, c.email, c.passport_no, c.status, c.visa_type,"
        " c.visa_interview_date, c.residence_until,"
        " coalesce(e.name,'') AS employer_name, coalesce(p.title,'') AS position_title"
        " FROM candidate c LEFT JOIN employer e ON e.id=c.employer_id LEFT JOIN position p ON p.id=c.position_id"
        f" WHERE c.id IN ({marks})"
        " ORDER BY coalesce(nullif(trim(c.name_lat),''), c.name_cyr) COLLATE NOCASE, c.id",
        ids,
    ).fetchall()
    out = [dict(r) for r in rows]
    for r in out:
        r["recipient_name"] = r["name_lat"] or r["name_cyr"] or f"#{r['id']}"
        r["valid_email"] = _valid_email(r["email"])
    return out


def _recent_duplicate(conn: sqlite3.Connection, entity_type: str, entity_id: int, rendered_subject: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM comm_recipient WHERE entity_type=? AND entity_id=? AND status='sent'"
        " AND lower(rendered_subject)=lower(?) AND sent_at >= datetime('now','localtime','-1 day') LIMIT 1",
        (entity_type, entity_id, rendered_subject),
    ).fetchone()
    return row is not None


def _deliver_campaign(app, campaign_id: int, delay_sec: float = 0.5) -> None:
    """Deliver all queued recipients of campaign_id cleanly outside request lifecycle."""
    with app.app_context():
        conn = db_connect(Path(app.config["DATABASE"]))
        try:
            conn.execute("UPDATE comm_campaign SET status='sending' WHERE id=?", (campaign_id,))
            conn.commit()

            att_rows = conn.execute(
                "SELECT stored_name, original_name, mime FROM comm_attachment WHERE campaign_id=? ORDER BY id",
                (campaign_id,),
            ).fetchall()
            attachments: list[tuple[str, bytes, str]] = []
            cdir = _comm_dir()
            for a in att_rows:
                fp = cdir / a["stored_name"]
                if fp.is_file():
                    attachments.append((a["original_name"], fp.read_bytes(), a["mime"] or "application/octet-stream"))

            queued = conn.execute(
                "SELECT id, email, rendered_subject, rendered_html FROM comm_recipient"
                " WHERE campaign_id=? AND status='queued' ORDER BY id",
                (campaign_id,),
            ).fetchall()

            for idx, rec in enumerate(queued):
                ok, err = mailer.deliver(
                    conn,
                    [rec["email"]],
                    rec["rendered_subject"],
                    rec["rendered_html"],
                    kind="comm",
                    period=f"camp-{campaign_id}-rec-{rec['id']}",
                    attachments=attachments or None,
                )
                log_row = conn.execute("SELECT max(id) FROM mail_log WHERE period=?",
                                       (f"camp-{campaign_id}-rec-{rec['id']}",)).fetchone()
                mail_log_id = log_row[0] if log_row else None
                if ok:
                    conn.execute(
                        "UPDATE comm_recipient SET status='sent', error='', mail_log_id=?,"
                        " sent_at=datetime('now','localtime') WHERE id=?",
                        (mail_log_id, rec["id"]),
                    )
                else:
                    conn.execute(
                        "UPDATE comm_recipient SET status='failed', error=?, mail_log_id=? WHERE id=?",
                        ((err or "Грешка при изпращане")[:500], mail_log_id, rec["id"]),
                    )
                _refresh_campaign_counts(conn, campaign_id)
                conn.commit()
                if delay_sec > 0 and idx + 1 < len(queued):
                    time.sleep(delay_sec)

            _finalize_campaign(conn, campaign_id)
            conn.commit()
        finally:
            conn.close()


def _refresh_campaign_counts(conn: sqlite3.Connection, campaign_id: int) -> None:
    row = conn.execute(
        "SELECT"
        " sum(CASE WHEN status='sent' THEN 1 ELSE 0 END) AS s,"
        " sum(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS f,"
        " sum(CASE WHEN status='skipped' THEN 1 ELSE 0 END) AS k,"
        " count(*) AS t"
        " FROM comm_recipient WHERE campaign_id=?",
        (campaign_id,),
    ).fetchone()
    conn.execute(
        "UPDATE comm_campaign SET total_count=?, sent_count=?, failed_count=?, skipped_count=? WHERE id=?",
        (row["t"] or 0, row["s"] or 0, row["f"] or 0, row["k"] or 0, campaign_id),
    )


def _finalize_campaign(conn: sqlite3.Connection, campaign_id: int) -> None:
    _refresh_campaign_counts(conn, campaign_id)
    row = conn.execute("SELECT total_count, sent_count, failed_count, skipped_count FROM comm_campaign WHERE id=?",
                       (campaign_id,)).fetchone()
    if not row:
        return
    if row["failed_count"] and (row["sent_count"] or row["skipped_count"]):
        status = "partial"
    elif row["failed_count"]:
        status = "failed"
    else:
        status = "done"
    conn.execute(
        "UPDATE comm_campaign SET status=?, finished_at=datetime('now','localtime') WHERE id=?",
        (status, campaign_id),
    )


def _decode_csv_or_text(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_email_and_key(line_cells: list[str]) -> tuple[str, str, str]:
    """Extract (email, passport_hint, name_hint) from one CSV row or freeform line."""
    email = ""
    others: list[str] = []
    for cell in line_cells:
        c = (cell or "").strip()
        if not c:
            continue
        m = re.search(r"([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})", c)
        if m and not email:
            email = m.group(1).strip()
            rem = c.replace(m.group(0), "").replace("<", "").replace(">", "").strip(" ,;\t")
            if rem:
                others.append(rem)
        else:
            others.append(c)
    passport_hint = ""
    name_hint = ""
    for item in others:
        np = norm_passport(item)
        if 5 <= len(np) <= 15 and any(ch.isdigit() for ch in np) and not passport_hint and " " not in item.strip():
            passport_hint = np
        elif not re.fullmatch(r"\d{1,3}", item.strip()) and not name_hint:
            name_hint = item.strip()
    return email, passport_hint, name_hint


def _import_candidate_emails(conn: sqlite3.Connection, raw_text: str, file_bytes: bytes | None) -> tuple[int, int, int]:
    """Match rows from CSV or pasted lines to candidates by passport or name and update email."""
    text = _decode_csv_or_text(file_bytes) if file_bytes else (raw_text or "")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return 0, 0, 0

    candidates = [dict(r) for r in conn.execute("SELECT id, name_lat, name_cyr, passport_no, email, ref_no FROM candidate").fetchall()]
    by_pp: dict[str, list[dict]] = {}
    by_name: dict[str, list[dict]] = {}
    for c in candidates:
        pp = norm_passport(c.get("passport_no"))
        if pp:
            by_pp.setdefault(pp, []).append(c)
        for k in ("name_lat", "name_cyr"):
            nm = " ".join((c.get(k) or "").lower().split())
            if nm:
                by_name.setdefault(nm, []).append(c)

    sample = "\n".join(lines[:5])
    delimiter = ";" if sample.count(";") > sample.count(",") else ("\t" if "\t" in sample else ",")
    reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter)

    matched = 0
    updated = 0
    unmatched = 0
    for idx, row in enumerate(reader):
        if idx == 0 and any(h.strip().lower() in {"name", "имейл", "email", "passport", "паспорт", "pp no.", "invitation"} for h in row):
            continue
        email, pp_hint, name_hint = _extract_email_and_key(row)
        if not _valid_email(email):
            unmatched += 1
            continue
        target = None
        if pp_hint and len(by_pp.get(pp_hint, [])) == 1:
            target = by_pp[pp_hint][0]
        elif name_hint:
            nm_key = " ".join(name_hint.lower().split())
            uniq = {c["id"]: c for c in by_name.get(nm_key, [])}
            if len(uniq) == 1:
                target = next(iter(uniq.values()))
        if not target:
            unmatched += 1
            continue
        matched += 1
        old_email = (target.get("email") or "").strip()
        if old_email != email:
            conn.execute("UPDATE candidate SET email=?, updated_at=datetime('now','localtime') WHERE id=?", (email, target["id"]))
            auth.log_changes("candidate", target["id"], target, {"email": email})
            updated += 1
    conn.commit()
    return matched, updated, unmatched


def _render_recipient_message(conn: sqlite3.Connection, audience: str, row: dict,
                              subject_tpl: str, body_tpl: str, leasing: bool,
                              create_intake: bool) -> tuple[str, str, str]:
    base = _base_url(conn)
    intake_link = ""
    if leasing and audience == "workers" and ("intake_link" in body_tpl or "intake_link" in subject_tpl):
        if create_intake:
            from . import lease_intake
            u = auth.current_user()
            _, raw_token = lease_intake.create_invite(
                conn,
                candidate_id=row["id"],
                email=row["valid_email"],
                valid_days=30,
                created_by=(u["full_name"] or u["username"]) if u else "",
            )
            intake_link = f"{base}/intake/{raw_token}" if base else f"/intake/{raw_token}"
        else:
            intake_link = f"{base}/intake/<персонална-връзка>" if base else "/intake/<персонална-връзка>"
    ctx = _employer_context(row) if audience == "employers" else _worker_context(row, intake_link=intake_link)
    subj = _one_line(_render_text(subject_tpl, ctx))
    body = _render_text(body_tpl, ctx)
    html_out = _render_email_html(conn, subj, body)
    return subj, html_out, body


def register(app) -> None:
    @app.route("/communications")
    def communications():
        d = get_db()
        leasing = _is_leasing()
        audience = request.args.get("audience", "workers")
        if audience not in ("workers", "employers"):
            audience = "workers"

        if audience == "employers":
            rows, filters = query_employers(d, request.args, leasing)
            wf = {"country": [], "status": [], "exclude_new_refused": False, "employer": [],
                  "position": [], "visa_type": [], "contact": [], "assigned": [], "gender": "",
                  "stage_preset": "", "email_state": "all", "q": "", "intake_status": "",
                  "lease_state": "", "media_filter": ""}
            ef = filters
        else:
            rows, filters = query_workers(d, request.args, leasing)
            wf = filters
            ef = {"emp_filter": "all", "email_state": "all", "q": ""}

        templates = d.execute(
            "SELECT * FROM comm_template WHERE is_active=1 AND audience IN (?, 'all') ORDER BY id",
            (audience,),
        ).fetchall()
        with_email = sum(1 for r in rows if r["valid_email"])
        recent_campaigns = d.execute(
            "SELECT * FROM comm_campaign ORDER BY id DESC LIMIT 5"
        ).fetchall()

        return render_template(
            "comm_index.html",
            audience=audience,
            rows=rows,
            with_email=with_email,
            wf=wf,
            ef=ef,
            choices=_filter_choices(d, leasing),
            templates=templates,
            recent_campaigns=recent_campaigns,
            mail_ok=mailer.sender_ready(d),
            leasing=leasing,
        )

    @app.route("/communications/suggest")
    def communications_suggest():
        from werkzeug.datastructures import MultiDict

        d = get_db()
        leasing = _is_leasing()
        audience = request.args.get("audience", "workers")
        if audience not in ("workers", "employers"):
            audience = "workers"
        q = (request.args.get("q") or "").strip()
        limit = request.args.get("limit", default=12, type=int) or 12
        limit = max(1, min(limit, 25))
        if not q:
            return jsonify({"audience": audience, "total": 0, "items": []})

        params = MultiDict({"q": q})
        if audience == "employers":
            rows, _ = query_employers(d, params, leasing)
            items = [
                {
                    "id": r["id"],
                    "ref_no": r.get("ref_no"),
                    "display_name": r.get("name") or f"#{r['id']}",
                    "eik": r.get("eik") or "",
                    "rep_name": r.get("rep_name") or "",
                    "email": r.get("email") or "",
                    "valid_email": r.get("valid_email") or "",
                    "phone": r.get("phone") or "",
                    "worker_count": r.get("worker_count") or 0,
                    "case_count": r.get("case_count") or 0,
                    "profile_url": url_for("employer", eid=r["id"]),
                }
                for r in rows[:limit]
            ]
        else:
            rows, _ = query_workers(d, params, leasing)
            items = [
                {
                    "id": r["id"],
                    "ref_no": r.get("ref_no"),
                    "name_lat": r.get("name_lat") or "",
                    "name_cyr": r.get("name_cyr") or "",
                    "display_name": r.get("name_lat") or r.get("name_cyr") or f"#{r['id']}",
                    "email": r.get("email") or "",
                    "valid_email": r.get("valid_email") or "",
                    "country_name": r.get("country_name") or "",
                    "status": r.get("status") or "",
                    "employer_name": r.get("employer_name") or "",
                    "position_title": r.get("position_title") or "",
                    "visa_type": r.get("visa_type") or "",
                    "passport_no": r.get("passport_no") or "",
                    "phone": r.get("phone") or "",
                    "profile_url": url_for("candidate", cid=r["id"]),
                }
                for r in rows[:limit]
            ]
        return jsonify({"audience": audience, "total": len(rows), "items": items})

    @app.route("/communications/preview", methods=["POST"])
    def communications_preview():
        d = get_db()
        leasing = _is_leasing()
        audience = request.form.get("audience", "workers")
        if audience not in ("workers", "employers"):
            audience = "workers"
        subject = request.form.get("subject", "")
        body = request.form.get("body", "")
        force_resend = request.form.get("force_resend") == "1"
        raw_ids = [int(x) for x in request.form.getlist("recipient_ids") if x.isdigit()]
        targets = _load_target_rows(d, audience, raw_ids, leasing)

        sample = targets[0] if targets else {
            "id": 0, "name_lat": "Sample Worker", "name_cyr": "Примерен Работник",
            "employer_name": "Примерен Работодател", "position_title": "Работник",
            "status": "Нов", "visa_type": "Виза D 3 години", "passport_no": "PA1234567",
            "visa_interview_date": "", "residence_until": "", "name": "Примерен Работодател",
            "rep_name": "Иван Иванов", "rep_name_en": "Ivan Ivanov", "valid_email": "",
        }
        subj, html_out, _ = _render_recipient_message(d, audience, sample, subject, body, leasing, create_intake=False)
        valid_targets = [t for t in targets if t["valid_email"]]
        entity_type = "employer" if audience == "employers" else "candidate"
        dups = 0
        if not force_resend and subj:
            for t in valid_targets:
                if _recent_duplicate(d, entity_type, t["id"], subj):
                    dups += 1
        return jsonify({
            "subject": subj,
            "html": html_out,
            "selected": len(targets),
            "sendable": len(valid_targets),
            "missing_email": len(targets) - len(valid_targets),
            "duplicates_24h": dups,
        })

    @app.route("/communications/send", methods=["POST"])
    def communications_send():
        d = get_db()
        leasing = _is_leasing()
        audience = request.form.get("audience", "workers")
        if audience not in ("workers", "employers"):
            audience = "workers"
        subject = _one_line(request.form.get("subject", ""))
        body = (request.form.get("body") or "").strip()
        template_id = request.form.get("template_id", type=int)
        force_resend = request.form.get("force_resend") == "1"
        test_only = request.form.get("test_only") == "1"
        test_email = _valid_email(request.form.get("test_email"))

        if not mailer.sender_ready(d):
            flash("Пощата за изпращане не е настроена (Настройки → Поща).", "error")
            return redirect(url_for("communications", audience=audience))
        if not subject or not body:
            flash("Въведете тема и текст на писмото.", "error")
            return redirect(url_for("communications", audience=audience))

        files = [f for f in request.files.getlist("attachments") if f and f.filename]
        raw_attachments: list[tuple[str, bytes, str]] = []
        total_size = 0
        for f in files:
            data = f.read()
            total_size += len(data)
            if total_size > MAX_ATTACH_BYTES:
                flash("Общият размер на прикачените файлове не може да надвишава 10 MB.", "error")
                return redirect(url_for("communications", audience=audience))
            orig = _safe_filename(f.filename)
            mime = f.mimetype or mimetypes.guess_type(orig)[0] or "application/octet-stream"
            raw_attachments.append((orig, data, mime))

        raw_ids = [int(x) for x in request.form.getlist("recipient_ids") if x.isdigit()]
        targets = _load_target_rows(d, audience, raw_ids, leasing)

        if test_only:
            if not test_email:
                flash("Въведете валиден имейл адрес за тестовото изпращане.", "error")
                return redirect(url_for("communications", audience=audience))
            sample = targets[0] if targets else {
                "id": 0, "name_lat": "Test Worker", "name_cyr": "Тестов Работник",
                "employer_name": "Тестова Фирма", "position_title": "Работник",
                "status": "Нов", "visa_type": "Виза D 3 години", "passport_no": "PA0000000",
                "visa_interview_date": "", "residence_until": "", "name": "Тестова Фирма",
                "rep_name": "Тестов МОЛ", "rep_name_en": "Test Manager", "valid_email": test_email,
            }
            subj, html_out, _ = _render_recipient_message(d, audience, sample, subject, body, leasing, create_intake=False)
            ok, err = mailer.deliver(
                d,
                [test_email],
                "[ТЕСТ] " + subj,
                html_out,
                kind="comm_test",
                period=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                attachments=raw_attachments or None,
            )
            if ok:
                flash(f"Тестовото писмо е изпратено до {test_email}.", "ok")
            else:
                flash(f"Грешка при тестовото изпращане: {err}", "error")
            return redirect(url_for("communications", audience=audience))

        sendable = [t for t in targets if t["valid_email"]]
        if not sendable:
            flash("Изберете поне един получател с валиден имейл адрес.", "error")
            return redirect(url_for("communications", audience=audience))

        u = auth.current_user()
        uname = (u["full_name"] or u["username"]) if u else ""
        uid = u["id"] if u else None
        cur = d.execute(
            "INSERT INTO comm_campaign (audience, subject, body, template_id, filter_json, total_count, created_by_id, created_by)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (audience, subject, body, template_id, request.form.get("filter_json", "{}"), len(sendable), uid, uname),
        )
        campaign_id = cur.lastrowid

        cdir = _comm_dir()
        for orig, data, mime in raw_attachments:
            stored = f"{campaign_id}_{uuid.uuid4().hex[:10]}_{orig}"
            (cdir / stored).write_bytes(data)
            d.execute(
                "INSERT INTO comm_attachment (campaign_id, stored_name, original_name, mime, size)"
                " VALUES (?,?,?,?,?)",
                (campaign_id, stored, orig, mime, len(data)),
            )

        entity_type = "employer" if audience == "employers" else "candidate"
        queued_any = False
        for t in sendable:
            subj, html_out, _ = _render_recipient_message(
                d, audience, t, subject, body, leasing, create_intake=True
            )
            if not force_resend and _recent_duplicate(d, entity_type, t["id"], subj):
                d.execute(
                    "INSERT INTO comm_recipient (campaign_id, entity_type, entity_id, recipient_name, email,"
                    " rendered_subject, rendered_html, status, error)"
                    " VALUES (?,?,?,?,?,?,?,'skipped','Изпратено със същата тема през последните 24 часа')",
                    (campaign_id, entity_type, t["id"], t["recipient_name"], t["valid_email"], subj, html_out),
                )
            else:
                queued_any = True
                d.execute(
                    "INSERT INTO comm_recipient (campaign_id, entity_type, entity_id, recipient_name, email,"
                    " rendered_subject, rendered_html, status)"
                    " VALUES (?,?,?,?,?,?,?,'queued')",
                    (campaign_id, entity_type, t["id"], t["recipient_name"], t["valid_email"], subj, html_out),
                )

        if not queued_any:
            _finalize_campaign(d, campaign_id)
        else:
            _refresh_campaign_counts(d, campaign_id)
        d.commit()

        if queued_any:
            app_obj = current_app._get_current_object()
            if app_obj.config.get("TESTING"):
                _deliver_campaign(app_obj, campaign_id, delay_sec=0)
            else:
                threading.Thread(
                    target=_deliver_campaign, args=(app_obj, campaign_id, 0.5), name="comm-send", daemon=True
                ).start()
        return redirect(url_for("communications_campaign", cid=campaign_id))

    @app.route("/communications/<int:cid>")
    def communications_campaign(cid: int):
        d = get_db()
        camp = d.execute("SELECT * FROM comm_campaign WHERE id=?", (cid,)).fetchone()
        if not camp:
            abort(404)
        recipients = d.execute(
            "SELECT * FROM comm_recipient WHERE campaign_id=? ORDER BY id", (cid,)
        ).fetchall()
        attachments = d.execute(
            "SELECT * FROM comm_attachment WHERE campaign_id=? ORDER BY id", (cid,)
        ).fetchall()
        return render_template(
            "comm_campaign.html",
            camp=camp,
            recipients=recipients,
            attachments=attachments,
            leasing=_is_leasing(),
        )

    @app.route("/communications/<int:cid>/status")
    def communications_campaign_status(cid: int):
        d = get_db()
        camp = d.execute("SELECT * FROM comm_campaign WHERE id=?", (cid,)).fetchone()
        if not camp:
            abort(404)
        return jsonify({
            "id": camp["id"],
            "status": camp["status"],
            "total": camp["total_count"],
            "sent": camp["sent_count"],
            "failed": camp["failed_count"],
            "skipped": camp["skipped_count"],
            "finished_at": camp["finished_at"] or "",
        })

    @app.route("/communications/<int:cid>/retry", methods=["POST"])
    def communications_retry(cid: int):
        d = get_db()
        camp = d.execute("SELECT * FROM comm_campaign WHERE id=?", (cid,)).fetchone()
        if not camp:
            abort(404)
        failed = d.execute(
            "SELECT count(*) FROM comm_recipient WHERE campaign_id=? AND status='failed'", (cid,)
        ).fetchone()[0]
        if not failed:
            flash("Няма неуспешни получатели за повторно изпращане.", "warn")
            return redirect(url_for("communications_campaign", cid=cid))
        d.execute(
            "UPDATE comm_recipient SET status='queued', error='' WHERE campaign_id=? AND status='failed'", (cid,)
        )
        d.execute("UPDATE comm_campaign SET status='queued', finished_at=NULL WHERE id=?", (cid,))
        _refresh_campaign_counts(d, cid)
        d.commit()
        app_obj = current_app._get_current_object()
        if app_obj.config.get("TESTING"):
            _deliver_campaign(app_obj, cid, delay_sec=0)
        else:
            t = threading.Thread(target=_deliver_campaign, args=(app_obj, cid, 0.5), daemon=True)
            t.start()
        flash(f"Повторното изпращане към {failed} получател(и) е стартирано.", "ok")
        return redirect(url_for("communications_campaign", cid=cid))

    @app.route("/communications/history")
    def communications_history():
        d = get_db()
        campaigns = d.execute("SELECT * FROM comm_campaign ORDER BY id DESC LIMIT 100").fetchall()
        return render_template("comm_history.html", campaigns=campaigns, leasing=_is_leasing())

    @app.route("/communications/templates", methods=["GET", "POST"])
    def communications_templates():
        d = get_db()
        if request.method == "POST":
            tid = request.form.get("id", type=int)
            name = _one_line(request.form.get("name", ""))
            audience = request.form.get("audience", "all")
            if audience not in ("workers", "employers", "all"):
                audience = "all"
            subject = _one_line(request.form.get("subject", ""))
            body = (request.form.get("body") or "").strip()
            if not name or not subject or not body:
                flash("Попълнете име, тема и текст на шаблона.", "error")
                return redirect(url_for("communications_templates"))
            u = auth.current_user()
            uname = (u["full_name"] or u["username"]) if u else ""
            if tid:
                d.execute(
                    "UPDATE comm_template SET name=?, audience=?, subject=?, body=?,"
                    " updated_at=datetime('now','localtime') WHERE id=?",
                    (name, audience, subject, body, tid),
                )
                flash("Шаблонът е обновен.", "ok")
            else:
                d.execute(
                    "INSERT INTO comm_template (name, audience, subject, body, created_by) VALUES (?,?,?,?,?)",
                    (name, audience, subject, body, uname),
                )
                flash("Шаблонът е създаден.", "ok")
            d.commit()
            return redirect(url_for("communications_templates"))

        templates = d.execute("SELECT * FROM comm_template ORDER BY is_active DESC, id").fetchall()
        return render_template("comm_templates.html", templates=templates, leasing=_is_leasing())

    @app.route("/communications/templates/<int:tid>/delete", methods=["POST"])
    def communications_template_delete(tid: int):
        d = get_db()
        d.execute("DELETE FROM comm_template WHERE id=?", (tid,))
        d.commit()
        flash("Шаблонът е изтрит.", "ok")
        return redirect(url_for("communications_templates"))

    @app.route("/communications/import-emails", methods=["POST"])
    def communications_import_emails():
        d = get_db()
        f = request.files.get("email_file")
        file_bytes = f.read() if f and f.filename else None
        raw_text = request.form.get("raw_emails", "")
        if not file_bytes and not raw_text.strip():
            flash("Качете CSV файл или поставете редове с имейли.", "error")
            return redirect(url_for("communications"))
        matched, updated, unmatched = _import_candidate_emails(d, raw_text, file_bytes)
        flash(
            f"Импорт на имейли: съвпадения {matched}, обновени {updated}, неразпознати {unmatched}.",
            "ok" if matched else "warn",
        )
        return redirect(url_for("communications"))
