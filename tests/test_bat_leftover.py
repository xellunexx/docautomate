"""Battery, cross-group leftovers: S1-05 (one rule for the portal visitor's address), S6-07 (the refusal names the
real reason), D8-02 (a missed weekly/monthly report goes out later in its period), D7-10 (history labels a column
by entity and field), D6-09 (employer and position forms refuse a wrong ЕИК / ЕГН / НКПД). All data is invented."""
import re
from datetime import date, datetime, timedelta
from types import SimpleNamespace

from test_app import _employer, _id_from, _setup_case
from test_dashboard import _db
from test_lease_portal import db, lapp, seed  # noqa: F401 (fixtures)

from docautomate import forms, lease_reserve, lease_status, mailer, sm_import

T = date(2026, 12, 14)


# ------------------------------------------------------------------------------- S1-05

def test_portal_session_address_follows_the_one_visitor_rule(lapp, monkeypatch):
    """lease_portal._ip() is portal.visitor_ip(): the gateway in front (proxy()) passes a LAN visitor's address as
    Cf-Connecting-Ip without Cf-Ray; the session must record that address, not the gateway's 127.0.0.1. Behind the
    web server for a PORTAL_HOSTS address a Cf-Connecting-Ip the browser sent is still ignored."""
    ns = seed(lapp)
    monkeypatch.setenv("PORTAL_HOSTS", "portal.example")
    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "stafconsult")  # battery 3 AUTH-3: behind the gateway, as on the server;
    # only there a loopback Cf-Connecting-Ip is the gateway's own
    lapp.test_client().get(f"/naem/l/{ns.ta}", headers={"Cf-Connecting-Ip": "192.168.1.23"})
    lapp.test_client().get(f"/naem/l/{ns.tb}", headers={"Host": "portal.example", "Cf-Connecting-Ip": "198.51.100.9",
                                                        "Cf-Ray": "forged", "X-Forwarded-For": "203.0.113.5"})
    lapp.test_client().get(f"/naem/l/{ns.ta}", headers={"Host": "portal.example", "Cf-Connecting-Ip": "198.51.100.9",
                                                        "Cf-Ray": "forged"})
    conn = db(lapp)
    ips = [r[0] for r in conn.execute("SELECT ip FROM a3_portal_session ORDER BY id")]
    conn.close()
    assert ips == ["192.168.1.23", "203.0.113.5", "127.0.0.1"]


# ------------------------------------------------------------------------------- S6-07

def _check(st, start):
    return lease_reserve.check_period(SimpleNamespace(status=st, w=SimpleNamespace(gender="M")), start,
                                      start + timedelta(days=lease_status.MIN_PERIOD_DAYS - 1))


def test_a_working_worker_held_by_another_employer_is_refused_as_reserved():
    st = lease_status.derive(today=T, stage="Работещ", docs_ready_stages=("Работещ",),
                             assignments=[(T - timedelta(days=10), T + timedelta(days=90))],
                             pending_hold_until=T + timedelta(days=3))
    assert st.key == "working" and not st.reservable
    assert _check(st, T + timedelta(days=100)) == "вече е резервиран от друг работодател"


def test_a_working_worker_without_end_date_still_says_so():
    st = lease_status.derive(today=T, stage="Работещ", docs_ready_stages=("Работещ",),
                             assignments=[(T - timedelta(days=10), None)])
    assert _check(st, T + timedelta(days=100)) == "е на работа без крайна дата"
    # open-ended AND held: the hold is the reason the employer can act on
    st = lease_status.derive(today=T, stage="Работещ", docs_ready_stages=("Работещ",),
                             assignments=[(T - timedelta(days=10), None)], pending_hold_until=T + timedelta(days=3))
    assert _check(st, T + timedelta(days=100)) == "вече е резервиран от друг работодател"


# ------------------------------------------------------------------------------- D8-02

def _configure(c):
    mailer.save_settings(c, {"smtp_host": "h", "mail_from": "a@b.c", "mail_extra": "x@y.z", "send_hour": "8"})


def _log_ok(c, kind, period):
    c.execute("INSERT INTO mail_log (kind, period, recipients, ok, error) VALUES (?,?,?,?,?)",
              (kind, period, "x@y.z", 1, ""))
    c.commit()


