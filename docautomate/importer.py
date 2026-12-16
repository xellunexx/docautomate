"""One-time import of the Airtable "Candidates" table.

Two sources:
  * Airtable API (run on the office PC; the token is read from the AIRTABLE_TOKEN
    environment variable and never stored):
        python -m docautomate.importer --airtable
  * A CSV file exported from Airtable (Grid view -> Download CSV):
        python -m docautomate.importer --csv Candidates.csv

Re-running is safe: records are matched by Airtable id (API) or by passport number /
name + date of birth (CSV), and only *empty* fields are filled, so edits made in the
app are never overwritten.

Each record fills the worker's profile (employer, position, visa type, contact) and the
Справки columns (Вх.номер and the dates). Employer and position names are matched ignoring
capitals, punctuation and the alphabet (ALFA OOD = АЛФА ООД). An employer name that only
*resembles* an existing one is never merged by guessing: the import stops before writing
anything and lists the pairs; the operator decides each one in a mapping file (``--map``).
``--dry-run`` runs everything and rolls back, printing the same report.
"""
from __future__ import annotations

import argparse
import csv
import datetime as _dt
import difflib
import json
import os
import re
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_BASE = "appLalp0CKbGGFVEO"
DEFAULT_TABLE = "tblDlRvBuAEOMjBDD"  # Candidates

# Airtable field -> our column
F_NAME_CYR = "Име"
F_NAME_LAT = "Име лат"
F_DOB = "Дата на раждане"
F_PASSPORT = "Номер паспорт"
F_COUNTRY = "Държава"
F_EMPLOYER = "Фирма"
F_POSITION = "Позиция"
F_VISA = "Тип виза"
F_STATUS = "Статус"
F_CONTACT = "Контакт"           # free text in Airtable (usually a person), not a phone number
F_REGNO = "Вх.номер"
F_REGDATE = "Дата на входиране"
# Airtable date column -> candidate column (Справки)
SCHEDULE_DATES = {
    F_REGDATE: "filed_date",
    "Получено разрешение на": "permit_date",
    "Интервю": "visa_interview_date",
    "Билет": "ticket_date",
    "Срок": "residence_until",
}
KNOWN_FIELDS = (F_NAME_CYR, F_NAME_LAT, F_DOB, F_PASSPORT, F_COUNTRY, F_EMPLOYER, F_POSITION, F_VISA,
                F_STATUS, F_CONTACT, F_REGNO, *SCHEDULE_DATES)
IMPORT_USER = "импорт Airtable"     # who the history and status rows name
NEAR_MATCH = 0.85                  # similarity above which an employer name needs an operator decision

# Airtable "Тип виза" -> our case type name
VISA_TYPE_MAP = {
    "3 години": "Единно разрешение – 3 години (чл. 24и)",
    "3 месеца": "Виза 3 месеца",
    "удължаване": "Удължаване",
}


@dataclass
class ImportStats:
    candidates_new: int = 0
    candidates_updated: int = 0
    candidates_unchanged: int = 0
    employers_new: int = 0
    positions_new: int = 0
    cases_new: int = 0
    countries_unmatched: dict = field(default_factory=dict)
    skipped: list = field(default_factory=list)
    # data report (nothing here is corrected automatically)
    latin_with_cyrillic: list = field(default_factory=list)
    passport_with_cyrillic: list = field(default_factory=list)
    visa_unknown: dict = field(default_factory=dict)
    status_unknown: dict = field(default_factory=dict)
    employers_incomplete: list = field(default_factory=list)
    dry_run: bool = False

    def summary(self) -> str:
        lines = [
            f"Работници: {self.candidates_new} нови, {self.candidates_updated} допълнени, "
            f"{self.candidates_unchanged} без промяна",
            f"Работодатели: {self.employers_new} нови; длъжности: {self.positions_new} нови; "
            f"случаи: {self.cases_new} нови",
        ]
        if self.countries_unmatched:
            lines.append("Неразпознати държави (поправете ги в меню „Държави“): " +
                         ", ".join(f"{k} ({v})" for k, v in self.countries_unmatched.items()))
        if self.skipped:
            lines.append(f"Пропуснати записи: {len(self.skipped)}")
            lines += [f"  - {s}" for s in self.skipped[:20]]
        if self.visa_unknown:
            lines.append("Непознат тип виза (профилът остава без тип виза,"
                         " текстът е в „Бележки“): " +
                         ", ".join(f"{k} ({v})" for k, v in self.visa_unknown.items()))
        if self.status_unknown:
            lines.append("Непознат статус (записан е „Нов“, текстът е в „Бележки“): " +
                         ", ".join(f"{k} ({v})" for k, v in self.status_unknown.items()))
        if self.latin_with_cyrillic:
            lines.append(f"Име на латиница с букви на кирилица: {len(self.latin_with_cyrillic)}")
            lines += [f"  - {x}" for x in self.latin_with_cyrillic]
        if self.passport_with_cyrillic:
            lines.append(f"Номер на паспорт с букви на кирилица: {len(self.passport_with_cyrillic)}")
            lines += [f"  - {x}" for x in self.passport_with_cyrillic]
        if self.employers_incomplete:
            lines.append("Нови работодатели само с име (попълнете ЕИК, седалище, МОЛ, телефон, имейл): "
                         f"{len(self.employers_incomplete)}")
        if self.dry_run:
            lines.append("ПРОБА: нищо не е записано.")
        return "\n".join(lines)


