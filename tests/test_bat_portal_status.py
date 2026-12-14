"""Battery, portal group: what the catalogue says about a worker's availability must follow the same rule the
reservation check uses (S6-01, S6-05, S6-06, S6-08, S6-10), the card must not contradict itself (S6-02, S6-03),
the labels must say what the code does (S6-09, S6-11), and the server filters each have a test (S10-03, D10-05).
All data is invented."""
import random
import re
from datetime import date, timedelta
from types import SimpleNamespace

from test_lease_portal import db, lapp, portal, seed, staff  # noqa: F401 (fixtures)
from test_lease_runway import runway_data

from docautomate import help as H, lease_help, lease_portal, lease_reserve, lease_status  # noqa: F401 (lease_help fills H)

T = date(2026, 12, 14)
READY = ("Работещ",)


def derive(**kw):
    base = dict(today=T, stage="Работещ", docs_ready_stages=READY)
    base.update(kw)
    return lease_status.derive(**base)


def add_assignment(app, cid, employer, start, end, contract=None, client=None):
    """An a2 assignment; with `contract` also its leasing row (a3_assignment)."""
    conn = db(app)
    aid = conn.execute("INSERT INTO a2_assignment (candidate_id, employer_id, start_date, end_date, client_employer_id)"
                       " VALUES (?,?,?,?,?)", (cid, employer, start.isoformat(), end.isoformat() if end else None,
                                               client)).lastrowid
    if contract:
        conn.execute("INSERT INTO a3_assignment (assignment_id, contract_id) VALUES (?,?)", (aid, contract))
    conn.commit()
    conn.close()
    return aid


def card_of(page, cid):
    return next(x for x in runway_data(page)["cards"] if x["id"] == cid)


def stop_counts(page):
    return dict(re.findall(r'data-rw-stop="(\w+)".*?data-rw-stop-count>(\d+)<', page, re.S))


# ------------------------------------------------------------------------------- S6-01: the gap rule

def test_the_shortest_reservation_is_what_the_gap_rule_measures():
    shortest = min((lease_status.end_of_period(T, n, u) - T).days + 1 for u, n in lease_reserve.DURATIONS)
    assert lease_status.MIN_PERIOD_DAYS == shortest


def test_an_open_ended_assignment_from_tomorrow_leaves_no_period_to_reserve():
    st = derive(assignments=[(T + timedelta(days=1), None)])
    assert st.key == "planned" and st.reservable is False and st.free_from is None
    st = derive(assignments=[(T + timedelta(days=3), T + timedelta(days=20))])   # 3 free days fit no reservation
    assert st.reservable and st.free_from == T + timedelta(days=21)
    st = derive(assignments=[(T + timedelta(days=10), T + timedelta(days=20))])  # 10 free days fit a week
    assert st.reservable and st.free_from == T
    st = derive(assignments=[(T - timedelta(days=5), T + timedelta(days=5)), (T + timedelta(days=8), None)])
    assert st.key == "working" and st.label == f"На работа до {lease_status.bg(T + timedelta(days=5))}"
    assert st.reservable is False and st.free_from is None                       # 2 free days, then open-ended


def test_whenever_the_card_offers_a_start_the_reservation_check_accepts_it():
    """The property behind S6-01: the first day the card offers passes check_period for the shortest period."""
    rnd = random.Random(7)
    for _ in range(3000):
        spans = []
        for _ in range(rnd.randint(0, 3)):
            s = T + timedelta(days=rnd.randint(-20, 40))
            e = None if rnd.random() < 0.2 else s + timedelta(days=rnd.randint(0, 30))
            spans.append((s, e))
        st = derive(assignments=spans)
        if not st.reservable or st.key not in ("free", "planned", "working"):
            continue
        start = st.free_from
        end = start + timedelta(days=lease_status.MIN_PERIOD_DAYS - 1)
        reason = lease_reserve.check_period(SimpleNamespace(status=st, w=SimpleNamespace(gender="M")), start, end)
        assert reason == "", (spans, st, reason)


def test_portal_does_not_offer_a_worker_busy_from_tomorrow_without_end(lapp, staff):
    ns = seed(lapp)
    today = date.today()
    add_assignment(lapp, ns.anil, ns.eor, today + timedelta(days=1), None)
    a = portal(lapp, ns.ta)
    page = a.get("/naem/").get_data(as_text=True)
    anil = card_of(page, ns.anil)
    assert anil["reservable"] is False and anil["can_start"] == "" and anil["avail"] != "Може да започне веднага"
    assert anil["reserve_label"] == "Зает"
    now = a.get(f"/naem/?by={today.isoformat()}").get_data(as_text=True)
    assert "Anil Sharma" not in now and int(stop_counts(page)["now"]) == now.count("data-rw-cell")