def test_a_missed_monday_or_first_is_caught_up_later_in_the_period(app):
    c = _db(app)
    _configure(c)
    # Tuesday 2.2.2027 09:00: Monday's movement report (2027-W05) never went out
    assert ("movement", "2027-W05") in mailer.due(c, datetime(2027, 2, 2, 9, 0))
    # 2.3.2027 09:00: the report for March never went out on the 1st
    assert ("residence", "2027-03") in mailer.due(c, datetime(2027, 3, 2, 9, 0))
    # Sunday at the end of the week, last day of the month: still due
    assert ("movement", "2027-W05") in mailer.due(c, datetime(2027, 2, 7, 23, 0))
    assert ("residence", "2027-03") in mailer.due(c, datetime(2027, 3, 31, 8, 0))


def test_caught_up_reports_go_once_per_period_and_never_before_the_hour(app):
    c = _db(app)
    _configure(c)
    _log_ok(c, "movement", "2027-W05")
    _log_ok(c, "residence", "2027-02")
    assert [k for k, _ in mailer.due(c, datetime(2027, 2, 3, 9, 0))] == ["delays"]
    assert mailer.due(c, datetime(2027, 2, 3, 7, 59)) == []         # the send hour still holds every day
    # a new week: Monday before the hour nothing, at the hour the new week's report
    assert mailer.due(c, datetime(2027, 2, 8, 7, 0)) == []
    assert ("movement", "2027-W06") in mailer.due(c, datetime(2027, 2, 8, 8, 0))


# ------------------------------------------------------------------------------- D7-10

