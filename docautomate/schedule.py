"""Справки (График): statuses, delay thresholds and the computed "Addition info" values (задание 03, 06, 07)."""
from __future__ import annotations

import re
from datetime import date, datetime

from .grammar import parse_date

# The 11 statuses of the задание, in order.
STATUSES = (
    "Нов", "Изпратен легализация", "Готови документи", "Подаден Миграция", "Подаден АЗ",
    "Получено разрешение", "Интервю за виза", "Преминал интервю", "Получена виза",
    "Пристигане България", "Работещ",
)
# Statuses that existed in Airtable but are not in the задание. Kept so old records stay readable;
# no delay colour for them. Every one ends the worker's process (no residence extension, no insurance).
# „Приключил договор“ (client, 16.12.2026): the contract ran its full term; also the status of an earlier case
# closed when the worker comes back for a new season (app.case_edit, close_season).
EXTRA_STATUSES = ("Отказ", "Уволнен", "Избягал", "Приключил договор")
ALL_STATUSES = STATUSES + EXTRA_STATUSES

# Стаф Мениджмънт (the instance with DOCAUTOMATE_PORTAL_KEY=stafconsult): the leased worker's documents are
# apostilled, so its workers get „Подаден за апостил“ right after „Нов“ and the date column „Дата апостил“.
# Staff Consulting keeps the lists above unchanged. The helpers below give the lists of the running instance.
SM_INSTANCE = "stafconsult"
APOSTILLE_STATUS = "Подаден за апостил"
LEGALISATION_STATUS = "Изпратен легализация"
SM_DATE_FIELDS = (("apostille_date", "Дата апостил"),)

# задание раздел 07: (orange after more than N days, red after more than M days)
THRESHOLDS = {
    "Нов": (14, 21),
    "Изпратен легализация": (7, 14),
    # operator decision: the same expectation as legalisation until a different service level is given
    "Подаден за апостил": (7, 14),
    "Готови документи": (7, 14),
    "Подаден Миграция": (40, 60),
    "Подаден АЗ": (14, 20),
    "Получено разрешение": (14, 21),
    "Преминал интервю": (60, 90),
}

# Columns of the График that the team edits (задание раздел 03), in display order.
TEXT_FIELDS = (("in_no", "Входящ номер"), ("contact", "Контакт"),)
DATE_FIELDS = (
    ("filed_date", "Дата на входиране"),
    ("permit_date", "Получено разрешение Миграция"),
    ("visa_interview_date", "Интервю за виза"),
    ("visa_date", "Получена виза"),
    ("ticket_date", "Самолетен билет"),
    ("arrival_date", "Дата на пристигане"),
    ("migration_reg_date", "Регистрация Миграция"),
    ("lk_submit_date", "Подаване на ЛК"),
    ("lk_pickup_date", "Взимане на ЛК"),
    ("residence_until", "Срок на пребиваване"),
)
EDITABLE = dict(TEXT_FIELDS + DATE_FIELDS)

