"""Застраховки: medical-insurance requests to the insurer, by the „Интервю за виза“ date (Стаф Консултинг).

The program PREPARES one Excel and one mail per employer; the operator presses „Изпрати“. Nothing is sent by
itself (no background job here). Insurance starts one calendar month after the visa interview and runs 6 months,
ending on the same calendar day (month-end clamps to the last day of the shorter month).

The insurer's address is data (setting `insurer_to`), not code. SMTP settings come from mailer.settings(); the
send below follows the same SSL/STARTTLS/timeout rules as mailer.send and logs to mail_log (kind 'insurance').
"""
from __future__ import annotations

import calendar
import io
import re
import smtplib
import ssl
import threading
from datetime import date, datetime
from email.message import EmailMessage

from flask import abort, flash, redirect, render_template, request, send_file, url_for

from . import auth, mailer, portal
from . import schedule as sched
from .grammar import fmt_date, months_bg
from .db import get_db

STATUS = "Интервю за виза"
MONTHS = 6
KIND = "insurance"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

SCHEMA = """
CREATE TABLE IF NOT EXISTS insurance_request (
    id INTEGER PRIMARY KEY,
    candidate_id INTEGER NOT NULL REFERENCES candidate(id) ON DELETE CASCADE,
    employer_id INTEGER REFERENCES employer(id) ON DELETE SET NULL,
    interview_date TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('sent', 'marked', 'superseded')),
    mail_log_id INTEGER,
    created_by INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_insurance_request_candidate ON insurance_request(candidate_id, state);
-- one active (sent/marked) request per worker: a second one is refused by the database itself
CREATE UNIQUE INDEX IF NOT EXISTS ux_insurance_request_active ON insurance_request(candidate_id)
    WHERE state IN ('sent', 'marked');
"""

# employer card fields the policyholder footer needs, with the name shown when one is missing
EMPLOYER_NEEDS = (("name", "име"), ("eik", "ЕИК"), ("address", "адрес"), ("rep_name", "представляващ"),
                  ("rep_egn", "ЕГН на представляващия"))


# One send/mark per employer at a time in this process: the re-check of who is pending, the SMTP talk and the
# recording of the rows happen under the lock, so a double-click or two operators cannot mail the insurer twice.
_LOCKS: dict = {}
_LOCKS_GUARD = threading.Lock()


def employer_lock(employer_id) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(employer_id, threading.Lock())


def _one_line(value) -> str:
    """Header-safe text: line breaks and runs of whitespace become one space."""
    return " ".join(str(value or "").split())


def init(conn) -> None:
    conn.executescript(SCHEMA)


def enabled() -> bool:
    """Only the Стаф Консултинг instance; Стаф Мениджмънт has no insurance page."""
    return portal.instance_key() != "stafconsult"


# ------------------------------------------------------------------ dates
def add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _as_date(value) -> date | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def dates(interview) -> tuple[date, date] | None:
    """(start, end): start = interview + 1 calendar month, end = start + 6 months (same calendar day)."""
    d = _as_date(interview)
    if d is None:
        return None
    start = add_months(d, 1)
    return start, add_months(start, MONTHS)


def _bg(d) -> str:
    return d.strftime("%d.%m.%Y") if d else ""


# ------------------------------------------------------------------ who is pending
# Client, 04.12.2026: the „Интервю за виза“ DATE decides („1 месец след тази дата“), not the status. A worker is listed
# when that date is today or later, whatever the status, except the statuses that end the process.
OUT = sched.EXTRA_STATUSES   # Отказ, Уволнен, Избягал, Приключил договор

_ROWS_SQL = """
SELECT ca.id, ca.name_lat, ca.birth_date, ca.passport_no, ca.visa_interview_date, ca.employer_id, ca.status,
       COALESCE(NULLIF(co.name_official, ''), co.name, '') AS citizenship
  FROM candidate ca LEFT JOIN country co ON co.id = ca.citizenship_id
 WHERE COALESCE(ca.status, '') NOT IN ({out})
   AND NOT EXISTS (SELECT 1 FROM insurance_request ir WHERE ir.candidate_id = ca.id AND ir.state IN ('sent','marked'))
 ORDER BY ca.name_lat, ca.id
""".format(out=",".join("?" * len(OUT)))


