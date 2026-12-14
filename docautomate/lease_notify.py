"""Notices for staff (in the program) and mail (only when a mailbox is set up; nothing depends on it).

In-program notices are derived on read from the data (pending reservations, codes to pass on by hand, …), so
there is no notice table to keep in step. Mail goes through mailer.deliver in a background thread: a slow mail
server never holds up the employer's click, and a failure is kept in mail_log.
"""
from __future__ import annotations

import threading
from datetime import date
from pathlib import Path

from flask import current_app, render_template

from . import lease_db, mailer


def mail_ready(conn) -> bool:
    return mailer.sender_ready(conn)


def staff_recipients(conn) -> list[str]:
    return mailer.recipients(conn)


def send_later(subject: str, template: str, to: list[str], kind: str, ref: str, on_result=None,
               attachments: list[tuple[str, bytes, str]] | None = None, **ctx) -> bool:
    """Render now (inside the request), send in a thread with its own connection. False when mail is not set up.
    `on_result(conn, ok)` runs after the attempt in the same thread (e.g. hand a code to staff when mail failed)."""
    app = current_app._get_current_object()
    from .db import get_db
    if not to or not mail_ready(get_db()):
        return False
    html = render_template(template, **ctx)

    def run():
        from .db import connect
        conn = connect(Path(app.config["DATABASE"]))
        try:
            ok, _err = mailer.deliver(conn, to, subject, html, kind, ref, attachments=attachments)
            if on_result is not None:
                on_result(conn, ok)
        finally:
            conn.close()

    if app.config.get("TESTING"):
        run()
    else:
        threading.Thread(target=run, name="lease-mail", daemon=True).start()
    return True


def base_url(conn) -> str:
    return mailer.settings(conn).get("base_url", "").rstrip("/")


def staff_notices(conn, today: date) -> dict:
    """What staff should act on now (shown on /leasing and counted in the menu)."""
    pending = conn.execute(
        "SELECT r.*, e.name AS employer FROM a3_reservation r JOIN employer e ON e.id=r.employer_id"
        " WHERE r.status='pending' AND r.hold_until>=? ORDER BY r.hold_until, r.id", (today.isoformat(),)).fetchall()
    codes = conn.execute(
        "SELECT c.*, l.contact_email, e.name AS employer FROM a3_portal_code c JOIN a3_link l ON l.id=c.link_id"
        " JOIN employer e ON e.id=l.employer_id WHERE c.delivery='staff' AND c.used_at IS NULL"
        " AND c.expires_at>=datetime('now','localtime') AND c.attempts<? ORDER BY c.id DESC",
        (lease_db.int_setting(conn, "code_attempts"),)).fetchall()
    from . import lease_ops
    ops = lease_ops.notices(conn, today)   # Stage 2: endings, document expiries, extension requests, disputes
    from . import lease_pay
    out = {"pending": pending, "codes": codes, "ending": ops["ending"], "expiring": ops["expiring"],
           "extensions": ops["extensions"], "disputes": ops["disputes"],
           "paid_proformas": lease_pay.paid_proformas(conn, today)}
    out["count"] = sum(len(v) for v in out.values() if isinstance(v, list))
    out["days"] = ops["days"]
    return out