# Client, 29.11.2026: the columns of Справки (График) in her order. The same list is the order of the Excel
# and PDF exports. № stays frozen in front of Име and is not in the list; „Самолетен билет“ and „Срок на
# пребиваване“ were not in her list and stay at the end (operator decision). (key, header, kind, header hover)
GRID_COLUMNS = (
    ("name_cyr", "Име", "name", ""),
    ("employer", "Фирма", "chip", "Работодател. „Фирма“ е името на колоната в Airtable"),
    ("citizenship", "Държава", "chip", "Страна на произход. „Държава“ е името на колоната в Airtable"),
    ("position", "Позиция", "chip", "Длъжност. „Позиция“ е името на колоната в Airtable"),
    ("status", "Статус", "status", ""),
    ("visa_type", "Тип виза", "visa", ""),
    ("contact", "Контакт", "text", ""),
    ("days", "Дни в статус", "days",
     "Изчислено: дни, откакто работникът е в статуса. „Подаден Миграция“ (или „Подаден АЗ“, когато е първото "
     "подаване), „Получено разрешение“ и „Преминал интервю“ се броят от датата в своята колона; другите – от "
     "смяната на статуса в програмата"),
    ("delay", "Забавяне", "delay", "Изчислено: оранжево или червено, ако работникът стои в статуса по-дълго от позволеното"),
    ("res", "Дни до изтичане", "res", "Изчислено: дни до „Срок на пребиваване“"),
    ("in_no", "Входящ номер", "text", ""),
    ("filed_date", "Дата на входиране", "date", ""),
    ("permit_date", "Получено разрешение", "date", ""),
    ("visa_interview_date", "Интервю за виза", "date", ""),
    ("visa_date", "Получена виза", "date", ""),
    ("arrival_date", "Пристигане", "date", ""),
    ("migration_reg_date", "Регистрация Миграция", "date", ""),
    ("lk_submit_date", "Подаване на ЛК", "date", ""),
    ("lk_pickup_date", "Взимане на ЛК", "date", ""),
    ("assigned", "Отговорник (Assigned)", "assigned", ""),
    ("att_passport", "Паспорт и свидетелство", "att", ""),
    ("att_invitation", "Invitation Letter", "att", ""),
    ("att_documents", "Документи", "att", ""),
    ("att_permit", "Разрешение", "att", ""),
    ("att_insurance", "Мед.застраховка", "att", ""),
    ("att_visa_interview", "Интервю виза", "att", ""),
    ("att_nap", "НАП", "att", ""),
    ("name_lat", "Име лат", "plain", "Име на латиница. „Име лат“ е името на колоната в Airtable"),
    ("birth_date", "Дата на раждане", "plain_date", ""),
    ("passport_no", "Номер паспорт", "plain", "Номер на паспорт (името на колоната в Airtable)"),
    ("ticket_date", "Самолетен билет", "date", ""),
    ("residence_until", "Срок на пребиваване", "date", ""),
)
# columns that exist only in the program (not in the client's Airtable): the „Addition info“ shortcut


def sm_instance() -> bool:
    """True in the Стаф Мениджмънт instance."""
    from .portal import instance_key
    return instance_key() == SM_INSTANCE


def main_statuses() -> tuple:
    """The working statuses of the running instance, in order (SM: „Подаден за апостил“ after „Нов“, then
    from „Изпратен легализация“ on)."""
    if not sm_instance():
        return STATUSES
    return (STATUSES[0], APOSTILLE_STATUS) + STATUSES[STATUSES.index(LEGALISATION_STATUS):]


def worker_statuses() -> tuple:
    """Every status a worker can be set to in the running instance (main statuses plus the old extra ones)."""
    return main_statuses() + EXTRA_STATUSES


def date_fields() -> tuple:
    """The editable date columns of the running instance (SM adds „Дата апостил“)."""
    return DATE_FIELDS + (SM_DATE_FIELDS if sm_instance() else ())


def grid_columns() -> tuple:
    """The Справки columns of the running instance. SM: „Дата апостил“ right after the passport number (or
    right after „Статус“ when the grid has no passport column)."""
    if not sm_instance():
        return GRID_COLUMNS
    after = "passport_no" if any(c[0] == "passport_no" for c in GRID_COLUMNS) else "status"
    out = []
    for col in GRID_COLUMNS:
        out.append(col)
        if col[0] == after:
            out += [(k, label, "date", "") for k, label in SM_DATE_FIELDS]
    return tuple(out)


APP_ONLY = frozenset({"visa_date", "arrival_date", "migration_reg_date", "lk_submit_date", "lk_pickup_date",
                      "days", "delay", "res"})

# задание раздел 08: days left until „Срок на пребиваване“
RESIDENCE_BANDS = (("red", 0, 60), ("orange", 61, 90), ("yellow", 91, 120))


# A stored value is the day, then either nothing, a dot tail or a time:
#   day [whitespace dots]                          - the tail parse_date strips itself („01.12.2026 .“)
#   day [T or space]HH:MM[:SS[.ffffff]][Z|±HH[:]MM] - „T“ only after a yyyy-mm-dd day (checked in _day)
# The day part has no ASCII space and no „T“; it goes to grammar.parse_date, which holds every day rule.
# re.ASCII: the time takes only the digits 0-9; the dot tail's whitespace stays Unicode, as str.strip is.
_DAY_TIME = re.compile(
    r"(?P<day>[^\sT]+)"
    r"(?:(?P<tail>(?u:\s)+\.+)"
    r"|(?P<sep>[T ])(?P<h>\d{2}):(?P<m>\d{2})(?::(?P<s>\d{2})(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}(?::?\d{2})?)?)?",
    re.ASCII)
_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)