def _today() -> date:
    """Bulgarian local date (the package sets TZ=Europe/Sofia when it is not given)."""
    return date.today()


# what the insurer needs of every worker (the columns of the file), with the name shown when one is missing
WORKER_NEEDS = (("name_lat", "име на латиница"), ("birth_date", "дата на раждане"),
                ("passport_no", "номер на паспорт"), ("citizenship", "гражданство"))


def worker_gaps(row) -> list[str]:
    """What the insurer's file would leave blank for this worker (a birth date must also be a real date)."""
    out = []
    for key, label in WORKER_NEEDS:
        value = str(row.get(key) or "").strip()
        if not value or (key == "birth_date" and _as_date(value) is None):
            out.append(label)
    return out


def pending(conn) -> list[dict]:
    """Workers to request insurance for, grouped by employer (by employer name). rows: an interview date today or
    later (start/end computed). missing: in „Интервю за виза“ with no interview date – shown with a warning, left
    out of the file and the mail. incomplete: an interview date, but a gap the insurer cannot insure (no Latin name,
    birth date, passport or citizenship) – also a warning left out of the file and the mail, so one worker's gap does
    not hold back the rest of the employer (REP-7). Dates are parsed in Python, so any stored date format counts."""
    today = _today()
    employers = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM employer")}
    groups: dict = {}
    for r in conn.execute(_ROWS_SQL, OUT).fetchall():
        x = dict(r)
        interview = _as_date(r["visa_interview_date"])
        if interview is None and r["status"] != STATUS:
            continue
        if interview is not None and interview < today:
            continue
        g = groups.setdefault(r["employer_id"] if r["employer_id"] in employers else None,
                              {"employer": employers.get(r["employer_id"]), "rows": [], "missing": [],
                               "incomplete": []})
        if interview is not None:
            x["interview"], (x["start"], x["end"]) = interview, dates(interview)
            x["gaps"] = worker_gaps(x)
            g["incomplete" if x["gaps"] else "rows"].append(x)
        else:
            x["interview"] = x["start"] = x["end"] = None
            g["missing"].append(x)
    return sorted(groups.values(), key=lambda g: (g["employer"] is None, (g["employer"] or {}).get("name", "")))


def group_for(conn, employer_id: int) -> dict | None:
    return next((g for g in pending(conn) if g["employer"] and g["employer"]["id"] == employer_id), None)


def changed(conn) -> list[dict]:
    """Sent/marked requests whose worker (not in an end status: Отказ / Уволнен / Избягал / Приключил договор) now has a different interview date."""
    out = []
    for r in conn.execute(
            "SELECT ir.*, ca.name_lat, ca.visa_interview_date AS now_date, e.name AS employer_name"
            "  FROM insurance_request ir JOIN candidate ca ON ca.id = ir.candidate_id"
            "  LEFT JOIN employer e ON e.id = ir.employer_id"
            " WHERE ir.state IN ('sent','marked') AND COALESCE(ca.status, '') NOT IN ({})"
            " ORDER BY ca.name_lat".format(",".join("?" * len(OUT))), OUT):
        if _as_date(r["now_date"]) and _as_date(r["now_date"]) != _as_date(r["interview_date"]):
            out.append({**dict(r), "old": _as_date(r["interview_date"]), "new": _as_date(r["now_date"])})
    return out


# ------------------------------------------------------------------ settings and what blocks a send
def mail_settings(conn) -> dict:
    s = mailer.settings(conn)
    row = conn.execute("SELECT value FROM setting WHERE key='insurer_to'").fetchone()
    s["insurer_to"] = (row[0] if row else "").strip()
    return s


def insurer(s: dict) -> list[str]:
    # commas, semicolons and any whitespace (line breaks included) separate the addresses
    return [x for x in re.split(r"[,;\s]+", s.get("insurer_to") or "") if x]