class ImportNeedsMapping(Exception):
    """Employer names that only resemble existing employers. Nothing was written."""

    def __init__(self, suggestions: dict):
        self.suggestions = suggestions
        pairs = "; ".join(f"„{k}“ ~ " + " / ".join(f"„{n}“ (№ {i})" for i, n in v)
                          for k, v in suggestions.items())
        super().__init__("Нищо не е записано: някои работодатели във файла приличат на вече въведени, а програмата "
                         "не гадае дали са същите. Обърнете се към супер юзъра – той решава за всеки (същата "
                         "фирма или нова) с файл за съответствие. Прилики: " + pairs)


# ---------------------------------------------------------------- sources

AIRTABLE_429_RETRIES = 4     # waits after HTTP 429 before a read gives up
AIRTABLE_429_WAIT = 30       # seconds, Airtable's documented back-off when it sends no Retry-After
AIRTABLE_429_MAX_WAIT = 120  # a longer Retry-After is capped


def _retry_after(r) -> float:
    try:
        v = float((getattr(r, "headers", None) or {}).get("Retry-After", ""))
    except (TypeError, ValueError):
        return AIRTABLE_429_WAIT
    return min(max(v, 1.0), AIRTABLE_429_MAX_WAIT)


def fetch_airtable(token: str, base: str = DEFAULT_BASE, table: str = DEFAULT_TABLE,
                   session=None) -> list[dict]:
    """Read all records via the Airtable Web API (100 per page, 5 req/s limit)."""
    import requests
    s = session or requests.Session()
    url = f"https://api.airtable.com/v0/{base}/{table}"
    headers = {"Authorization": f"Bearer {token}"}
    params: dict = {"pageSize": 100, "cellFormat": "json"}
    out: list[dict] = []
    limited = 0   # HTTP 429 answers in a row
    while True:
        r = s.get(url, headers=headers, params=params, timeout=60)
        if r.status_code == 429:
            # rate-limited: wait as Airtable asks (30 s by default), a bounded number of times, then give up
            # (the caller logs it; the next read tries again) instead of retrying forever
            limited += 1
            if limited > AIRTABLE_429_RETRIES:
                raise RuntimeError(f"Airtable ограничава заявките (HTTP 429) и след {AIRTABLE_429_RETRIES} опита"
                                   " – четенето е прекъснато и ще се опита отново по-късно.")
            time.sleep(_retry_after(r))
            continue
        limited = 0
        if r.status_code in (401, 403):
            raise PermissionError("Airtable отказа достъп – проверете токена и правата му (data.records:read).")
        r.raise_for_status()
        data = r.json()
        for rec in data.get("records", []):
            # createdTime: the day the person was entered in Airtable (the „Нов“ clock starts there)
            out.append({"_id": rec["id"], "_createdTime": rec.get("createdTime", ""), **rec.get("fields", {})})
        if not data.get("offset"):
            return out
        params["offset"] = data["offset"]
        time.sleep(0.25)


def read_csv(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    return [{k.strip(): (v or "").strip() for k, v in row.items() if k} for row in rows]


# ---------------------------------------------------------------- dates

def _detect_day_first(values: list[str]) -> bool:
    """For d/m/y vs m/d/y CSV exports: day-first if any first number > 12."""
    for v in values:
        m = re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{2,4}).*", v.strip())
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a > 12:
                return True
            if b > 12:
                return False
    return True  # Bulgarian default


