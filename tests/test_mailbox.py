"""The mailbox the program sends from (13.12.2026, before the client's Gmail mailbox goes in).

Three rules, each one a mechanism and not a patch for one screen:
1. The mailbox is one record from one source. When the server names it, the screen shows it read-only and a save
   never copies it into the database; a mailbox typed on the screen takes nothing from the server.
2. A password is never offered to a server other than the one it was typed for, and a mailbox that has a user
   but no password for its server sends nothing at all.
3. One address for answers, used by every mail, so replies reach people.
"""
from html.parser import HTMLParser
from pathlib import Path

import pytest

from docautomate import mailer
from docautomate.db import connect

BOX = ("smtp_host", "smtp_port", "smtp_security", "smtp_user", "smtp_password", "mail_from")
SERVER_BOX = {"SMTP_HOST": "smtp.server.example", "SMTP_USER": "box@server.example",
              "SMTP_PASSWORD": "server-secret", "MAIL_FROM": "box@server.example"}
UPSERT = "INSERT INTO setting (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value"
FIELD_NAMES = {k for k, _, _ in mailer.FIELDS} | {"reply_to"}


@pytest.fixture(autouse=True)
def _no_public_address(monkeypatch):
    monkeypatch.delenv("PORTAL_HOSTS", raising=False)      # the mail variables: conftest.py clears them for all


def _db(app):
    return connect(Path(app.config["DATABASE"]))


def _rows(app):
    conn = _db(app)
    try:
        return {r[0]: r[1] for r in conn.execute("SELECT key, value FROM setting")}
    finally:
        conn.close()


def _put(app, **rows):
    conn = _db(app)
    for k, v in rows.items():
        conn.execute(UPSERT, (k, v))
    conn.commit()
    conn.close()


def _settings(app):
    conn = _db(app)
    try:
        return mailer.settings(conn)
    finally:
        conn.close()


def _ready(app):
    conn = _db(app)
    try:
        return mailer.sender_ready(conn)
    finally:
        conn.close()


def _server_names_the_mailbox(monkeypatch, **more):
    for k, v in {**SERVER_BOX, **more}.items():
        monkeypatch.setenv("DOCAUTOMATE_" + k, v)


class Form(HTMLParser):
    """The mail form as a browser holds it: field -> value shown, the grey hint, and the fields switched off."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.values, self.disabled, self.help, self.hint = {}, set(), {}, {}
        self._select, self._option = None, None

    def _field(self, a):
        self.help[a["name"]] = a.get("data-help")
        self.hint[a["name"]] = a.get("placeholder") or ""
        if "disabled" in a:
            self.disabled.add(a["name"])

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "input" and a.get("name") in FIELD_NAMES:
            self.values[a["name"]] = a.get("value") or ""
            self._field(a)
        elif tag == "select" and a.get("name") in FIELD_NAMES:
            self._select = a["name"]
            self._field(a)
        elif tag == "option" and self._select:
            self._option = "selected" in a or self._select not in self.values

    def handle_data(self, data):
        if self._select and self._option:
            self.values[self._select] = data.strip()
            self._option = None

    def handle_endtag(self, tag):
        if tag == "select":
            self._select = None


def _page(client):
    return client.get("/settings/mail").get_data(as_text=True)


def _form(client):
    f = Form()
    f.feed(_page(client))
    return f


def _save_as_shown(client, **typed):
    """Save the page the way a browser does: every field that is switched on, as it is shown, plus what was typed."""
    f = _form(client)
    data = {k: v for k, v in f.values.items() if k not in f.disabled}
    data.update(typed)
    return client.post("/settings/mail", data=data)


class Wire:
    """Stands in for the mail servers: remembers which one was called, with what login, and the message."""
    calls = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host = host
        Wire.calls.append(("connect", host, port))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        Wire.calls.append(("starttls", self.host))

    def login(self, user, password):
        Wire.calls.append(("login", self.host, user, password))

    def send_message(self, msg):
        Wire.calls.append(("send", self.host, msg))


@pytest.fixture
def wire(monkeypatch):
    Wire.calls = []
    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", Wire)
    monkeypatch.setattr(mailer.smtplib, "SMTP", Wire)
    return Wire


def _send_one(app):
    """One mail through the mailbox, the way the reports and leasing send (mailer.deliver)."""
    Wire.calls = []
    conn = _db(app)
    try:
        return mailer.deliver(conn, ["a@example.com"], "тема", "<p>текст</p>", "test", "p")
    finally:
        conn.close()


def _logins():
    return [(c[1], c[3]) for c in Wire.calls if c[0] == "login"]


def _sent():
    return [c[2] for c in Wire.calls if c[0] == "send"]


def _office_box(client, host="smtp.office.example", password="office-secret"):
    client.post("/settings/mail", data={"smtp_host": host, "smtp_user": "office@example.com",
                                        "smtp_password": password, "mail_from": "office@example.com"})


# ---------------------------------------------------------------- 1. one mailbox, one source
def test_a_mailbox_named_by_the_server_is_used_whole_whatever_the_database_holds(app, monkeypatch):
    _server_names_the_mailbox(monkeypatch)
    _put(app, smtp_host="smtp.other.example", smtp_port="2525", smtp_security="starttls",
         smtp_user="someone@other.example", smtp_password="typed-secret", mail_from="someone@other.example")
    s = _settings(app)
    assert {k: s.get(k) for k in BOX} == {
        "smtp_host": "smtp.server.example", "smtp_port": "465", "smtp_security": "ssl",
        "smtp_user": "box@server.example", "smtp_password": "server-secret", "mail_from": "box@server.example"}


def test_a_mailbox_typed_on_the_screen_takes_nothing_from_the_server(app, monkeypatch):
    """The server names no mail server, so the office's own mailbox is the record. A user, password or sender left
    in the server's settings must not complete it: that is how a password reaches a server it was not meant for."""
    for k, v in {"SMTP_USER": "box@server.example", "SMTP_PASSWORD": "server-secret",
                 "MAIL_FROM": "box@server.example", "SMTP_PORT": "2525"}.items():
        monkeypatch.setenv("DOCAUTOMATE_" + k, v)
    _put(app, smtp_host="smtp.office.example")
    s = _settings(app)
    assert {k: s.get(k) for k in BOX} == {
        "smtp_host": "smtp.office.example", "smtp_port": "465", "smtp_security": "ssl",
        "smtp_user": None, "smtp_password": None, "mail_from": None}
    assert not _ready(app)


