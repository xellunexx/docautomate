"""Round 3, kit (KIT-PDF-1, KIT-PDF-4): no test opens a real mail connection unless it opts in, and one that
tries fails even when the program swallows the refusal; the portal header shows the Staff Management logo."""
import os
import smtplib
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PROBE = "KIT_SMTP_PROBE"


def test_smtp_refuses_without_opt_in(_no_real_smtp):
    with pytest.raises(RuntimeError, match="allow_smtp"):
        smtplib.SMTP("127.0.0.1", 9, timeout=1)
    with pytest.raises(RuntimeError, match="allow_smtp"):
        smtplib.SMTP_SSL("127.0.0.1", 9, timeout=1)
    assert _no_real_smtp == [("127.0.0.1", 9), ("127.0.0.1", 9)]
    _no_real_smtp.clear()  # both were expected here; the guard's teardown check is tested below


@pytest.mark.allow_smtp
def test_smtp_opt_in_gets_the_real_classes():
    assert isinstance(smtplib.SMTP, type) and isinstance(smtplib.SMTP_SSL, type)


def test_a_local_fake_replaces_the_guard(monkeypatch):
    class FakeSMTP:
        def __init__(self, *a, **kw):
            self.args = a
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    assert smtplib.SMTP_SSL("h", 465).args == ("h", 465)


@pytest.mark.skipif(os.environ.get(PROBE) != "1", reason="runs only inside test_a_swallowed_smtp_attempt_fails")
def test_probe_mail_sent_with_a_mailbox(app):
    """A mailbox saved in the settings: mailer.deliver catches the refusal and logs a failure, as on a network
    error. The guard must still fail this test."""
    from docautomate import mailer
    from docautomate.db import connect
    conn = connect(Path(app.config["DATABASE"]))
    try:
        for k, v in {"smtp_host": "127.0.0.1", "smtp_port": "9", "mail_from": "a@example.invalid"}.items():
            conn.execute("INSERT OR REPLACE INTO setting (key, value) VALUES (?,?)", (k, v))
        conn.commit()
        ok, _ = mailer.deliver(conn, ["b@example.invalid"], "s", "<p>x</p>", kind="probe", period="p")
    finally:
        conn.close()
    assert ok is False


def test_a_swallowed_smtp_attempt_fails():
    env = {**os.environ, PROBE: "1", "DOCAUTOMATE_NO_PDF_COM": "1"}
    cmd = [sys.executable, "-m", "pytest", "-q", "-n", "0", "-p", "no:randomly", "-p", "no:cacheprovider",
           "tests/test_bat3_kit.py::test_probe_mail_sent_with_a_mailbox"]
    r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=300)
    out = r.stdout + r.stderr
    assert r.returncode != 0 and "tried to open a real SMTP connection" in out, out[-3000:]
