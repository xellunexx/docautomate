"""E-mail reports to the super users (задание 07, 09): daily delays, Monday movement, residence on the 1st.

Nothing is sent until a mailbox is set in Настройки → Имейл рапорти. The send time is local time of this
computer (the office PC runs on Bulgarian time). Each report is sent once per day/week/month; the log
keeps what was sent and any error.
"""
from __future__ import annotations

import os
import smtplib
import ssl
import threading
import time
from datetime import date, datetime
from email.message import EmailMessage

from flask import render_template

from . import reports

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
    ("reply_to", "Адрес за отговори", "Адресът, който хората четат: там отиват отговорите на всички писма и копието "
     "на заявката до застрахователя. Празно = адресът на подателя"),
    ("mail_extra", "Допълнителни получатели", "Имейли, разделени със запетая. Супер юзърите с имейл получават рапортите винаги"),
    ("send_hour", "Час на изпращане", "0–23, българско време. Рапортите тръгват в началото на този час"),
    ("base_url", "Адрес на програмата (за връзките в писмата)",
     "Адресът, на който колегите отварят програмата, напр. https://staffconsult.tenderops.io. Празно = публичният "
     "адрес на сървъра. Без верен адрес връзките в писмата не се отварят"),
)
DEFAULTS = {"smtp_port": "465", "smtp_security": "ssl", "send_hour": "8", "base_url": "http://127.0.0.1:5000"}
# Values the server can supply (DOCAUTOMATE_<name>, from the service settings or the local .env).
ENV = {"smtp_host": "SMTP_HOST", "smtp_port": "SMTP_PORT", "smtp_security": "SMTP_SECURITY",
       "smtp_user": "SMTP_USER", "smtp_password": "SMTP_PASSWORD", "mail_from": "MAIL_FROM",
       "reply_to": "MAIL_REPLY_TO", "mail_extra": "MAIL_TO", "send_hour": "MAIL_HOUR", "base_url": "BASE_URL"}
# The mailbox is one record from one source. When the server names the mail server (DOCAUTOMATE_SMTP_HOST), the
# whole mailbox comes from the server: the screen shows it read-only and nothing typed or saved there replaces a
# part of it. Otherwise the mailbox is the one typed on the „Имейл рапорти“ screen and takes nothing from the
# server. A mix of the two is how a password ends up offered to a server it was not meant for.
# For the other values the server's value is the default and a value saved on the screen wins.
MAILBOX = ("smtp_host", "smtp_port", "smtp_security", "smtp_user", "smtp_password", "mail_from")
PASSWORD_HOST = "smtp_password_host"   # the server the stored password was typed for; no other gets it
_UPSERT = "INSERT INTO setting (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value"


def init(conn) -> None:
    conn.executescript(SCHEMA)
    _tie_untied_password(conn)


def _tie_untied_password(conn) -> None:
    """A password saved before passwords were tied to their server belongs to the server saved beside it. Runs at
    every start and before every save, so no save can move the server first."""
    conn.execute("INSERT OR IGNORE INTO setting (key, value) SELECT ?, coalesce((SELECT value FROM setting WHERE"
                 " key='smtp_host'), '') WHERE EXISTS (SELECT 1 FROM setting WHERE key='smtp_password'"
                 " AND trim(value)<>'')", (PASSWORD_HOST,))


def _env(key: str) -> str:
    return os.environ.get("DOCAUTOMATE_" + ENV[key], "").strip()


def from_server() -> bool:
    """The server names the mailbox: then all of it comes from the server (see MAILBOX)."""
    return bool(_env("smtp_host"))


def _host(value) -> str:
    return str(value or "").strip().lower().rstrip(".")


def inherited() -> dict:
    """What each value is with nothing saved on the screen: built-in, the public address, the server's."""
    out = dict(DEFAULTS)
    # on the server the program has a public address (PORTAL_HOSTS, the same one the portal uses): the links
    # in the e-mails point there unless a different address is saved; 127.0.0.1 works only on that computer
    public = next((h.strip() for h in os.environ.get("PORTAL_HOSTS", "").split(",") if h.strip()), "")
    if public:
        out["base_url"] = "https://" + public
    server = from_server()
    for key in ENV:
        if key in MAILBOX and not server:
            continue  # a mailbox typed on the screen takes nothing from the server
        value = _env(key)
        if value:
            out[key] = value
    return out


def _stored(conn) -> dict:
    return {r[0]: r[1] for r in conn.execute("SELECT key, value FROM setting") if (r[1] or "").strip()}


def settings(conn) -> dict:
    out = inherited()
    stored = _stored(conn)
    typed_for = _host(stored.pop(PASSWORD_HOST, ""))
    if from_server():
        stored = {k: v for k, v in stored.items() if k not in MAILBOX}
    elif not typed_for or typed_for != _host(stored.get("smtp_host")):
        stored.pop("smtp_password", None)  # typed for another server (or for none): never offered to this one
    out.update(stored)
    return out


def password_typed_for(conn) -> str | None:
    """None when all is well; else the server the stored password was typed for ('' = unknown), which is not the
    server on the screen now. Until the password is typed again nothing is sent (lacks_password)."""
    stored = _stored(conn)
    host, typed_for = _host(stored.get("smtp_host")), _host(stored.get(PASSWORD_HOST))
    if from_server() or not stored.get("smtp_password") or not host or typed_for == host:
        return None
    return typed_for