def test_a_planned_worker_with_a_short_gap_starts_after_the_assignment(lapp, staff):
    ns = seed(lapp)
    today = date.today()
    end = today + timedelta(days=12)
    add_assignment(lapp, ns.anil, ns.eor, today + timedelta(days=2), end)
    a = portal(lapp, ns.ta)
    anil = card_of(a.get("/naem/").get_data(as_text=True), ns.anil)
    after = end + timedelta(days=1)
    assert anil["can_start"] == after.isoformat() and anil["avail"] == f"Може да започне от {after:%d.%m}"
    assert anil["reserve_label"] == f"Резервирай от {after:%d.%m}"


# ------------------------------------------------------------------------------- S6-05: a past arrival

def test_a_past_expected_arrival_is_unknown_not_a_start_date():
    st = derive(stage="Нов", arrival=T - timedelta(days=60))
    assert st.key == "preparing" and st.arrival is None and "пристига" not in st.label
    st = derive(stage="Нов", arrival=T + timedelta(days=5))
    assert st.arrival == T + timedelta(days=5) and "пристига ~" in st.label


def test_portal_does_not_count_a_late_arrival_as_now(lapp, staff):
    ns = seed(lapp)
    conn = db(lapp)
    conn.execute("UPDATE candidate SET arrival_date=? WHERE id=?",
                 ((date.today() - timedelta(days=60)).isoformat(), ns.mohammed))
    conn.commit()
    conn.close()
    a = portal(lapp, ns.ta)
    page = a.get("/naem/").get_data(as_text=True)
    mo = card_of(page, ns.mohammed)
    assert mo["can_start"] == "" and mo["arrival"] == "" and "Пристига ~" not in mo["avail"]
    assert "Mohammed Islam" not in a.get(f"/naem/?by={date.today().isoformat()}").get_data(as_text=True)


# ------------------------------------------------------------------------------- S6-06 and S6-10: the counters

def header(page):
    return {label: int(n) for n, label in re.findall(r"<strong>(\d+)</strong><span>(свободни [^<]+)</span>", page)}


def test_the_header_now_counter_and_the_now_stop_count_the_same_workers(lapp, staff):
    ns = seed(lapp)
    today = date.today()
    add_assignment(lapp, ns.anil, ns.eor, today + timedelta(days=20), today + timedelta(days=40))  # planned, free now
    conn = db(lapp)
    conn.execute("UPDATE candidate SET arrival_date=? WHERE id=?", ((today - timedelta(days=9)).isoformat(), ns.mohammed))
    conn.commit()
    conn.close()
    page = portal(lapp, ns.ta).get("/naem/").get_data(as_text=True)
    assert header(page)["свободни сега"] == int(stop_counts(page)["now"]) == 3     # Ramesh, Sunita, Anil


def test_a_worker_held_by_another_employer_is_not_soon_free(lapp, staff):
    ns = seed(lapp)
    today = date.today()
    end = today + timedelta(days=10)
    add_assignment(lapp, ns.anil, ns.eor, today - timedelta(days=30), end)
    b = portal(lapp, ns.tb)
    start = (end + timedelta(days=1)).isoformat()
    assert b.post("/naem/rezervacia", data={"csrf": b.csrf, "worker": str(ns.anil), "start": start,
                                             "duration": "weeks:1"}).status_code == 302
    a = portal(lapp, ns.ta)
    page = a.get("/naem/").get_data(as_text=True)
    assert card_of(page, ns.anil)["soon"] is False and header(page)["свободни до 30 дни"] == 0
    assert "Anil Sharma" not in a.get("/naem/?status=soon").get_data(as_text=True)
    page_b = b.get("/naem/").get_data(as_text=True)                             # the same rule for the holder
    assert header(page_b)["свободни до 30 дни"] == 0


# ------------------------------------------------------------------------------- S6-08 and D10-05: the stops

def test_the_stops_get_later_from_left_to_right_on_every_day_of_the_year():
    day = date(2026, 1, 1)
    while day.year == 2026:
        stops = lease_portal._when_stops(day)
        assert [s[0] for s in stops] == ["now", "week", "month", "later"]
        now, week, month = (s[2] for s in stops[:3])
        assert now == day and week == day + timedelta(days=7) and now < week < month, day
        day += timedelta(days=1)


