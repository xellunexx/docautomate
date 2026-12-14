"""E-mail reports to the super users (задание 07, 09): daily delays, Monday movement, residence on the 1st.

Nothing is sent until a mailbox is set in Настройки → Имейл рапорти. The send time is local time of this
computer (the office PC runs on Bulgarian time). Each report is sent once per day/week/month; a weekly or
monthly one missed on its day goes out at the next run in its week/month. The log keeps what was sent and any
error.
"""
from __future__ import annotations

import logging
import os
import re
import smtplib
import ssl
import threading
import time
from datetime import date, datetime
from email.message import EmailMessage
from email.utils import getaddresses

from flask import render_template

from . import reports

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS setting (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS mail_log (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,                    -- delays | movement | residence | test
    period TEXT NOT NULL,                  -- 2026-11-27 / 2026-W48 / 2026-12
    sent_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    recipients TEXT NOT NULL DEFAULT '',
    ok INTEGER NOT NULL DEFAULT 1,
    error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_mail_log_kind ON mail_log(kind, period);
"""

FIELDS = (
    ("smtp_host", "Сървър за изпращане (SMTP)", "напр. smtp.gmail.com"),
    ("smtp_port", "Порт", "465 за SSL, 587 за STARTTLS"),
    ("smtp_security", "Защита", "ssl или starttls"),
    ("smtp_user", "Потребител", "обикновено целият имейл адрес"),
    ("smtp_password", "Парола", "за Gmail: „парола за приложение“"),
    ("mail_from", "Адрес на подателя", "адресът, от който излизат рапортите"),
    ("mail_extra", "Допълнителни получатели", "Имейли, разделени със запетая. Супер юзърите с имейл получават рапортите винаги"),
    ("send_hour", "Час на изпращане", "0–23, българско време. Рапортите тръгват в началото на този час"),
    ("base_url", "Адрес на програмата (за връзките в писмата)",
     "Адресът, на който колегите отварят програмата, напр. https://staffconsult.tenderops.io. Празно = публичният "
     "адрес на сървъра. Без верен адрес връзките в писмата не се отварят"),
)
DEFAULTS = {"smtp_port": "465", "smtp_security": "ssl", "send_hour": "8", "base_url": "http://127.0.0.1:5000"}
# Values the office can keep in the local .env instead of the screen (the password stays out of the
# database that way). A value saved on the „Имейл рапорти“ screen wins over .env.
ENV = {"smtp_host": "SMTP_HOST", "smtp_port": "SMTP_PORT", "smtp_security": "SMTP_SECURITY",
       "smtp_user": "SMTP_USER", "smtp_password": "SMTP_PASSWORD", "mail_from": "MAIL_FROM",
       "mail_extra": "MAIL_TO", "send_hour": "MAIL_HOUR", "base_url": "BASE_URL"}


def init(conn) -> None:
    conn.executescript(SCHEMA)


def settings(conn) -> dict:
    out = dict(DEFAULTS)
    # on the server the program has a public address (PORTAL_HOSTS, the same one the portal uses): the links
    # in the e-mails point there unless a different address is saved; 127.0.0.1 works only on that computer
    public = next((h.strip() for h in os.environ.get("PORTAL_HOSTS", "").split(",") if h.strip()), "")
    if public:
        out["base_url"] = "https://" + public
    for key, name in ENV.items():
        value = os.environ.get("DOCAUTOMATE_" + name, "").strip()
        if value:
            out[key] = value
    out.update({r[0]: r[1] for r in conn.execute("SELECT key, value FROM setting") if (r[1] or "").strip()})
    return out


SECURITY = ("ssl", "starttls")


def _ascii_int(value: str) -> bool:
    return value.isascii() and value.isdigit()


def _one_sender(value: str) -> bool:
    """Exactly one address with „@“ and no control character (a line break would add a header). A quoted display
    name may hold a comma: „"Staff, Ltd" <office@…>“ is one sender (REP-6)."""
    if re.search(r"[\x00-\x1f\x7f]", value):
        return False
    if re.search(r"[,;]", re.sub(r'"(?:[^"\\]|\\.)*"', "", value)):   # a separator outside a quoted name
        return False
    found = [a for _, a in getaddresses([value]) if a]
    return len(found) == 1 and "@" in found[0]


def _check(key: str, value: str) -> tuple[str, str]:
    """(value to store, why it is refused or ''). Empty is always allowed: it means „take .env or the default“."""
    if not value:
        return value, ""
    # REP-5: str.isdigit() also accepts digits int() refuses (a superscript „²“); only ASCII digits count
    if key == "send_hour":
        return value, "" if _ascii_int(value) and 0 <= int(value) <= 23 else "цяло число от 0 до 23"
    if key == "smtp_port":
        return value, "" if _ascii_int(value) and 0 < int(value) < 65536 else "цяло число (465 или 587)"
    if key == "smtp_security":
        value = value.lower()
        return value, "" if value in SECURITY else "ssl или starttls"
    if key == "mail_from" and not _one_sender(value):
        return value, "един имейл адрес, без нови редове"
    if key in ("mail_extra", "smtp_host", "smtp_user", "base_url") and re.search(r"[\r\n]", value):
        return value, "без нови редове"
    return value, ""


def save_settings(conn, values: dict) -> dict:
    """Store the fields given. A value that cannot work (an hour 25, a port „abc“, a sender with a line break)
    is not stored: {key: why} is returned for the screen and the stored value stays as it was."""
    errors = {}
    for k, _, _ in FIELDS:
        if k in values:
            if k == "smtp_password" and not values[k]:
                continue  # empty = keep the stored password
            value, why = _check(k, str(values[k]).strip())
            if why:
                errors[k] = why
                continue
            conn.execute("INSERT INTO setting (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (k, value))
    conn.commit()
    return errors


def recipients(conn) -> list[str]:
    s = settings(conn)
    out = [r[0] for r in conn.execute("SELECT email FROM app_user WHERE is_super=1 AND is_active=1 AND email<>''")]
    out += [x.strip() for x in s.get("mail_extra", "").split(",") if x.strip()]
    return list(dict.fromkeys(out))


def configured(conn) -> bool:
    s = settings(conn)
    return bool(s.get("smtp_host") and s.get("mail_from") and recipients(conn))


def build(conn, kind: str, today: date | None = None) -> tuple[str, str]:
    """(subject, html) of one report."""
    today = today or date.today()
    rows = reports.workers(conn)
    base = settings(conn).get("base_url", "").rstrip("/")
    if kind == "delays":
        items = reports.delayed(rows, today)
        red = sum(1 for x in items if x["delay"] == "red")
        subject = f"Забавяне по статус: {red} червени, {len(items) - red} оранжеви ({today:%d.%m.%Y})"
        html = render_template("mail_delays.html", items=items, base=base, today=today)
    elif kind == "movement":
        m = reports.movement(rows, today)
        subject = f"Движение за седмицата {m['last'][0]:%d.%m} – {m['last'][1]:%d.%m.%Y}"
        html = render_template("mail_movement.html", m=m, base=base)
    elif kind == "residence":
        g = reports.residence(rows, today)
        subject = (f"Изтичащо пребиваване: {len(g['red'])} червени, {len(g['orange'])} оранжеви,"
                   f" {len(g['yellow'])} жълти ({today:%m.%Y})")
        html = render_template("mail_residence.html", g=g, base=base)
    else:
        raise ValueError(kind)
    return subject, html


def send(conn, kind: str, period: str, today: date | None = None, log_kind: str | None = None) -> tuple[bool, str]:
    s = settings(conn)
    to = recipients(conn)
    if not configured(conn):
        return False, "Няма настроена поща или получател."
    subject, html = build(conn, kind, today)
    return deliver(conn, to, subject, html, log_kind or kind, period)


def sender_ready(conn) -> bool:
    """A mailbox to send from is set (recipients aside): leasing writes to employers, not only to super users."""
    s = settings(conn)
    return bool(s.get("smtp_host") and s.get("mail_from"))


def deliver(
    conn,
    to: list[str],
    subject: str,
    html: str,
    kind: str,
    period: str,
    attachments: list[tuple[str, bytes, str]] | None = None,
) -> tuple[bool, str]:
    """Send one HTML message through the configured mailbox and keep the outcome in mail_log."""
    s = settings(conn)
    if not sender_ready(conn) or not to:
        return False, "Няма настроена поща или получател."
    ok, error = True, ""
    try:
        # built inside the try: a header the library refuses (a line break in the sender) is a logged failure
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = subject, s["mail_from"], ", ".join(to)
        msg.set_content("Отворете писмото в програма за поща, която показва HTML.")
        msg.add_alternative(html, subtype="html")
        for fname, data, mime in (attachments or []):
            maintype, _, subtype = (mime or "application/octet-stream").partition("/")
            msg.add_attachment(data, maintype=maintype or "application", subtype=subtype or "octet-stream", filename=fname)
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
        log.warning("mail %s %s not sent: %s", kind, period, error)
    conn.execute("INSERT INTO mail_log (kind, period, recipients, ok, error) VALUES (?,?,?,?,?)",
                 (kind, period, ", ".join(to), 1 if ok else 0, error))
    conn.commit()
    return ok, error


def due(conn, now: datetime) -> list[tuple[str, str]]:
    """Reports whose time has come and that were not sent successfully for their period yet. Nothing goes out
    before the send hour of the day. The weekly report is due from Monday's send hour to the end of its week, the
    monthly one from the 1st's send hour to the end of its month: one missed on its day (program not running, mail
    server down all day) goes out at the next run in its period, once (battery D8-02)."""
    try:
        hour = int(settings(conn).get("send_hour") or 8)
    except ValueError:
        hour = 8
    if not 0 <= hour <= 23:
        hour = 8   # an impossible hour would mean „never“
    if now.hour < hour:
        return []
    # past the send hour, so the week's Monday and the month's 1st (at that hour) have come: each is due until sent
    todo = [("delays", now.strftime("%Y-%m-%d")), ("movement", now.strftime("%G-W%V")),
            ("residence", now.strftime("%Y-%m"))]
    return [(k, p) for k, p in todo
            if not conn.execute("SELECT 1 FROM mail_log WHERE kind=? AND period=? AND ok=1", (k, p)).fetchone()]


# Other modules' once-a-minute jobs, run in the same loop: job(conn, now). a3: lease_ops.scheduled (leasing's
# rating invitations and notices; it checks for itself whether leasing is on and a mailbox is set up).
JOBS: list = []


def start_scheduler(app, connect, interval=60) -> threading.Thread:
    """Background check once a minute while the program runs. A failed send is retried next hour."""
    def loop():
        last_try = {}
        while True:
            try:
                with app.app_context(), app.test_request_context():
                    conn = connect()
                    try:
                        for job in JOBS:
                            try:
                                job(conn, datetime.now())
                            except Exception:  # one module's job never stops the reports
                                log.exception("scheduled job %s failed", getattr(job, "__name__", job))
                        if configured(conn):
                            now = datetime.now()
                            for kind, period in due(conn, now):
                                key = (kind, period)
                                if last_try.get(key) and (time.time() - last_try[key]) < 3600:
                                    continue
                                last_try[key] = time.time()
                                send(conn, kind, period, now.date())
                    finally:
                        conn.close()
            except Exception:  # never let the scheduler kill the program
                log.exception("mail scheduler run failed")
            time.sleep(interval)
    t = threading.Thread(target=loop, name="mail-reports", daemon=True)
    t.start()
    return t
