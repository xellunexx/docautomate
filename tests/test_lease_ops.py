"""Leasing Stage 2 (spec 4.5, 5.1, 5.2): assignments board, extension, termination, worked hours (staff, Excel,
employer), weekly/monthly confirmation and lock, ratings, notices, the daily mail job."""
import io
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from conftest import make_user
from docautomate import lease_ops
from test_lease_portal import SECRETS, FakeSMTP, db, lapp, portal, seed, staff  # noqa: F401  (fixtures)

TODAY = date.today()


def assign(app, worker, client, start, end, eor, site="Хотел, корпус А", pay="3.21", bill="10.00", title="Готвач"):
    """A leasing assignment as a confirmed reservation leaves it (the confirmation itself: test_lease_portal)."""
    conn = db(app)
    aid = conn.execute("INSERT INTO a2_assignment (candidate_id, employer_id, client_employer_id, position_title,"
                       " start_date, end_date) VALUES (?,?,?,?,?,?)",
                       (worker, eor, client, title, start.isoformat(), end.isoformat() if end else None)).lastrowid
    conn.execute("INSERT INTO a3_assignment (assignment_id, site, work_from, work_to, pay_rate, bill_rate)"
                 " VALUES (?,?,?,?,?,?)", (aid, site, "08:00", "16:00", pay, bill))
    conn.commit()
    conn.close()
    return aid


def last_month():
    first = TODAY.replace(day=1) - timedelta(days=1)
    return first.replace(day=1), first


def ym(day):
    return day.strftime("%Y-%m")


# ---------------------------------------------------------------------------------------- board and statuses

def test_board_lists_and_calendars_assignments_with_derived_status(lapp, staff):
    ns = seed(lapp)
    act = assign(lapp, ns.ramesh, ns.a, TODAY - timedelta(days=10), TODAY + timedelta(days=20), ns.eor)
    plan = assign(lapp, ns.sunita, ns.a, TODAY + timedelta(days=5), TODAY + timedelta(days=60), ns.eor)
    fin = assign(lapp, ns.anil, ns.b, TODAY - timedelta(days=90), TODAY - timedelta(days=2), ns.eor)
    conn = db(lapp)
    rows = {a["id"]: a for a in lease_ops.assignments(conn, TODAY)}
    conn.close()
    assert (rows[act]["status_label"], rows[plan]["status_label"], rows[fin]["status_label"]) == (
        "Активно", "Планирано", "Приключило")
    page = staff.get("/leasing/assignments").get_data(as_text=True)
    assert "Ramesh Kumar" in page and "Sunita Rai" in page and "Anil Sharma" not in page    # current only
    assert "остават 20 дни" in page and "warn-row" in page                                   # ends within 30 days
    assert "Anil Sharma" in staff.get("/leasing/assignments?status=finished").get_data(as_text=True)
    cal = staff.get(f"/leasing/assignments?view=calendar&by=worker&m={ym(TODAY)}").get_data(as_text=True)
    assert "Ramesh Kumar" in cal and "■" in cal
    by_emp = staff.get(f"/leasing/assignments?view=calendar&by=employer&m={ym(TODAY)}").get_data(as_text=True)
    assert "Хотел Алфа ЕООД" in by_emp


def test_termination_needs_a_reason_and_makes_the_status_terminated(lapp, staff):
    ns = seed(lapp)
    aid = assign(lapp, ns.ramesh, ns.a, TODAY - timedelta(days=30), TODAY + timedelta(days=30), ns.eor)
    on = (TODAY - timedelta(days=1)).strftime("%d.%m.%Y")
    r = staff.post(f"/leasing/assignments/{aid}", data={"action": "terminate", "terminated_on": on, "terminated_reason": ""})
    assert "Причина: задължително" in r.get_data(as_text=True)
    assert staff.post(f"/leasing/assignments/{aid}", data={"action": "terminate", "terminated_on": on,
                                                           "terminated_reason": "напусна"}).status_code == 302
    conn = db(lapp)
    a = lease_ops.assignment(conn, aid, TODAY)
    assert a["status_label"] == "Прекратено" and a["eff_end"] == TODAY - timedelta(days=1)
    assert conn.execute("SELECT count(*) FROM audit_log WHERE entity='a3_assignment' AND new_value LIKE '%напусна%'"
                        ).fetchone()[0] == 1
    conn.close()


