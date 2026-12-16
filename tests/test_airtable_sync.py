"""The Airtable sync must never write to Airtable while the lock is on (operator decision 2026-11-29).
No real network: every request goes to a fake session that records the HTTP method."""
import pytest

from docautomate import airtable_sync
from docautomate.db import connect, init_db


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch):
    """conftest clears the inherited DOCAUTOMATE_NO_AIRTABLE and AIRTABLE_TOKEN, so these tests see the sync as
    the server does once a token is set. A real HTTP session must never be used here: any request through
    requests.Session fails the test instead of reaching Airtable."""
    import requests

    def _refuse(self, method, url, *a, **k):
        raise AssertionError(f"real network call {method} {url} attempted")

    monkeypatch.setattr(requests.Session, "request", _refuse)


def _empty_queue():
    while not airtable_sync._queue.empty():
        airtable_sync._queue.get_nowait()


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
    assert airtable_sync.enabled()          # the sync is on: only the write lock may keep the queue empty
    _empty_queue()
    try:
        airtable_sync.enqueue(1)
        assert airtable_sync._queue.empty()
        # a pull where a person changed a value here since the link (dirty_remote): only the lock stops the push
        conn = _db(tmp_path)
        rec = {"_id": "recY", "Име": "Местен", "Контакт": "от Airtable"}
        airtable_sync._pull_record(conn, rec, _stats())
        cid = conn.execute("SELECT id FROM candidate WHERE airtable_id='recY'").fetchone()[0]
        _person_edit(conn, cid, "contact", "от програмата")
        airtable_sync._pull_record(conn, rec, _stats())
        assert conn.execute("SELECT contact FROM candidate WHERE id=?", (cid,)).fetchone()[0] == "от програмата"
        assert airtable_sync._queue.empty()
    finally:
        _empty_queue()


def test_sync_switched_off_on_the_server_shows_the_disabled_message(client, monkeypatch):
    """DOCAUTOMATE_NO_AIRTABLE=1 (the setting of the Стаф Мениджмънт unit) wins over a token: nothing is read."""
    monkeypatch.setenv("AIRTABLE_TOKEN", "fake-token")
    monkeypatch.setenv("DOCAUTOMATE_NO_AIRTABLE", "1")
    called = []
    monkeypatch.setattr(airtable_sync, "pull", lambda d, **k: called.append(1) or _stats())
    assert not airtable_sync.enabled()
    r = client.post("/schedule/sync", follow_redirects=True)
    assert r.status_code == 200 and called == []
    assert "четенето не е включено" in r.get_data(as_text=True)
    assert "Прочети от Airtable" not in client.get("/schedule").get_data(as_text=True)


def test_manual_sync_button_sends_nothing(client, monkeypatch):
    monkeypatch.setenv("AIRTABLE_TOKEN", "fake-token")
    monkeypatch.setattr(airtable_sync, "pull", lambda d, **k: {"applied": 0, "conflicts": 0, "created": 0, "errors": 0})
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


def _person_edit(conn, cid, column, value, at="2099-01-01 00:00:00"):
    """A change made by a logged-in person in the program, as app._update writes it (value + history)."""
    from docautomate import auth
    auth.init(conn)
    conn.execute(f"UPDATE candidate SET {column}=? WHERE id=?", (value, cid))
    conn.execute("INSERT INTO audit_log (at, user_id, username, action, entity, entity_id, field, new_value)"
                 " VALUES (?, 1, 'служител', 'update', 'candidate', ?, ?, ?)", (at, cid, column, value))
    conn.commit()