class AmbiguousDates(ValueError):
    """No value of the batch shows whether its dates are day/month or month/day, and some could be read both
    ways: the import stops before any write instead of guessing (battery 3, RECORDS-4)."""

    def __init__(self, sample: str):
        self.sample = sample
        super().__init__(
            "Датите в източника могат да се прочетат и като ден/месец, и като месец/ден (напр. "
            f"„{sample}“), а нито една не показва реда. Нищо не е записано. Посочете реда на датите "
            "(ден/месец/година или месец/ден/година) и пуснете импорта отново.")


DATE_FORMATS = ("dmy", "mdy")
# the d/m/y form importer.to_iso reads, trailing dot / time / text included, so no value it reads escapes the check
_DATE_PARTS = re.compile(r"(\d{1,2})[/.](\d{1,2})[/.](\d{2,4})\.?(?:\s.*)?")


def date_order(values: list[str], date_format: str | None = None) -> bool:
    """True = day first. The one rule for every importer (this one and sm_import): an explicit date format
    (dmy / mdy) wins; otherwise a value with a part > 12 decides; when none decides and some value could be read
    both ways (e.g. 3/4/1990), AmbiguousDates is raised instead of guessing. Values that are all unambiguous
    (5/5/2026) or not d/m/y at all (ISO, empty) read day first."""
    if date_format:
        if date_format not in DATE_FORMATS:
            raise ValueError("Редът на датите е dmy (ден/месец/година) или mdy (месец/ден/година).")
        return date_format == "dmy"
    ambiguous = []
    for v in values:
        m = _DATE_PARTS.fullmatch(str(v or "").strip())
        if not m:
            continue
        a, b = int(m.group(1)), int(m.group(2))
        if a > 12 or b > 12:
            return _detect_day_first(values)
        if a != b:
            ambiguous.append(str(v).strip())
    if ambiguous:
        raise AmbiguousDates(ambiguous[0])
    return True


def to_iso(value, day_first: bool = True) -> str | None:
    if not value:
        return None
    s = str(value).strip()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{2,4})\.?(?:\s.*)?", s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000 if y <= _dt.date.today().year % 100 else 1900
        d, mo = (a, b) if day_first else (b, a)
        try:
            return _dt.date(y, mo, d).isoformat()
        except ValueError:
            return None
    return None


# ---------------------------------------------------------------- import

def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, list):  # multi-select
        return ", ".join(map(str, v))
    if isinstance(v, dict):
        return str(v.get("name", ""))
    return re.sub(r"\s+", " ", str(v)).strip()


def _get_or_create_employer(conn, name, stats):
    row = conn.execute("SELECT id FROM employer WHERE lower(name)=lower(?)", (name,)).fetchone()
    if row:
        return row["id"]
    stats.employers_new += 1
    return conn.execute("INSERT INTO employer (name) VALUES (?)", (name,)).lastrowid


def _get_or_create_position(conn, employer_id, title, stats):
    row = conn.execute("SELECT id FROM position WHERE employer_id=? AND lower(title)=lower(?)",
                       (employer_id, title)).fetchone()
    if row:
        return row["id"]
    stats.positions_new += 1
    return conn.execute("INSERT INTO position (employer_id, title) VALUES (?,?)",
                        (employer_id, title)).lastrowid


def _case_type_id(conn, visa: str) -> int:
    """This program's case type for the visa (case_pipeline.case_type_for_visa); a new one of this program's when
    there is none, so the import never lands on the other program's types."""
    from . import case_pipeline
    v = visa.strip() if visa else "3 години"
    row = case_pipeline.case_type_for_visa(conn, "Удължаване" if v.lower() == "удължаване" else v)
    if row:
        return row["id"]
    name, family = VISA_TYPE_MAP.get(v.lower(), v), case_pipeline.instance_family()
    row = conn.execute("SELECT id FROM case_type WHERE name=? AND pipeline_family=?", (name, family)).fetchone()
    if row:
        return row["id"]
    return conn.execute("INSERT INTO case_type (name, residence_period, pipeline_family) VALUES (?,?,?)",
                        (name, v, family)).lastrowid