# ---------------------------------------------------------------------------------------- overlaps and extension

def test_overlap_is_refused_on_extension_and_on_the_assignment_form_where_leasing_is_on(lapp, staff):
    ns = seed(lapp)
    first = assign(lapp, ns.ramesh, ns.a, TODAY, TODAY + timedelta(days=30), ns.eor)
    assign(lapp, ns.ramesh, ns.b, TODAY + timedelta(days=40), TODAY + timedelta(days=90), ns.eor)
    r = staff.post(f"/leasing/assignments/{first}", data={"action": "extend",
                                                          "new_end": (TODAY + timedelta(days=50)).strftime("%d.%m.%Y")})
    assert "не може да се застъпват" in r.get_data(as_text=True)
    ok = staff.post(f"/leasing/assignments/{first}", data={"action": "extend",
                                                           "new_end": (TODAY + timedelta(days=39)).strftime("%d.%m.%Y")})
    assert ok.status_code == 302
    # the A2 form in the worker profile: where leasing is on, an overlapping save is refused (spec 5.1)
    form = {"employer_id": str(ns.eor), "client_employer_id": str(ns.b), "position_title": "Готвач",
            "start_date": (TODAY + timedelta(days=10)).strftime("%d.%m.%Y"), "end_date": ""}
    r = staff.post(f"/workers/{ns.ramesh}/assignments/new", data=form)
    assert r.status_code == 200 and "не може да се застъпват" in r.get_data(as_text=True)
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a2_assignment WHERE candidate_id=?", (ns.ramesh,)).fetchone()[0] == 2
    conn.close()
    form["start_date"] = (TODAY + timedelta(days=100)).strftime("%d.%m.%Y")
    assert staff.post(f"/workers/{ns.ramesh}/assignments/new", data=form).status_code == 302


def test_employer_asks_for_an_extension_staff_approve_or_refuse(lapp, staff):
    ns = seed(lapp)
    aid = assign(lapp, ns.ramesh, ns.a, TODAY - timedelta(days=10), TODAY + timedelta(days=20), ns.eor)
    p = portal(lapp, ns.ta)
    page = p.get("/naem/pri-nas").get_data(as_text=True)
    assert "Ramesh Kumar" in page and "Хотел, корпус А" in page and "08:00–16:00" in page and "остават 20 дни" in page
    assert ">1</strong><span>приключващи до 30 дни" in page
    new_end = TODAY + timedelta(days=80)
    p.post(f"/naem/naznachenie/{aid}/udalzhi", data={"csrf": p.csrf, "new_end": new_end.isoformat(), "note": "сезон"})
    assert "чака потвърждение" in p.get("/naem/pri-nas").get_data(as_text=True)
    home = staff.get("/leasing").get_data(as_text=True)
    assert "Хотел Алфа ЕООД" in home and new_end.strftime("%d.%m.%Y") in home
    conn = db(lapp)
    xid = conn.execute("SELECT id FROM a3_extension").fetchone()[0]
    assert "задължително" in staff.post(f"/leasing/extensions/{xid}/refuse", data={"note": ""},
                                         follow_redirects=True).get_data(as_text=True)
    staff.post(f"/leasing/extensions/{xid}/approve", data={"note": ""})
    assert conn.execute("SELECT end_date FROM a2_assignment WHERE id=?", (aid,)).fetchone()[0] == new_end.isoformat()
    assert conn.execute("SELECT status FROM a3_extension").fetchone()[0] == "approved"
    assert conn.execute("SELECT count(*) FROM audit_log WHERE field LIKE 'крайна дата%'").fetchone()[0] == 1
    conn.close()


# ---------------------------------------------------------------------------------------- scoping (D5 security)

