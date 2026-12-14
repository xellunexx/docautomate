"""Battery group „lifecycle“: the Airtable read must survive failures, never lose a person's edit to a race,
stop retrying a rate limit, run once at a time, and count only committed work (D4-F1..F5).
No network: fetch_airtable is replaced, or given a fake session."""
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from docautomate import airtable_sync, auth, importer
from docautomate.db import connect, init_db


def _db(tmp_path):
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    auth.init(conn)
    conn.commit()
    return conn


def _drain():
    while not airtable_sync._queue.empty():
        airtable_sync._queue.get_nowait()


class _Stop(BaseException):
    """Ends the endless background loop inside a test."""


def test_the_background_loop_survives_a_failed_round_and_logs_it(tmp_path, monkeypatch):
    """D4-F1: one „database is locked“ must not kill the thread; it is logged and the next round runs."""
    _db(tmp_path).close()
    _drain()
    calls = []

    def failing_pull(conn, files=True):
        calls.append(1)
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
        raise _Stop()

    monkeypatch.setattr(airtable_sync, "pull", failing_pull)
    monkeypatch.setattr(airtable_sync, "PULL_INTERVAL", 0)
    monkeypatch.setattr(airtable_sync, "_QUEUE_WAIT", 0.01, raising=False)
    monkeypatch.setattr(airtable_sync, "_ERROR_BACKOFF", 0, raising=False)
    with pytest.raises(_Stop):
        airtable_sync._worker(SimpleNamespace(config={"DATABASE": str(tmp_path / "t.db")}))
    assert len(calls) == 2
    c = connect(tmp_path / "t.db")
    try:
        msgs = [r[0] for r in c.execute("SELECT message FROM sync_log WHERE direction='error'")]
    finally:
        c.close()
    assert any("database is locked" in m for m in msgs), msgs


def test_a_person_edit_made_during_the_merge_is_not_overwritten(tmp_path, monkeypatch):
    """D4-F2: the record is read and written in one write transaction; a person's save waits for it and wins."""
    conn = _db(tmp_path)
    records = [{"_id": "recA", "Име": "Иван", "Контакт": "airtable-old"}]
    monkeypatch.setattr(importer, "fetch_airtable", lambda *a, **k: records)
    airtable_sync.pull(conn, files=False)
    cid = conn.execute("SELECT id FROM candidate").fetchone()[0]
    records[:] = [{"_id": "recA", "Име": "Иван", "Контакт": "airtable-new"}]

    def staff_save():
        other = connect(tmp_path / "t.db")
        try:
            other.execute("UPDATE candidate SET contact='typed-by-person' WHERE id=?", (cid,))
            other.execute("INSERT INTO audit_log (user_id, username, action, entity, entity_id, field, new_value)"
                          " VALUES (1, 'служител', 'update', 'candidate', ?, 'contact', 'typed-by-person')", (cid,))
            other.commit()
        finally:
            other.close()

    real = airtable_sync.local_fields
    started = []

    def local_fields_then_staff_saves(c, cand):
        out = real(c, cand)
        if not started:
            t = threading.Thread(target=staff_save)
            started.append(t)
            t.start()
            t.join(1.0)    # the person presses „Запази“ right after the read
        return out

    monkeypatch.setattr(airtable_sync, "local_fields", local_fields_then_staff_saves)
    airtable_sync.pull(conn, files=False)
    started[0].join(10)
    monkeypatch.setattr(airtable_sync, "local_fields", real)
    assert conn.execute("SELECT contact FROM candidate WHERE id=?", (cid,)).fetchone()[0] == "typed-by-person"
    s = airtable_sync.pull(conn, files=False)          # and the next read keeps it and shows the conflict
    assert conn.execute("SELECT contact FROM candidate WHERE id=?", (cid,)).fetchone()[0] == "typed-by-person"
    assert s["errors"] == 0