def test_value_typed_before_the_first_read_gives_way_to_airtable(tmp_path):
    # a worker entered here by hand before the first Airtable read: Airtable is the truth (it was kept before)
    conn = _db(tmp_path)
    conn.execute("INSERT INTO candidate (name_cyr, contact, status, airtable_id) VALUES ('Име', 'Иван', 'Нов', 'recB')")
    conn.commit()
    s = _stats()
    airtable_sync._pull_record(conn, {"_id": "recB", "Име": "Име", "Контакт": "Петър",
                                      "Статус": "Изпратен легализация"}, s)
    w = conn.execute("SELECT contact, status FROM candidate").fetchone()
    assert s["conflicts"] == 0 and (w[0], w[1]) == ("Петър", "Изпратен легализация")


def test_a_difference_left_by_the_first_read_is_taken_from_airtable(tmp_path):
    # the state the first version left: the program's old value counted as "changed here" against a baseline
    # that already held Airtable's value, so it was never corrected; the conflict line leaves the banner
    conn = _db(tmp_path)
    cid = conn.execute("INSERT INTO candidate (name_cyr, status, airtable_id) VALUES ('Име', 'Нов', 'recR')").lastrowid
    airtable_sync._save_snapshot(conn, "recR", cid, {"Име": "Име", "Статус": "Изпратен легализация"})
    airtable_sync._log(conn, "conflict", cid, "recR", "Статус", "Нов", "Изпратен легализация", "старо")
    conn.commit()
    airtable_sync._pull_record(conn, {"_id": "recR", "Име": "Име", "Статус": "Изпратен легализация"}, _stats())
    assert conn.execute("SELECT status FROM candidate").fetchone()[0] == "Изпратен легализация"
    assert airtable_sync.pending_conflicts(conn) == []


def test_a_value_a_person_typed_after_the_link_is_kept(tmp_path):
    conn = _db(tmp_path)
    rec = {"_id": "recP", "Име": "Име", "Контакт": "Петър"}
    airtable_sync._pull_record(conn, rec, _stats())
    cid = conn.execute("SELECT id FROM candidate").fetchone()[0]
    _person_edit(conn, cid, "contact", "Иван")
    s = _stats()
    airtable_sync._pull_record(conn, rec, s)                      # Airtable unchanged: the person's value stays
    assert conn.execute("SELECT contact FROM candidate").fetchone()[0] == "Иван" and s["conflicts"] == 0
    s = _stats()
    airtable_sync._pull_record(conn, {**rec, "Контакт": "Мария"}, s)   # both changed: kept, shown as conflict
    assert conn.execute("SELECT contact FROM candidate").fetchone()[0] == "Иван" and s["conflicts"] == 1


def test_a_person_edit_from_before_the_link_does_not_count(tmp_path):
    conn = _db(tmp_path)
    cid = conn.execute("INSERT INTO candidate (name_cyr, contact, airtable_id) VALUES ('Име', 'Иван', 'recQ')").lastrowid
    conn.commit()
    _person_edit(conn, cid, "contact", "Иван", at="2000-01-01 00:00:00")
    airtable_sync._pull_record(conn, {"_id": "recQ", "Име": "Име", "Контакт": "Петър"}, _stats())
    assert conn.execute("SELECT contact FROM candidate").fetchone()[0] == "Петър"


def test_reading_never_erases_a_value_airtable_never_had(tmp_path):
    conn = _db(tmp_path)
    conn.execute("INSERT INTO candidate (name_cyr, permit_date, airtable_id) VALUES ('Име', '2026-03-26', 'recZ')")
    conn.commit()
    for _ in range(2):
        airtable_sync._pull_record(conn, {"_id": "recZ", "Име": "Име"}, _stats())
    assert conn.execute("SELECT permit_date FROM candidate").fetchone()[0] == "2026-03-26"


def test_a_passport_number_with_a_space_is_the_same_number(tmp_path):
    conn = _db(tmp_path)
    conn.execute("INSERT INTO candidate (name_cyr, passport_no, airtable_id) VALUES ('Име', 'FA0608954', 'recV')")
    conn.commit()
    s = _stats()
    airtable_sync._pull_record(conn, {"_id": "recV", "Име": "Име", "Номер паспорт": "FA 0608954"}, s)
    assert s["applied"] == 0 and s["conflicts"] == 0
    assert conn.execute("SELECT passport_no FROM candidate").fetchone()[0] == "FA0608954"


