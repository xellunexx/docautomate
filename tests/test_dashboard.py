"""Stage 5 of the задание: dashboard, calendar, status board, reports and e-mails."""
from datetime import date, datetime, timedelta
from pathlib import Path

from docautomate import mailer, reports
from docautomate.db import connect

from test_app import _setup_case


def _db(app):
    return connect(Path(app.config["DATABASE"]))


def _rows(**cols):
    base = {"status": "Нов", "status_changed_at": None, "created_at": "2026-01-01 08:00:00", "residence_until": None,
            "filed_date": None, "permit_date": None, "visa_interview_date": None, "visa_date": None,
            "arrival_date": None, "migration_reg_date": None, "lk_submit_date": None, "lk_pickup_date": None,
            "ref_no": 1, "name_cyr": "А"}
    return {**base, **cols}


def test_week_and_month_bounds():
    assert reports.week_bounds(date(2026, 11, 26)) == (date(2026, 11, 23), date(2026, 11, 29))
    assert reports.month_bounds(date(2026, 2, 10)) == (date(2026, 2, 1), date(2026, 2, 28))
    weeks = reports.calendar_weeks(date(2026, 11, 1), date(2026, 11, 30), [])
    assert weeks[0][0]["date"] == date(2026, 10, 26) and not weeks[0][0]["in_range"]
    assert all(len(w) == 7 for w in weeks)


def test_events_include_both_period_ends_and_filter_by_kind():
    rows = [_rows(arrival_date="2026-11-23", lk_pickup_date="2026-11-29", visa_interview_date="2026-11-30")]
    evs = reports.events(rows, date(2026, 11, 23), date(2026, 11, 29))
    assert [e["label"] for e in evs] == ["Пристигане", "Взимане на ЛК"]
    assert [e["label"] for e in reports.events(rows, date(2026, 11, 23), date(2026, 11, 29), ["arrival_date"])] \
        == ["Пристигане"]


def test_delay_report_red_first_then_days_over():
    today = date(2026, 11, 26)
    d = lambda n: (today - timedelta(days=n)).isoformat() + " 08:00:00"  # noqa: E731
    rows = [_rows(ref_no=1, status="Подаден Миграция", status_changed_at=d(45)),   # orange, 5 over
            _rows(ref_no=2, status="Подаден Миграция", status_changed_at=d(70)),   # red, 10 over
            _rows(ref_no=3, status="Готови документи", status_changed_at=d(20)),   # red, 6 over
            _rows(ref_no=4, status="Готови документи", status_changed_at=d(9)),    # orange, 2 over
            _rows(ref_no=5, status="Работещ", status_changed_at=d(400))]           # no colour
    out = reports.delayed(rows, today)
    assert [x["r"]["ref_no"] for x in out] == [2, 3, 1, 4]


def test_residence_groups_and_stage_medians():
    today = date(2026, 11, 26)
    d = lambda n: (today + timedelta(days=n)).isoformat()  # noqa: E731
    rows = [_rows(residence_until=d(n)) for n in (60, 61, 90, 91, 120, 121, -1)] + [_rows()]
    g = reports.residence(rows, today)
    assert (len(g["red"]), len(g["orange"]), len(g["yellow"]), len(g["expired"]), len(g["none"])) == (1, 2, 2, 1, 1)
    st = reports.stage_times([_rows(filed_date="2026-01-01", permit_date="2026-01-11"),
                              _rows(filed_date="2026-01-01", permit_date="2026-01-31"),
                              _rows(filed_date="2026-02-01", permit_date="2026-01-01")])  # wrong order: skipped
    assert st["permit"] == {"median": 20.0, "count": 2} and st["visa"]["count"] == 0