def test_another_employers_assignment_hours_and_rating_are_404(lapp, staff):
    ns = seed(lapp)
    mine = assign(lapp, ns.ramesh, ns.a, TODAY - timedelta(days=60), TODAY - timedelta(days=1), ns.eor)
    theirs = assign(lapp, ns.anil, ns.b, TODAY - timedelta(days=60), TODAY - timedelta(days=1), ns.eor)
    p = portal(lapp, ns.ta)
    assert p.get(f"/naem/chasove/{mine}").status_code == 200
    assert p.get(f"/naem/chasove/{theirs}").status_code == 404
    assert p.post(f"/naem/chasove/{theirs}", data={"csrf": p.csrf}).status_code == 404
    assert p.post(f"/naem/naznachenie/{theirs}/udalzhi", data={"csrf": p.csrf, "new_end": "2099-01-01"}).status_code == 404
    assert p.post(f"/naem/naznachenie/{theirs}/otsenka", data={"csrf": p.csrf, "stars": "1"}).status_code == 404
    assert "Anil Sharma" not in p.get("/naem/pri-nas").get_data(as_text=True)
    assert "Anil Sharma" not in p.get(f"/naem/chasove?m={ym(TODAY)}").get_data(as_text=True)
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_rating").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM a3_extension").fetchone()[0] == 0
    conn.close()


def test_stage2_portal_pages_never_show_a_forbidden_field(lapp, staff):
    ns = seed(lapp)
    aid = assign(lapp, ns.ramesh, ns.a, TODAY - timedelta(days=60), TODAY + timedelta(days=5), ns.eor, pay="3.21")
    p = portal(lapp, ns.ta)
    for url in ("/naem/pri-nas", f"/naem/chasove?m={ym(TODAY)}", f"/naem/chasove/{aid}"):
        html = p.get(url).get_data(as_text=True)
        assert "Ramesh Kumar" in html, url
        for name, value in SECRETS.items():
            assert value not in html, f"{url} shows {name}"
        assert "3.21" not in html, url                       # the worker's pay rate, in either spelling


# ---------------------------------------------------------------------------------------- hours

def grid_form(p, day, **hours):
    data = {"csrf": getattr(p, "csrf", ""), "m": ym(day)}
    for k, v in hours.items():
        data[f"h-{day.isoformat()}-{k}"] = v
    return data


def test_hours_by_staff_and_employer_lock_on_confirmation_and_change_only_with_a_reason(lapp, staff):
    ns = seed(lapp)
    first, last = last_month()
    aid = assign(lapp, ns.ramesh, ns.a, first, last + timedelta(days=60), ns.eor)
    day1, day2 = first, first + timedelta(days=1)
    assert staff.post(f"/leasing/hours/{aid}", data=grid_form(staff, day1, regular="8", overtime="1,5")).status_code == 302
    p = portal(lapp, ns.ta)
    assert p.post(f"/naem/chasove/{aid}", data=grid_form(p, day2, regular="7,5")).status_code == 302
    page = p.get(f"/naem/chasove?m={ym(first)}").get_data(as_text=True)
    assert ">15,5<" in page and ">1,5<" in page and ">17<" in page            # regular, overtime, total
    deadline = (last + timedelta(days=5)).strftime("%d.%m.%Y")
    assert f"Чака вашето потвърждение до {deadline}" in page
    assert "смятат за приети" not in page                                   # the setting is off by default
    # the employer confirms the month: its days lock
    p.post("/naem/chasove/potvardi", data={"csrf": p.csrf, "kind": "month", "start": first.isoformat()})
    r = p.post(f"/naem/chasove/{aid}", data=grid_form(p, day2, regular="6"))
    assert "потвърдени и заключени" in r.get_data(as_text=True)
    r = staff.post(f"/leasing/hours/{aid}", data=grid_form(staff, day2, regular="6"))
    assert "само с причина" in r.get_data(as_text=True)
    r = staff.post(f"/leasing/hours/{aid}", data={**grid_form(staff, day2, regular="6"), "reason": "грешка в отчета"})
    assert r.status_code == 302
    conn = db(lapp)
    assert conn.execute("SELECT hours FROM a3_hours WHERE day=? AND hour_type='regular'", (day2.isoformat(),)).fetchone()[0] == "6"
    line = conn.execute("SELECT * FROM audit_log WHERE entity='a3_hours' ORDER BY id DESC").fetchone()
    assert line["old_value"] == "Редовни 7,5" and line["new_value"] == "Редовни 6 — причина: грешка в отчета"
    sources = {r[0] for r in conn.execute("SELECT source FROM a3_hours")}
    assert sources == {"admin"}                                             # the staff change replaced the employer's
    assert lease_ops.month_accepted(conn, ns.a, ym(first), TODAY)
    conn.close()