def test_two_airtable_records_of_one_person_do_not_overwrite_each_other(tmp_path):
    conn = _db(tmp_path)
    a = {"_id": "recA1", "Име": "Двама", "Номер паспорт": "XX2", "Статус": "Нов"}
    b = {"_id": "recA2", "Име": "Двама", "Номер паспорт": "XX2", "Статус": "Отказ"}
    counts = []
    for _ in range(3):   # three background reads
        airtable_sync._pull_record(conn, a, _stats())
        airtable_sync._pull_record(conn, b, _stats())
        counts.append(conn.execute("SELECT count(*) FROM status_history").fetchone()[0])
    assert counts[0] == counts[1] == counts[2]
    assert conn.execute("SELECT count(*) FROM candidate").fetchone()[0] == 1


def test_records_linked_before_the_link_time_existed_get_it(tmp_path):
    conn = _db(tmp_path)
    cid = conn.execute("INSERT INTO candidate (name_cyr) VALUES ('Име')").lastrowid
    conn.execute("INSERT INTO sync_state (airtable_id, candidate_id, synced_at) VALUES ('recO', ?, '2026-12-01 10:00:00')", (cid,))
    conn.execute("INSERT INTO sync_state (airtable_id, candidate_id, synced_at) VALUES ('recY', ?, '2026-12-01 10:00:00')", (cid,))
    conn.execute("INSERT INTO sync_log (ts, direction, message) VALUES ('2026-11-29 01:38:39', 'pull', 'първо четене')")
    conn.execute("INSERT INTO sync_log (ts, direction, airtable_id, message) VALUES"
                 " ('2026-11-30 09:00:00', 'pull', 'recY', 'Свързан със съществуващ запис')")
    conn.commit()
    init_db(conn)
    got = dict(conn.execute("SELECT airtable_id, linked_at FROM sync_state").fetchall())
    assert got == {"recO": "2026-11-29 01:38:39", "recY": "2026-11-30 09:00:00"}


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
    monkeypatch.setattr(airtable_sync, "pull", lambda d, **k: {"applied": 0, "conflicts": 0, "created": 0, "errors": 0})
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


def _cand(conn, cid):
    return conn.execute("SELECT * FROM candidate WHERE id=?", (cid,)).fetchone()


def test_new_worker_from_airtable_gets_employer_position_and_country(tmp_path):
    conn = _db(tmp_path)
    s = _stats()
    airtable_sync._pull_record(conn, {"_id": "recN", "Име": "Нов Човек", "Фирма": "Тест ООД",
                                      "Позиция": "Готвач", "Държава": "Узбекистан"}, s)
    w = conn.execute("SELECT * FROM candidate WHERE airtable_id='recN'").fetchone()
    assert s["created"] == 1 and w["employer_id"] and w["citizenship_id"]
    pos = conn.execute("SELECT * FROM position WHERE id=?", (w["position_id"],)).fetchone()
    assert pos["title"] == "Готвач" and pos["employer_id"] == w["employer_id"]


def test_pull_commits_the_last_new_worker(tmp_path, monkeypatch):
    conn = _db(tmp_path)
    monkeypatch.setattr(airtable_sync.importer, "fetch_airtable",
                        lambda *a: [{"_id": "recLast", "Име": "Последен", "Контакт": "x"}])
    airtable_sync.pull(conn)
    conn.close()
    again = connect(tmp_path / "t.db")
    w = again.execute("SELECT * FROM candidate WHERE airtable_id='recLast'").fetchone()
    assert w is not None and w["contact"] == "x"
    assert again.execute("SELECT count(*) FROM sync_state WHERE airtable_id='recLast'").fetchone()[0] == 1


