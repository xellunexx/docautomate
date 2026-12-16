"""Battery round 3, group „leasing“ (LEASING-1..7). All data is invented.

1 the „Освобождават се“ report leaves out a worker booked again too soon to take any reservation, and names the
  day a later booking starts; 2 every reservation form's default period ends before the worker's next booking,
  and says „свободен до …“; 3 a start the employer typed survives „Махни“ (it only ever moves later); 4 a refused
  link switch (429) keeps the employer's current session; 5 resume/renew follow link_new's contract rule; 6 the
  table's hint points at the right column and states the whole rule; 7 an extension settles the client's own
  pending reservation it swallows."""
import json
import re
from datetime import date, datetime, timedelta

import pytest

from docautomate import lease_ops, lease_pay, lease_portal, lease_reserve, lease_status
from test_bat2_leasing_round2 import default_start, post_as_rendered
from test_lease_ops import assign
from test_lease_portal import csrf_of, db, lapp, portal, seed, staff  # noqa: F401 (fixtures)

TODAY = date.today()


# ------------------------------------------------------------------------------- LEASING-1: the freeing report

def test_l1_a_worker_booked_again_within_a_week_is_not_freeing(lapp):
    ns = seed(lapp)
    end = TODAY + timedelta(days=10)
    assign(lapp, ns.anil, ns.a, TODAY - timedelta(days=30), end, ns.eor)
    assign(lapp, ns.anil, ns.b, end + timedelta(days=3), None, ns.eor)        # open-ended, 2 free days between
    conn = db(lapp)
    rows = lease_pay.freeing(conn, TODAY, 30)
    conn.close()
    assert ns.anil not in {r[0].w.id for r in rows}


def test_l1_a_later_booking_is_named_in_the_report(lapp, staff):
    ns = seed(lapp)
    end = TODAY + timedelta(days=10)
    again = end + timedelta(days=20)
    assign(lapp, ns.anil, ns.a, TODAY - timedelta(days=30), end, ns.eor)
    assign(lapp, ns.anil, ns.b, again, again + timedelta(days=60), ns.eor)
    conn = db(lapp)
    got = {r[0].w.id: r[1:] for r in lease_pay.freeing(conn, TODAY, 30)}
    conn.close()
    assert got[ns.anil] == (end + timedelta(days=1), again)
    page = staff.get("/leasing/reports").get_data(as_text=True)
    part = page.split("До 30 дни")[1].split("До 60 дни")[0]
    assert f"свободен от {end + timedelta(days=1):%d.%m.%Y}, отново зает от {again:%d.%m.%Y}" in part, part


# ------------------------------------------------------------------------------- LEASING-2: the default period

def test_l2_the_profile_form_as_shown_saves_for_a_worker_booked_later(lapp):
    ns = seed(lapp)
    assign(lapp, ns.anil, ns.b, TODAY + timedelta(days=20), TODAY + timedelta(days=80), ns.eor)
    a = portal(lapp, ns.ta)
    html = a.get(f"/naem/rabotnik/{ns.anil}").get_data(as_text=True)
    start = TODAY + timedelta(days=1)
    assert default_start(html) == start.isoformat()
    assert re.search(r'<option value="weeks:2" selected', html)        # 3 weeks would reach day 21
    assert f"свободен до {TODAY + timedelta(days=19):%d.%m.%Y}" in html
    assert post_as_rendered(a, html).status_code == 302
    conn = db(lapp)
    rows = conn.execute("SELECT start_date, duration_unit, duration_n FROM a3_reservation WHERE candidate_id=?",
                        (ns.anil,)).fetchall()
    conn.close()
    assert [tuple(r) for r in rows] == [(start.isoformat(), "weeks", 2)]


def test_l2_a_free_worker_keeps_the_usual_six_months_and_no_note(lapp):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    html = a.get(f"/naem/rabotnik/{ns.anil}").get_data(as_text=True)
    assert re.search(r'<option value="months:6" selected', html)
    assert "свободен до" not in html and re.search(r'data-f-limits hidden', html)


