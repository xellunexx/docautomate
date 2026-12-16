"""The test kit itself (battery D9-01, D9-10, D9-11/D10-07/D5-09/S5-08): what the shell exports must not change
what the suite does, and at least one test runs with the server's own password hash and SQLite journal."""
import os
import sqlite3
from pathlib import Path

import pytest

from docautomate import airtable_sync, render
from docautomate.app import create_app
from docautomate.db import connect


def test_word_is_off_whatever_the_shell_exported():
    # conftest forces "1"; only the explicit opt-in DOCAUTOMATE_TEST_ALLOW_COM=1 may let Word start
    if os.environ.get("DOCAUTOMATE_TEST_ALLOW_COM") == "1":
        pytest.skip("Word COM explicitly allowed for this run")
    assert os.environ["DOCAUTOMATE_NO_PDF_COM"] == "1"
    assert render.converter_name() != "word"


def test_inherited_airtable_switches_do_not_reach_a_test():
    assert "DOCAUTOMATE_NO_AIRTABLE" not in os.environ and "AIRTABLE_TOKEN" not in os.environ
    assert not airtable_sync.enabled()


def test_ordinary_tests_use_the_fast_database():
    assert os.environ.get("DOCAUTOMATE_FAST_DB") == "1"


@pytest.mark.production_settings
def test_server_password_hash_and_journal(tmp_path):
    """The server's settings, not the Test Turbo ones: werkzeug's default hash (scrypt) for the first user, a user
    added on /users and a changed password, and SQLite's rollback journal with fsync."""
    assert "DOCAUTOMATE_FAST_DB" not in os.environ
    app = create_app(data_dir=tmp_path / "data", testing=True)
    c = app.test_client()
    assert c.post("/setup", data={"username": "shef", "full_name": "Шеф", "password": "dobra-parola",
                                  "password2": "dobra-parola"}).status_code == 302
    assert c.post("/users", data={"username": "vtori", "password": "vtora-parola",
                                  "password2": "vtora-parola"}).status_code == 302
    d = connect(Path(app.config["DATABASE"]))
    uid = d.execute("SELECT id FROM app_user WHERE username='vtori'").fetchone()[0]
    assert c.post(f"/users/{uid}", data={"full_name": "Втори", "is_active": "1",
                                         "password": "nova-parola-1"}).status_code == 302
    hashes = dict(d.execute("SELECT username, password_hash FROM app_user").fetchall())
    assert set(hashes) == {"shef", "vtori"}
    for name, h in hashes.items():
        assert h.startswith("scrypt:"), (name, h.split("$")[0])
    other = app.test_client()
    assert other.post("/login", data={"username": "vtori", "password": "nova-parola-1"}).status_code == 302
    # the production journal: a real file journal with fsync, not the in-memory one of the fast tests
    assert d.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert d.execute("PRAGMA synchronous").fetchone()[0] != 0
    d.close()


@pytest.mark.production_settings
def test_production_journal_locks_a_second_writer_and_keeps_both_writes(tmp_path):
    """Two connections as two requests: while one writes, the other waits (here: gives up after 0.1 s instead of
    corrupting anything); after the commit both writes are on disk."""
    app = create_app(data_dir=tmp_path / "data", testing=True)
    db = Path(app.config["DATABASE"])
    first, second = connect(db), connect(db)
    second.execute("PRAGMA busy_timeout = 100")
    first.execute("BEGIN IMMEDIATE")
    first.execute("INSERT INTO candidate (name_cyr) VALUES ('Първи')")
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        second.execute("INSERT INTO candidate (name_cyr) VALUES ('Втори')")
    first.commit()
    second.execute("INSERT INTO candidate (name_cyr) VALUES ('Втори')")
    second.commit()
    first.close()
    second.close()
    again = connect(db)
    names = sorted(r[0] for r in again.execute("SELECT name_cyr FROM candidate WHERE name_cyr IN ('Първи','Втори')"))
    assert names == ["Втори", "Първи"]
    again.close()