def test_the_office_mailbox_is_back_whole_when_the_server_stops_naming_one(client, app, monkeypatch):
    _office_box(client)
    _server_names_the_mailbox(monkeypatch)
    assert _settings(app)["smtp_password"] == "server-secret"
    for name in SERVER_BOX:
        monkeypatch.delenv("DOCAUTOMATE_" + name)
    s = _settings(app)
    assert (s["smtp_host"], s["smtp_user"], s["smtp_password"], s["mail_from"]) == \
        ("smtp.office.example", "office@example.com", "office-secret", "office@example.com")


def test_the_server_mailbox_is_shown_read_only_and_the_other_fields_stay_open(client, monkeypatch):
    assert _form(client).disabled == set()                       # a mailbox from the screen: everything is open
    _server_names_the_mailbox(monkeypatch)
    f = _form(client)
    assert f.disabled == set(BOX)
    assert f.values["smtp_host"] == "smtp.server.example" and f.values["smtp_password"] == ""
    assert f.hint["smtp_password"] == "зададена на сървъра"
    assert all(f.help[k] == "m:" + k for k in f.values)           # switched off or not, each field keeps its help
    assert "server-secret" not in _page(client)


def test_a_server_mailbox_with_a_part_missing_is_reported_as_the_servers_to_fix(client, monkeypatch):
    monkeypatch.setenv("DOCAUTOMATE_SMTP_HOST", "smtp.server.example")          # no sender, no user
    html = _page(client)
    assert "пощата на сървъра е непълна" in html and "попълнете сървъра за поща" not in html


def test_saving_the_page_never_copies_the_server_mailbox_into_the_database(client, app, monkeypatch):
    _server_names_the_mailbox(monkeypatch)
    _save_as_shown(client, mail_extra="boss@example.com")
    assert _rows(app) == {"mail_extra": "boss@example.com"}


def test_a_request_cannot_replace_a_part_of_the_server_mailbox(client, app, monkeypatch):
    """What the browser is not shown, a forged or an old form can still send."""
    _server_names_the_mailbox(monkeypatch)
    client.post("/settings/mail", data={"smtp_host": "smtp.attacker.example", "smtp_port": "2525",
                                        "smtp_security": "starttls", "smtp_user": "x@attacker.example",
                                        "smtp_password": "x", "mail_from": "x@attacker.example",
                                        "smtp_password_host": "smtp.attacker.example"})
    assert _rows(app) == {}
    s = _settings(app)
    assert (s["smtp_host"], s["smtp_password"], s["mail_from"]) == \
        ("smtp.server.example", "server-secret", "box@server.example")


