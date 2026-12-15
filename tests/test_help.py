"""Помощ: the help must cover every control, say only things that exist, and stay in Bulgarian.

These tests are what keeps descriptors from drifting: a new button without a hover text or a help entry,
a help entry for a button that was removed, or English words in the interface fail here."""
import html
import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from docautomate import forms, help as H, profiles

from test_app import _setup_case

ROOT = Path(__file__).resolve().parent.parent
TPL = ROOT / "docautomate" / "templates"
# templates that are not pages of their own: layout pieces, e-mail bodies, error and chooser pages
NOT_PAGES = {"base.html", "_macros.html", "_rowlink.html", "_dash_filters.html", "mail_delays.html",
             "mail_movement.html", "mail_residence.html", "error.html", "forbidden.html", "portal.html",
             "portal_down.html", "refused.html", "lease_intake.html", "lease_mail_intake.html", "comm_mail.html"}
LAYOUT_KEYS = {c["key"] for c in H.LAYOUT}
NEEDS_TITLE = {"button", "select", "summary"}


def _form_fields():
    return {f.name for lst in (forms.CANDIDATE, forms.EMPLOYER, forms.POSITION, forms.CASE, forms.COUNTRY,
                               profiles.HISTORY_FIELDS, profiles.ASSIGNMENT_FIELDS) for f in lst}


def _sched_fields():
    from docautomate import schedule as sched
    return dict(sched.TEXT_FIELDS + sched.DATE_FIELDS)


def _mail_fields():
    from docautomate import mailer
    return {k for k, _, _ in mailer.FIELDS}


# data-help keys written by a loop: prefix -> the field list they come from
LOOP_KEYS = {"f": _form_fields, "s": _sched_fields, "a": lambda: {k for k, _, _ in forms.AGENCY}, "m": _mail_fields}
INPUT_TYPES_WITH_TITLE = {"checkbox", "file", "search", "radio"}


