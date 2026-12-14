"""Round 2, kit (battery KIT-R1, X4): what the shell carries never reaches a test, a key one test loads does not
leak into the next, and no test builds a real Anthropic client unless it opts in."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

import conftest

ROOT = Path(__file__).resolve().parent.parent
PROBE = "DOCAUTOMATE_TEST_KIT_PROBE"
SHELL = {
    "ANTHROPIC_API_KEY": "sk-ant-shell-fake",
    "AIRTABLE_TOKEN": "pat-shell-fake",
    "DOCAUTOMATE_NO_AIRTABLE": "1",
    "DOCAUTOMATE_PORTAL_KEY": "stafconsult",
    "DOCAUTOMATE_LEASING": "1",
    "STAFCONSULT_URL": "http://127.0.0.1:9",
    "PORTAL_HOSTS": "shell.example",
    "SYNCHRO_URL": "http://127.0.0.1:9",
}


def test_every_shell_switch_is_scrubbed():
    assert set(SHELL) <= set(conftest._INHERITED_ENV)


@pytest.mark.skipif(os.environ.get(PROBE) != "1", reason="runs only inside test_a_shell_env_never_reaches_a_test")
def test_probe_sees_a_clean_environment():
    import anthropic
    left = {k: os.environ[k] for k in SHELL if k in os.environ}
    assert left == {}
    with pytest.raises(RuntimeError):
        anthropic.Anthropic(api_key="x")


@pytest.mark.skipif(os.environ.get(PROBE) != "1", reason="runs only inside test_a_shell_env_never_reaches_a_test")
def test_probe_main_instance_seed(app):
    from docautomate import portal
    assert portal.instance_key() == "docautomate"


def test_a_shell_env_never_reaches_a_test():
    """A pytest run from a shell carrying every switch, the dotenv test (which loads a key) first."""
    env = {**os.environ, **SHELL, PROBE: "1", "DOCAUTOMATE_NO_PDF_COM": "1"}
    me = "tests/test_bat2_kit_env.py"
    cmd = [sys.executable, "-m", "pytest", "-q", "-n", "0", "-p", "no:randomly", "-p", "no:cacheprovider",
           "tests/test_ai_text.py::test_dotenv_loader_does_not_override",
           f"{me}::test_probe_sees_a_clean_environment", f"{me}::test_probe_main_instance_seed",
           "tests/test_schedule.py::test_grid_columns_follow_the_clients_order"]  # went red in the SM shell (X4)
    r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=300)
    assert r.returncode == 0 and "4 passed" in r.stdout, r.stdout[-3000:] + r.stderr[-2000:]


def test_the_real_client_refuses_without_opt_in():
    import anthropic
    with pytest.raises(RuntimeError, match="allow_anthropic_client"):
        anthropic.Anthropic(api_key="x")


@pytest.mark.allow_anthropic_client
def test_the_real_client_is_built_with_opt_in():
    import anthropic
    c = anthropic.Anthropic(api_key="x")  # building makes no call
    assert type(c).__name__ == "Anthropic"