def _find_candidate(conn, rec_id, passport, name, dob, name_lat=""):
    if rec_id:
        row = conn.execute("SELECT * FROM candidate WHERE airtable_id=?", (rec_id,)).fetchone()
        if row:
            return row
    if passport:
        row = conn.execute("SELECT * FROM candidate WHERE upper(passport_no)=upper(?)", (passport,)).fetchone()
        if row:
            return row
    if name and dob:
        return conn.execute("SELECT * FROM candidate WHERE name_cyr=? AND birth_date=?", (name, dob)).fetchone()
    if name and not passport:
        # no passport and no date: only an exact name match with the same gaps counts as the same person
        return conn.execute("SELECT * FROM candidate WHERE name_cyr=? AND passport_no='' AND birth_date IS NULL",
                            (name,)).fetchone()
    if name_lat and not name and not passport:
        # Latin name only: same rules, on the Latin name
        if dob:
            return conn.execute("SELECT * FROM candidate WHERE name_cyr='' AND name_lat=? AND birth_date=?",
                                (name_lat, dob)).fetchone()
        return conn.execute("SELECT * FROM candidate WHERE name_cyr='' AND name_lat=? AND passport_no=''"
                            " AND birth_date IS NULL", (name_lat,)).fetchone()
    return None


# Bulgarian streamlined transliteration, used here ONLY to build comparison keys for names
# (so a name typed in Latin finds the same name typed in Cyrillic); nothing is stored in this form.
_TRANSLIT = dict(zip("абвгдежзийклмнопрстуфхцчшщъьюя",
                     ["a", "b", "v", "g", "d", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s",
                      "t", "u", "f", "h", "ts", "ch", "sh", "sht", "a", "y", "yu", "ya"]))


def name_key(name: str) -> str:
    """Comparison key: lower case, Latin letters, no spaces or punctuation."""
    s = "".join(_TRANSLIT.get(ch, ch) for ch in (name or "").lower())
    return re.sub(r"[^a-z0-9]", "", s)


def _col_key(name: str) -> str:
    """Column-name key: lower case, letters and digits only ('Име лат.' == 'Име лат' == ' име лат ')."""
    return re.sub(r"[\W_]", "", (name or "").lower())


_KNOWN_BY_KEY = {_col_key(f): f for f in KNOWN_FIELDS}


def _canon(rec: dict) -> tuple[dict, list[str]]:
    """Rename columns to the importer's field names; also return 'Колона: стойност' lines for the
    columns the importer has no place for (plain text only; file links and empty cells are left out)."""
    out, extra = {}, []
    for k, v in rec.items():
        known = _KNOWN_BY_KEY.get(_col_key(k))
        if known:
            out[known] = v
            continue
        out[k] = v
        # "_id", "_createdTime": the record's own data from the API, not a column of the table
        if not k.startswith("_") and isinstance(v, str) and v.strip() and "http" not in v:
            extra.append(f"{k.strip()}: {v.strip()}")
    return out, extra


def _has_cyrillic(s: str) -> bool:
    return any("Ѐ" <= ch <= "ӿ" for ch in s or "")


def _resolve_employers(conn, names: set, mapping: dict) -> tuple[dict, dict]:
    """Airtable employer name -> existing employer id, or None (= create on first use).
    Returns (resolved, suggestions); suggestions lists names that only resemble an existing employer."""
    existing = conn.execute("SELECT id, name FROM employer").fetchall()
    by_key: dict = {}
    for e in existing:
        by_key.setdefault(name_key(e["name"]), e["id"])
    decided = mapping.get("employers", {})
    resolved, suggestions = {}, {}
    for n in sorted(names):
        if n in decided:
            v = decided[n]
            resolved[n] = None if v == "new" else int(v)
            continue
        k = name_key(n)
        if k in by_key:
            resolved[n] = by_key[k]
            continue
        near = [(e["id"], e["name"]) for e in existing
                if difflib.SequenceMatcher(None, k, name_key(e["name"])).ratio() >= NEAR_MATCH]
        if near:
            suggestions[n] = near
        resolved[n] = None
    return resolved, suggestions


def _position_for(conn, employer_id, title, stats):
    """Existing position of this employer with the same name key, else a new one."""
    k = name_key(title)
    for r in conn.execute("SELECT id, title FROM position WHERE employer_id=?", (employer_id,)):
        if name_key(r["title"]) == k:
            return r["id"]
    stats.positions_new += 1
    return conn.execute("INSERT INTO position (employer_id, title) VALUES (?,?)", (employer_id, title)).lastrowid


