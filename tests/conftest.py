import os
import shutil
import sys
from pathlib import Path

import pytest

# Test Turbo: memory/no-fsync SQLite (tests marked "production_settings" run without it, see below).
os.environ.setdefault("DOCAUTOMATE_FAST_DB", "1")

# Word COM opens windows on the operator's desktop: off for every test run, whatever the shell exported (an
# inherited "0" or "" used to switch it back on, because render.py only checks for "1"). The one way to let a
# test start Word is the explicit opt-in DOCAUTOMATE_TEST_ALLOW_COM=1.
if os.environ.get("DOCAUTOMATE_TEST_ALLOW_COM") != "1":
    os.environ["DOCAUTOMATE_NO_PDF_COM"] = "1"

# What the shell may carry never reaches a test (battery KIT-R1, X4; battery 3 KIT-PDF-1/2): the server units set
# instance switches (DOCAUTOMATE_PORTAL_KEY, _LEASING, _SESSION_COOKIE, _APP_NAME, _NO_AIRTABLE, ...), the mailbox
# login (DOCAUTOMATE_SMTP_*, _MAIL_*), STAFCONSULT_*, PORTAL_HOSTS and SYNCHRO_URL; an operator may have exported a
# real AIRTABLE_* token or ANTHROPIC_* key. The scrub is a rule, not a list of names: every DOCAUTOMATE_* variable
# goes except the test-kit switches in _KEPT_ENV, and so does every variable of the families in _SCRUBBED_PREFIXES
# and _SCRUBBED_NAMES. A switch added later inside these families (a new DOCAUTOMATE_* say) is covered without touching
# this file; one outside them (a bare SMTP_PASSWORD, a GMAIL_*) is not, and tests/test_bat3_kit.py
# (test_every_env_variable_the_program_reads_is_scrubbed) fails until a family here covers it: it parses
# docautomate/ and checks every name read through os.environ or os.getenv (an alias, an in-test, a split line
# included) against _scrubbed below, apart from the OS variables it lists by name (OS_NAMES). Every test starts
# from the main instance with no token, no key and no mailbox; a test that needs one sets its own with monkeypatch.
# The scrub runs once here (so session fixtures such as the seeded data_dir are built clean too) and again before
# every test (so a value one test leaked into os.environ is gone for the next).
_KEPT_ENV = frozenset({
    "DOCAUTOMATE_FAST_DB", "DOCAUTOMATE_NO_PDF_COM", "DOCAUTOMATE_TEST_ALLOW_COM", "DOCAUTOMATE_SOFFICE",
    # inputs of the release check in tests/test_templates.py (README): they change what the suite checks, never how
    # the program behaves
    "DOCAUTOMATE_PII_FILE", "DOCAUTOMATE_RELEASE",
})
_SCRUBBED_PREFIXES = ("DOCAUTOMATE_", "AIRTABLE_", "ANTHROPIC_", "STAFCONSULT_")
_SCRUBBED_NAMES = frozenset({"PORTAL_HOSTS", "SYNCHRO_URL"})


def _scrubbed(name: str) -> bool:
    name = name.upper()
    if name in _KEPT_ENV:
        return False
    return name in _SCRUBBED_NAMES or name.startswith(_SCRUBBED_PREFIXES)


def _scrub_env() -> None:
    for name in [k for k in os.environ if _scrubbed(k)]:
        os.environ.pop(name, None)


_scrub_env()


@pytest.fixture(autouse=True)
def _no_inherited_env():
    _scrub_env()


@pytest.fixture(autouse=True)
def _no_real_smtp(request, monkeypatch):
    """No test opens a mail connection (with a mailbox login from the shell it would send real mail): smtplib.SMTP
    and SMTP_SSL refuse, and a test that tried one fails even when the program swallowed the refusal. A test that
    checks sending installs its own fake (monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", Fake)); one that needs
    the real classes opts in with @pytest.mark.allow_smtp. The fixture's value is the list of refused attempts (a
    test of the guard itself empties it after checking)."""
    if request.node.get_closest_marker("allow_smtp"):
        yield []
        return
    import smtplib
    tried = []

    def _refuse(*a, **kw):
        tried.append(a[:2])
        raise RuntimeError("tests never open a real SMTP connection; install a fake smtplib.SMTP/SMTP_SSL or "
                           "mark the test allow_smtp")

    monkeypatch.setattr(smtplib, "SMTP", _refuse)
    monkeypatch.setattr(smtplib, "SMTP_SSL", _refuse)
    yield tried
    if tried:
        pytest.fail(f"the test tried to open a real SMTP connection: {tried}", pytrace=False)


@pytest.fixture(autouse=True)
def _no_real_anthropic_client(request, monkeypatch):
    """No test builds a real Anthropic client (it would call api.anthropic.com, with a real key at a cost): the
    constructors raise. A test that needs the real class opts in with @pytest.mark.allow_anthropic_client."""
    if request.node.get_closest_marker("allow_anthropic_client"):
        return
    try:
        import anthropic
    except ImportError:  # pragma: no cover
        return

    def _refuse(*a, **kw):
        raise RuntimeError("tests never build a real Anthropic client; pass client= or mark the test "
                           "allow_anthropic_client")

    monkeypatch.setattr(anthropic, "Anthropic", _refuse)
    monkeypatch.setattr(anthropic, "AsyncAnthropic", _refuse)


