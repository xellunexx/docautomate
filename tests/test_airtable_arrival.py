"""Airtable „Билет“ fills both „Самолетен билет“ (ticket_date) and „Пристигане“ (arrival_date).

Operator decision 2026-12-15: the Airtable ticket date is the arrival day. The extra column follows the same truth
rule as every synced field: Airtable wins unless a person typed the value in the program after the link."""
from docautomate import airtable_sync
from docautomate.db import connect, init_db


def _db(tmp_path):
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    return conn


def _stats():
    return {"applied": 0, "conflicts": 0, "created": 0, "errors": 0}


def _person_edit(conn, cid, column, value, at="2099-01-01 00:00:00"):
    from docautomate import auth
    auth.init(conn)
    conn.execute(f"UPDATE candidate SET {column}=? WHERE id=?", (value, cid))
    conn.execute("INSERT INTO audit_log (at, user_id, username, action, entity, entity_id, field, new_value)"
                 " VALUES (?, 1, 'служител', 'update', 'candidate', ?, ?, ?)", (at, cid, column, value))
    conn.commit()


def _dates(conn):
    return tuple(conn.execute("SELECT ticket_date, arrival_date FROM candidate").fetchone())


def test_new_worker_from_airtable_gets_ticket_and_arrival(tmp_path):
    conn = _db(tmp_path)
    airtable_sync._pull_record(conn, {"_id": "recN", "Име": "Име", "Билет": "2026-10-02"}, _stats())
    assert _dates(conn) == ("2026-10-02", "2026-10-02")


def test_linked_worker_with_empty_arrival_gets_it_on_the_next_read(tmp_path):
    # the live state before the change: ticket_date already pulled, snapshot holds Билет, arrival_date empty
    conn = _db(tmp_path)
    cid = conn.execute("INSERT INTO candidate (name_cyr, ticket_date, airtable_id)"
                       " VALUES ('Име', '2026-07-31', 'recL')").lastrowid
    airtable_sync._save_snapshot(conn, "recL", cid, {"Име": "Име", "Билет": "2026-07-31"})
    conn.commit()
    s = _stats()
    airtable_sync._pull_record(conn, {"_id": "recL", "Име": "Име", "Билет": "2026-07-31"}, s)
    assert _dates(conn) == ("2026-07-31", "2026-07-31") and s["conflicts"] == 0 and s["applied"] == 1
    s = _stats()
    airtable_sync._pull_record(conn, {"_id": "recL", "Име": "Име", "Билет": "2026-07-31"}, s)
    assert s["applied"] == 0   # a second read changes nothing


def test_airtable_ticket_change_moves_the_arrival_too(tmp_path):
    conn = _db(tmp_path)
    rec = {"_id": "recM", "Име": "Име", "Билет": "2026-09-30"}
    airtable_sync._pull_record(conn, rec, _stats())
    airtable_sync._pull_record(conn, {**rec, "Билет": "2026-10-05"}, _stats())
    assert _dates(conn) == ("2026-10-05", "2026-10-05")


def test_arrival_a_person_typed_after_the_link_is_kept(tmp_path):
    conn = _db(tmp_path)
    rec = {"_id": "recP", "Име": "Име", "Билет": "2026-06-08"}
    airtable_sync._pull_record(conn, rec, _stats())
    cid = conn.execute("SELECT id FROM candidate").fetchone()[0]
    _person_edit(conn, cid, "arrival_date", "2026-06-09")
    s = _stats()
    airtable_sync._pull_record(conn, rec, s)                           # Airtable unchanged: kept, no conflict
    assert _dates(conn) == ("2026-06-08", "2026-06-09") and s["conflicts"] == 0
    s = _stats()
    airtable_sync._pull_record(conn, {**rec, "Билет": "2026-06-20"}, s)  # both changed: kept, shown as conflict
    assert _dates(conn) == ("2026-06-20", "2026-06-09") and s["conflicts"] == 1
    fields = [r[0] for r in conn.execute("SELECT field FROM sync_log WHERE direction='conflict' AND seen=0")]
    assert fields == ["Билет → Пристигане"]


def test_arrival_typed_before_the_link_gives_way_to_airtable(tmp_path):
    conn = _db(tmp_path)
    cid = conn.execute("INSERT INTO candidate (name_cyr, arrival_date, airtable_id)"
                       " VALUES ('Име', '2026-01-01', 'recB')").lastrowid
    conn.commit()
    _person_edit(conn, cid, "arrival_date", "2026-01-01", at="2000-01-01 00:00:00")
    airtable_sync._pull_record(conn, {"_id": "recB", "Име": "Име", "Билет": "2026-05-11"}, _stats())
    assert _dates(conn) == ("2026-05-11", "2026-05-11")


def test_reading_never_erases_an_arrival_airtable_never_had(tmp_path):
    conn = _db(tmp_path)
    conn.execute("INSERT INTO candidate (name_cyr, arrival_date, airtable_id) VALUES ('Име', '2026-03-26', 'recZ')")
    conn.commit()
    for _ in range(2):
        airtable_sync._pull_record(conn, {"_id": "recZ", "Име": "Име"}, _stats())
    assert _dates(conn) == (None, "2026-03-26")


def test_ticket_cleared_in_airtable_clears_an_arrival_nobody_typed(tmp_path):
    conn = _db(tmp_path)
    rec = {"_id": "recC", "Име": "Име", "Билет": "2026-06-22"}
    airtable_sync._pull_record(conn, rec, _stats())
    airtable_sync._pull_record(conn, {"_id": "recC", "Име": "Име"}, _stats())
    assert _dates(conn) == ("", "")


def test_person_twice_in_airtable_gets_one_arrival_that_does_not_flip(tmp_path):
    conn = _db(tmp_path)
    a = {"_id": "recA1", "Име": "Двама", "Номер паспорт": "XX2", "Билет": "2026-07-15"}
    b = {"_id": "recA2", "Име": "Двама", "Номер паспорт": "XX2", "Билет": "2026-07-20"}
    seen = []
    for _ in range(3):   # three background reads
        airtable_sync._pull_record(conn, a, _stats())
        airtable_sync._pull_record(conn, b, _stats())
        seen.append(_dates(conn)[1])
    assert seen[0] and seen[0] == seen[1] == seen[2]
    n = conn.execute("SELECT count(*) FROM sync_log WHERE direction='pull' AND field='Билет → Пристигане'").fetchone()[0]
    assert n == 1   # filled once, never rewritten (the two records' different dates show once as a difference,
    #                 exactly like „Билет“ itself)
    ticket = conn.execute("SELECT count(*) FROM sync_log WHERE direction='conflict' AND field='Билет'").fetchone()[0]
    arrival = conn.execute("SELECT count(*) FROM sync_log WHERE direction='conflict'"
                           " AND field='Билет → Пристигане'").fetchone()[0]
    assert ticket == arrival == 1


def test_writes_to_airtable_stay_locked():
    assert airtable_sync.AIRTABLE_WRITES_ALLOWED is False
