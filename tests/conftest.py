import os
import shutil
import sys
from pathlib import Path

import pytest

# Test Turbo: disable crashing Word COM in non-COM unit tests & enable memory/no-fsync SQLite
os.environ.setdefault("DOCAUTOMATE_NO_PDF_COM", "1")
os.environ.setdefault("DOCAUTOMATE_FAST_DB", "1")


@pytest.fixture(autouse=True)
def _fast_password_hash(monkeypatch):
    """Use fast pbkdf2:sha256:1000 in unit tests (real werkzeug hash/verify, ~100x faster than scrypt)."""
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


@pytest.fixture(autouse=True)
def _no_mail_from_this_computer(monkeypatch):
    """A mail server named in this computer's environment would switch every test to „the server names the
    mailbox“ (docautomate/mailer.py): the tests set what they need themselves."""
    for name in ("SMTP_HOST", "SMTP_PORT", "SMTP_SECURITY", "SMTP_USER", "SMTP_PASSWORD", "MAIL_FROM",
                 "MAIL_REPLY_TO", "MAIL_TO", "MAIL_HOUR", "BASE_URL"):
        monkeypatch.delenv("DOCAUTOMATE_" + name, raising=False)


sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from docautomate.app import create_app  # noqa: E402
from docautomate.render import find_soffice  # noqa: E402


@pytest.fixture(scope="session")
def _seed_data_dir(tmp_path_factory):
    """Build and seed one master data_dir once per worker; each test gets an isolated copy in ~3ms."""
    seed = tmp_path_factory.mktemp("seed") / "data"
    create_app(data_dir=seed, testing=True)
    return seed


@pytest.fixture
def app(tmp_path, _seed_data_dir):
    target = tmp_path / "data"
    shutil.copytree(_seed_data_dir, target)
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