def test_dashboard_board_reports_render_with_data(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    monday, _ = reports.week_bounds(date.today())
    c = _db(app)
    c.execute("UPDATE candidate SET status='Подаден Миграция', status_changed_at=?, arrival_date=?,"
              " residence_until=? WHERE id=?",
              ((date.today() - timedelta(days=70)).isoformat(), monday.isoformat(),
               (date.today() + timedelta(days=30)).isoformat(), cid))
    c.commit()
    html = client.get("/").data.decode()
    assert "Управленско табло" in html and "cal-card ev-arrival_date" in html and "Testova Anna" not in html
    assert "1</b><span>забавяния" in html and "Тестова Анна" in html
    assert "cal-card" not in client.get("/?kind=lk_pickup_date").data.decode()
    assert "cal month" in client.get("/?view=month").data.decode()
    html = client.get("/board").data.decode()
    assert "board-card delay-red" in html
    html = client.get("/reports").data.decode()
    assert "Забавяне по статус" in html and "Тестова Анна" in html and "Изтичащо пребиваване" in html
    html = client.get(f"/reports?employer_report={eid}").data.decode()
    assert "ТЕСТ ЕООД" in html and "Печат / PDF" in html
    # a custom period replaces the week
    html = client.get("/?from=01.01.2020&to=02.01.2020").data.decode()
    assert "01.01.2020 – 02.01.2020" in html


def test_mail_schedule_and_send(client, app, monkeypatch):
    c = _db(app)
    assert not mailer.configured(c)
    assert mailer.due(c, datetime(2026, 11, 30, 7, 0)) == []  # before the hour
    client.post("/settings/mail", data={"smtp_host": "smtp.example.com", "smtp_port": "465", "smtp_security": "ssl",
                                        "smtp_user": "u", "smtp_password": "secret", "mail_from": "office@example.com",
                                        "mail_extra": "boss@example.com", "send_hour": "8",
                                        "base_url": "http://x"})
    s = mailer.settings(c)
    assert s["smtp_password"] == "secret"
    client.post("/settings/mail", data={"smtp_password": "", "smtp_host": "smtp.example.com"})
    assert mailer.settings(c)["smtp_password"] == "secret"  # empty keeps the stored password
    assert mailer.configured(c)
    # Monday 30.11.2026 at 08:00 → daily + weekly (November's monthly report went out on the 1st);
    # 1 December → daily + monthly, and the weekly one of 30.11 too while it is not sent (catch-up, battery D8-02)
    c.execute("INSERT INTO mail_log (kind, period, recipients, ok, error) VALUES ('residence','2026-11','x',1,'')")
    c.commit()
    assert [k for k, _ in mailer.due(c, datetime(2026, 11, 30, 8, 0))] == ["delays", "movement"]
    assert [k for k, _ in mailer.due(c, datetime(2026, 12, 1, 9, 0))] == ["delays", "movement", "residence"]

    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None, context=None):
            sent.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def login(self, user, pw):
            sent.append(("login", user))

        def send_message(self, msg):
            sent.append(("send", msg["Subject"], msg["To"]))
    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", FakeSMTP)
    with app.app_context():
        ok, err = mailer.send(c, "delays", "2026-11-30")
    assert ok and err == ""
    assert sent[0] == ("connect", "smtp.example.com", 465) and sent[-1][0] == "send"
    assert "boss@example.com" in sent[-1][2] and sent[-1][1].startswith("Забавяне по статус: 0 червени")
    # sent once per period
    assert [k for k, _ in mailer.due(c, datetime(2026, 11, 30, 10, 0))] == ["movement"]
    with app.app_context():
        for kind in ("movement", "residence"):
            assert mailer.send(c, kind, "p")[0]


def test_failed_send_is_logged_not_raised(client, app, monkeypatch):
    c = _db(app)
    mailer.save_settings(c, {"smtp_host": "h", "mail_from": "a@b.c", "mail_extra": "x@y.z"})

    def boom(*a, **k):
        raise OSError("няма връзка")
    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", boom)
    with app.app_context():
        ok, err = mailer.send(c, "delays", "2026-11-30")
    assert not ok and "няма връзка" in err
    assert c.execute("SELECT ok FROM mail_log").fetchone()[0] == 0
    assert [k for k, _ in mailer.due(c, datetime(2026, 11, 30, 9, 0))][0] == "delays"  # retried later