def test_the_server_can_ask_for_starttls_in_any_letter_case(app, monkeypatch, wire):
    _server_names_the_mailbox(monkeypatch, SMTP_PORT="587", SMTP_SECURITY="STARTTLS")
    ok, err = _send_one(app)
    assert ok, err
    assert [c[0] for c in wire.calls] == ["connect", "starttls", "login", "send"] and wire.calls[0][2] == 587


def test_saving_the_page_as_shown_stores_nothing_the_office_did_not_type(client, app, monkeypatch):
    """Found on 13.12.2026: the page showed the server's and the built-in values in its fields, so any „Запиши“
    wrote them into the database, where they then won over the server for good (the address for the links first)."""
    monkeypatch.setenv("PORTAL_HOSTS", "staff.example.bg")
    monkeypatch.setenv("DOCAUTOMATE_MAIL_TO", "office@example.com")
    monkeypatch.setenv("DOCAUTOMATE_MAIL_HOUR", "7")
    f = _form(client)
    assert (f.values["base_url"], f.values["mail_extra"], f.values["send_hour"], f.values["smtp_port"]) == \
        ("https://staff.example.bg", "office@example.com", "7", "465")      # the page does show them
    _save_as_shown(client)
    assert _rows(app) == {}
    monkeypatch.setenv("PORTAL_HOSTS", "new.example.bg")
    assert _settings(app)["base_url"] == "https://new.example.bg"             # still follows the server


def test_what_the_office_types_is_stored_and_an_emptied_field_goes_back_to_the_server_value(client, app, monkeypatch):
    monkeypatch.setenv("DOCAUTOMATE_MAIL_HOUR", "7")
    _save_as_shown(client, send_hour="9", base_url="https://own.example.bg")
    assert _rows(app) == {"send_hour": "9", "base_url": "https://own.example.bg"}
    _save_as_shown(client, send_hour="")
    assert _rows(app) == {"base_url": "https://own.example.bg"}
    assert _settings(app)["send_hour"] == "7"


def test_an_emptied_mailbox_field_is_gone_not_kept_as_an_empty_row(client, app):
    _office_box(client)
    assert _ready(app)
    _save_as_shown(client, mail_from="")
    assert "mail_from" not in _rows(app) and not _ready(app)


# ---------------------------------------------------------------- 2. a password belongs to its server
def test_the_stored_password_is_never_offered_to_another_server_and_no_mail_goes_there(client, app, wire):
    """The password field left empty used to mean „keep it“, also when the server changed in the same save: the
    password, the user name and the mail itself then went to the new server. A forged request is enough for that."""
    _office_box(client)
    client.post("/settings/mail", data={"smtp_host": "smtp.attacker.example",
                                        "smtp_password_host": "smtp.attacker.example"})
    ok, err = _send_one(app)
    assert not ok and "парола" in err
    assert wire.calls == []                                       # not even a connection: no user name, no mail
    assert not _ready(app)
    client.post("/settings/mail", data={"smtp_host": " SMTP.office.example. "})    # its own server, typed loosely
    ok, err = _send_one(app)
    assert ok, err
    assert _logins() == [("smtp.office.example", "office-secret")]


def test_a_password_typed_with_a_new_server_belongs_to_that_server(client, app, wire):
    _office_box(client)
    client.post("/settings/mail", data={"smtp_host": "smtp.new.example", "smtp_password": "new-secret"})
    _send_one(app)
    assert _logins() == [("smtp.new.example", "new-secret")]
    client.post("/settings/mail", data={"smtp_host": "smtp.office.example"})       # back, without a password
    ok, _ = _send_one(app)
    assert not ok and wire.calls == []


def test_a_mailbox_with_a_user_and_no_password_sends_nothing_and_is_not_ready(client, app, wire):
    client.post("/settings/mail", data={"smtp_host": "smtp.office.example", "smtp_user": "office@example.com",
                                        "mail_from": "office@example.com", "mail_extra": "boss@example.com"})
    conn = _db(app)
    assert not mailer.sender_ready(conn) and not mailer.configured(conn)
    with app.app_context():
        ok, err = mailer.send(conn, "delays", "2026-12-13")       # the scheduled reports' way in
    conn.close()
    assert not ok and "парола" in err and wire.calls == []
    assert "Готово за изпращане" not in _page(client)