def _history(conn, action, entity, entity_id, label, field="", new=""):
    conn.execute("INSERT INTO audit_log (user_id, username, action, entity, entity_id, label, field, old_value,"
                 " new_value) VALUES (NULL,?,?,?,?,?,?,'',?)",
                 (IMPORT_USER, action, entity, entity_id, label, field, new or ""))


def import_records(conn: sqlite3.Connection, records: list[dict], day_first: bool | None = None,
                   mapping: dict | None = None, dry_run: bool = False, cases: bool = True,
                   date_format: str | None = None) -> ImportStats:
    """cases=False: fill the profile and Справки only; a case is made later, when documents are generated.
    date_format (dmy / mdy) or day_first fixes the order of the dates; without them date_order decides and
    refuses a batch it cannot decide (AmbiguousDates, before any write)."""
    from . import auth, case_pipeline
    from .db import VISA_TYPES, find_country
    from .schedule import ALL_STATUSES

    auth.init(conn)  # the history table lives with the users; a database made by the CLI may not have it yet
    stats = ImportStats(dry_run=dry_run)
    canon = [_canon(r) for r in records]
    records = [r for r, _ in canon]
    extras = [x for _, x in canon]
    if day_first is None:
        day_first = date_order([_text(r.get(F_DOB)) for r in records] +
                               [_text(r.get(c)) for r in records for c in SCHEDULE_DATES] +
                               [_text(r.get(F_REGDATE)) for r in records], date_format)
    emp_names = {_text(r.get(F_EMPLOYER)) for r in records} - {""}
    emp_ids, suggestions = _resolve_employers(conn, emp_names, mapping or {})
    decided = (mapping or {}).get("employers", {})   # the operator's explicit choices are kept as they are
    created_by_key: dict = {}
    if suggestions:
        raise ImportNeedsMapping(suggestions)   # before any write
    visa_by_lower = {v.lower(): v for v in VISA_TYPES}
    for line_no, rec in enumerate(records, start=2):
        rec_id = rec.get("_id") or None
        name = _text(rec.get(F_NAME_CYR))
        name_lat = _text(rec.get(F_NAME_LAT))
        passport = _text(rec.get(F_PASSPORT)).replace(" ", "").upper()
        dob = to_iso(_text(rec.get(F_DOB)), day_first)
        if not (name or name_lat or passport):
            stats.skipped.append(f"{rec_id or '?'}: няма име и паспорт")
            continue
        country_txt = _text(rec.get(F_COUNTRY))
        country = find_country(conn, country_txt)
        if country_txt and not country:
            stats.countries_unmatched[country_txt] = stats.countries_unmatched.get(country_txt, 0) + 1

        who = f"ред {line_no}: {name or name_lat or passport}"
        if _has_cyrillic(name_lat):
            stats.latin_with_cyrillic.append(f"{who} – „{name_lat}“")
        if _has_cyrillic(passport):
            stats.passport_with_cyrillic.append(f"{who} – „{passport}“")
        visa_txt = _text(rec.get(F_VISA))
        visa = visa_by_lower.get(visa_txt.lower(), "")
        if visa_txt and not visa:
            stats.visa_unknown[visa_txt] = stats.visa_unknown.get(visa_txt, 0) + 1
        status_txt = _text(rec.get(F_STATUS))
        status = status_txt if status_txt in ALL_STATUSES else ("Нов" if status_txt else "")
        if status_txt and status_txt not in ALL_STATUSES:
            stats.status_unknown[status_txt] = stats.status_unknown.get(status_txt, 0) + 1
        # values the program has no field for are not guessed and not dropped: they go to the notes
        notes = []
        if visa_txt and not visa:
            notes.append(f"Тип виза в Airtable: {visa_txt}")
        if status_txt and status_txt not in ALL_STATUSES:
            notes.append(f"Статус в Airtable: {status_txt}")
        notes += extras[line_no - 2]

        # employer and position of the profile (names resolved before the loop; created on first use)
        emp_name = _text(rec.get(F_EMPLOYER))
        emp_id = None
        if emp_name:
            emp_id = emp_ids.get(emp_name)
            if emp_id is None and emp_name not in decided:
                # ALFA OOD and АЛФА ООД in one file are one employer, also when it is created by this import
                emp_id = created_by_key.get(name_key(emp_name))
                if emp_id is not None:
                    emp_ids[emp_name] = emp_id
            if emp_id is None:
                emp_id = conn.execute("INSERT INTO employer (name) VALUES (?)", (emp_name,)).lastrowid
                emp_ids[emp_name] = emp_id
                created_by_key.setdefault(name_key(emp_name), emp_id)
                stats.employers_new += 1
                stats.employers_incomplete.append(emp_name)
                _history(conn, "create", "employer", emp_id, emp_name)
        pos_title = _text(rec.get(F_POSITION))
        pos_id = None
        if emp_id and pos_title:
            before = stats.positions_new
            pos_id = _position_for(conn, emp_id, pos_title, stats)
            if stats.positions_new > before:
                _history(conn, "create", "position", pos_id, pos_title)

        values = {
            "name_cyr": name, "name_lat": name_lat, "birth_date": dob, "passport_no": passport,
            "citizenship_id": country["id"] if country else None,
            "contact": _text(rec.get(F_CONTACT)), "status": status,
            "employer_id": emp_id, "visa_type": visa, "in_no": _text(rec.get(F_REGNO)),
            "notes": "\n".join(notes),
        }
        for col_name, col in SCHEDULE_DATES.items():
            values[col] = to_iso(_text(rec.get(col_name)), day_first)
        existing = _find_candidate(conn, rec_id, passport, name, dob, name_lat)
        if existing is None:
            cols = {k: v for k, v in values.items() if v not in (None, "")}
            if rec_id:
                cols["airtable_id"] = rec_id
            if pos_id:
                cols["position_id"] = pos_id
            cid = conn.execute(
                f"INSERT INTO candidate ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                list(cols.values()),
            ).lastrowid
            stats.candidates_new += 1
            _history(conn, "create", "candidate", cid, name or name_lat)
            if values["status"]:
                conn.execute("INSERT INTO status_history (candidate_id, old_status, new_status, changed_by)"
                             " VALUES (?,'',?,?)", (cid, values["status"], IMPORT_USER))
        else:
            cid = existing["id"]
            # fill only empty fields; never overwrite what staff edited in the app
            updates = {k: v for k, v in values.items() if v not in (None, "") and not existing[k]}
            # a position belongs to an employer: attach it only when the profile's employer is that one
            prof_emp = updates.get("employer_id") or existing["employer_id"]
            if pos_id and not existing["position_id"] and prof_emp == emp_id:
                updates["position_id"] = pos_id
            for k, v in updates.items():
                _history(conn, "update", "candidate", cid, existing["name_cyr"] or existing["name_lat"], k, str(v))
            if rec_id and not existing["airtable_id"]:
                updates["airtable_id"] = rec_id
            if updates:
                sets = ", ".join(f"{k}=?" for k in updates)
                conn.execute(f"UPDATE candidate SET {sets}, updated_at=datetime('now','localtime') WHERE id=?",
                             [*updates.values(), cid])
                stats.candidates_updated += 1
            else:
                stats.candidates_unchanged += 1

        if not emp_id or not cases:
            continue
        ctype = _case_type_id(conn, _text(rec.get(F_VISA)))
        if rec_id:
            dup = conn.execute('SELECT id FROM "case" WHERE airtable_id=?', (rec_id,)).fetchone()
            if not dup:
                # same case imported earlier from CSV (no Airtable id): link it instead of duplicating.
                # Link only when it is clearly the same application: same position and no conflicting
                # registration number. Otherwise the API record is inserted as its own case (nothing dropped).
                reg_no = _text(rec.get(F_REGNO))
                unlinked = conn.execute(
                    'SELECT id FROM "case" WHERE candidate_id=? AND employer_id=? AND case_type_id=?'
                    " AND position_id IS ? AND (reg_no='' OR ?='' OR reg_no=?) AND airtable_id IS NULL",
                    (cid, emp_id, ctype, pos_id, reg_no, reg_no)).fetchall()
                if len(unlinked) == 1:
                    case_id = unlinked[0]["id"]
                    conn.execute('UPDATE "case" SET airtable_id=? WHERE id=?', (rec_id, case_id))
                    # also fill case fields that are still empty; never overwrite what staff entered
                    fill = {"status": status, "reg_no": reg_no,
                            "reg_date": to_iso(_text(rec.get(F_REGDATE)), day_first)}
                    for col, val in fill.items():
                        if val:
                            conn.execute(f'UPDATE "case" SET {col}=? WHERE id=? AND ({col} IS NULL OR {col}=\'\')',
                                         (val, case_id))
                    dup = unlinked[0]
        else:
            dup = conn.execute('SELECT id FROM "case" WHERE candidate_id=? AND employer_id=? AND case_type_id=?',
                               (cid, emp_id, ctype)).fetchone()
        if dup:
            continue
        # the contract terms every other path starts a case with: per the case type's visa (a „3 месеца“ case is
        # a 3-month contract with 1 month probation, not 36/6) – case_pipeline.case_defaults
        ct_row = conn.execute("SELECT * FROM case_type WHERE id=?", (ctype,)).fetchone() if ctype else None
        terms = case_pipeline.case_defaults(case_pipeline.visa_type_for(ct_row))
        conn.execute(
            'INSERT INTO "case" (candidate_id, employer_id, position_id, case_type_id, status, reg_no, reg_date,'
            ' contract_months, probation_months, leave_days, extra_leave_days, notice_months, working_time, airtable_id)'
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, emp_id, pos_id, ctype, status, _text(rec.get(F_REGNO)),
             to_iso(_text(rec.get(F_REGDATE)), day_first), terms["contract_months"], terms["probation_months"],
             terms["leave_days"], terms["extra_leave_days"], terms["notice_months"],
             "пълно работно време", rec_id),
        )
        stats.cases_new += 1
    if dry_run:
        conn.rollback()
    else:
        conn.commit()
    return stats


