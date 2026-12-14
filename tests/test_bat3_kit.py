"""Round 3, kit (KIT-PDF-1, KIT-PDF-4): no test opens a real mail connection unless it opts in, and one that
tries fails even when the program swallows the refusal, while a test's own fake sending through mailer.deliver stays
green; every environment variable the program reads is covered by the conftest scrub rule (REV-KIT-1, REV-KIT-2)."""
import os
import re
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


def test_a_local_fake_replaces_the_guard(app, monkeypatch, _no_real_smtp):
    """The documented way to test sending: a test installs its own fake over the guard. The program's real send
    path (mailer.deliver with a mailbox saved in the settings) reaches the fake, the message goes out, nothing is
    recorded as a refused attempt, so the guard's teardown check stays green."""
    from docautomate import mailer
    from docautomate.db import connect
    opened = []

    class FakeSMTP:
        def __init__(self, host, port, **kw):
            opened.append((host, port))
            self.sent = []

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def login(self, user, password):
            opened.append(("login", user))

        def send_message(self, msg):
            opened.append(("sent", msg["To"]))

    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", FakeSMTP)
    conn = connect(Path(app.config["DATABASE"]))
    try:
        for k, v in {"smtp_host": "fake.example.invalid", "smtp_port": "465", "smtp_user": "u@example.invalid",
                     "mail_from": "a@example.invalid"}.items():
            conn.execute("INSERT OR REPLACE INTO setting (key, value) VALUES (?,?)", (k, v))
        conn.commit()
        ok, error = mailer.deliver(conn, ["b@example.invalid"], "s", "<p>x</p>", kind="kit", period="p")
        logged = conn.execute("SELECT ok FROM mail_log WHERE kind='kit'").fetchall()
    finally:
        conn.close()
    assert (ok, error) == (True, "")
    assert opened == [("fake.example.invalid", 465), ("login", "u@example.invalid"), ("sent", "b@example.invalid")]
    assert [r[0] for r in logged] == [1]
    assert _no_real_smtp == []


# --- REV-KIT-2: every environment variable the program reads is covered by the conftest scrub rule -------------
# The scrub (tests/conftest.py) is a rule over name families, so a new switch inside a family is covered by itself;
# a switch outside every family (say SMTP_PASSWORD or GMAIL_TOKEN) would reach tests from the shell. This check reads
# every os.environ / os.getenv in docautomate/ and fails for a name the rule does not scrub, unless the name is a kept
# test-kit switch (_KEPT_ENV) or an operating-system variable listed below.
OS_NAMES = frozenset({"WINDIR", "PROGRAMFILES", "PROGRAMFILES(X86)", "TZ"})  # set by Windows / the OS, never a switch
_ENV_CALL = re.compile(r"\b(?:environ\s*(?:\.\s*(?:get|pop|setdefault)\s*\(|(?P<sub>\[))|getenv\s*\()"
                       r"""\s*(?P<arg>[rbuRBU]?(?P<q>["'])[^"'\n]*(?P=q)|[^\s,)\]]+)"""
                       r"(?P<concat>\s*\+)?(?P<store>\s*\]\s*=(?!=))?")
_LITERAL = re.compile(r"""^[rbuRBU]?(["'])(?P<name>[^"']+)\1$""")


def _env_reads(source: str):
    """(kind, value, line) for every environment read in a source text: ("name", NAME) for a literal name,
    ("prefix", PREFIX) for a literal joined with + to something computed, ("dynamic", expr) for a computed name.
    A store under a computed name (os.environ[k] = v, the .env loader) is not a read and is skipped."""
    for m in _ENV_CALL.finditer(source):
        line = source.count("\n", 0, m.start()) + 1
        lit = _LITERAL.match(m.group("arg"))
        if lit:
            yield ("prefix" if m.group("concat") else "name"), lit.group("name"), line
        elif not (m.group("sub") and m.group("store")):
            yield "dynamic", m.group("arg"), line


def _uncovered(reads, scrubbed, kept) -> list:
    out = []
    for kind, value, where in reads:
        name = value.upper()
        if kind == "name" and not (scrubbed(name) or name in kept or name in OS_NAMES):
            out.append((where, value))
        elif kind == "prefix" and not scrubbed(name + "ANY_NEW_SWITCH"):
            out.append((where, value + "*"))
        elif kind == "dynamic":
            out.append((where, f"<computed name {value}>"))
    return out


def _conftest(request):
    for plugin in request.config.pluginmanager.get_plugins():
        if Path(getattr(plugin, "__file__", "") or "").resolve() == ROOT / "tests" / "conftest.py":
            return plugin
    raise AssertionError("tests/conftest.py is not loaded")


def test_the_env_detector_flags_a_switch_outside_the_scrubbed_families(request):
    rule = _conftest(request)
    invented = "\n".join([
        'a = os.environ.get("SMTP_PASSWORD", "")',        # a new switch outside every family
        "b = os.getenv('GMAIL_APP_TOKEN')",
        'c = os.environ["DOCAUTOMATE_NEW_SWITCH"]',        # inside a family: covered
        'd = os.environ.get("MAILBOX_" + key, "")',        # a computed name under an unscrubbed prefix
        'e = os.environ.get("DOCAUTOMATE_" + key, "")',    # a computed name under a scrubbed prefix: covered
        'f = os.environ.get(name)',                        # nothing to check: must be named
        'g = os.environ.get("WINDIR", "")',                # an OS variable
        "os.environ[k] = v",                               # a store (the .env loader), not a read
        'h = os.environ["SMTP_" + key]',                   # a computed name under an unscrubbed prefix
        'i = os.environ.get("ProgramFiles(x86)", "")',     # an OS variable with a bracket in its name
        'j = os.environ.get("MAIL(X)_KEY")',               # a bracketed name outside every family
    ])
    found = _uncovered(_env_reads(invented), rule._scrubbed, rule._KEPT_ENV)
    assert found == [(1, "SMTP_PASSWORD"), (2, "GMAIL_APP_TOKEN"), (4, "MAILBOX_*"), (6, "<computed name name>"),
                     (9, "SMTP_*"), (11, "MAIL(X)_KEY")]


def test_every_env_variable_the_program_reads_is_scrubbed(request):
    rule = _conftest(request)
    found, reads = [], 0
    for path in sorted((ROOT / "docautomate").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        hits = list(_env_reads(path.read_text(encoding="utf-8")))
        reads += len(hits)
        found += [(rel, line, what) for line, what in _uncovered(hits, rule._scrubbed, rule._KEPT_ENV)]
    assert reads > 20, reads  # the scan sees the program's reads (a broken pattern would find none and pass)
    assert found == [], ("these environment variables reach tests from the shell: widen _SCRUBBED_PREFIXES / "
                         f"_SCRUBBED_NAMES in tests/conftest.py, or list an OS variable in OS_NAMES: {found}")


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