def test_hours_are_checked_before_anything_is_written(lapp, staff):
    ns = seed(lapp)
    first, _last = last_month()
    aid = assign(lapp, ns.ramesh, ns.a, first + timedelta(days=2), first + timedelta(days=20), ns.eor)
    for form, error in [(grid_form(staff, first + timedelta(days=3), regular="20", overtime="5"), "над 24 часа"),
                        (grid_form(staff, first + timedelta(days=3), regular="-1"), "между 0 и 24"),
                        (grid_form(staff, first + timedelta(days=3), regular="осем"), "не е число"),
                        (grid_form(staff, first + timedelta(days=3), regular="7,1"), "четвърт час"),
                        (grid_form(staff, first, regular="8"), "извън назначението")]:
        r = staff.post(f"/leasing/hours/{aid}", data=form)
        assert error in r.get_data(as_text=True), error
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_hours").fetchone()[0] == 0
    conn.close()


def test_week_confirmation_dispute_and_reopen(lapp, staff):
    ns = seed(lapp)
    first, last = last_month()
    aid = assign(lapp, ns.ramesh, ns.a, first, last + timedelta(days=60), ns.eor)
    p = portal(lapp, ns.ta)
    monday = first - timedelta(days=first.weekday())
    p.post("/naem/chasove/potvardi", data={"csrf": p.csrf, "kind": "week", "start": monday.isoformat()})
    conn = db(lapp)
    assert conn.execute("SELECT status FROM a3_hours_period WHERE kind='week'").fetchone()[0] == "confirmed"
    assert "потвърдени и заключени" in p.post(f"/naem/chasove/{aid}", data=grid_form(p, first, regular="8")).get_data(as_text=True)
    # a week that has not ended cannot be confirmed
    this_monday = TODAY - timedelta(days=TODAY.weekday())
    p.post("/naem/chasove/potvardi", data={"csrf": p.csrf, "kind": "week", "start": this_monday.isoformat()})
    assert conn.execute("SELECT count(*) FROM a3_hours_period WHERE status='confirmed'").fetchone()[0] == 1
    # dispute the month; staff see it and reopen
    p.post("/naem/chasove/nesaotvetstvie", data={"csrf": p.csrf, "kind": "month", "start": first.isoformat(),
                                                 "note": "Ramesh 3-ти: 6 часа, не 8"})
    assert "Ramesh 3-ти: 6 часа, не 8" in staff.get("/leasing").get_data(as_text=True)
    pid = conn.execute("SELECT id FROM a3_hours_period WHERE kind='week'").fetchone()[0]
    staff.post(f"/leasing/hours/periods/{pid}/reopen", data={"reason": ""})
    assert conn.execute("SELECT status FROM a3_hours_period WHERE id=?", (pid,)).fetchone()[0] == "confirmed"
    staff.post(f"/leasing/hours/periods/{pid}/reopen", data={"reason": "грешно потвърдено"})
    assert conn.execute("SELECT status FROM a3_hours_period WHERE id=?", (pid,)).fetchone()[0] == "open"
    assert p.post(f"/naem/chasove/{aid}", data=grid_form(p, first, regular="8")).status_code == 302
    conn.close()


def test_unconfirmed_hours_count_as_accepted_only_when_the_setting_is_on(lapp, staff):
    ns = seed(lapp)
    first, last = last_month()
    assign(lapp, ns.ramesh, ns.a, first, last, ns.eor)
    conn = db(lapp)
    after = last + timedelta(days=6)
    assert not lease_ops.month_accepted(conn, ns.a, ym(first), after)
    conn.execute("INSERT OR REPLACE INTO a3_setting (key, value) VALUES ('unconfirmed_hours_accepted', 'on')")
    conn.commit()
    assert lease_ops.month_accepted(conn, ns.a, ym(first), after)
    assert not lease_ops.month_accepted(conn, ns.a, ym(first), last + timedelta(days=5))     # not before the deadline
    p = portal(lapp, ns.ta)
    assert "смятат за приети" in p.get(f"/naem/chasove?m={ym(first)}").get_data(as_text=True)
    conn.close()