def test_the_month_stop_is_the_last_day_of_this_month_unless_the_week_reaches_past_it():
    assert lease_portal._when_stops(date(2026, 12, 14))[2][1:] == ("Този месец", date(2026, 12, 31))
    assert lease_portal._when_stops(date(2026, 2, 3))[2][2] == date(2026, 2, 28)
    assert lease_portal._when_stops(date(2026, 12, 23))[2][2] == date(2026, 12, 31)    # week = 30.12, still before
    assert lease_portal._when_stops(date(2026, 12, 24))[2][2] == date(2027, 1, 31)     # week = 31.12 = month end
    label, by = lease_portal._when_stops(date(2026, 12, 28))[2][1:]
    assert (label, by) == ("Следващия месец", date(2027, 1, 31))


def test_the_page_carries_the_stop_dates_of_today(lapp, staff):
    ns = seed(lapp)
    page = portal(lapp, ns.ta).get("/naem/").get_data(as_text=True)
    by = dict(re.findall(r'data-rw-stop="(\w+)" data-by="([\d-]*)"', page))
    want = {k: (b.isoformat() if b else "") for k, _l, b in lease_portal._when_stops(date.today())}
    assert by == want and by["now"] == date.today().isoformat()
    assert by["week"] == (date.today() + timedelta(days=7)).isoformat()


# ------------------------------------------------------------------------------- S6-02 and S6-03: the card

def test_a_working_worker_is_not_called_first_in_bulgaria(lapp, staff):
    ns = seed(lapp)
    today = date.today()
    add_assignment(lapp, ns.anil, ns.eor, today - timedelta(days=30), today + timedelta(days=90))   # no a3 row
    a = portal(lapp, ns.ta)
    page = a.get("/naem/").get_data(as_text=True)
    cell = re.search(r'data-id="%d">(.*?)</article>' % ns.anil, page, re.S).group(1)
    assert "На работа до" in cell and "Първо назначение" not in cell
    assert card_of(page, ns.anil)["first_in_bg"] is False and card_of(page, ns.ramesh)["first_in_bg"] is True
    ramesh = re.search(r'data-id="%d">(.*?)</article>' % ns.ramesh, page, re.S).group(1)
    assert "Първо назначение в България" in ramesh                               # nobody's history is invented
    assert "Първо назначение" not in a.get(f"/naem/rabotnik/{ns.anil}").get_data(as_text=True)
    table = a.get("/naem/?view=b").get_data(as_text=True)
    row = re.search(r'value="%d".*?</tr>' % ns.anil, table, re.S).group(0)
    assert "Първо назначение" not in row


def test_the_rater_count_counts_employers_not_labels(lapp, staff):
    ns = seed(lapp)
    conn = db(lapp)
    emp = "INSERT INTO employer (name, eik, address, rep_name, phone, email) VALUES (?,?,?,?,?,?)"
    c1 = conn.execute(emp, ("Фирма Едно ООД", "200000011", "Русе", "А", "1", "x1@example.com")).lastrowid
    c2 = conn.execute(emp, ("Фирма Две ООД", "200000012", "Плевен", "Б", "2", "x2@example.com")).lastrowid
    conn.commit()
    conn.close()
    for client, (s, e) in ((c1, ("2025-01-05", "2025-03-30")), (c2, ("2025-05-05", "2025-08-30"))):
        aid = add_assignment(lapp, ns.anil, ns.eor, date.fromisoformat(s), date.fromisoformat(e), contract=ns.ca,
                             client=client)
        conn = db(lapp)
        conn.execute("INSERT INTO a3_rating (assignment_id, stars) VALUES (?, 5)", (aid,))
        conn.commit()
        conn.close()
    page = portal(lapp, ns.ta).get("/naem/").get_data(as_text=True)
    anil = card_of(page, ns.anil)
    assert anil["employers_rated"] == 2 and "от 2 работодатели" in page
    assert [h["who"] for h in anil["previous"]] == ["Работодател в България"] * 2   # the label stays generalised


# ------------------------------------------------------------------------------- S6-09 and S6-11: the words

def test_the_date_filter_is_called_what_it_does(lapp, staff):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    table = a.get("/naem/?view=b").get_data(as_text=True)
    assert '<label for="by">Да започне до</label>' in table and "Свободен от</label>" not in table
    controls = {c["key"]: c for c in H.PAGES["lease_portal_workers"]["controls"]}
    assert controls["f-by"]["label"] == "Да започне до"