def test_l2_a_booking_right_after_tomorrow_moves_the_start_past_it(lapp):
    """Free today, booked from day 5 to 9: the free week from today does not exist from tomorrow on, so the form
    starts after the booking instead of offering a period the check refuses."""
    ns = seed(lapp)
    assign(lapp, ns.anil, ns.b, TODAY + timedelta(days=5), TODAY + timedelta(days=9), ns.eor)
    a = portal(lapp, ns.ta)
    html = a.get(f"/naem/rabotnik/{ns.anil}").get_data(as_text=True)
    assert default_start(html) == (TODAY + timedelta(days=10)).isoformat()
    assert post_as_rendered(a, html).status_code == 302
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_reservation WHERE candidate_id=?", (ns.anil,)).fetchone()[0] == 1
    conn.close()


def test_l2_longest_fit_rule():
    s = date(2027, 1, 4)
    D = lease_reserve.DURATIONS
    assert lease_status.longest_fit((), s, D, ("months", 6)) == ("months", 6)
    assert lease_status.longest_fit((), s, D) == ("months", 12)
    assert lease_status.longest_fit(((s + timedelta(days=50), None),), s, D, ("months", 6)) == ("weeks", 6)
    assert lease_status.longest_fit(((s + timedelta(days=3), None),), s, D) is None
    assert lease_status.free_until(((s + timedelta(days=3), s + timedelta(days=9)),), s) == s + timedelta(days=2)
    assert lease_status.free_until(((s - timedelta(days=3), None),), s) == s - timedelta(days=4)
    assert lease_status.free_until((), s) is None


def test_l2_form_defaults_says_when_no_period_fits():
    s = TODAY + timedelta(days=1)
    cards = [{"name": "A", "reservable": True, "status_key": "free", "free_from": TODAY, "arrival": None,
              "busy": ((TODAY + timedelta(days=3), None),)}]
    f = lease_portal.form_defaults(cards, TODAY)
    assert f["fits"] is False and f["duration"] == "months:6" and f["start"] == s
    assert f["limits"] == [f"A: свободен до {TODAY + timedelta(days=2):%d.%m.%Y}"]


def test_l2_the_runway_cards_carry_the_bookings(lapp):
    ns = seed(lapp)
    assign(lapp, ns.anil, ns.b, TODAY + timedelta(days=20), None, ns.eor)
    a = portal(lapp, ns.ta)
    html = a.get("/naem/").get_data(as_text=True)
    cards = {c["id"]: c for c in json.loads(re.search(r'<script id="lp-rw-data" type="application/json">(.*?)</script>',
                                                      html, re.S).group(1))["cards"]}
    assert cards[ns.anil]["busy"] == [[(TODAY + timedelta(days=20)).isoformat(), ""]]
    assert "Anil Sharma" not in json.dumps(cards[ns.anil]["busy"])


# ------------------------------------------------------------------------------- LEASING-2/3: the runway form (jsdom)

def test_l2_l3_runway_period_and_typed_start(lapp, tmp_path, monkeypatch):
    from test_js import needs_node, run_js   # noqa: F401
    if needs_node.args[0]:
        pytest.skip("Node or jsdom missing")
    ns = seed(lapp)
    assign(lapp, ns.anil, ns.b, TODAY + timedelta(days=20), TODAY + timedelta(days=80), ns.eor)
    a = portal(lapp, ns.ta)
    html = a.get("/naem/").get_data(as_text=True)
    cards = {c["id"]: c for c in json.loads(re.search(r'<script id="lp-rw-data" type="application/json">(.*?)</script>',
                                                      html, re.S).group(1))["cards"]}
    tomorrow = (TODAY + timedelta(days=1)).isoformat()
    arrival = (TODAY + timedelta(days=40)).isoformat()
    others = [i for i in (ns.ramesh, ns.sunita) if i in cards and cards[i]["reservable"]]
    rest = max([tomorrow] + [cards[i]["can_start"] for i in others if cards[i]["can_start"]])
    page = tmp_path / "runway.html"
    page.write_text(html, encoding="utf-8")
    expect = tmp_path / "start.json"
    expect.write_text(json.dumps({
        "cases": [{"team": [ns.mohammed, *others], "start": arrival},
                  # all of them free together only after Anil's booking (day 20-80): the group's first free week
                  {"team": [ns.mohammed, ns.anil], "start": (TODAY + timedelta(days=81)).isoformat(),
                   "duration": "months:6", "limits": []},
                  {"team": [ns.anil], "start": tomorrow, "duration": "weeks:2",
                   "limits": [f"Anil Sharma: свободен до {TODAY + timedelta(days=19):%d.%m.%Y}"]},
                  {"team": others or [ns.mohammed], "start": rest if others else arrival, "duration": "months:6",
                   "limits": []}],
        "after_remove": rest,
        "typed": {"value": (TODAY + timedelta(days=200)).isoformat(), "early": TODAY.isoformat(), "floor": rest}}),
        encoding="utf-8")
    monkeypatch.setenv("RUNWAY_HTML", str(page))
    monkeypatch.setenv("RUNWAY_START_EXPECT", str(expect))
    assert "all passed" in run_js("lease_runway_start.mjs")