def test_country_cleared_in_airtable_is_cleared_here(tmp_path):
    conn = _db(tmp_path)
    airtable_sync._pull_record(conn, {"_id": "recK", "Име": "Име", "Държава": "Узбекистан"}, _stats())
    w = conn.execute("SELECT * FROM candidate WHERE airtable_id='recK'").fetchone()
    assert w["citizenship_id"]
    airtable_sync._pull_record(conn, {"_id": "recK", "Име": "Име"}, _stats())
    assert _cand(conn, w["id"])["citizenship_id"] is None


def test_mapped_employer_spelling_selects_the_existing_employer(tmp_path):
    conn = _db(tmp_path)
    e = conn.execute("INSERT INTO employer (name) VALUES ('Сиин стар ЕООД')").lastrowid
    conn.execute("INSERT INTO candidate (name_cyr, airtable_id) VALUES ('Име', 'recM')")
    conn.commit()
    airtable_sync.load_employer_aliases(conn, {"employers": {"СИЙН СТАР ЕООД": e}})
    try:
        airtable_sync._pull_record(conn, {"_id": "recM", "Име": "Име", "Фирма": "СИЙН СТАР ЕООД"}, _stats())
        assert conn.execute("SELECT employer_id FROM candidate WHERE airtable_id='recM'").fetchone()[0] == e
        assert conn.execute("SELECT count(*) FROM employer").fetchone()[0] == 1
    finally:
        airtable_sync.load_employer_aliases(conn, {})


def test_employer_change_moves_position_and_clears_old_workplace(tmp_path):
    conn = _db(tmp_path)
    a = conn.execute("INSERT INTO employer (name) VALUES ('Първа ООД')").lastrowid
    b = conn.execute("INSERT INTO employer (name) VALUES ('Втора ООД')").lastrowid
    conn.execute("INSERT INTO employer_address (employer_id, address) VALUES (?, 'гр. Тест, ул. А 1')", (a,))
    pa = conn.execute("INSERT INTO position (employer_id, title) VALUES (?, 'Готвач')", (a,)).lastrowid
    airtable_sync._pull_record(conn, {"_id": "recE", "Име": "Име", "Фирма": "Първа ООД", "Позиция": "Готвач"},
                               _stats())
    w = conn.execute("SELECT * FROM candidate WHERE airtable_id='recE'").fetchone()
    assert w["position_id"] == pa
    conn.execute("UPDATE candidate SET workplace_address='гр. Тест, ул. А 1' WHERE id=?", (w["id"],))
    conn.commit()
    airtable_sync._pull_record(conn, {"_id": "recE", "Име": "Име", "Фирма": "Втора ООД", "Позиция": "Готвач"},
                               _stats())
    w = _cand(conn, w["id"])
    owner = conn.execute("SELECT employer_id FROM position WHERE id=?", (w["position_id"],)).fetchone()[0]
    assert w["employer_id"] == b and owner == b and w["workplace_address"] == ""


def test_status_from_airtable_restarts_the_status_clock(tmp_path):
    conn = _db(tmp_path)
    airtable_sync._pull_record(conn, {"_id": "recS", "Име": "Име", "Статус": "Нов"}, _stats())
    w = conn.execute("SELECT * FROM candidate WHERE airtable_id='recS'").fetchone()
    conn.execute("UPDATE candidate SET status_changed_at='2026-01-01 10:00:00' WHERE id=?", (w["id"],))
    conn.commit()
    airtable_sync._pull_record(conn, {"_id": "recS", "Име": "Име", "Статус": "Готови документи"}, _stats())
    w = _cand(conn, w["id"])
    assert w["status"] == "Готови документи" and not w["status_changed_at"].startswith("2026-01-01")
    h = conn.execute("SELECT * FROM status_history WHERE candidate_id=?", (w["id"],)).fetchall()
    assert [(x["old_status"], x["new_status"], x["changed_by"]) for x in h] == [("Нов", "Готови документи", "Airtable")]