def test_the_page_does_not_promise_free_workers_or_an_endless_hold(lapp, staff):
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    for url in ("/naem/", "/naem/?view=b"):
        page = a.get(url).get_data(as_text=True)
        assert "Свободни работници за вас" not in page and "<h1>Работници за вас</h1>" in page
    worker = H.PAGES["lease_portal_worker"]
    reserve = next(c for c in worker["controls"] if c["key"] == "p-reserve")
    assert "работни дни" in reserve["text"] and "работни дни" in worker["purpose"]


# ------------------------------------------------------------------------------- S10-03: the server filters

def rated_seed(app):
    """The seed, plus one finished leasing assignment of Sunita rated 5 (so `rated=4` keeps only her)."""
    ns = seed(app)
    aid = add_assignment(app, ns.sunita, ns.eor, date(2025, 1, 5), date(2025, 3, 30), contract=ns.ca, client=ns.a)
    conn = db(app)
    conn.execute("INSERT INTO a3_rating (assignment_id, stars) VALUES (?, 5)", (aid,))
    conn.commit()
    conn.close()
    return ns


def names(page):
    return sorted(set(re.findall(r'<h2 class="lp-rw-nm">([^<]+)</h2>', page)))


def test_each_server_filter_keeps_what_it_says(lapp, staff):
    ns = rated_seed(lapp)
    today = date.today()
    add_assignment(lapp, ns.anil, ns.eor, today - timedelta(days=30), today + timedelta(days=10))
    a = portal(lapp, ns.ta)
    cases = {"rated=4": ["Sunita Rai"], "q=RAMESH": ["Ramesh Kumar"], "q=ГОТВАЧ": ["Anil Sharma", "Ramesh Kumar"],
             "status=free": ["Ramesh Kumar", "Sunita Rai"], "status=soon": ["Anil Sharma"],
             "status=preparing": ["Mohammed Islam"], "status=working": ["Anil Sharma"], "status=reserved": [],
             "prof=Готвач": ["Ramesh Kumar"]}
    for query, want in cases.items():
        page = a.get(f"/naem/?{query}").get_data(as_text=True)
        assert names(page) == want, query
        assert runway_data(page)["partial"] is True, query
    assert runway_data(a.get("/naem/").get_data(as_text=True))["partial"] is False


def test_stops_count_with_the_other_filters_on(lapp, staff):
    ns = rated_seed(lapp)
    a = portal(lapp, ns.ta)
    today = date.today().isoformat()
    for extra in ("q=a", "rated=4", "status=preparing", "prof=Готвач", "q=i&status=free"):
        page = a.get(f"/naem/?{extra}&by={today}").get_data(as_text=True)
        for key, by in re.findall(r'data-rw-stop="(\w+)" data-by="([\d-]*)"', page):
            url = f"/naem/?{extra}" + (f"&by={by}" if by else "")
            shown = a.get(url).get_data(as_text=True).count("data-rw-cell")
            assert int(stop_counts(page)[key]) == shown, (extra, key)


def test_two_assignments_starting_the_same_day_with_one_open_end_do_not_crash():
    """Found on the way (property test above): sorting (start, end) tuples compared None with a date."""
    st = derive(assignments=[(T, T + timedelta(days=5)), (T, None)])
    assert st.key == "working" and st.reservable is False and st.free_from is None


def test_the_runway_script_builds_no_control_of_its_own():
    """S9-08: the help rule (data-help + title) is checked on the server's HTML, so the script may not create a
    button, link or field itself: it clones them from the page (e.g. „Махни“ from its <template>)."""
    from pathlib import Path
    src = (Path(lease_portal.__file__).parent / "static" / "lease-runway.js").read_text(encoding="utf-8")
    made = re.findall(r'(?:el|document\.createElement)\(\s*"(button|a|select|textarea)"', src)
    inputs = re.findall(r'createElement\("input"\);\s*\n\s*(\w+)\.type = "(\w+)"', src)
    assert made == [] and inputs and all(t == "hidden" for _v, t in inputs), (made, inputs)


def test_the_view_links_keep_every_filter(lapp, staff):
    """S10-06: „Карти“ / „Таблица“ (and the table's profession links) carry `by` and `rated` too."""
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    by = date.today().isoformat()
    for view in ("a", "b"):
        page = a.get(f"/naem/?view={view}&q=a&status=free&by={by}&rated=4").get_data(as_text=True)
        links = re.findall(r'href="(/naem/\?view=[ab][^"]*)"', page)
        assert len(links) >= 2, view
        for href in links:
            href = href.replace("&amp;", "&")
            assert f"by={by}" in href and "rated=4" in href and "q=a" in href and "status=free" in href, href