def test_excel_template_round_trip_and_an_import_with_an_error_writes_nothing(lapp, staff):
    ns = seed(lapp)
    first, last = last_month()
    aid = assign(lapp, ns.ramesh, ns.a, first, last, ns.eor)
    other = assign(lapp, ns.anil, ns.b, first, last, ns.eor)
    r = staff.get(f"/leasing/hours/template?client={ns.a}&m={ym(first)}")
    assert r.status_code == 200 and r.mimetype.endswith("spreadsheetml.sheet")
    wb = load_workbook(io.BytesIO(r.data))
    ws = wb.active
    head = [c.value for c in ws[3]]
    assert head[:4] == ["№ назначение", "Работник", "Длъжност", "Дата"] and "Редовни" in head
    rows = list(ws.iter_rows(min_row=4))
    assert len(rows) == (last - first).days + 1 and all(row[0].value == aid for row in rows)   # only this employer
    rows[0][4].value = 8
    rows[1][4].value = "7,5"
    rows[1][5].value = 2

    def upload(book):
        buf = io.BytesIO()
        book.save(buf)
        return staff.post("/leasing/hours/import", data={"client": str(ns.a), "m": ym(first),
                                                         "file": (io.BytesIO(buf.getvalue()), "chasove.xlsx")},
                          content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)

    bad = load_workbook(io.BytesIO(r.data))
    bad.active.cell(row=4, column=5, value=8)
    bad.active.cell(row=5, column=1, value=other)                  # another employer's assignment
    assert "не е на този работодател" in upload(bad)
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_hours").fetchone()[0] == 0
    assert "Внесени са от Excel: 2 дни" in upload(wb)
    got = {(r[0], r[1]): r[2] for r in conn.execute("SELECT day, hour_type, hours FROM a3_hours")}
    assert got == {(first.isoformat(), "regular"): "8", ((first + timedelta(days=1)).isoformat(), "regular"): "7.5",
                   ((first + timedelta(days=1)).isoformat(), "overtime"): "2"}
    assert {r[0] for r in conn.execute("SELECT source FROM a3_hours")} == {"import"}
    conn.close()


# ---------------------------------------------------------------------------------------- ratings

def test_rating_after_the_end_shows_in_the_profile_with_hours_and_staff_can_hide_the_comment(lapp, staff):
    ns = seed(lapp)
    first, last = last_month()
    live = assign(lapp, ns.sunita, ns.a, TODAY - timedelta(days=5), TODAY + timedelta(days=5), ns.eor)
    done = assign(lapp, ns.ramesh, ns.a, first, last, ns.eor)
    staff.post(f"/leasing/hours/{done}", data=grid_form(staff, first, regular="8"))
    staff.post(f"/leasing/hours/{done}", data=grid_form(staff, first + timedelta(days=1), regular="4,5"))
    p = portal(lapp, ns.ta)
    p.post(f"/naem/naznachenie/{live}/otsenka", data={"csrf": p.csrf, "stars": "5"})
    p.post(f"/naem/naznachenie/{done}/otsenka", data={"csrf": p.csrf, "stars": "9"})
    conn = db(lapp)
    assert conn.execute("SELECT count(*) FROM a3_rating").fetchone()[0] == 0          # not before the end; 1–5 only
    p.post(f"/naem/naznachenie/{done}/otsenka", data={"csrf": p.csrf, "stars": "4", "comment": "Точен и бърз"})
    p.post(f"/naem/naznachenie/{done}/otsenka", data={"csrf": p.csrf, "stars": "1"})       # only once
    assert [r[0] for r in conn.execute("SELECT stars FROM a3_rating")] == [4]
    other = portal(lapp, ns.tb)                                                         # another employer looks
    prof = other.get(f"/naem/rabotnik/{ns.ramesh}").get_data(as_text=True)
    assert "4/5" in prof and "Точен и бърз" in prof and "12,5 отработени часа" in prof and "Хотел, Варна" in prof
    staff.post(f"/leasing/ratings/{done}/hide", data={"reason": "лични данни"})
    prof = other.get(f"/naem/rabotnik/{ns.ramesh}").get_data(as_text=True)
    assert "4/5" in prof and "Точен и бърз" not in prof
    assert "лични данни" in staff.get("/leasing/ratings").get_data(as_text=True)
    conn.close()


