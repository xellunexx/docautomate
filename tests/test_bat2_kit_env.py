"""Round 2, kit (battery KIT-R1, X4) and round 3 (KIT-PDF-1..3): what the shell carries never reaches a test, a key
one test loads does not leak into the next, and no test builds a real Anthropic client unless it opts in.

The check is a rule, written here on its own and not read from conftest: no DOCAUTOMATE_* variable outside the
test-kit switches and no AIRTABLE_*/ANTHROPIC_*/STAFCONSULT_* variable, PORTAL_HOSTS or SYNCHRO_URL reaches a test.
The shell below also carries switches that no hand-written list names (DOCAUTOMATE_FOO_PROBE), so a scrub that
names variables one by one cannot pass it."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PROBE = "KIT_ENV_PROBE"  # not in a scrubbed family: it must reach the child run
KIT_SWITCHES = {"DOCAUTOMATE_FAST_DB", "DOCAUTOMATE_NO_PDF_COM", "DOCAUTOMATE_TEST_ALLOW_COM", "DOCAUTOMATE_SOFFICE",
                "DOCAUTOMATE_PII_FILE", "DOCAUTOMATE_RELEASE"}
SHELL = {
    "ANTHROPIC_API_KEY": "sk-ant-shell-fake",
    "ANTHROPIC_BASE_URL": "http://127.0.0.1:9",
    "AIRTABLE_TOKEN": "pat-shell-fake",
    "AIRTABLE_BASE": "app-shell-fake",
    "DOCAUTOMATE_NO_AIRTABLE": "1",
    "DOCAUTOMATE_PORTAL_KEY": "stafconsult",
    "DOCAUTOMATE_LEASING": "1",
    "DOCAUTOMATE_SESSION_COOKIE": "stafconsult_session",   # set by the Staff Management unit (KIT-PDF-2)
    "DOCAUTOMATE_APP_NAME": "Staff Mgmt",
    "DOCAUTOMATE_SMTP_HOST": "127.0.0.1",                  # a mailbox login (KIT-PDF-1)
    "DOCAUTOMATE_SMTP_PORT": "9",
    "DOCAUTOMATE_SMTP_SECURITY": "starttls",
    "DOCAUTOMATE_SMTP_USER": "shell-user",
    "DOCAUTOMATE_SMTP_PASSWORD": "shell-password",
    "DOCAUTOMATE_MAIL_FROM": "shell@example.invalid",
    "DOCAUTOMATE_FOO_PROBE": "1",                          # no list names it (KIT-PDF-3)
    "STAFCONSULT_URL": "http://127.0.0.1:9",
    "STAFCONSULT_SESSION_COOKIE": "x",
    "PORTAL_HOSTS": "shell.example",
    "SYNCHRO_URL": "http://127.0.0.1:9",
}


def _leaked(environ) -> dict:
    out = {}
    for k, v in environ.items():
        name = k.upper()
        if name.startswith("DOCAUTOMATE_") and name not in KIT_SWITCHES:
            out[k] = v
        elif name.startswith(("AIRTABLE_", "ANTHROPIC_", "STAFCONSULT_")) or name in ("PORTAL_HOSTS", "SYNCHRO_URL"):
            out[k] = v
    return out


def test_no_scrubbed_variable_reaches_this_test():
    assert _leaked(os.environ) == {}


@pytest.mark.skipif(os.environ.get(PROBE) != "1", reason="runs only inside test_a_shell_env_never_reaches_a_test")
def test_probe_sees_a_clean_environment():
    import anthropic
    assert _leaked(os.environ) == {}
    with pytest.raises(RuntimeError):
        anthropic.Anthropic(api_key="x")


@pytest.mark.skipif(os.environ.get(PROBE) != "1", reason="runs only inside test_a_shell_env_never_reaches_a_test")
def test_probe_main_instance_seed(app):
    from docautomate import mailer, portal
    from docautomate.db import connect
    assert portal.instance_key() == "docautomate"
    assert app.config["SESSION_COOKIE_NAME"] != "stafconsult_session"
    conn = connect(Path(app.config["DATABASE"]))
    try:
        s = mailer.settings(conn)
    finally:
        conn.close()
    assert not s.get("smtp_host") and not s.get("smtp_user") and not s.get("smtp_password")


def test_a_shell_env_never_reaches_a_test():
    """A pytest run from a shell carrying every switch, the dotenv test (which loads a key) first."""
    env = {**os.environ, **SHELL, PROBE: "1", "DOCAUTOMATE_NO_PDF_COM": "1"}
    me = "tests/test_bat2_kit_env.py"
    cmd = [sys.executable, "-m", "pytest", "-q", "-n", "0", "-p", "no:randomly", "-p", "no:cacheprovider",
           "tests/test_ai_text.py::test_dotenv_loader_does_not_override",
           f"{me}::test_probe_sees_a_clean_environment", f"{me}::test_probe_main_instance_seed",
           f"{me}::test_no_scrubbed_variable_reaches_this_test",
           "tests/test_schedule.py::test_grid_columns_follow_the_clients_order",  # went red in the SM shell (X4)
           "tests/test_crossorigin.py::test_a_tool_without_cookies_may_sign_in",  # red with SESSION_COOKIE (KIT-PDF-2)
           "tests/test_crossorigin.py::test_sign_in_cookie_carries_samesite_lax"]
    r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=300)
    assert r.returncode == 0 and "7 passed" in r.stdout, r.stdout[-3000:] + r.stderr[-2000:]


def test_the_real_client_refuses_without_opt_in():
    import anthropic
    with pytest.raises(RuntimeError, match="allow_anthropic_client"):
        anthropic.Anthropic(api_key="x")


@pytest.mark.allow_anthropic_client
def test_the_real_client_is_built_with_opt_in():
    import anthropic
    c = anthropic.Anthropic(api_key="x")  # building makes no call
    assert type(c).__name__ == "Anthropic"