def test_mapped_employer_id_wins_over_a_same_key_twin(tmp_path):
    conn = _db(tmp_path)
    # same name key; the other twin comes first whether the table is read by id or by name
    conn.execute("INSERT INTO employer (name) VALUES ('БЛИЗНАК  ООД')")
    chosen = conn.execute("INSERT INTO employer (name) VALUES ('Близнак ООД')").lastrowid
    conn.execute("INSERT INTO candidate (name_cyr, airtable_id) VALUES ('Име', 'recT')")
    conn.commit()
    airtable_sync.load_employer_aliases(conn, {"employers": {"Близнак (стар)": chosen}})
    try:
        airtable_sync._pull_record(conn, {"_id": "recT", "Име": "Име", "Фирма": "Близнак (стар)"}, _stats())
        assert conn.execute("SELECT employer_id FROM candidate WHERE airtable_id='recT'").fetchone()[0] == chosen
    finally:
        airtable_sync.load_employer_aliases(conn, {})


def test_a_worker_deleted_here_does_not_come_back_from_airtable(app, client):
    """Bug found in the UI-text audit: deleting a worker left the Airtable link behind, so the next read
    created the worker again (without cases or files)."""
    from pathlib import Path
    conn = connect(Path(app.config["DATABASE"]))
    cid = conn.execute("INSERT INTO candidate (name_cyr, passport_no, airtable_id) VALUES ('Изтрит', 'DD1', 'recDel')"
                       ).lastrowid
    airtable_sync._save_snapshot(conn, "recDel", cid, {"Име": "Изтрит"})
    airtable_sync._save_snapshot(conn, "recDelTwin", cid, {"Име": "Изтрит"})   # same person twice in Airtable
    conn.commit()
    assert client.post(f"/candidates/{cid}/delete").status_code == 302
    for aid in ("recDel", "recDelTwin"):
        airtable_sync._pull_record(conn, {"_id": aid, "Име": "Изтрит", "Номер паспорт": "DD1"}, _stats())
    conn.commit()
    assert conn.execute("SELECT count(*) FROM candidate").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM sync_state").fetchone()[0] == 0


def test_worker_from_airtable_keeps_the_day_the_record_was_created_there(tmp_path):
    # the status clock of „Нов“ starts at creation: the import day is not the creation day
    conn = _db(tmp_path)
    airtable_sync._pull_record(conn, {"_id": "recT", "_createdTime": "2026-03-10T11:00:00.000Z",
                                      "Име": "Стар Запис", "Статус": "Нов"}, _stats())
    w = conn.execute("SELECT created_at FROM candidate WHERE airtable_id='recT'").fetchone()
    assert w["created_at"].startswith("2026-03-10")
    # an existing worker imported earlier is moved back on the next read; a later Airtable date never moves it
    conn.execute("UPDATE candidate SET created_at='2026-11-29 01:29:09' WHERE airtable_id='recT'")
    airtable_sync._pull_record(conn, {"_id": "recT", "_createdTime": "2026-03-10T11:00:00.000Z",
                                      "Име": "Стар Запис", "Статус": "Нов"}, _stats())
    assert conn.execute("SELECT created_at FROM candidate WHERE airtable_id='recT'").fetchone()[0].startswith("2026-03-10")
    airtable_sync._pull_record(conn, {"_id": "recT", "_createdTime": "2026-12-01T11:00:00.000Z",
                                      "Име": "Стар Запис", "Статус": "Нов"}, _stats())
    assert conn.execute("SELECT created_at FROM candidate WHERE airtable_id='recT'").fetchone()[0].startswith("2026-03-10")


def test_fetch_keeps_the_airtable_creation_time():
    from docautomate import importer

    class S:
        def get(self, url, headers=None, params=None, timeout=None):
            class R:
                status_code = 200
                def raise_for_status(self): pass
                def json(self): return {"records": [{"id": "rec1", "createdTime": "2026-03-10T11:00:00.000Z",
                                                     "fields": {"Име": "А"}}]}
            return R()
    assert importer.fetch_airtable("t", session=S())[0]["_createdTime"] == "2026-03-10T11:00:00.000Z"