def test_a_password_typed_with_no_server_is_not_kept(client, app, wire):
    client.post("/settings/mail", data={"smtp_user": "office@example.com", "smtp_password": "office-secret",
                                        "mail_from": "office@example.com"})
    assert set(_rows(app)) == {"smtp_user", "mail_from"}
    client.post("/settings/mail", data={"smtp_host": "smtp.attacker.example"})
    assert _form(client).hint["smtp_password"] == ""               # nothing stored, so nothing is promised
    ok, _ = _send_one(app)
    assert not ok and wire.calls == []


def test_the_screen_names_both_servers_when_the_stored_password_is_for_another_one(client, app):
    _office_box(client)
    assert _form(client).hint["smtp_password"] == "записана – празно = без промяна"
    r = client.post("/settings/mail", data={"smtp_host": "smtp.new.example"}, follow_redirects=True)
    html = r.get_data(as_text=True)
    warning = [ln for ln in html.splitlines() if 'class="flash warn"' in ln and "smtp.office.example" in ln]
    assert warning and "smtp.new.example" in warning[0]            # who it was typed for, who would get it now
    assert "Настройките са записани." not in html and "Готово за изпращане" not in html
    assert _form(client).hint["smtp_password"] == "записаната парола е за друг сървър – въведете я отново"


def test_a_password_saved_before_this_rule_stays_with_the_server_saved_beside_it(app):
    _put(app, smtp_host="smtp.office.example", smtp_user="office@example.com", smtp_password="old-secret",
         mail_from="office@example.com")
    conn = _db(app)
    mailer.init(conn)                                  # what every start of the program runs
    conn.commit()
    assert mailer.settings(conn)["smtp_password"] == "old-secret"
    conn.execute(UPSERT, ("smtp_host", "smtp.attacker.example"))
    conn.commit()
    mailer.init(conn)                                  # a later start must not tie it to the new server
    conn.commit()
    assert "smtp_password" not in mailer.settings(conn)
    conn.close()


def test_a_password_saved_before_this_rule_is_tied_before_a_save_can_move_the_server(client, app):
    """A database from before the rule can arrive under a running program (a restored backup): the first save
    must not be able to change the server before the old password is tied to the one it was saved with."""
    _put(app, smtp_host="smtp.office.example", smtp_user="office@example.com", smtp_password="old-secret",
         mail_from="office@example.com")
    client.post("/settings/mail", data={"smtp_host": "smtp.attacker.example"})
    assert _rows(app)["smtp_password_host"] == "smtp.office.example"
    assert "smtp_password" not in _settings(app)


# ---------------------------------------------------------------- 3. one address for answers
def test_every_mail_names_the_address_for_answers(client, app, wire):
    _office_box(client)
    _send_one(app)
    assert _sent()[0]["Reply-To"] is None                         # none set: the mail is what it was
    client.post("/settings/mail", data={"reply_to": "people@example.com"})
    ok, err = _send_one(app)
    assert ok, err
    assert _sent()[0]["Reply-To"] == "people@example.com" and _sent()[0]["From"] == "office@example.com"


def test_the_address_for_answers_can_come_from_the_server_and_the_screen_wins(client, app, monkeypatch):
    monkeypatch.setenv("DOCAUTOMATE_MAIL_REPLY_TO", "people@server.example")
    assert _settings(app).get("reply_to") == "people@server.example"
    client.post("/settings/mail", data={"reply_to": "people@example.com"})
    assert _settings(app).get("reply_to") == "people@example.com"


@pytest.mark.parametrize("key", ["mail_from", "reply_to"])
def test_a_mail_that_cannot_be_built_is_a_logged_failure_not_a_crash(client, app, wire, key):
    """The reports and leasing send from background threads: an address the mail library refuses must end in the
    log, like the insurer mail already does, not in an error nobody sees."""
    _office_box(client)
    _put(app, **{key: "office@example.com\nBcc: x@example.com"})
    ok, err = _send_one(app)
    assert not ok and err
    assert _sent() == []
    conn = _db(app)
    assert [r[0] for r in conn.execute("SELECT ok FROM mail_log")] == [0]
    conn.close()