# ------------------------------------------------------------------------------- LEASING-4: switch + 429

def test_l4_a_refused_switch_keeps_the_current_session(lapp):
    ns = seed(lapp)
    b = portal(lapp, ns.tb)
    conn = db(lapp)
    before = conn.execute("SELECT count(*) FROM a3_portal_session WHERE link_id=?", (ns.lb,)).fetchone()[0]
    stamp = lease_portal.stamp(datetime.now())
    conn.executemany("INSERT INTO a3_portal_session (link_id, sid_hash, csrf, expires_at, ip, created_at)"
                     " VALUES (?,?,?,?,?,?)",
                     [(ns.la, f"{i:064d}", "c", "2999-01-01 00:00:00", "127.0.0.1", stamp)
                      for i in range(lease_portal.SESSIONS_PER_HOUR)])
    conn.commit()
    conn.close()
    assert b.get(f"/naem/l/{ns.ta}").status_code == 200                    # the „Продължи“ page
    r = b.post(f"/naem/l/{ns.ta}", data={"csrf": b.csrf})
    assert r.status_code == 429
    conn = db(lapp)
    after = conn.execute("SELECT count(*) FROM a3_portal_session WHERE link_id=?", (ns.lb,)).fetchone()[0]
    conn.close()
    assert before >= 1 and after == before
    assert b.get("/naem/").status_code == 200


# ------------------------------------------------------------------------------- LEASING-5: resume / renew

@pytest.mark.parametrize("action", ["resume", "renew"])
def test_l5_resume_and_renew_refuse_a_link_on_a_contract_not_signed(lapp, staff, action):
    ns = seed(lapp)
    conn = db(lapp)
    conn.execute("UPDATE a3_contract SET status='terminated' WHERE id=?", (ns.ca,))
    conn.execute("UPDATE a3_link SET active=0 WHERE id=?", (ns.la,))
    conn.commit()
    tail = conn.execute("SELECT token_hash FROM a3_link WHERE id=?", (ns.la,)).fetchone()[0]
    conn.close()
    r = staff.post(f"/leasing/links/{ns.la}/{action}", follow_redirects=True)
    assert "Линкът работи само при подписан договор" in r.get_data(as_text=True)
    conn = db(lapp)
    row = conn.execute("SELECT active, token_hash FROM a3_link WHERE id=?", (ns.la,)).fetchone()
    conn.close()
    assert tuple(row) == (0, tail)


def test_l5_resume_still_works_on_a_signed_contract(lapp, staff):
    ns = seed(lapp)
    conn = db(lapp)
    conn.execute("UPDATE a3_link SET active=0 WHERE id=?", (ns.la,))
    conn.commit()
    conn.close()
    assert staff.post(f"/leasing/links/{ns.la}/resume").status_code == 302
    conn = db(lapp)
    assert conn.execute("SELECT active FROM a3_link WHERE id=?", (ns.la,)).fetchone()[0] == 1
    conn.close()


# ------------------------------------------------------------------------------- LEASING-6: the table hint