def test_mail_settings_can_come_from_env_and_the_screen_wins(client, app, monkeypatch):
    c = _db(app)
    for k, v in {"SMTP_HOST": "smtp.example.com", "SMTP_USER": "office@example.com", "SMTP_PASSWORD": "pw",
                 "MAIL_FROM": "office@example.com", "MAIL_TO": "office@example.com"}.items():
        monkeypatch.setenv("DOCAUTOMATE_" + k, v)
    s = mailer.settings(c)
    assert (s["smtp_host"], s["mail_from"], s["smtp_password"], s["smtp_port"]) == \
        ("smtp.example.com", "office@example.com", "pw", "465")
    assert mailer.recipients(c) == ["office@example.com"] and mailer.configured(c)
    html = client.get("/settings/mail").data.decode()
    assert "office@example.com" in html and 'value="pw"' not in html  # the password is never shown
    mailer.save_settings(c, {"mail_from": "other@example.com", "smtp_host": ""})
    s = mailer.settings(c)
    assert s["mail_from"] == "other@example.com" and s["smtp_host"] == "smtp.example.com"  # empty on screen = .env


def test_filter_button_keeps_the_period_navigation_and_the_view(client):
    """Bug found in the UI-text audit: the От/До fields are always filled, so „Покажи“ made every period
    'custom' and the ‹ днес › arrows disappeared; the links днес/Седмица/Месец dropped the filters."""
    from datetime import date
    from docautomate import reports
    s, e = reports.month_bounds(date.today())
    html = client.get(f"/?view=month&from={s:%d.%m.%Y}&to={e:%d.%m.%Y}&visa=3+години").data.decode()
    assert 'data-help="cal-prev"' in html                     # still the month view with arrows
    assert 'name="view" value="month"' in html                 # the filter form keeps the view
    for label in ("днес", "Седмица", "Месец"):                 # navigation keeps the visa filter
        link = [ln for ln in html.splitlines() if f">{label}</a>" in ln][0]
        assert "visa=3" in link, label
    # a really different period is still a custom one
    html = client.get("/?from=01.01.2026&to=15.01.2026").data.decode()
    assert 'data-help="cal-prev"' not in html


def test_mail_links_default_to_the_public_address(app, monkeypatch):
    """Found in the UI-text audit: without a saved address the e-mail links pointed at 127.0.0.1, which a
    colleague's computer cannot open. On the server the public address (PORTAL_HOSTS) is the default."""
    from pathlib import Path
    from docautomate import mailer
    from docautomate.db import connect
    monkeypatch.setenv("PORTAL_HOSTS", "staff.example.bg, other.example.bg")
    conn = connect(Path(app.config["DATABASE"]))
    assert mailer.settings(conn)["base_url"] == "https://staff.example.bg"
    conn.execute("INSERT OR REPLACE INTO setting (key, value) VALUES ('base_url', 'https://own.example.bg')")
    assert mailer.settings(conn)["base_url"] == "https://own.example.bg"      # the screen still wins
    monkeypatch.delenv("PORTAL_HOSTS")
    conn.execute("DELETE FROM setting WHERE key='base_url'")
    assert mailer.settings(conn)["base_url"] == "http://127.0.0.1:5000"       # office PC: as before


def test_permit_card_shows_the_permits_received_in_the_period():
    """Client, 03.12.2026: the period was this week (30.11–06.12) but the card listed permits from October – it
    showed everyone still in status „Получено разрешение“. The card is the permits received inside От–До."""
    today = date(2026, 11, 26)
    rows = [_rows(ref_no=1, status="Получено разрешение", permit_date="2026-11-24"),   # in the period, waiting
            _rows(ref_no=2, status="Получено разрешение", permit_date="2026-09-01"),   # long ago: not this period
            _rows(ref_no=3, status="Получено разрешение"),                             # no date: in no period
            _rows(ref_no=4, status="Интервю за виза", permit_date="2026-11-23"),       # in the period, moved on
            _rows(ref_no=5, status="Получено разрешение", permit_date="2026-11-30")]   # after the period
    out = reports.permits(rows, date(2026, 11, 23), date(2026, 11, 29), today)
    assert [x["r"]["ref_no"] for x in out["rows"]] == [4, 1], "only the period; the earliest permit first"
    assert [x["days"] for x in out["rows"]] == [3, 2]