def test_a_repeated_rate_limit_gives_up_after_a_few_tries(monkeypatch):
    """D4-F3: HTTP 429 forever must end in an error, not an endless loop."""
    slept = []
    monkeypatch.setattr(importer.time, "sleep", lambda s: slept.append(s))

    class Limited:
        status_code = 429
        headers = {}

    class Session:
        n = 0

        def get(self, *a, **k):
            Session.n += 1
            if Session.n > 40:
                raise AssertionError("harness stop: the read would loop forever")
            return Limited()

    with pytest.raises(RuntimeError, match="429"):
        importer.fetch_airtable("fake", session=Session())
    assert Session.n <= 6 and sum(slept) <= 200, (Session.n, slept)


def test_a_rate_limit_that_clears_still_reads_everything(monkeypatch):
    monkeypatch.setattr(importer.time, "sleep", lambda s: None)
    answers = [SimpleNamespace(status_code=429, headers={"Retry-After": "2"}),
               SimpleNamespace(status_code=200, raise_for_status=lambda: None,
                               json=lambda: {"records": [{"id": "rec1", "fields": {"Име": "А"}}]})]

    class Session:
        def get(self, *a, **k):
            return answers.pop(0)

    assert [r["_id"] for r in importer.fetch_airtable("fake", session=Session())] == ["rec1"]


def test_only_one_read_runs_at_a_time(tmp_path, monkeypatch):
    """D4-F4: a second read while one runs returns at once as busy, without reading or logging errors."""
    conn = _db(tmp_path)
    go, entered = threading.Event(), threading.Event()
    records = [{"_id": f"rec{i}", "Име": f"Работник {i}"} for i in range(5)]

    def fetch(*a, **k):
        if not entered.is_set():
            entered.set()
            go.wait(10)
        return records

    monkeypatch.setattr(importer, "fetch_airtable", fetch)
    results = {}

    def background():
        c = connect(tmp_path / "t.db")
        try:
            results["background"] = airtable_sync.pull(c, files=False)
        finally:
            c.close()

    t = threading.Thread(target=background)
    t.start()
    assert entered.wait(10)
    try:
        results["manual"] = airtable_sync.pull(conn, files=False)
    finally:
        go.set()
        t.join(20)
    assert results["manual"].get("busy") is True, results
    assert results["background"]["created"] == 5 and results["background"]["errors"] == 0, results
    assert conn.execute("SELECT count(*) FROM sync_log WHERE direction='error'").fetchone()[0] == 0


def test_manual_button_says_a_read_is_already_running(client, monkeypatch):
    monkeypatch.setenv("AIRTABLE_TOKEN", "fake-token")

    def no_network(*a, **k):
        raise AssertionError("network read attempted")

    monkeypatch.setattr(importer, "fetch_airtable", no_network)
    assert airtable_sync._pull_lock.acquire(timeout=5)
    try:
        r = client.post("/schedule/sync", follow_redirects=True)
    finally:
        airtable_sync._pull_lock.release()
    assert "вече тече" in r.get_data(as_text=True)


def test_stats_count_only_committed_work_and_the_map_error_is_kept(tmp_path, monkeypatch):
    """D4-F5: a rolled-back new worker is not counted, and the import-map error line survives the rollback."""
    conn = _db(tmp_path)
    (tmp_path / "import-map.json").write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(importer, "fetch_airtable", lambda *a, **k: [{"_id": "recN", "Име": "Нов Човек"}])

    def broken_extra(*a, **k):
        raise RuntimeError("injected record failure")

    monkeypatch.setattr(airtable_sync, "_pull_extra", broken_extra)
    stats = airtable_sync.pull(conn, files=False)
    assert conn.execute("SELECT count(*) FROM candidate").fetchone()[0] == 0
    assert stats["created"] == 0 and stats["errors"] == 1, stats
    msgs = [r[0] for r in conn.execute("SELECT message FROM sync_log WHERE direction='error' ORDER BY id")]
    assert any(m.startswith("import-map.json") for m in msgs) and any("injected" in m for m in msgs), msgs