def test_l6_the_table_hint_names_the_status_column_and_the_whole_rule(lapp):
    ns = seed(lapp)
    assign(lapp, ns.anil, ns.b, TODAY + timedelta(days=20), TODAY + timedelta(days=80), ns.eor)
    a = portal(lapp, ns.ta)
    html = a.get("/naem/?view=b").get_data(as_text=True)
    assert "до името му" not in html
    assert "В колона „Статус“" in html and "най-ранното „свободен до“" in html
    assert f"Може да започне веднага · свободен до {TODAY + timedelta(days=19):%d.%m}" in html


# ------------------------------------------------------------------------------- LEASING-7: extension settles own hold

def test_l7_an_extension_settles_the_clients_own_overlapping_reservation(lapp):
    ns = seed(lapp)
    aid = assign(lapp, ns.ramesh, ns.a, TODAY - timedelta(days=10), TODAY + timedelta(days=20), ns.eor)
    conn = db(lapp)
    with lapp.test_request_context():
        created, refused = lease_reserve.reserve(
            conn, employer_id=ns.a, contract_id=ns.ca, link_id=None, worker_ids=[ns.ramesh],
            start=TODAY + timedelta(days=21), n=2, unit="weeks", work_from="", work_to="", note="", today=TODAY,
            who="тест")
        assert created and not refused, refused
        assert lease_ops.extend(conn, aid, TODAY + timedelta(days=40), TODAY) == ""
    conn.commit()
    status, note = conn.execute("SELECT status, decision_note FROM a3_reservation WHERE id=?",
                                (created[0],)).fetchone()
    held = conn.execute("SELECT count(*) FROM audit_log WHERE entity='a3_reservation' AND entity_id=?"
                        " AND new_value LIKE 'Отменена: погълната%'", (created[0],)).fetchone()[0]
    conn.close()
    assert status == "cancelled" and f"назначение № {aid}" in note and held == 1


def test_l7_a_reservation_reaching_past_the_new_end_says_so(lapp):
    ns = seed(lapp)
    aid = assign(lapp, ns.ramesh, ns.a, TODAY - timedelta(days=10), TODAY + timedelta(days=20), ns.eor)
    conn = db(lapp)
    with lapp.test_request_context():
        created, _ = lease_reserve.reserve(
            conn, employer_id=ns.a, contract_id=ns.ca, link_id=None, worker_ids=[ns.ramesh],
            start=TODAY + timedelta(days=21), n=2, unit="months", work_from="", work_to="", note="", today=TODAY,
            who="тест")
        assert lease_ops.extend(conn, aid, TODAY + timedelta(days=30), TODAY) == ""
    conn.commit()
    status, note = conn.execute("SELECT status, decision_note FROM a3_reservation WHERE id=?",
                                (created[0],)).fetchone()
    conn.close()
    assert status == "cancelled" and "удължете отново" in note


# ------------------------------------------------------------------------------- review round 3 (REV-LEASING-1..4)

def test_rev_l1_a_short_follow_up_lists_the_worker_from_its_end(lapp):
    """A follow-up too short to free the worker in between moves the report's day to its end, never drops him."""
    ns = seed(lapp)
    end = TODAY + timedelta(days=10)
    follow = (end + timedelta(days=3), end + timedelta(days=8))
    assign(lapp, ns.anil, ns.a, TODAY - timedelta(days=30), end, ns.eor)
    assign(lapp, ns.anil, ns.b, *follow, ns.eor)
    conn = db(lapp)
    got = {n: {r[0].w.id: r[1:] for r in lease_pay.freeing(conn, TODAY, n)} for n in (30, 60)}
    conn.close()
    assert got[30][ns.anil] == (follow[1] + timedelta(days=1), None)
    assert got[60][ns.anil] == (follow[1] + timedelta(days=1), None)


def test_rev_l1_a_follow_up_ending_after_the_window_leaves_the_worker_out_of_that_window(lapp):
    ns = seed(lapp)
    end = TODAY + timedelta(days=10)
    follow = (end + timedelta(days=3), end + timedelta(days=30))                # ends on day 40
    assign(lapp, ns.anil, ns.a, TODAY - timedelta(days=30), end, ns.eor)
    assign(lapp, ns.anil, ns.b, *follow, ns.eor)
    conn = db(lapp)
    got = {n: {r[0].w.id: r[1:] for r in lease_pay.freeing(conn, TODAY, n)} for n in (30, 60)}
    conn.close()
    assert ns.anil not in got[30]
    assert got[60][ns.anil] == (follow[1] + timedelta(days=1), None)