# ---------------------------------------------------------------- files from Airtable (client, 29.11.2026)
class _Resp:
    content = b"%PDF-1.4 test"

    def raise_for_status(self):
        pass


class _ReadOnly:
    def __init__(self):
        self.methods = []

    def get(self, url, **k):
        self.methods.append("GET")
        return _Resp()

    def post(self, *a, **k):
        raise AssertionError("write attempted")
    patch = put = delete = request = post


def _files_db(tmp_path):
    import sqlite3
    from docautomate import airtable_files, auth
    conn = _db(tmp_path)
    conn.row_factory = sqlite3.Row
    auth.init(conn)
    airtable_files.init(conn)
    return conn


def test_every_airtable_file_is_copied_once_even_after_a_delete_here(tmp_path):
    from docautomate import airtable_files
    conn = _files_db(tmp_path)
    cid = conn.execute("INSERT INTO candidate (name_cyr, airtable_id) VALUES ('Файлов', 'recF')").lastrowid
    conn.commit()
    recs = [{"_id": "recF", "Application form": [{"id": "attA", "url": "https://example/a", "filename": "form.pdf"}],
             "НАП": [{"id": "attN", "url": "https://example/n", "filename": "nap.pdf"}]}]
    s = _ReadOnly()
    st = airtable_files.copy_worker_files(conn, recs, tmp_path, s)
    assert st["copied"] == 2 and s.methods == ["GET", "GET"]
    cats = {r["original_name"]: r["category"] for r in conn.execute("SELECT * FROM attachment")}
    assert cats == {"form.pdf": "documents", "nap.pdf": "nap"}       # Application form goes to Документи
    conn.execute("DELETE FROM attachment WHERE original_name='nap.pdf'")   # staff delete a file here
    conn.commit()
    st = airtable_files.copy_worker_files(conn, recs, tmp_path, s)
    assert st["copied"] == 0 and st["skipped_existing"] == 2 and len(s.methods) == 2   # not copied back


def test_files_copied_before_are_known_by_their_stored_name(tmp_path):
    from docautomate import airtable_files
    conn = _files_db(tmp_path)
    cid = conn.execute("INSERT INTO candidate (name_cyr, airtable_id) VALUES ('Стар', 'recO')").lastrowid
    conn.execute("INSERT INTO attachment (owner_type, owner_id, category, stored_name, original_name)"
                 " VALUES ('worker', ?, 'passport', ?, 'p.pdf')", (cid, f"worker-{cid}-at-attOld.pdf"))
    conn.commit()
    airtable_files.init(conn)
    s = _ReadOnly()
    recs = [{"_id": "recO", "Паспорт и свидетелство": [{"id": "attOld", "url": "https://example/o", "filename": "p.pdf"}]}]
    assert airtable_files.copy_worker_files(conn, recs, tmp_path, s)["copied"] == 0 and s.methods == []


def test_employer_requests_bring_the_request_file_and_the_missing_position(tmp_path):
    from docautomate import airtable_files
    conn = _files_db(tmp_path)
    eid = conn.execute("INSERT INTO employer (name) VALUES ('АЛФА ООД')").lastrowid
    conn.execute("INSERT INTO position (employer_id, title) VALUES (?, 'Готвач')", (eid,))
    conn.commit()
    reqs = [{"_id": "rec1", "Job Title": "Алфа ООД", "Department": "ГОТВАЧ",
             "ЗАЯВКА": [{"id": "attQ", "url": "https://example/q", "filename": "zayavka.pdf"}]},
            {"_id": "rec2", "Job Title": "Алфа ООД", "Department": "Общ работник"},
            {"_id": "rec3", "Job Title": "Непозната ЕООД", "Department": "Шофьор",
             "ЗАЯВКА": [{"id": "attU", "url": "https://example/u", "filename": "u.pdf"}]}]
    s = _ReadOnly()
    st = airtable_files.copy_requests(conn, reqs, tmp_path, s)
    assert st["copied"] == 1 and st["positions_new"] == 1 and st["unmatched"] == ["Непозната ЕООД"]
    a = conn.execute("SELECT * FROM attachment").fetchone()
    assert (a["owner_type"], a["owner_id"], a["category"]) == ("employer", eid, "requests")
    titles = sorted(r[0] for r in conn.execute("SELECT title FROM position WHERE employer_id=?", (eid,)))
    assert titles == ["Готвач", "Общ работник"]                       # ГОТВАЧ = Готвач, not a second one
    assert conn.execute("SELECT count(*) FROM employer").fetchone()[0] == 1   # no employer made from a request
    assert s.methods == ["GET"]


