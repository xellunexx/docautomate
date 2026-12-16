"""Battery 3, records group, round 4.

R4-RECORDS-N1: a number printed before a hard-coded „месеца“ / „дни“ / „години“ read „1 месеца“, „1 дни“
(the case-type mismatch warning, the pipeline deadlines, ...). Every such count goes through the grammar helpers
(months_bg / days_bg / years_bg, also as Jinja filters); a source scan keeps new ones out.
R4-RECORDS-N2: „прието като ЛНЧ“ was repeated on every save of an employer whose stored number is an ЛНЧ; it is
said only when the number is new or changed.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from docautomate import forms, grammar, pipeline
from test_app import _employer, _id_from
from test_bat3_records import _db, _new_case_form, _visa_case_type

ROOT = Path(__file__).resolve().parent.parent / "docautomate"


# ---------------------------------------------------------------- N1: the helpers

@pytest.mark.parametrize("name,one,many", [("months_bg", "месец", "месеца"), ("days_bg", "ден", "дни"),
                                            ("years_bg", "година", "години")])
def test_bulgarian_count_words(name, one, many):
    fn = getattr(grammar, name)
    assert fn(1) == one and fn("1") == one
    for n in (0, 2, 11, 21, 36, 1.5, None, "—"):
        assert fn(n) == many, n


def test_term_text_uses_the_year_helper():
    assert grammar.term_text_bg(12) == "1 година" and grammar.term_text_bg(36) == "3 години"
    assert grammar.term_text_bg(1) == "1 месец" and grammar.term_text_bg(7) == "7 месеца"


# ---------------------------------------------------------------- N1: the case-type warning

def test_the_case_type_warning_says_1_месец(client, app):
    ct = _visa_case_type(app, "3 месеца")
    r = _new_case_form(client, app, ct["id"], contract_months="1", probation_months="0", notice_months="0")
    assert r.status_code == 302, r.get_data(as_text=True)[:400]
    page = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "срокът на договора е 1 месец," in page and "1 месеца" not in page
    assert "е за 3 месеца" in page


# ---------------------------------------------------------------- N1: pipeline deadlines

def test_deadlines_say_1_ден():
    today = date(2026, 12, 14)
    steps = pipeline.deadlines({"status": "", "status_changed_at": None, "created_at": None, "residence_until": None,
                                "passport_expiry": (today + timedelta(days=1)).isoformat()}, today)
    text = " ".join(s[1] for s in steps)
    assert "след 1 ден)" in text and "1 дни" not in text


# ---------------------------------------------------------------- N1: the source scan (the class, not the instance)

_UNIT = r"(?:месеца|месец|месеци|години|година|дни|ден)\b"
_HARD_CODED = [
    re.compile(r"\}\}?\s*(?:</?b>)?\s*" + _UNIT),       # f"{n} месеца", {{ n }} дни, {{ n }}</b> дни
    re.compile(r"(?:~|\+)\s*['\"`]\s*" + _UNIT),         # Jinja ~ ' дни', JS + ' дни'
    re.compile(r"\$\{[^}]*\}\s*" + _UNIT),               # JS `${n} дни`
    re.compile(r"%[sd]\s*" + _UNIT),                     # "%d дни"
]


def test_no_count_is_printed_with_a_hard_coded_unit():
    """A number printed before a fixed „месеца/дни/години“ reads „1 месеца“ when it is 1: route it through
    grammar.months_bg / days_bg / years_bg (Jinja: |months_bg, |days_bg, |years_bg)."""
    hits = []
    for p in sorted(ROOT.rglob("*")):
        if p.suffix not in (".py", ".html", ".js") or "vendor" in p.parts:
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if any(pat.search(line) for pat in _HARD_CODED):
                hits.append(f"{p.relative_to(ROOT)}:{i}: {line.strip()[:120]}")
    assert not hits, "\n".join(hits)


def test_the_jinja_filters_exist(app):
    env = app.jinja_env
    assert env.from_string("{{ 1|months_bg }} {{ 1|days_bg }} {{ 1|years_bg }} {{ 2|days_bg }}").render() \
        == "месец ден година дни"


# ---------------------------------------------------------------- N2

class _Row(dict):
    def keys(self):
        return super().keys()


def test_the_lnch_warning_only_for_a_new_or_changed_number():
    stored = _Row(eik="", rep_egn="1000000001")
    _, warnings = forms.check_employer({"eik": "", "rep_egn": "1000000001"}, stored)
    assert not any("ЛНЧ" in w for w in warnings)
    _, warnings = forms.check_employer({"eik": "", "rep_egn": "1000 000 001"}, stored)   # spaces: same number
    assert not any("ЛНЧ" in w for w in warnings)
    _, warnings = forms.check_employer({"eik": "", "rep_egn": "1000000001"})              # new record
    assert any("прието като ЛНЧ" in w for w in warnings)
    _, warnings = forms.check_employer({"eik": "", "rep_egn": "1000000001"}, _Row(eik="", rep_egn="7501010010"))
    assert any("прието като ЛНЧ" in w for w in warnings)                                  # changed


def test_resaving_an_employer_with_an_lnch_does_not_warn_again(client, app):
    r = client.post("/employers/new", data={**_employer("ЛНЧ ДВА ЕООД", eik="200000511"), "rep_egn": "1000000001"},
                    follow_redirects=True)
    assert "прието като ЛНЧ" in r.get_data(as_text=True)
    eid = _db(app).execute("SELECT id FROM employer WHERE name='ЛНЧ ДВА ЕООД'").fetchone()[0]
    r = client.post(f"/employers/{eid}", data={**_employer("ЛНЧ ДВА ЕООД", eik="200000511"),
                                               "rep_egn": "1000000001"}, follow_redirects=True)
    assert r.status_code == 200
    assert "прието като ЛНЧ" not in r.get_data(as_text=True)