# ------------------------------------------------------------------------------- review round 4 (R3V-LEASING-1)

def test_r3v_l1_the_window_counts_the_last_busy_day(lapp):
    """A worker whose assignment ends ON the window's last day is in that window; one day later is not."""
    ns = seed(lapp)
    assign(lapp, ns.anil, ns.a, TODAY - timedelta(days=30), TODAY + timedelta(days=30), ns.eor)
    assign(lapp, ns.sunita, ns.a, TODAY - timedelta(days=30), TODAY + timedelta(days=31), ns.eor)
    conn = db(lapp)
    got = {n: {r[0].w.id: r[1:] for r in lease_pay.freeing(conn, TODAY, n)} for n in (30, 60)}
    conn.close()
    assert got[30][ns.anil] == (TODAY + timedelta(days=31), None)
    assert ns.sunita not in got[30]
    assert got[60][ns.sunita] == (TODAY + timedelta(days=32), None)


def test_r3v_l1_a_short_follow_up_ending_on_the_window_edge_counts(lapp):
    """The short-follow-up rule (REV-LEASING-1) with the follow-up's last day exactly on the window's last day."""
    ns = seed(lapp)
    end = TODAY + timedelta(days=20)
    follow = (end + timedelta(days=3), TODAY + timedelta(days=30))
    assign(lapp, ns.anil, ns.a, TODAY - timedelta(days=30), end, ns.eor)
    assign(lapp, ns.anil, ns.b, *follow, ns.eor)
    conn = db(lapp)
    got = {r[0].w.id: r[1:] for r in lease_pay.freeing(conn, TODAY, 30)}
    conn.close()
    assert got[ns.anil] == (follow[1] + timedelta(days=1), None)


def _runway_html(client, query=""):
    html = client.get("/naem/" + query).get_data(as_text=True)
    data = json.loads(re.search(r'<script id="lp-rw-data" type="application/json">(.*?)</script>', html, re.S).group(1))
    return html, {c["id"]: c for c in data["cards"]}


def test_rev_l2_a_team_member_not_on_the_page_keeps_his_bookings(lapp, tmp_path, monkeypatch):
    """„Избран екип“ keeps each member's bookings: on a page filtered so that he is not among the cards, the
    form still ends the period before his next booking and says „свободен до“ (toggleTeam stores `busy`)."""
    from test_js import needs_node, run_js   # noqa: F401
    if needs_node.args[0]:
        pytest.skip("Node or jsdom missing")
    ns = seed(lapp)
    assign(lapp, ns.anil, ns.b, TODAY + timedelta(days=20), TODAY + timedelta(days=80), ns.eor)
    a = portal(lapp, ns.ta)
    full, cards = _runway_html(a)
    anil = cards[ns.anil]
    assert anil["busy"]
    # 1. adding him to the team (on the full page) stores his bookings with him
    page = tmp_path / "full.html"
    page.write_text(full, encoding="utf-8")
    expect = tmp_path / "store.json"
    expect.write_text(json.dumps({"cases": [], "store_busy_of": ns.anil}), encoding="utf-8")
    monkeypatch.setenv("RUNWAY_HTML", str(page))
    monkeypatch.setenv("RUNWAY_START_EXPECT", str(expect))
    assert "all passed" in run_js("lease_runway_start.mjs")
    # 2. on a page that does not show him, the form reads them from the team entry
    other = next(c for i, c in cards.items() if i != ns.anil and c["reservable"])
    filtered, shown = _runway_html(a, "?q=" + other["name"].split()[0])
    assert ns.anil not in shown
    page.write_text(filtered, encoding="utf-8")
    member = {k: anil[k] for k in ("id", "name", "initials", "profession", "free_from", "can_start", "busy")}
    expect.write_text(json.dumps({"cases": [{
        "team": [ns.anil], "members": [member], "start": (TODAY + timedelta(days=1)).isoformat(),
        "duration": "weeks:2", "limits": [f"Anil Sharma: свободен до {TODAY + timedelta(days=19):%d.%m.%Y}"]}]}),
        encoding="utf-8")
    assert "all passed" in run_js("lease_runway_start.mjs")