def test_dashboard_permit_card_and_visa_type_in_reports_and_mails(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    c = _db(app)
    monday, _ = reports.week_bounds(date.today())
    # permit 70 days ago (delayed), arrival this week (an event), residence ending in 30 days: every table shows
    c.execute("UPDATE candidate SET status='Получено разрешение', permit_date=?, visa_type='3 години',"
              " arrival_date=?, residence_until=? WHERE id=?",
              ((date.today() - timedelta(days=70)).isoformat(), monday.isoformat(),
               (date.today() + timedelta(days=30)).isoformat(), cid))
    c.commit()
    def permit_card(page):
        card = page[page.index('data-help="kpi-permits"'):]
        return card[:card.index("</details>")]
    html = client.get("/").data.decode()
    # the default period is this week: a permit from 70 days ago is not in the card (client, 03.12.2026);
    # it is still a delay, so the „забавяния“ card keeps it
    assert "0</b><span>получено разрешение" in html
    assert "70" not in permit_card(html) and "Няма получени разрешения в този период." in permit_card(html)
    html = client.get("/reports").data.decode()
    assert html.count("<th>Тип виза</th>") == 3 and "<td>3 години</td>" in html   # delays, week, residence
    html = client.get(f"/reports?employer_report={eid}").data.decode()
    assert html.count("<th>Тип виза</th>") == 4
    with app.app_context():
        for kind in ("delays", "movement", "residence"):
            assert "<th>Тип виза</th>" in mailer.build(c, kind)[1], kind
    # a permit received this week counts even after the worker moved on; the status column says where they are
    c.execute("UPDATE candidate SET status='Интервю за виза', permit_date=? WHERE id=?", (monday.isoformat(), cid))
    c.commit()
    html = client.get("/").data.decode()
    assert "1</b><span>получено разрешение" in html and "получени в периода" in html
    card = permit_card(html)
    assert "<th>Статус</th>" in card and "<td>Интервю за виза</td>" in card
    assert f'<td class="num">{(date.today() - monday).days}</td>' in card


def test_calendar_includes_filed_date_event_and_filter(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    monday, sunday = reports.week_bounds(date.today())
    rows = [_rows(filed_date=monday.isoformat(), arrival_date=sunday.isoformat())]
    evs = reports.events(rows, monday, sunday)
    assert [e["field"] for e in evs] == ["filed_date", "arrival_date"]
    assert [e["label"] for e in reports.events(rows, monday, sunday, ["filed_date"])] == ["Дата на входиране"]

    c = _db(app)
    c.execute("UPDATE candidate SET filed_date=? WHERE id=?", (monday.isoformat(), cid))
    c.commit()
    html = client.get("/").get_data(as_text=True)
    assert 'value="filed_date"' in html and "Дата на входиране" in html
    assert "cal-card ev-filed_date" in html
    filtered = client.get("/?kind=filed_date").get_data(as_text=True)
    assert "cal-card ev-filed_date" in filtered
    assert "cal-card ev-filed_date" not in client.get("/?kind=arrival_date").get_data(as_text=True)


def test_mail_settings_are_for_the_super_user_only(client, app):
    """The help text says only the super user sets up the e-mail reports (battery D9-04): a plain user gets 403
    on the page and on a save, and the saved settings stay as they were."""
    from conftest import make_user
    client.post("/settings/mail", data={"smtp_host": "smtp.example.test", "smtp_port": "465"})
    before = mailer.settings(_db(app))
    assert before["smtp_host"] == "smtp.example.test"
    make_user(app, "plain", "Обикновен")
    plain = app.test_client()
    assert plain.post("/login", data={"username": "plain", "password": "parola-123"}).status_code == 302
    assert plain.get("/settings/mail").status_code == 403
    assert plain.post("/settings/mail", data={"smtp_host": "evil.example.test", "smtp_port": "25"}).status_code == 403
    assert mailer.settings(_db(app)) == before