def blockers(s: dict, group: dict) -> list[str]:
    """Why „Изпрати на застрахователя“ is disabled for this employer (empty = it can be sent)."""
    out = []
    if not (s.get("smtp_host") and s.get("mail_from")):
        out.append("не е настроена пощата (сървър и адрес на подателя в „Имейл рапорти“)")
    if not insurer(s):
        out.append("няма имейл на застрахователя (полето горе на страницата)")
    emp = group.get("employer")
    if not emp:
        out.append("работниците нямат работодател")
    else:
        miss = [label for key, label in EMPLOYER_NEEDS if not str(emp.get(key) or "").strip()]
        if miss:
            out.append("в картата на работодателя липсва: " + ", ".join(miss))
    # D8-01 / REP-7: a worker the insurer cannot insure (a gap in the data) is in group["incomplete"], left out of
    # the file and the mail; the send stops only when no worker with complete data remains
    if reason := rows_blocker(group):
        out.append(reason)
    return out


def rows_blocker(group: dict | None) -> str:
    """Why there is nothing to put in the insurer's file, send or mark for this employer ('' = there is).
    One reason for the page, the file, the send and the mark (REPORTS-4)."""
    if group and group.get("rows"):
        return ""
    if group and group.get("incomplete"):
        return "няма работник с пълни данни за застрахователя (попълнете липсващото в профила)"
    return "няма работници с дата на интервю"


# ------------------------------------------------------------------ file and mail
def filename(employer: dict) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", str(employer.get("name") or "")).strip(" ._")
    name = re.sub(r"_+", "_", name) or "работодател"
    return f"{name}_ЗАСТРАХОВКИ.xlsx"


def build_xlsx(employer: dict, rows: list[dict]) -> bytes:
    """One sheet, no header: row 1 empty, data from row 2 in A–E (name, employer, citizenship, birth date as a
    real date dd.mm.yyyy, passport as text), one empty row, then the policyholder (the employer) in column A."""
    import xlsxwriter
    out = io.BytesIO()
    wb = xlsxwriter.Workbook(out, {"in_memory": True})
    ws = wb.add_worksheet()
    date_fmt = wb.add_format({"num_format": "dd.mm.yyyy"})
    for col, width in enumerate((32, 28, 30, 12, 14)):
        ws.set_column(col, col, width)
    i = 1
    for r in rows:
        ws.write_string(i, 0, str(r.get("name_lat") or ""))
        ws.write_string(i, 1, str(employer.get("name") or ""))
        ws.write_string(i, 2, str(r.get("citizenship") or ""))
        born = _as_date(r.get("birth_date"))
        if born:
            ws.write_datetime(i, 3, datetime(born.year, born.month, born.day), date_fmt)
        else:
            ws.write_string(i, 3, str(r.get("birth_date") or ""))
        ws.write_string(i, 4, str(r.get("passport_no") or ""))   # text: an all-digit passport stays text
        i += 1
    i += 1                                                     # one empty row between data and footer
    footer = (f"{employer.get('name') or ''} ЕИК {employer.get('eik') or ''}", str(employer.get("address") or ""),
              str(employer.get("rep_name") or "").upper(), f"ЕГН {employer.get('rep_egn') or ''}")
    for line in footer:
        ws.write_string(i, 0, line)
        i += 1
    wb.close()
    return out.getvalue()


def _workers(n: int) -> str:
    return f"{n} работник" if n == 1 else f"{n} работници"


def mail_text(employer: dict, rows: list[dict]) -> tuple[str, str]:
    name = _one_line(employer.get("name"))
    subject = f"Медицинска застраховка – {name} ({_workers(len(rows))})"
    by_start: dict = {}
    for r in rows:
        by_start.setdefault((r["start"], r["end"]), []).append(r)
    lines = ["Здравейте,", "",
             f"Моля, направете медицинска застраховка за работниците от приложената таблица на {name}.", ""]
    for (start, end), items in sorted(by_start.items()):
        lines.append(f"Начало {_bg(start)}, срок {MONTHS} {months_bg(MONTHS)} "
                     f"(до {_bg(end)}) – {_workers(len(items))}:")
        lines += [f"  – {r['name_lat']}" for r in items]
        lines.append("")
    lines += ["Благодарим!", "", "Поздрави"]
    return subject, "\n".join(lines)