def test_background_read_copies_new_files_but_the_button_does_not(tmp_path, monkeypatch):
    from docautomate import airtable_files, importer
    conn = _files_db(tmp_path)
    monkeypatch.setattr(importer, "fetch_airtable", lambda *a, **k: [])
    calls = []
    monkeypatch.setattr(airtable_files, "copy_worker_files", lambda *a, **k: calls.append("w") or {"copied": 0})
    monkeypatch.setattr(airtable_files, "copy_requests", lambda *a, **k: calls.append("r") or {"copied": 0})
    airtable_sync.pull(conn, files=False)
    assert calls == []
    airtable_sync.pull(conn)
    assert calls == ["w", "r"]


def test_a_file_shared_by_several_workers_is_copied_to_each(tmp_path):
    """Found after the first live copy: one Airtable file (e.g. a group permit) attached to several people went
    only to the first of them, because "copied once" was remembered per file instead of per file and worker."""
    from docautomate import airtable_files
    conn = _files_db(tmp_path)
    a = conn.execute("INSERT INTO candidate (name_cyr, airtable_id) VALUES ('Първи', 'recA')").lastrowid
    b = conn.execute("INSERT INTO candidate (name_cyr, airtable_id) VALUES ('Втори', 'recB')").lastrowid
    conn.commit()
    shared = {"id": "attShared", "url": "https://example/s", "filename": "razreshenie-grupa.pdf"}
    recs = [{"_id": "recA", "Разрешение": [shared]}, {"_id": "recB", "Разрешение": [shared]}]
    s = _ReadOnly()
    st = airtable_files.copy_worker_files(conn, recs, tmp_path, s)
    assert st["copied"] == 2
    owners = sorted(r[0] for r in conn.execute("SELECT owner_id FROM attachment WHERE original_name='razreshenie-grupa.pdf'"))
    assert owners == sorted([a, b])
    # deleting it from one worker does not bring it back to that worker, and the other keeps theirs
    conn.execute("DELETE FROM attachment WHERE owner_id=?", (a,))
    conn.commit()
    assert airtable_files.copy_worker_files(conn, recs, tmp_path, s)["copied"] == 0


def test_the_old_per_file_memory_is_upgraded_to_per_worker(tmp_path):
    from docautomate import airtable_files
    conn = _files_db(tmp_path)
    conn.execute("DROP TABLE airtable_file")
    conn.execute("CREATE TABLE airtable_file (att_id TEXT PRIMARY KEY, owner_type TEXT NOT NULL, owner_id INTEGER"
                 " NOT NULL, copied_at TEXT NOT NULL DEFAULT (datetime('now','localtime')))")
    conn.execute("INSERT INTO airtable_file (att_id, owner_type, owner_id) VALUES ('attX', 'worker', 1)")
    conn.commit()
    airtable_files.init(conn)
    pk = [r[1] for r in conn.execute("PRAGMA table_info(airtable_file)") if r[5]]
    assert pk == ["att_id", "owner_type", "owner_id"]
    assert conn.execute("SELECT owner_id FROM airtable_file WHERE att_id='attX'").fetchone()[0] == 1
