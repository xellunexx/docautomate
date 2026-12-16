"""Battery group „lifecycle“ (D5-03): a start that fails after a column was added must not lose the one-time
data backfill that the new column gates; the next clean start runs it."""
import pytest

from docautomate import db as dbm
from docautomate.db import connect, init_db


def _old_database(path):
    """A database as an older version left it: no candidate.status_changed_at yet, an unknown old status."""
    conn = connect(path)
    init_db(conn)
    conn.execute("DROP TRIGGER IF EXISTS trg_candidate_status")
    conn.execute("ALTER TABLE candidate DROP COLUMN status_changed_at")
    conn.execute("INSERT INTO candidate (name_cyr, status) VALUES ('Стар Работник', 'Стар-несъществуващ')")
    conn.commit()
    conn.close()


def _worker(path):
    conn = connect(path)
    try:
        r = conn.execute("SELECT status, status_changed_at, notes FROM candidate").fetchone()
        return dict(r)
    finally:
        conn.close()


def test_backfill_survives_a_failed_first_start(tmp_path, monkeypatch):
    control, crashed = tmp_path / "control.db", tmp_path / "crashed.db"
    _old_database(control)
    _old_database(crashed)
    conn = connect(control)
    init_db(conn)
    conn.close()
    expected = _worker(control)
    assert expected["status"] == "Нов" and expected["status_changed_at"] and "Стар статус" in expected["notes"]

    class Boom(dict):
        def items(self):
            raise RuntimeError("simulated crash late in init_db")

    monkeypatch.setattr(dbm, "COUNTRY_EN", Boom())
    conn = connect(crashed)
    with pytest.raises(RuntimeError):
        init_db(conn)
    conn.close()                       # nothing committed after the failure point
    monkeypatch.undo()
    conn = connect(crashed)
    init_db(conn)                      # the clean restart
    conn.close()
    got = _worker(crashed)
    assert got["status"] == "Нов" and got["status_changed_at"] and "Стар статус: Стар-несъществуващ" in got["notes"], got
    conn = connect(crashed)
    try:   # and the pending mark is cleared, so a third start does not run it again
        init_db(conn)
        assert _worker(crashed)["notes"].count("Стар статус") == 1
        assert not conn.execute("SELECT 1 FROM applied_step WHERE name LIKE 'backfill pending:%'").fetchone()
    finally:
        conn.close()