class Controls(HTMLParser):
    """Interactive controls of a rendered page: tag, attributes, visible text."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items, self._open = [], []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "input" and a.get("type") != "hidden":
            self.items.append({"tag": tag, "a": a, "text": ""})
        elif tag in ("button", "select", "textarea", "summary") or (tag == "a" and "btn" in (a.get("class") or "")):
            item = {"tag": tag, "a": a, "text": ""}
            self.items.append(item)
            self._open.append(item)

    def handle_endtag(self, tag):
        if self._open and self._open[-1]["tag"] == tag:
            self._open.pop()

    def handle_data(self, data):
        for it in self._open:
            it["text"] += data


def _in_help_json(html):
    m = re.search(r'<script id="help-data" type="application/json">(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


@pytest.fixture
def pages(client, app):
    eid, pid, cid, case_id = _setup_case(client, app)
    client.post(f"/cases/{case_id}/generate")          # so the lists of generated documents render too
    client.post(f"/workers/{cid}/history/new", data={"employer_name": "Тест Непал", "position_title": "готвач",
                                                     "start_date": "01.01.2020", "end_date": "31.12.2022"})
    client.post(f"/workers/{cid}/assignments/new", data={"employer_id": str(eid), "client_employer_id": str(eid),
                                                         "position_id": str(pid), "start_date": "01.01.2026"})
    urls = [("home", "/"), ("employers", "/employers"), ("employer", f"/employers/{eid}"),
            ("employer", "/employers/new"), ("position", f"/positions/{pid}"),
            ("position", f"/employers/{eid}/positions/new"), ("candidates", "/candidates"),
            ("candidate", f"/candidates/{cid}"), ("candidate", "/candidates/new"), ("schedule", "/schedule"),
            ("worker_profile", f"/workers/{cid}/profile"),
            ("employment_history_edit", f"/workers/{cid}/history/new"),
            ("employment_history_edit", f"/workers/{cid}/history/1/edit"),
            ("assignment_edit", f"/workers/{cid}/assignments/new"), ("assignment_edit", "/assignments/1/edit"),
            ("assignment_board", "/assignments"),
            ("schedule", f"/schedule/{cid}/card"), ("board", "/board"), ("reports", "/reports"),
            ("comm_index", "/communications"), ("comm_templates", "/communications/templates"),
            ("comm_history", "/communications/history"), ("insurance", "/insurance"),
            ("cases", "/cases"), ("case_edit", f"/cases/{case_id}/edit"), ("case_edit", "/cases/new"),
            ("case_view", f"/cases/{case_id}"), ("templates", "/templates"), ("placeholders", "/placeholders"),
            ("agency", "/agency"), ("case_types", "/case-types"), ("countries", "/countries"),
            ("import", "/import"), ("users", "/users"), ("mail_settings", "/settings/mail"),
            ("history", "/history"), ("account", "/account"), ("help_hub", "/help")]
    out = []
    for pid_, url in urls:
        r = client.get(url)
        assert r.status_code == 200, url
        out.append((pid_, url, r.get_data(as_text=True)))
    anon = app.test_client()
    out.append(("login", "/login", anon.get("/login").get_data(as_text=True)))
    return out



def test_the_one_time_hint_is_offered_only_after_signing_in(client, app):
    """13.12.2026: „Първи път тук?“ was spent on the login page, which has help too, so nobody saw it inside the
    program. The help data says whether someone is signed in; help.js offers the hint only then."""
    anon = app.test_client()
    assert _in_help_json(anon.get("/login").get_data(as_text=True))["hint"] is False
    assert _in_help_json(client.get("/").get_data(as_text=True))["hint"] is True

def test_every_page_template_has_help():
    have = {t for p in H.PAGES.values() for t in p.get("templates", ())}
    missing = sorted(f.name for f in TPL.glob("*.html") if f.name not in NOT_PAGES and f.name not in have)
    assert not missing, f"templates without a help page: {missing}"


def test_every_control_on_every_page_has_help_and_a_hover_text(pages):
    problems = []
    for pid, url, html in pages:
        known = {c["key"] for c in H.PAGES[pid]["controls"]} | LAYOUT_KEYS
        p = Controls()
        p.feed(html)
        for it in p.items:
            a, tag = it["a"], it["tag"]
            label = " ".join(it["text"].split())[:40] or a.get("name") or a.get("id") or a.get("aria-label") or "?"
            key = a.get("data-help")
            if not key:
                problems.append(f"{url}: <{tag}> «{label}» has no data-help")
                continue
            if key not in known:
                problems.append(f"{url}: data-help={key!r} («{label}») has no text in help.py page {pid!r}")
            needs = tag in NEEDS_TITLE or (tag == "a") or (tag == "input" and a.get("type") in INPUT_TYPES_WITH_TITLE)
            if needs and not (a.get("title") or "").strip():
                problems.append(f"{url}: <{tag}> «{label}» has no hover text (title)")
    assert not problems, "\n".join(problems[:60]) + (f"\n… and {len(problems) - 60} more" if len(problems) > 60 else "")


def test_every_help_entry_points_at_a_control_that_exists():
    problems = []
    for pid, p in H.PAGES.items():
        src = "".join((TPL / t).read_text(encoding="utf-8") for t in p.get("templates", ()))
        for c in p["controls"]:
            k = c["key"]
            prefix, _, rest = k.partition(":")
            if rest and prefix in LOOP_KEYS:
                # a key written by a loop over a field list: the field must exist in that list, and the page
                # must have such a loop (or the literal key)
                if rest not in LOOP_KEYS[prefix]():
                    problems.append(f"{pid}: {k} is not in its field list")
                elif f'data-help="{prefix}:{{{{' not in src and f'data-help="{k}"' not in src:
                    problems.append(f"{pid}: help for {k!r} but no data-help=\"{prefix}:…\" in {p.get('templates')}")
            elif f'data-help="{k}"' not in src and f"dataset.help = '{k}'" not in src:
                problems.append(f"{pid}: help for {k!r} («{c['label']}») but no data-help=\"{k}\" in {p.get('templates')}")
            if not c["text"].strip():
                problems.append(f"{pid}: {k!r} has an empty text")
    assert not problems, "\n".join(problems)


# Latin words allowed in the interface: product and file names the client uses as they are
ALLOWED_LATIN = {"airtable", "synchro", "docautomate", "excel", "pdf", "word", "ai", "csv", "zip", "docx", "jpg",
                 "png", "smtp", "ssl", "starttls", "gmail", "invitation", "letter", "mb", "https", "http", "www",
                 "assigned", "addition", "info", "application", "form", "portal",
                 "tenderops", "io", "staffconsult", "example", "bg", "com", "com", "cloudflare", "tiff", "tif", "bmp",
                 "webp", "gif", "doc", "xlsx", "html", "id", "ru", "en", "eik", "iso"}


# Latin that is not English prose: what the user clicks in Airtable's own menus, Roman numerals of the ДХ
# parts (I–VI), passport country codes, the English labels printed on the Заявление („contact phone“,
# „държава/country“) and examples of values typed into Latin-script fields (Kitchen worker, gr. Sofia…)
ALLOWED_LATIN |= {"candidates", "grid", "view", "download", "ii", "iii", "iv", "vi", "uzb", "kgz", "contact", "phone",
                  "country", "kitchen", "worker", "manager", "ood", "gr", "sofia", "tashkent", "region", "treyd",
                  "zhelyazkov"}
# keys as printed on the keyboard (the grid's shared editor: Enter, Tab, Shift+Tab, Esc)
ALLOWED_LATIN |= {"enter", "tab", "shift", "esc", "staff", "management", "consulting", "mp", "webm"}


def _latin_words(text):
    return {w.lower() for w in re.findall(r"[A-Za-z]{2,}", text)}


def test_the_interface_speaks_bulgarian():
    """Template text (Jinja code and HTML tags taken out), the help texts and the form labels. Data values are
    not in the templates, so names like Ivanov do not count. Product names are allowed (ALLOWED_LATIN); the
    client's own words Assigned and Addition info appear only in brackets after the Bulgarian word."""
    problems = []
    for f in TPL.glob("*.html"):
        if f.name in {"lease_intake.html", "lease_mail_intake.html"}:
            continue  # Candidate questionnaire & its e-mail are intentionally in English for foreign workers
        src = f.read_text(encoding="utf-8")
        src = re.sub(r"<script.*?</script>", " ", src, flags=re.S)     # code, not text (JS messages: below)
        src = re.sub(r"<style.*?</style>", " ", src, flags=re.S)
        src = re.sub(r"\{% set \w+ %\}.*?\{% endset %\}", " ", src, flags=re.S)   # attribute snippets, not text
        src = re.sub(r"<code[^>]*>.*?</code>", " ", src, flags=re.S)                 # field names in examples
        src = re.sub(r"\{#.*?#\}|\{%.*?%\}|\{\{.*?\}\}", " ", src, flags=re.S)
        src = html.unescape(src)
        titles = " ".join(v for v in re.findall(r'(?:title|placeholder|aria-label)="([^"]*)"', src)
                          if "<<" not in v)                                           # the passport-line example
        src = re.sub(r'placeholder="[^"]*<<[^"]*"', " ", src)
        text = re.sub(r"<[^>]+>", " ", src)
        bad = _latin_words(text + " " + titles) - ALLOWED_LATIN
        if bad:
            problems.append(f"{f.name}: {sorted(bad)}")
    texts = [c["label"] + " " + c["text"] for p in H.PAGES.values() for c in p["controls"]]
    texts += [p["title"] + " " + p["purpose"] + " " + " ".join(p["steps"]) for p in H.PAGES.values()]
    texts += [c["label"] + " " + c["text"] for c in H.LAYOUT]
    texts += [f.label + " " + f.help for lst in (forms.CANDIDATE, forms.EMPLOYER, forms.POSITION, forms.CASE,
                                                 forms.COUNTRY) for f in lst]
    bad = set().union(*(_latin_words(t) for t in texts)) - ALLOWED_LATIN
    if bad:
        problems.append(f"help.py / forms.py: {sorted(bad)}")
    for word in ("Assigned", "Addition info"):
        for f in TPL.glob("*.html"):
            if f.name in {"lease_intake.html", "lease_mail_intake.html"}:
                continue  # Candidate questionnaire & its e-mail are intentionally in English for foreign workers
            for line in f.read_text(encoding="utf-8").splitlines():
                if word in line and f"({word})" not in line and "{#" not in line and "//" not in line \
                        and "data-" not in line.split(word)[0][-12:]:
                    problems.append(f"{f.name}: „{word}“ without the Bulgarian word first: {line.strip()[:90]}")
    assert not problems, "\n".join(problems)


def test_pages_carry_their_help_and_the_plain_user_sees_no_super_user_entries(pages, app):
    from conftest import make_user
    for pid, url, html in pages:
        if url.endswith("/card"):
            continue                                       # a piece loaded into Справки, not a page
        data = _in_help_json(html)
        assert data and data["page"] and data["page"]["id"] == pid, url
    login = dict((u, h) for _, u, h in pages)["/login"]
    assert _in_help_json(login)["index_url"] is None       # no search before login
    make_user(app, "ivana", "Ивана Колева")
    c = app.test_client()
    c.post("/login", data={"username": "ivana", "password": "parola-123"})
    idx = c.get("/help/index.json").get_json()
    assert idx and not [x for p in idx for x in p["controls"] if x["super"]]
    assert "История на промените" not in json.dumps(_in_help_json(c.get("/").get_data(as_text=True))["layout"],
                                                   ensure_ascii=False)