# ---------------------------------------------------------------------------------------- notices and daily job

def test_notices_for_endings_and_document_expiry_inside_the_window(lapp, staff):
    ns = seed(lapp)
    assign(lapp, ns.ramesh, ns.a, TODAY - timedelta(days=10), TODAY + timedelta(days=25), ns.eor)
    assign(lapp, ns.sunita, ns.a, TODAY - timedelta(days=10), TODAY + timedelta(days=200), ns.eor)
    assign(lapp, ns.anil, ns.b, TODAY - timedelta(days=10), TODAY + timedelta(days=200), ns.eor)
    conn = db(lapp)
    conn.execute("UPDATE candidate SET residence_until=? WHERE id=?", ((TODAY + timedelta(days=12)).isoformat(), ns.sunita))
    conn.execute("UPDATE candidate SET residence_until=? WHERE id=?", ((TODAY + timedelta(days=120)).isoformat(), ns.anil))
    conn.commit()
    n = lease_ops.notices(conn, TODAY)
    assert [a["name"] for a in n["ending"]] == ["Ramesh Kumar"]
    assert [x["a"]["name"] for x in n["expiring"]] == ["Sunita Rai"]
    home = staff.get("/leasing").get_data(as_text=True)
    assert "Ramesh Kumar" in home and "Sunita Rai" in home and "Anil Sharma" not in home
    conn.close()


def test_daily_job_mails_rating_invitations_and_notices_once(lapp, staff, monkeypatch):
    from docautomate import mailer
    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", FakeSMTP)
    FakeSMTP.sent, FakeSMTP.fail = [], False
    ns = seed(lapp)
    make_user(lapp, "boss", "Шеф", is_super=True)
    assign(lapp, ns.ramesh, ns.a, TODAY - timedelta(days=60), TODAY - timedelta(days=3), ns.eor)
    assign(lapp, ns.anil, ns.b, TODAY - timedelta(days=300), TODAY - timedelta(days=200), ns.eor)   # old: no invite
    assign(lapp, ns.sunita, ns.a, TODAY - timedelta(days=10), TODAY + timedelta(days=10), ns.eor)
    conn = db(lapp)
    lease_ops_now = datetime.combine(TODAY, datetime.min.time()).replace(hour=9)
    with lapp.test_request_context():
        assert lease_ops.daily(conn, lease_ops_now) == {"invited": 0, "notices": 0}   # no mailbox: nothing, no marks
        conn.execute("UPDATE app_user SET email='boss@example.com' WHERE username='boss'")
        for k, v in (("smtp_host", "smtp.example.com"), ("mail_from", "office@example.com")):
            conn.execute("INSERT INTO setting (key, value) VALUES (?,?)", (k, v))
        conn.commit()
        assert lease_ops.daily(conn, lease_ops_now) == {"invited": 1, "notices": 1}
        assert lease_ops.daily(conn, lease_ops_now) == {"invited": 0, "notices": 0}   # once a day
        assert lease_ops.daily(conn, lease_ops_now + timedelta(days=1)) == {"invited": 0, "notices": 0}  # once per item
    to = [m["To"] for m in FakeSMTP.sent]
    assert to == ["a@example.com", "boss@example.com"]
    assert "Ramesh Kumar" in FakeSMTP.sent[0].get_body(("html",)).get_content()
    assert "Sunita Rai" in FakeSMTP.sent[1].get_body(("html",)).get_content()
    conn.close()


def test_the_mail_scheduler_runs_the_leasing_job(lapp):
    from docautomate import mailer
    assert lease_ops.scheduled in mailer.JOBS


@pytest.mark.parametrize("value,expected", [("8", Decimal("8")), ("7,5", Decimal("7.5")), ("", None), ("0", Decimal("0"))])
def test_parse_hours(value, expected):
    assert lease_ops.parse_hours(value) == expected