def test_rev_l3_the_staff_flash_names_the_cancelled_reservation(lapp, staff):
    ns = seed(lapp)
    aid = assign(lapp, ns.ramesh, ns.a, TODAY - timedelta(days=10), TODAY + timedelta(days=20), ns.eor)
    conn = db(lapp)
    with lapp.test_request_context():
        created, _ = lease_reserve.reserve(
            conn, employer_id=ns.a, contract_id=ns.ca, link_id=None, worker_ids=[ns.ramesh],
            start=TODAY + timedelta(days=21), n=2, unit="months", work_from="", work_to="", note="", today=TODAY,
            who="тест")
    conn.commit()
    conn.close()
    page = staff.post(f"/leasing/assignments/{aid}", data={
        "action": "extend", "new_end": (TODAY + timedelta(days=30)).strftime("%d.%m.%Y")},
        follow_redirects=True).get_data(as_text=True)
    assert "Назначението е удължено." in page
    assert f"Резервация № {created[0]} на същия работодател е отменена" in page, page


def test_rev_l3_an_approved_request_names_the_cancelled_reservation_too(lapp, staff):
    ns = seed(lapp)
    aid = assign(lapp, ns.ramesh, ns.a, TODAY - timedelta(days=10), TODAY + timedelta(days=20), ns.eor)
    conn = db(lapp)
    with lapp.test_request_context():
        created, _ = lease_reserve.reserve(
            conn, employer_id=ns.a, contract_id=ns.ca, link_id=None, worker_ids=[ns.ramesh],
            start=TODAY + timedelta(days=21), n=2, unit="weeks", work_from="", work_to="", note="", today=TODAY,
            who="тест")
        assert lease_ops.request_extension(conn, aid, ns.a, TODAY + timedelta(days=40), "", TODAY, "тест") == ""
    conn.commit()
    xid = conn.execute("SELECT id FROM a3_extension").fetchone()[0]
    conn.close()
    page = staff.post(f"/leasing/extensions/{xid}/approve", data={"note": ""},
                      follow_redirects=True).get_data(as_text=True)
    assert "Удължаването е одобрено." in page
    assert f"Резервация № {created[0]} на същия работодател е отменена" in page, page


def test_rev_l3_no_reservation_no_extra_flash(lapp, staff):
    ns = seed(lapp)
    aid = assign(lapp, ns.ramesh, ns.a, TODAY - timedelta(days=10), TODAY + timedelta(days=20), ns.eor)
    page = staff.post(f"/leasing/assignments/{aid}", data={
        "action": "extend", "new_end": (TODAY + timedelta(days=30)).strftime("%d.%m.%Y")},
        follow_redirects=True).get_data(as_text=True)
    assert "Назначението е удължено." in page and "на същия работодател е отменена" not in page


def test_rev_l4_the_hint_allows_ending_on_the_free_until_day(lapp):
    ns = seed(lapp)
    html = portal(lapp, ns.ta).get("/naem/?view=b").get_data(as_text=True)
    assert "свършва най-късно на най-ранното „свободен до“" in html
    assert "свършва преди най-ранното" not in html


def test_rev_l4_a_preparing_row_counts_free_until_from_the_arrival():
    """The row's line for a worker still preparing documents follows the same rule as the others, from the day he
    can start (his arrival). lease_status.derive makes a worker with any booking „planned“, so today a preparing
    row has no booking; the rule is applied anyway so the line never depends on that."""
    arrival = TODAY + timedelta(days=40)
    card = {"status_key": "preparing", "arrival": arrival, "reservable": True, "free_from": TODAY,
            "busy": ((TODAY + timedelta(days=60), TODAY + timedelta(days=120)),)}
    want = f"Пристига ~{arrival:%d.%m} · свободен до {TODAY + timedelta(days=59):%d.%m}"
    assert lease_portal._availability(card) == want
    assert lease_portal._availability(dict(card, busy=())) == f"Пристига ~{arrival:%d.%m}"
    assert lease_portal._availability(dict(card, arrival=None)) == "Подготвя документите"