def save_settings(conn, values: dict) -> None:
    """Store what the office typed, and only that. A field left as the server or the program supplies it is not
    copied into the database (there it would win over the server from then on); the server's mailbox is never
    stored at all, whatever the request carries."""
    server, base = from_server(), inherited()
    _tie_untied_password(conn)
    password = ""
    for k, _, _ in FIELDS:
        if k not in values or (server and k in MAILBOX):
            continue
        value = str(values[k]).strip()
        if k == "smtp_password":
            password = value  # empty = keep the stored password
            continue
        if k == "smtp_host":
            value = _host(value)  # one spelling: the one the password is compared with is the one connected to
        if value and value != base.get(k, ""):
            conn.execute(_UPSERT, (k, value))
        else:
            conn.execute("DELETE FROM setting WHERE key=?", (k,))
    if password:
        row = conn.execute("SELECT value FROM setting WHERE key='smtp_host'").fetchone()
        host = _host(row[0] if row else "")
        if host:  # a password with no server to tie it to is not kept
            conn.execute(_UPSERT, ("smtp_password", password))
            conn.execute(_UPSERT, (PASSWORD_HOST, host))
    conn.commit()


def reply_address(s: dict) -> str:
    """Where answers and the office's own copies go: the address people read, else the sender's."""
    return str(s.get("reply_to") or s.get("mail_from") or "").strip()


NO_PASSWORD = "Няма парола за сървъра за изпращане: въведете я в „Имейл рапорти“."


def lacks_password(s: dict) -> bool:
    """A user is set but there is no password for this server (never typed, or typed for another server). Such a
    mailbox sends nothing: a sign-in without it would hand the user name and the mail to a server nobody chose."""
    return bool(s.get("smtp_user")) and not s.get("smtp_password")


def usable(s: dict) -> bool:
    """This mailbox can send: the one rule for the reports, the insurer mail and leasing."""
    return bool(s.get("smtp_host") and s.get("mail_from")) and not lacks_password(s)


def transmit(s: dict, msg: EmailMessage) -> None:
    """Hand one message to the mailbox's server. The only place that connects and signs in, for every kind of
    mail; it raises on anything that goes wrong and the caller logs it."""
    if not usable(s):
        raise ValueError(NO_PASSWORD if lacks_password(s) else "Няма настроена поща.")
    port = int(s.get("smtp_port") or 465)
    if str(s.get("smtp_security") or "").strip().lower() == "starttls":
        with smtplib.SMTP(s["smtp_host"], port, timeout=30) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            if s.get("smtp_user"):
                smtp.login(s["smtp_user"], s["smtp_password"])
            smtp.send_message(msg)
    else:
        with smtplib.SMTP_SSL(s["smtp_host"], port, timeout=30, context=ssl.create_default_context()) as smtp:
            if s.get("smtp_user"):
                smtp.login(s["smtp_user"], s["smtp_password"])
            smtp.send_message(msg)


def recipients(conn) -> list[str]:
    s = settings(conn)
    out = [r[0] for r in conn.execute("SELECT email FROM app_user WHERE is_super=1 AND is_active=1 AND email<>''")]
    out += [x.strip() for x in s.get("mail_extra", "").split(",") if x.strip()]
    return list(dict.fromkeys(out))


def configured(conn) -> bool:
    return usable(settings(conn)) and bool(recipients(conn))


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
        return False, NO_PASSWORD if lacks_password(s) else "Няма настроена поща или получател."
    subject, html = build(conn, kind, today)
    return deliver(conn, to, subject, html, log_kind or kind, period)


def sender_ready(conn) -> bool:
    """A mailbox that can send is set (recipients aside): leasing writes to employers, not only to super users."""
    return usable(settings(conn))


def deliver(conn, to: list[str], subject: str, html: str, kind: str, period: str) -> tuple[bool, str]:
    """Send one HTML message through the configured mailbox and keep the outcome in mail_log."""
    s = settings(conn)
    if not usable(s) or not to:
        return False, NO_PASSWORD if lacks_password(s) else "Няма настроена поща или получател."
    ok, error = True, ""
    try:
        msg = EmailMessage()  # inside: an address the library refuses is a failed send in the log, not a crash
        msg["Subject"], msg["From"], msg["To"] = subject, s["mail_from"], ", ".join(to)
        if s.get("reply_to"):
            msg["Reply-To"] = s["reply_to"]
        msg.set_content("Отворете писмото в програма за поща, която показва HTML.")
        msg.add_alternative(html, subtype="html")
        transmit(s, msg)
    except Exception as exc:  # bad address, network, login, refused recipient…
        ok, error = False, str(exc)[:500]
    conn.execute("INSERT INTO mail_log (kind, period, recipients, ok, error) VALUES (?,?,?,?,?)",
                 (kind, period, ", ".join(to), 1 if ok else 0, error))
    conn.commit()
    return ok, error


def due(conn, now: datetime) -> list[tuple[str, str]]:
    """Reports whose time has come and that were not sent successfully for their period yet."""
    try:
        hour = int(settings(conn).get("send_hour") or 8)
    except ValueError:
        hour = 8
    if now.hour < hour:
        return []
    todo = [("delays", now.strftime("%Y-%m-%d"))]
    if now.weekday() == 0:
        todo.append(("movement", now.strftime("%G-W%V")))
    if now.day == 1:
        todo.append(("residence", now.strftime("%Y-%m")))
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
                                pass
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
                pass
            time.sleep(interval)
    t = threading.Thread(target=loop, name="mail-reports", daemon=True)
    t.start()
    return t