# ------------------------------------------------------------------ recording and sending
def _record(conn, rows, employer_id, state, user_id, mail_log_id=None) -> None:
    for r in rows:     # OR IGNORE: the unique index keeps one active request per worker
        conn.execute("INSERT OR IGNORE INTO insurance_request (candidate_id, employer_id, interview_date, start_date, end_date,"
                     " state, mail_log_id, created_by) VALUES (?,?,?,?,?,?,?,?)",
                     (r["id"], employer_id, r["interview"].isoformat(), r["start"].isoformat(),
                      r["end"].isoformat(), state, mail_log_id, user_id))


def _user_id(user):
    try:
        return user["id"] if user else None
    except (KeyError, IndexError, TypeError):
        return None


def send(conn, employer_id: int, user=None) -> tuple[bool, str, list[dict]]:
    """Mail the employer's file to the insurer. (ok, error, rows sent). Refuses (no mail, no log) when a
    blocker is open. Same SMTP rules as mailer.send. The re-check, the SMTP talk and the recording run under
    the employer's lock, so overlapping requests mail the insurer once."""
    with employer_lock(employer_id):
        return _send_locked(conn, employer_id, user)


def _message(s: dict, to: list[str], emp: dict, rows: list[dict]) -> EmailMessage:
    subject, body = mail_text(emp, rows)
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, s["mail_from"], ", ".join(to)
    msg["Cc"] = s["mail_from"]
    msg["Reply-To"] = s["mail_from"]
    msg.set_content(body)
    msg.add_attachment(build_xlsx(emp, rows), maintype="application",
                       subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=filename(emp))
    return msg


def _send_locked(conn, employer_id: int, user=None) -> tuple[bool, str, list[dict]]:
    conn.commit()                      # end any open read so the re-check sees what another request recorded
    group = group_for(conn, employer_id)
    s = mail_settings(conn)
    if group is None:
        return False, "Няма чакащи работници за този работодател.", []
    reasons = blockers(s, group)
    if reasons:
        return False, "; ".join(reasons), []
    emp, rows = group["employer"], group["rows"]
    to = insurer(s)
    ok, error = True, ""
    try:
        msg = _message(s, to, emp, rows)   # a header the library refuses is a failed send, not a crash
        port = int(s.get("smtp_port") or 465)
        if s.get("smtp_security") == "starttls":
            with smtplib.SMTP(s["smtp_host"], port, timeout=30) as smtp:
                smtp.starttls(context=ssl.create_default_context())
                if s.get("smtp_user"):
                    smtp.login(s["smtp_user"], s.get("smtp_password", ""))
                smtp.send_message(msg)
        else:
            with smtplib.SMTP_SSL(s["smtp_host"], port, timeout=30, context=ssl.create_default_context()) as smtp:
                if s.get("smtp_user"):
                    smtp.login(s["smtp_user"], s.get("smtp_password", ""))
                smtp.send_message(msg)
    except Exception as exc:  # bad header, network, login, refused recipient…
        ok, error = False, str(exc)[:500]
    log_id = conn.execute("INSERT INTO mail_log (kind, period, recipients, ok, error) VALUES (?,?,?,?,?)",
                          (KIND, f"{date.today().isoformat()} / {_one_line(emp['name'])}",
                           ", ".join(to + [_one_line(s["mail_from"])]), 1 if ok else 0, error)).lastrowid
    if ok:
        _record(conn, rows, employer_id, "sent", _user_id(user), log_id)
    conn.commit()
    return ok, error, rows if ok else []