def pytest_configure(config):
    config.addinivalue_line("markers", "production_settings: run with the production password hash and the "
                                       "production SQLite journal (no Test Turbo shortcuts)")
    config.addinivalue_line("markers", "allow_anthropic_client: the test may build a real anthropic.Anthropic "
                                       "client (all others get one that raises)")
    config.addinivalue_line("markers", "allow_smtp: the test may use the real smtplib.SMTP / SMTP_SSL classes "
                                       "(all others get ones that refuse)")


@pytest.fixture(autouse=True)
def _production_settings(request, monkeypatch):
    """A test marked production_settings runs the database without DOCAUTOMATE_FAST_DB (journal and fsync as on
    the server). Its password hash is left alone by _fast_password_hash."""
    if request.node.get_closest_marker("production_settings"):
        monkeypatch.delenv("DOCAUTOMATE_FAST_DB", raising=False)


@pytest.fixture(autouse=True)
def _fast_password_hash(request, monkeypatch):
    """Use fast pbkdf2:sha256:1000 in unit tests (real werkzeug hash/verify, ~100x faster than scrypt).
    Not for tests marked production_settings: they check what the server really stores."""
    if request.node.get_closest_marker("production_settings"):
        return
    import werkzeug.security as _ws
    _orig = _ws.generate_password_hash

    def _fast(password, method="pbkdf2:sha256:1000", salt_length=16):
        return _orig(password, method=method, salt_length=salt_length)

    monkeypatch.setattr(_ws, "generate_password_hash", _fast)
    try:
        import docautomate.auth as _auth
        monkeypatch.setattr(_auth, "generate_password_hash", _fast)
    except Exception:
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from docautomate.app import create_app  # noqa: E402
from docautomate.render import find_soffice  # noqa: E402


@pytest.fixture(scope="session")
def _seed_data_dir(tmp_path_factory):
    """Build and seed one master data_dir once per worker; each test gets an isolated copy in ~3ms."""
    seed = tmp_path_factory.mktemp("seed") / "data"
    create_app(data_dir=seed, testing=True)
    return seed


@pytest.fixture(scope="session")
def _seed_data_dir_sm(tmp_path_factory):
    """The same for the Стаф Мениджмънт program: its database is seeded with its own case types and master links."""
    seed = tmp_path_factory.mktemp("seed-sm") / "data"
    before = os.environ.get("DOCAUTOMATE_PORTAL_KEY")
    os.environ["DOCAUTOMATE_PORTAL_KEY"] = "stafconsult"
    try:
        create_app(data_dir=seed, testing=True)
    finally:
        if before is None:
            os.environ.pop("DOCAUTOMATE_PORTAL_KEY", None)
        else:
            os.environ["DOCAUTOMATE_PORTAL_KEY"] = before
    return seed


@pytest.fixture
def sm_instance(monkeypatch):
    """Run the test as the Стаф Мениджмънт program (DOCAUTOMATE_PORTAL_KEY=stafconsult). Its database holds only its
    own case types, so a test of Стаф Мениджмънт cases needs this, not the Стаф Консултинг default."""
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")


@pytest.fixture
def app(tmp_path, request):
    sm = os.environ.get("DOCAUTOMATE_PORTAL_KEY") == "stafconsult"
    target = tmp_path / "data"
    shutil.copytree(request.getfixturevalue("_seed_data_dir_sm" if sm else "_seed_data_dir"), target)
    return create_app(data_dir=target, testing=True)


@pytest.fixture
def client(app):
    """A logged-in super user, like the office owner. Tests for plain users and anonymous access
    make their own clients."""
    c = app.test_client()
    make_user(app, "test", "Тест Тестов", is_super=True)
    r = c.post("/login", data={"username": "test", "password": "parola-123"})
    assert r.status_code == 302
    return c


def make_user(app, username, full_name="", is_super=False, password="parola-123"):
    from werkzeug.security import generate_password_hash

    from docautomate.db import connect
    conn = connect(Path(app.config["DATABASE"]))
    conn.execute("INSERT INTO app_user (username, full_name, password_hash, is_super) VALUES (?,?,?,?)",
                 (username, full_name, generate_password_hash(password, method="pbkdf2:sha256:1000"), 1 if is_super else 0))
    conn.commit()
    conn.close()


needs_pdf = pytest.mark.skipif(find_soffice() is None, reason="LibreOffice not installed")


# The front-door rule (docautomate/crossorigin.py) refuses a post that carries cookies and none of the marks a
# browser adds to every request (Sec-Fetch-Site, Origin, Referer). The test client adds none, so a request that
# sets none of the three itself says what a browser says for a page of the program: Sec-Fetch-Site: same-origin.
# A test that needs a truly bare request uses bare(client).
ORIGIN_MARKS = ("HTTP_SEC_FETCH_SITE", "HTTP_ORIGIN", "HTTP_REFERER")


def bare(c):
    """A test client whose requests carry only the headers the test gives them: no default mark."""
    c.bare_marks = True
    return c


@pytest.fixture(autouse=True)
def _own_page_mark(monkeypatch):
    """Every test client, also of apps built outside the app fixture; redirects that are followed included."""
    import werkzeug.test as _wt
    _run = _wt.Client.run_wsgi_app

    def run_wsgi_app(self, environ, buffered=False):
        if not getattr(self, "bare_marks", False) and not any(k in environ for k in ORIGIN_MARKS):
            environ["HTTP_SEC_FETCH_SITE"] = "same-origin"
        return _run(self, environ, buffered=buffered)

    monkeypatch.setattr(_wt.Client, "run_wsgi_app", run_wsgi_app)