def test_history_labels_the_case_note_apart_from_the_worker_status(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    c = _db(app)
    for entity, eid_, new in (("case", case_id, "чака отговор"), ("candidate", cid, "Готови документи")):
        c.execute("INSERT INTO audit_log (username, action, entity, entity_id, label, field, old_value, new_value)"
                  " VALUES ('Тест', 'update', ?, ?, 'x', 'status', '', ?)", (entity, eid_, new))
    c.commit()
    html = client.get("/history").data.decode()
    cells = re.findall(r"<td>([^<]*)</td><td class=\"hist-val\">[^<]*</td><td class=\"hist-val\">(чака отговор|"
                       r"Готови документи)</td>", html)
    got = {v: label for label, v in cells}
    assert got["чака отговор"] == "Бележка за състоянието на случая"
    assert got["Готови документи"] == "Статус"
    labels = forms.column_labels()
    assert labels["case.status"] == "Бележка за състоянието на случая" and labels["status"] == "Статус"


# ------------------------------------------------------------------------------- D6-09

def _ref_eik(digits8):
    """An independent ЕИК check digit (Агенция по вписванията rule) to test sm_import.eik_valid against."""
    r = sum(int(d) * w for d, w in zip(digits8, range(1, 9))) % 11
    if r == 10:
        r = sum(int(d) * w for d, w in zip(digits8, range(3, 11))) % 11
        r = 0 if r == 10 else r
    return str(r)


def test_eik_and_egn_validators_are_right():
    # hand-computed: 2·1+0+8·3+5·4+5·5+2·6+5·7+6·8 = 166, 166 mod 11 = 1
    assert sm_import.eik_valid("208552561") and not sm_import.eik_valid("208552562")
    for prefix in ("20000009", "12345678", "83164179", "00000000", "99999999"):
        good = prefix + _ref_eik(prefix)
        assert sm_import.eik_valid(good), good
        assert not sm_import.eik_valid(prefix + str((int(good[-1]) + 1) % 10)), prefix
    assert not sm_import.eik_valid("12345678") and not sm_import.eik_valid("20855256A")
    # 13 digits: a branch; weights 2,7,3,5 over digits 9-12: 1·2+0·7+0·3+0·5 = 2
    assert sm_import.eik_valid("2085525610002") and not sm_import.eik_valid("2085525610003")
    # ЕГН 7501010010: 7·2+5·4+0+1·5+0+1·9+0+0+1·6 = 54, 54 mod 11 = 10 -> 0; ninth digit odd -> F
    assert sm_import.egn_valid("7501010010") and sm_import.egn_gender("7501010010") == "F"
    assert not sm_import.egn_valid("7501010011") and not sm_import.egn_valid("0000000000")
    assert not sm_import.egn_valid("7513010010")             # month 13 is no date
    assert sm_import.egn_date("0541010000").year == 2005      # month +40 = born in the 2000s


def test_employer_form_refuses_a_wrong_eik_or_egn(client, app):
    for eik in ("123", "20000009A", "200000099"):
        r = client.post("/employers/new", data=_employer("ГРЕШЕН ЕООД", eik=eik))
        assert r.status_code == 200 and "ЕИК:" in r.data.decode(), eik
    r = client.post("/employers/new", data=_employer("ГРЕШЕН ЕООД", eik="200000098", rep_egn="7501010011"))
    assert r.status_code == 200 and "ЕГН на МОЛ:" in r.data.decode()
    assert _db(app).execute("SELECT count(*) FROM employer WHERE name='ГРЕШЕН ЕООД'").fetchone()[0] == 0
    # spaces are taken out, an empty ЕГН stays allowed, a right pair is saved
    eid = _id_from(client.post("/employers/new", data=_employer("ВЕРЕН ЕООД", eik="200 000 098", rep_egn="")))
    eid2 = _id_from(client.post("/employers/new", data=_employer("ВЕРЕН 2 ЕООД", eik="208552561",
                                                                rep_egn="750101 0010", rep_gender="F")))
    row = _db(app).execute("SELECT eik, rep_egn FROM employer WHERE id=?", (eid2,)).fetchone()
    assert eid and tuple(row) == ("208552561", "7501010010")


def test_a_number_the_record_already_holds_does_not_block_other_edits(client, app):
    """An import keeps a wrong check digit as a warning; editing that employer's phone must still save."""
    eid = _id_from(client.post("/employers/new", data=_employer("СТАР ЕООД", eik="200000098")))
    c = _db(app)
    c.execute("UPDATE employer SET eik='200000099', rep_egn='0000000000' WHERE id=?", (eid,))
    c.commit()
    r = client.post(f"/employers/{eid}", data=_employer("СТАР ЕООД", eik="200 000 099", rep_egn="0000000000",
                                                        phone="+359 222"))
    assert r.status_code == 302
    assert _db(app).execute("SELECT phone FROM employer WHERE id=?", (eid,)).fetchone()[0] == "+359 222"
    r = client.post(f"/employers/{eid}", data=_employer("СТАР ЕООД", eik="200000097"))   # a changed wrong one
    assert r.status_code == 200 and "ЕИК: контролната цифра" in r.data.decode()


def test_employer_form_warns_when_the_gender_contradicts_the_egn(client, app):
    r = client.post("/employers/new", data=_employer("ПОЛ ЕООД", eik="200000098", rep_egn="7501010010",
                                                     rep_gender="M"), follow_redirects=True)
    assert "Работодателят е записан" in r.data.decode() and "не съвпада с ЕГН" in r.data.decode()


def test_worker_form_refuses_a_wrong_nkpd_it_would_write_into_the_position(client, app):
    from test_bases import _worker
    c = _db(app)
    npl = c.execute("SELECT id FROM country WHERE iso3='NPL'").fetchone()[0]
    eid = _id_from(client.post("/employers/new", data=_employer("НКПД ЕООД", eik="200000098")))
    pid = c.execute("INSERT INTO position (employer_id, title, nkpd) VALUES (?, 'Общ работник', '12')",
                    (eid,)).lastrowid
    c.commit()
    base = {**_worker(eid, npl, passport_no="NK1", visa_type="3 години"), "position_id": str(pid)}
    r = client.post("/candidates/new", data={**base, "position_nkpd": "123"})
    assert r.status_code == 200 and "Код по НКПД: трябва да е 8 цифри" in r.data.decode()
    r = client.post("/candidates/new", data={**base, "position_id": "", "position_new": "Готвач",
                                             "position_new_nkpd": "1234"})
    assert r.status_code == 200 and "Код по НКПД: трябва да е 8 цифри" in r.data.decode()
    # the position's own old code, shown again unchanged, does not block the worker
    assert client.post("/candidates/new", data={**base, "position_nkpd": "12"}).status_code == 302


def test_position_form_refuses_a_wrong_nkpd(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    for bad in ("12", "9622000A", "962200011"):
        r = client.post(f"/positions/{pid}", data={"title": "Работник", "nkpd": bad})
        assert r.status_code == 200 and "Код по НКПД:" in r.data.decode(), bad
    assert client.post(f"/positions/{pid}", data={"title": "Работник", "nkpd": "9622 0001"}).status_code == 302
    assert _db(app).execute("SELECT nkpd FROM position WHERE id=?", (pid,)).fetchone()[0] == "96220001"
    assert client.post(f"/positions/{pid}", data={"title": "Работник", "nkpd": ""}).status_code == 302