def _day(value) -> date | None:
    """A stored date as a day, for Справки and the process (pipeline). The text must be a day in a form
    grammar.parse_date accepts at input (dd.mm.yyyy, dd/mm/yyyy, dd-mm-yyyy, yyyy-mm-dd, a trailing dot, also
    after spaces), or a day optionally followed by a time (space HH:MM[:SS[.ffffff]][zone], ASCII digits) -
    „T“ instead of the space only after a yyyy-mm-dd day, so an ISO timestamp is one such form. A dot tail
    and a time are not combined. The day itself is read only by parse_date (year >= 1900, four-digit year,
    a real calendar day), so the two cannot drift apart; anything else after the day is refused, never cut off. Never raises: what is
    refused is None here. Other date readers still exist (reports.parse_day, the insurance reader). None when
    empty or unreadable."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    match = _DAY_TIME.fullmatch(str(value).strip())
    if not match:
        return None
    if match["sep"] == "T" and not _ISO_DAY.fullmatch(match["day"]):
        return None
    if match["h"] is not None and not (int(match["h"]) < 24 and int(match["m"]) < 60
                                       and (match["s"] is None or int(match["s"]) < 60)):
        return None
    try:
        iso = parse_date(match["day"])
    except ValueError:
        return None
    return date.fromisoformat(iso) if iso else None


# The last time a worker was MOVED into their current status (a status_history row with a previous status; the
# row an import writes for the first status has old_status ''). Add it to a worker query as `status_entered_at`
# (the alias of the candidate table is `ca`) so that a return to „Нов“ restarts the clock (battery D7-02).
STATUS_ENTERED_SQL = ("(SELECT max(h.changed_at) FROM status_history h WHERE h.candidate_id=ca.id"
                      " AND h.new_status=ca.status AND h.old_status<>'' AND h.deleted_at IS NULL) AS status_entered_at")


def status_start(status: str, status_changed_at, created_at, entered_at=None) -> date | None:
    """Day the status was set in the program: creation for „Нов“ (for workers from Airtable, their creation
    there), else the manual change. A worker moved BACK to „Нов“ (entered_at: the history row of that move)
    counts from that move, not from creation. A deleted worker's history is tagged and never read as entered_at
    (STATUS_ENTERED_SQL, db.retire_status_history), so a later worker on the reused id is not affected."""
    if status == "Нов":
        return _day(entered_at) or _day(created_at) or _day(status_changed_at)
    return _day(status_changed_at) or _day(created_at)


def days_in_status(status, status_changed_at, created_at, today: date | None = None,
                   entered_at=None) -> int | None:
    """Days since the status was set in the program (the „Без движение“ warning counts this)."""
    start = status_start(status, status_changed_at, created_at, entered_at)
    if start is None:
        return None
    return ((today or date.today()) - start).days


# Client, 29.11.2026: for these statuses the delay counts from the date typed in the column (the day it
# really happened), not from the day the status was switched in the program. The workers that came from
# Airtable all had their status set on the import day, so their real waiting time is only in these dates.
DATE_CLOCK = {"Получено разрешение": "permit_date", "Преминал интервю": "visa_interview_date"}
FILING_STATUSES = ("Подаден Миграция", "Подаден АЗ")


def clock_column(status: str, visa_type: str = "") -> str:
    """The date column the delay of `status` counts from, or '' when it counts from the status change.
    „Дата на входиране“ records the worker's FIRST filing (Миграция; АЗ on a path without Миграция, as the
    3-month visa): only that filing status counts from it. The second filing has no date column."""
    if status in DATE_CLOCK:
        return DATE_CLOCK[status]
    if status in FILING_STATUSES:
        from .pipeline import path_for   # pipeline imports this module
        first = next((s for s in path_for(visa_type) if s in FILING_STATUSES), "")
        return "filed_date" if status == first else ""
    return ""


def _get(row, key):
    try:
        return row[key]
    except (KeyError, IndexError):
        return None


def clock_start(row, today: date | None = None) -> tuple[date | None, str]:
    """(day the delay clock starts, the column it came from or ''). The column date wins when filled in and
    not in the future; otherwise the day the status was set in the program."""
    col = clock_column(row["status"] or "", _get(row, "visa_type") or "")
    day = _day(_get(row, col)) if col else None
    if day and day <= (today or date.today()):
        return day, col
    return status_start(row["status"], row["status_changed_at"], row["created_at"],
                        _get(row, "status_entered_at")), ""


def delay(status: str, days: int | None) -> str:
    """'red', 'orange' or '' (задание 07: strictly more than the threshold; red wins)."""
    if days is None or status not in THRESHOLDS:
        return ""
    orange, red = THRESHOLDS[status]
    if days > red:
        return "red"
    if days > orange:
        return "orange"
    return ""


def days_over(status: str, days: int | None, colour: str) -> int:
    """Days past the threshold of the given colour, for sorting the daily report."""
    if not colour or days is None:
        return 0
    orange, red = THRESHOLDS[status]
    return days - (red if colour == "red" else orange)


def residence_days(residence_until, today: date | None = None) -> int | None:
    end = _day(residence_until)
    return None if end is None else (end - (today or date.today())).days


def residence_band(days: int | None) -> str:
    """'red' / 'orange' / 'yellow', 'expired' for past dates, 'none' without a date, '' when far away."""
    if days is None:
        return "none"
    if days < 0:
        return "expired"
    for name, lo, hi in RESIDENCE_BANDS:
        if lo <= days <= hi:
            return name
    return ""


def addition_info(row, today: date | None = None) -> dict:
    """The automatic "Addition info" values for one worker row."""
    start, col = clock_start(row, today)
    d = None if start is None else ((today or date.today()) - start).days
    colour = delay(row["status"], d)
    rd = residence_days(row["residence_until"], today)
    return {
        "created": _day(row["created_at"]),
        "status_changed": _day(row["status_changed_at"]),
        "status_start": start,
        "clock": col,
        "days_in_status": d,
        "delay": colour,
        "days_over": days_over(row["status"], d, colour),
        "residence_days": rd,
        "residence_band": residence_band(rd),
    }


# ---------------------------------------------------------------- Airtable-like colour chips (Справки)
# Airtable's light palette (approximate hex values of its select-option colours). Statuses and visa types use
# the colours of the client's own Airtable base; other values (company, country, position) get a stable colour
# from their name, so the same company always has the same colour.
AT_PALETTE = {
    "blueLight2": "#cfdfff", "cyanLight2": "#d0f0fd", "tealLight2": "#c2f5e9", "greenLight2": "#d1f7c4",
    "yellowLight2": "#ffeab6", "orangeLight2": "#fee2d5", "redLight2": "#ffdce5", "pinkLight2": "#ffdaf6",
    "purpleLight2": "#ede2fe", "grayLight2": "#eeeeee",
    "blueLight1": "#9cc7ff", "orangeLight1": "#ffa981", "redBright": "#f82b60",
}
STATUS_COLOR = {
    "Нов": "yellowLight2", "Изпратен легализация": "blueLight2", "Подаден за апостил": "pinkLight2",
    "Готови документи": "tealLight2",
    "Подаден Миграция": "cyanLight2", "Подаден АЗ": "blueLight2", "Получено разрешение": "orangeLight1",
    "Интервю за виза": "orangeLight2", "Преминал интервю": "redLight2", "Получена виза": "grayLight2",
    "Пристигане България": "purpleLight2", "Работещ": "greenLight2", "Отказ": "redBright",
    "Уволнен": "cyanLight2", "Избягал": "tealLight2", "Приключил договор": "grayLight2",
}
VISA_COLOR = {"3 години": "greenLight2", "1 година": "blueLight2", "Удължаване": "cyanLight2",
              "3 месеца": "tealLight2"}
_ROTATION = ("blueLight2", "cyanLight2", "tealLight2", "greenLight2", "yellowLight2", "orangeLight2",
             "redLight2", "pinkLight2", "purpleLight2", "grayLight2")


def chip_color(value, kind: str = "") -> str:
    """Background colour (hex) for a value shown as a chip."""
    if not value:
        return ""
    if kind == "status" and value in STATUS_COLOR:
        name = STATUS_COLOR[value]
    elif kind == "visa" and value in VISA_COLOR:
        name = VISA_COLOR[value]
    else:
        import zlib
        name = _ROTATION[zlib.crc32(str(value).encode("utf-8")) % len(_ROTATION)]
    return AT_PALETTE[name]


def chip_ink(bg: str) -> str:
    """Text colour that stays readable on the chip (white only on the strong red)."""
    return "#ffffff" if bg == AT_PALETTE["redBright"] else "#1d1f25"