# ------------------------------------------------------------------ pages
def register(app) -> None:
    from pathlib import Path

    from .db import connect
    conn = connect(Path(app.config["DATABASE"]))
    try:
        init(conn)
        conn.commit()
    finally:
        conn.close()

    @app.context_processor
    def _insurance_globals():
        return {"insurance_enabled": enabled()}

    def _guard():
        if not enabled():
            abort(404)

    def _audit(rows, text):
        for r in rows:
            auth.log("update", "candidate", r["id"], r["name_lat"], "Медицинска застраховка", "", text(r))

    @app.get("/insurance")
    def insurance():
        _guard()
        d = get_db()
        s = mail_settings(d)
        groups = pending(d)
        for g in groups:
            g["blockers"] = blockers(s, g)
            g["no_rows"] = rows_blocker(g)
            g["mail"] = mail_text(g["employer"], g["rows"]) if g["employer"] and g["rows"] else None
        log = d.execute("SELECT * FROM mail_log WHERE kind=? ORDER BY id DESC LIMIT 20", (KIND,)).fetchall()
        return render_template("insurance.html", groups=groups, changed=changed(d), s=s, log=log, fmt=fmt_date)

    @app.get("/insurance/<int:eid>.xlsx")
    def insurance_xlsx(eid):
        _guard()
        g = group_for(get_db(), eid)
        if g is None:
            abort(404)
        if reason := rows_blocker(g):       # REPORTS-4: never hand out a file without workers
            flash(f"Няма Excel файл за {g['employer']['name'] if g['employer'] else 'този работодател'}: {reason}.",
                  "error")
            return redirect(url_for("insurance"))
        return send_file(io.BytesIO(build_xlsx(g["employer"], g["rows"])), mimetype=XLSX_MIME, as_attachment=True,
                         download_name=filename(g["employer"]))

    @app.post("/insurance/<int:eid>/send")
    def insurance_send(eid):
        _guard()
        d = get_db()
        g = group_for(d, eid)
        reasons = blockers(mail_settings(d), g) if g else ["няма чакащи работници"]
        if reasons:
            flash("Заявката не може да се изпрати: " + "; ".join(reasons) + ".", "error")
            return redirect(url_for("insurance"))
        ok, err, rows = send(d, eid, auth.current_user())
        if ok:
            _audit(rows, lambda r: f"заявена до застрахователя: {_bg(r['start'])} – {_bg(r['end'])}")
            d.commit()
            flash(f"Заявката за {g['employer']['name']} е изпратена ({_workers(len(rows))}).", "ok")
        else:
            flash("Изпращането не успя. Проверете настройките на пощата и имейла на застрахователя. "
                  f"Техническа причина: {err}", "error")
        return redirect(url_for("insurance"))

    @app.post("/insurance/<int:eid>/mark")
    def insurance_mark(eid):
        _guard()
        d = get_db()
        with employer_lock(eid):          # cannot race a send of the same employer
            d.commit()
            g = group_for(d, eid)
            if reason := rows_blocker(g):
                flash(f"Няма какво да се отбележи: {reason}.", "error")
                return redirect(url_for("insurance"))
            _record(d, g["rows"], eid, "marked", _user_id(auth.current_user()))
            _audit(g["rows"], lambda r: f"отбелязана като изпратена ръчно: {_bg(r['start'])} – {_bg(r['end'])}")
            d.commit()
        flash(f"Отбелязано като изпратено: {g['employer']['name']} ({_workers(len(g['rows']))}). "
              "Нищо не е изпратено от програмата.", "ok")
        return redirect(url_for("insurance"))

    @app.post("/insurance/requests/<int:rid>/again")
    def insurance_again(rid):
        _guard()
        d = get_db()
        cur = d.execute("UPDATE insurance_request SET state='superseded' WHERE id=? AND state IN ('sent','marked')",
                        (rid,))
        d.commit()
        flash("Работникът отново чака заявка." if cur.rowcount else "Заявката вече е сменена.",
              "ok" if cur.rowcount else "error")
        return redirect(url_for("insurance"))

    @app.post("/insurance/settings")
    @auth.super_required
    def insurance_settings():
        _guard()
        d = get_db()
        value = ", ".join(insurer({"insurer_to": request.form.get("insurer_to", "")}))
        d.execute("INSERT INTO setting (key, value) VALUES ('insurer_to', ?)"
                  " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (value,))
        d.commit()
        flash("Имейлът на застрахователя е записан.", "ok")
        return redirect(url_for("insurance"))