def main(argv=None) -> int:
    from .db import connect, init_db
    from .app import default_data_dir

    p = argparse.ArgumentParser(description="Еднократен импорт на кандидати от Airtable")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--csv", type=Path, help="CSV файл, свален от Airtable")
    src.add_argument("--airtable", action="store_true", help="чете директно от Airtable (AIRTABLE_TOKEN)")
    p.add_argument("--base", default=os.environ.get("AIRTABLE_BASE", DEFAULT_BASE))
    p.add_argument("--table", default=os.environ.get("AIRTABLE_TABLE", DEFAULT_TABLE))
    p.add_argument("--data-dir", type=Path, default=None)
    p.add_argument("--dry-run", action="store_true", help="проба: показва какво ще стане, без да записва")
    p.add_argument("--profile-only", action="store_true",
                   help="без стари „случаи“: само профил и Справки (случай се прави при генериране)")
    p.add_argument("--date-format", choices=DATE_FORMATS, default=None,
                   help="редът на датите в CSV: dmy (ден/месец/година) или mdy (месец/ден/година); без него "
                        "се познава от данните, а ако не може – импортът спира")
    p.add_argument("--map", type=Path, default=None,
                   help='JSON: {"employers": {"Име от Airtable": <id на работодател> или "new"}}')
    args = p.parse_args(argv)

    if args.airtable:
        token = os.environ.get("AIRTABLE_TOKEN", "").strip()
        if not token:
            print("Задайте токена: set AIRTABLE_TOKEN=pat... (не го записвайте във файл)", file=sys.stderr)
            return 2
        records = fetch_airtable(token, args.base, args.table)
    else:
        records = read_csv(args.csv)
    print(f"Прочетени записи: {len(records)}")
    data_dir = args.data_dir or default_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    conn = connect(data_dir / "docautomate.db")
    init_db(conn)
    mapping = json.loads(args.map.read_text(encoding="utf-8")) if args.map else None
    try:
        stats = import_records(conn, records, mapping=mapping, dry_run=args.dry_run,
                               cases=not args.profile_only, date_format=args.date_format)
    except AmbiguousDates as exc:
        print(f"{exc} (--date-format dmy или --date-format mdy)", file=sys.stderr)
        return 4
    except ImportNeedsMapping as exc:
        print(exc, file=sys.stderr)
        example = {"employers": {k: v[0][0] for k, v in exc.suggestions.items()}}
        print("Пример за файл (id = същата фирма, \"new\" = нова): " + json.dumps(example, ensure_ascii=False),
              file=sys.stderr)
        return 3
    print(stats.summary())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
