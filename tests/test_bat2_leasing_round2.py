"""Battery round 2, group „leasing“: the corrections the adversarial review asked for after round 1.

M-1/X2 the portal prefills the day the worker can start (a preparing worker: his arrival), so the default form
saves; M-2 every save of a terminated contract stops its links, and a one-time backfill in lease_db.init closes what
the old code left open (also S2-06 preview rows); X5 an extension is not blocked by the same employer's own
reservation; P-1 a burst of link opens stays within the hourly session limit; P-2 the hold-days help is true;
P-3 portal files carry a content version; P-4 one visitor-address rule; P-5 the „свободни до 30/60 дни“ report
counts the assignment end. All data is invented."""
import hashlib
import re
import threading
import time
from datetime import date, timedelta

from docautomate import lease_db, lease_ops, lease_pay, lease_portal, lease_reserve
from test_bat_money_rules import _contract_form
from test_lease_ops import assign
from test_lease_portal import csrf_of, db, lapp, portal, seed, staff  # noqa: F401 (fixtures)

TODAY = date.today()
COOKIE = "naem_sid"


def default_start(html: str) -> str:
    return re.search(r'name="start" value="([\d-]*)"', html).group(1)


def post_as_rendered(c, html: str):
    """Submit the reservation form exactly as the page filled it in."""
    form = html[html.index('action="/naem/rezervacia"'):]
    form = form[:form.index("</form>")]
    data = {"csrf": csrf_of(form), "start": default_start(form), "back": "/naem/",
            "duration": re.search(r'<option value="([^"]+)" selected', form).group(1)}
    data["worker"] = re.findall(r'name="worker" value="(\d+)"', form)
    return c.post("/naem/rezervacia", data=data)


# ------------------------------------------------------------------------------- M-1 / X2: the default start

def test_m1_the_default_form_for_a_preparing_worker_with_an_arrival_saves(lapp):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    html = a.get(f"/naem/rabotnik/{ns.mohammed}").get_data(as_text=True)
    arrival = TODAY + timedelta(days=40)
    assert default_start(html) == arrival.isoformat()
    assert post_as_rendered(a, html).status_code == 302
    conn = db(lapp)
    rows = conn.execute("SELECT start_date, preliminary FROM a3_reservation WHERE candidate_id=?",
                        (ns.mohammed,)).fetchall()
    conn.close()
    assert [tuple(r) for r in rows] == [(arrival.isoformat(), 1)]


def test_m1_an_arrival_already_past_still_prefills_tomorrow(lapp):
    ns = seed(lapp)
    conn = db(lapp)
    conn.execute("UPDATE candidate SET arrival_date=? WHERE id=?", ((TODAY - timedelta(days=3)).isoformat(), ns.mohammed))
    conn.commit()
    conn.close()
    a = portal(lapp, ns.ta)
    html = a.get(f"/naem/rabotnik/{ns.mohammed}").get_data(as_text=True)
    assert default_start(html) == (TODAY + timedelta(days=1)).isoformat()
    assert post_as_rendered(a, html).status_code == 302
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_reservation WHERE candidate_id=?", (ns.mohammed,)).fetchone()[0] == 1
    conn.close()


def test_x2_the_table_says_when_each_worker_can_start(lapp):
    """The table form (no script) cannot know which rows get ticked: each row shows its „can start“ line and the
    form says that a preparing worker starts on arrival."""
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    html = a.get("/naem/?view=b").get_data(as_text=True)
    assert f"Пристига ~{TODAY + timedelta(days=40):%d.%m}" in html
    assert "не по-рано от деня на пристигане" in html


def test_x2_the_runway_form_starts_on_the_latest_can_start_day(lapp, tmp_path, monkeypatch):
    import json
    from test_js import needs_node, run_js   # noqa: F401
    import pytest
    if needs_node.args[0]:
        pytest.skip("Node or jsdom missing")
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    html = a.get("/naem/").get_data(as_text=True)
    cards = {c["id"]: c for c in json.loads(re.search(r'<script id="lp-rw-data" type="application/json">(.*?)</script>',
                                                      html, re.S).group(1))["cards"]}
    tomorrow = (TODAY + timedelta(days=1)).isoformat()
    arrival = (TODAY + timedelta(days=40)).isoformat()
    assert cards[ns.mohammed]["can_start"] == arrival
    others = [i for i in (ns.ramesh, ns.sunita, ns.anil) if i in cards]
    rest = max([tomorrow] + [cards[i]["can_start"] for i in others if cards[i]["can_start"]])
    assert rest < arrival
    page = tmp_path / "runway.html"
    page.write_text(html, encoding="utf-8")
    expect = tmp_path / "start.json"
    expect.write_text(json.dumps({"cases": [{"team": [ns.mohammed, *others], "start": arrival},
                                            {"team": others, "start": rest},
                                            {"team": [ns.mohammed], "start": arrival}],
                                  "after_remove": rest}), encoding="utf-8")
    monkeypatch.setenv("RUNWAY_HTML", str(page))
    monkeypatch.setenv("RUNWAY_START_EXPECT", str(expect))
    assert "all passed" in run_js("lease_runway_start.mjs")


