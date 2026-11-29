"""The Airtable sync must never write to Airtable while the lock is on (operator decision 2026-11-29).
No real network: every request goes to a fake session that records the HTTP method."""
from docautomate import airtable_sync
from docautomate.db import connect, init_db


class FakeSession:
    def __init__(self):
        self.calls = []

    def _record(self, method, *a, **k):
        self.calls.append(method)
        raise AssertionError(f"network call {method} attempted")

    def get(self, *a, **k):
        return self._record("GET", *a, **k)

    def post(self, *a, **k):
        return self._record("POST", *a, **k)

    def patch(self, *a, **k):
        return self._record("PATCH", *a, **k)

    def request(self, method, *a, **k):
        return self._record(method, *a, **k)


def _db(tmp_path):
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    return conn


def test_lock_is_on():
    assert airtable_sync.AIRTABLE_WRITES_ALLOWED is False


def test_push_record_sends_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("AIRTABLE_TOKEN", "fake-token")
    conn = _db(tmp_path)
    linked = conn.execute("INSERT INTO candidate (name_cyr, airtable_id) VALUES ('Свързан', 'recX')").lastrowid
    local = conn.execute("INSERT INTO candidate (name_cyr) VALUES ('Само местен')").lastrowid
    conn.commit()
    s = FakeSession()
    assert airtable_sync.push_record(conn, linked, session=s) is False
    assert airtable_sync.push_record(conn, local, session=s) is False
    assert s.calls == []
    # nothing was marked as created or pushed
    assert conn.execute("SELECT airtable_id FROM candidate WHERE id=?", (local,)).fetchone()[0] is None
    assert conn.execute("SELECT count(*) FROM sync_log WHERE direction IN ('push','create')").fetchone()[0] == 0


def test_enqueue_and_pull_do_not_queue_pushes(tmp_path, monkeypatch):
    monkeypatch.setenv("AIRTABLE_TOKEN", "fake-token")
    while not airtable_sync._queue.empty():
        airtable_sync._queue.get_nowait()
    airtable_sync.enqueue(1)
    assert airtable_sync._queue.empty()
    # a pull where the local side differs from Airtable must not queue a push
    conn = _db(tmp_path)
    conn.execute("INSERT INTO candidate (name_cyr, contact, airtable_id) VALUES ('Местен', 'от програмата', 'recY')")
    conn.commit()
    stats = {"applied": 0, "conflicts": 0, "created": 0, "errors": 0}
    airtable_sync._pull_record(conn, {"_id": "recY", "Име": "Местен", "Контакт": "от Airtable"}, stats)
    assert airtable_sync._queue.empty()


def test_manual_sync_button_sends_nothing(client, monkeypatch):
    monkeypatch.setenv("AIRTABLE_TOKEN", "fake-token")
    monkeypatch.setattr(airtable_sync, "pull", lambda d: {"applied": 0, "conflicts": 0, "created": 0, "errors": 0})
    sent = []
    monkeypatch.setattr(airtable_sync, "push_record", lambda *a, **k: sent.append(a) or True)
    r = client.post("/schedule/sync", follow_redirects=True)
    assert r.status_code == 200 and sent == []
    assert "не се изпраща нищо" in r.get_data(as_text=True)


def _stats():
    return {"applied": 0, "conflicts": 0, "created": 0, "errors": 0}


def test_pull_skips_records_without_name_and_passport(tmp_path):
    conn = _db(tmp_path)
    s = _stats()
    airtable_sync._pull_record(conn, {"_id": "recEmpty", "Статус": "Нов"}, s)
    assert conn.execute("SELECT count(*) FROM candidate").fetchone()[0] == 0 and s["created"] == 0


def test_same_value_in_other_spelling_is_not_a_conflict(tmp_path):
    conn = _db(tmp_path)
    e = conn.execute("INSERT INTO employer (name) VALUES ('ALFA OOD')").lastrowid
    p = conn.execute("INSERT INTO position (employer_id, title) VALUES (?, 'Работник, кухня')", (e,)).lastrowid
    conn.execute("INSERT INTO candidate (name_cyr, contact, employer_id, position_id, airtable_id)"
                 " VALUES ('Име', '+359 87 611 36', ?, ?, 'recA')", (e, p))
    conn.commit()
    s = _stats()
    airtable_sync._pull_record(conn, {"_id": "recA", "Име": "Име", "Фирма": "АЛФА ООД",
                                      "Позиция": "Работник кухня", "Контакт": "‪+359\xa087\xa0611\xa036"}, s)
    assert s["conflicts"] == 0
    assert conn.execute("SELECT count(*) FROM sync_log WHERE direction='conflict'").fetchone()[0] == 0


def test_real_difference_is_still_a_conflict_and_local_value_kept(tmp_path):
    conn = _db(tmp_path)
    conn.execute("INSERT INTO candidate (name_cyr, contact, airtable_id) VALUES ('Име', 'Иван', 'recB')")
    conn.commit()
    s = _stats()
    airtable_sync._pull_record(conn, {"_id": "recB", "Име": "Име", "Контакт": "Петър"}, s)
    assert s["conflicts"] == 1
    assert conn.execute("SELECT contact FROM candidate").fetchone()[0] == "Иван"


def test_operator_declared_same_employer_is_not_a_conflict(tmp_path):
    conn = _db(tmp_path)
    e = conn.execute("INSERT INTO employer (name) VALUES ('Сиин стар ЕООД')").lastrowid
    conn.execute("INSERT INTO candidate (name_cyr, employer_id, airtable_id) VALUES ('Име', ?, 'recC')", (e,))
    conn.commit()
    airtable_sync.load_employer_aliases(conn, {"employers": {"СИЙН СТАР ЕООД": e}})
    try:
        s = _stats()
        airtable_sync._pull_record(conn, {"_id": "recC", "Име": "Име", "Фирма": "СИЙН СТАР ЕООД"}, s)
        assert s["conflicts"] == 0
        assert conn.execute("SELECT employer_id FROM candidate").fetchone()[0] == e
    finally:
        airtable_sync.load_employer_aliases(conn, {})


def test_person_twice_in_airtable_is_linked_once(tmp_path):
    conn = _db(tmp_path)
    conn.execute("INSERT INTO candidate (name_cyr, passport_no, airtable_id) VALUES ('Двама', 'XX1', 'recFirst')")
    conn.commit()
    for _ in range(3):   # three background reads
        airtable_sync._pull_record(conn, {"_id": "recFirst", "Име": "Двама", "Номер паспорт": "XX1"}, _stats())
        airtable_sync._pull_record(conn, {"_id": "recSecond", "Име": "Двама", "Номер паспорт": "XX1"}, _stats())
    assert conn.execute("SELECT airtable_id FROM candidate").fetchone()[0] == "recFirst"
    assert conn.execute("SELECT count(*) FROM sync_log WHERE message='Свързан със съществуващ запис'").fetchone()[0] == 1


def test_aliases_are_read_from_the_map_file_next_to_the_database(tmp_path):
    import json
    conn = _db(tmp_path)
    e = conn.execute("INSERT INTO employer (name) VALUES ('Сиин стар ЕООД')").lastrowid
    conn.commit()
    (tmp_path / "import-map.json").write_text(json.dumps({"employers": {"СИЙН СТАР ЕООД": e}}), encoding="utf-8")
    try:
        assert airtable_sync.load_employer_aliases(conn) == {"siynstareood": "siinstareood"}
    finally:
        airtable_sync.load_employer_aliases(conn, {})


def test_cyrillic_lookalike_in_a_latin_name_is_not_a_difference(tmp_path):
    conn = _db(tmp_path)
    conn.execute("INSERT INTO candidate (name_cyr, name_lat, airtable_id) VALUES ('Име', 'Ugli Uglic', 'recL')")
    conn.commit()
    s = _stats()
    airtable_sync._pull_record(conn, {"_id": "recL", "Име": "Име", "Име лат": "Ugli Uglic".replace("c", "с")}, s)
    assert s["conflicts"] == 0


def test_only_the_super_user_reads_airtable_and_sees_the_differences(app, client, monkeypatch):
    from conftest import make_user
    monkeypatch.setenv("AIRTABLE_TOKEN", "fake-token")
    monkeypatch.setattr(airtable_sync, "pull", lambda d: {"applied": 0, "conflicts": 0, "created": 0, "errors": 0})
    make_user(app, "plain", is_super=False)
    plain = app.test_client()
    plain.post("/login", data={"username": "plain", "password": "parola-123"})
    assert plain.post("/schedule/sync").status_code == 403
    assert plain.post("/schedule/sync/ack").status_code == 403
    page = plain.get("/schedule").get_data(as_text=True)
    assert "Прочети от Airtable" not in page and "Разлики с Airtable" not in page
    assert "Прочети от Airtable" in client.get("/schedule").get_data(as_text=True)    # the super user sees it


def test_file_import_copies_once_reads_only_and_logs(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("iaf", __import__("pathlib").Path(__file__).resolve().parent.parent
                                                  / "scripts" / "import_airtable_files.py")
    iaf = importlib.util.module_from_spec(spec); spec.loader.exec_module(iaf)
    conn = _db(tmp_path)
    conn.row_factory = __import__("sqlite3").Row
    from docautomate import auth
    auth.init(conn)
    cid = conn.execute("INSERT INTO candidate (name_cyr, airtable_id) VALUES ('Файлов', 'recF')").lastrowid
    conn.commit()

    class Resp:
        content = b"%PDF-1.4 test"
        def raise_for_status(self): pass

    class ReadOnly:
        def __init__(self): self.methods = []
        def get(self, url, **k): self.methods.append("GET"); return Resp()
        def post(self, *a, **k): raise AssertionError("write attempted")
        patch = put = delete = post

    recs = [{"_id": "recF", "Паспорт и свидетелство": [{"id": "attX", "url": "https://example/x", "filename": "pas.pdf", "size": 13}],
             "Документи": [{"id": "attY", "url": "https://example/y", "filename": "doc.pdf"}]},
            {"_id": "recNone", "Паспорт и свидетелство": [{"id": "attZ", "url": "https://example/z", "filename": "z.pdf"}]}]
    s = ReadOnly()
    st = iaf.import_files(conn, recs, tmp_path, {"passport"}, s)
    assert st["copied"] == 1 and st["no_worker"] == 1 and s.methods == ["GET"]          # passport only, read only
    row = conn.execute("SELECT * FROM attachment").fetchone()
    assert row["owner_id"] == cid and row["category"] == "passport" and row["original_name"] == "pas.pdf"
    assert (tmp_path / "attachments" / row["stored_name"]).read_bytes() == b"%PDF-1.4 test"
    assert conn.execute("SELECT count(*) FROM audit_log WHERE entity='attachment'").fetchone()[0] == 1
    st2 = iaf.import_files(conn, recs, tmp_path, {"passport"}, s)                       # second run: nothing new
    assert st2["copied"] == 0 and st2["skipped_existing"] == 1