# ------------------------------------------------------------------------------- M-2: terminated stays stopped

def test_m2_a_contract_terminated_before_the_fix_does_not_revive_its_session(lapp, staff):
    ns = seed(lapp)
    c = portal(lapp, ns.ta)
    conn = db(lapp)
    conn.execute("UPDATE a3_contract SET status='terminated' WHERE id=?", (ns.ca,))   # what the old code left
    conn.commit()
    conn.close()
    assert staff.post(f"/leasing/contracts/{ns.ca}", data=_contract_form(status="terminated")).status_code == 302
    assert staff.post(f"/leasing/contracts/{ns.ca}", data=_contract_form(status="signed")).status_code == 302
    assert c.get("/naem/").status_code != 200


def _backfill_journal(conn):
    return conn.execute("SELECT count(*) FROM audit_log WHERE entity='a3_link' AND new_value LIKE '%обновяване%'"
                        ).fetchone()[0]


def test_m2_init_backfill_stops_links_of_terminated_contracts_once(lapp):
    ns = seed(lapp)
    c = portal(lapp, ns.ta)
    conn = db(lapp)
    conn.execute("UPDATE a3_contract SET status='terminated' WHERE id=?", (ns.ca,))
    conn.commit()
    assert conn.execute("SELECT count(*) FROM a3_portal_session WHERE link_id=?", (ns.la,)).fetchone()[0] >= 1
    lease_db.init(conn)
    conn.commit()
    assert conn.execute("SELECT active FROM a3_link WHERE id=?", (ns.la,)).fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM a3_portal_session WHERE link_id=?", (ns.la,)).fetchone()[0] == 0
    assert conn.execute("SELECT active FROM a3_link WHERE id=?", (ns.lb,)).fetchone()[0] == 1    # signed: untouched
    assert _backfill_journal(conn) == 1
    lease_db.init(conn)                                                   # idempotent: nothing left to do
    conn.commit()
    assert _backfill_journal(conn) == 1
    conn.execute("UPDATE a3_contract SET status='signed' WHERE id=?", (ns.ca,))
    conn.commit()
    conn.close()
    assert c.get("/naem/").status_code != 200


def test_m2_init_backfill_closes_preview_rows_of_contracts_no_longer_draft(lapp):
    ns = seed(lapp)
    conn = db(lapp)
    lid = conn.execute("INSERT INTO a3_link (contract_id, employer_id, token_hash, token_tail, contact_email,"
                       " valid_until) VALUES (?,?,?,?,?,?)", (ns.cb, ns.b, lease_portal.sha("P" * 43), "PPPPPP",
                                                               "b@example.com", (TODAY + timedelta(days=9)).isoformat())
                       ).lastrowid
    conn.execute("INSERT INTO a3_link_preview (link_id) VALUES (?)", (lid,))          # closed_at NULL: the old gap
    conn.execute("INSERT INTO a3_portal_session (link_id, sid_hash, csrf, expires_at, ip) VALUES (?,?,?,?,?)",
                 (lid, "x" * 64, "c", "2999-01-01 00:00:00", "1.2.3.4"))
    conn.commit()
    lease_db.init(conn)
    conn.commit()
    assert conn.execute("SELECT closed_at IS NOT NULL FROM a3_link_preview WHERE link_id=?", (lid,)).fetchone()[0] == 1
    assert conn.execute("SELECT active FROM a3_link WHERE id=?", (lid,)).fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM a3_portal_session WHERE link_id=?", (lid,)).fetchone()[0] == 0
    assert conn.execute("SELECT active FROM a3_link WHERE id=?", (ns.lb,)).fetchone()[0] == 1   # the full link stays
    conn.close()


# ------------------------------------------------------------------------------- X5: the same employer's hold

def test_x5_an_extension_is_not_blocked_by_the_same_employers_reservation(lapp):
    ns = seed(lapp)
    aid = assign(lapp, ns.ramesh, ns.a, TODAY - timedelta(days=10), TODAY + timedelta(days=20), ns.eor)
    conn = db(lapp)
    with lapp.test_request_context():
        created, refused = lease_reserve.reserve(
            conn, employer_id=ns.a, contract_id=ns.ca, link_id=None, worker_ids=[ns.ramesh],
            start=TODAY + timedelta(days=21), n=2, unit="weeks", work_from="", work_to="", note="", today=TODAY,
            who="тест")
        assert created and not refused, refused
        err = lease_ops.extend(conn, aid, TODAY + timedelta(days=40), TODAY)
    assert err == ""
    conn.commit()
    assert conn.execute("SELECT end_date FROM a2_assignment WHERE id=?", (aid,)).fetchone()[0] == \
        (TODAY + timedelta(days=40)).isoformat()
    note = conn.execute("SELECT new_value FROM audit_log WHERE entity='a2_assignment' AND entity_id=?"
                        " ORDER BY id DESC LIMIT 1", (aid,)).fetchone()[0]
    assert f"резервация № {created[0]}" in note                       # staff are told to settle it
    conn.close()


# ------------------------------------------------------------------------------- P-1: burst of link opens

def test_p1_a_burst_of_link_opens_stays_within_the_hourly_session_limit(lapp, monkeypatch):
    ns = seed(lapp)
    real = lease_portal._ip

    def slow():                           # widens the window between counting the sessions and adding one
        time.sleep(0.01)
        return real()
    monkeypatch.setattr(lease_portal, "_ip", slow)
    out, lock = [], threading.Lock()

    def run():
        r = lapp.test_client().get(f"/naem/l/{ns.ta}").status_code
        with lock:
            out.append(r)
    threads = [threading.Thread(target=run) for _ in range(45)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    conn = db(lapp)
    made = conn.execute("SELECT count(*) FROM a3_portal_session WHERE link_id=?", (ns.la,)).fetchone()[0]
    conn.close()
    assert made <= lease_portal.SESSIONS_PER_HOUR, made
    assert out.count(302) == made and out.count(429) == 45 - made, out


# ------------------------------------------------------------------------------- P-2: the hold-days text

def test_p2_the_hold_days_are_shown_and_the_help_says_where(lapp):
    from docautomate import lease_help
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    for cid in (ns.mohammed, ns.ramesh):                                   # preliminary and ordinary
        html = a.get(f"/naem/rabotnik/{cid}").get_data(as_text=True)
        assert "2 работни дни" in html, cid           # the default hold (hold_working_days)
        btn = re.search(r'<button[^>]*data-help="p-reserve"[^>]*>', html).group(0)
        assert "няколко работни дни" in btn, btn
    text = " ".join(open(lease_help.__file__, encoding="utf-8").read().split()).replace('" "', "")
    assert "над формуляра" not in text and "под формуляра" in text


# ------------------------------------------------------------------------------- P-3: versioned files

def test_p3_portal_files_carry_a_content_version(lapp):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    html = a.get("/naem/").get_data(as_text=True)
    for name in ("style.css", "lease.css", "help.js", "lease-runway.css", "lease-runway.js"):
        body = (lease_portal.STATIC / name).read_bytes()
        v = hashlib.sha256(body).hexdigest()[:10]
        assert f"/naem/static/{name}?v={v}" in html, name
        r = a.get(f"/naem/static/{name}?v={v}")
        assert r.status_code == 200 and "max-age=3600" in r.headers["Cache-Control"]


# ------------------------------------------------------------------------------- P-4: one address rule

def test_p4_the_portal_uses_the_one_visitor_address_rule(lapp, monkeypatch):
    from docautomate import portal as portal_mod
    monkeypatch.setattr(portal_mod, "visitor_ip", lambda: "9" * 100)
    with lapp.test_request_context("/naem/"):
        assert lease_portal._ip() == "9" * 64


# ------------------------------------------------------------------------------- P-5: the staff report

def test_p5_freeing_counts_the_assignment_end_not_the_next_reservable_day(lapp):
    ns = seed(lapp)
    end = TODAY + timedelta(days=10)
    assign(lapp, ns.anil, ns.a, TODAY - timedelta(days=30), end, ns.eor)
    # open-ended follow-up after a gap a reservation fits in (battery 3 LEASING-1: a gap shorter than the shortest
    # reservation leaves the worker out, test_bat3_leasing)
    assign(lapp, ns.anil, ns.b, end + timedelta(days=10), None, ns.eor)
    conn = db(lapp)
    rows = lease_pay.freeing(conn, TODAY, 30)
    conn.close()
    got = {st.w.id: day for st, day, _again in rows}
    assert got.get(ns.anil) == end + timedelta(days=1), got


def test_p5_the_report_page_shows_the_day_after_the_end(lapp, staff):
    ns = seed(lapp)
    end = TODAY + timedelta(days=10)
    assign(lapp, ns.anil, ns.a, TODAY - timedelta(days=30), end, ns.eor)
    assign(lapp, ns.anil, ns.b, end + timedelta(days=10), end + timedelta(days=90), ns.eor)
    page = staff.get("/leasing/reports").get_data(as_text=True)
    part = page.split("До 30 дни")[1].split("До 60 дни")[0]
    assert "Anil Sharma" in part and f"свободен от {end + timedelta(days=1):%d.%m.%Y}" in part, part
