"""Worker status for leasing (spec 4.3), derived on read; working days. Pure: no database, no clock.

Nothing here is stored (docs/leasing.md, D4): the status follows from the documents stage, the reservations,
the assignments and the manual „Неактивен“ flag every time it is asked, so it cannot go stale and an expired
reservation frees the worker without any timer.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

# (male, female, unknown gender) — the gendered words of the statuses
WORDS = {
    "free": ("Свободен", "Свободна", "Свободен/а"),
    "reserved": ("Резервиран", "Резервирана", "Резервиран/а"),
    "inactive": ("Неактивен", "Неактивна", "Неактивен/а"),
    "planned": ("Назначен", "Назначена", "Назначен/а"),
    "born": ("роден", "родена", "роден/а"),
}

# order of the status filter in the portal and in staff lists
LABELS = {"free": "Свободни", "working": "На работа", "planned": "Назначени", "reserved": "Резервирани",
          "preparing": "Подготовка документи", "inactive": "Неактивни"}


def word(key: str, gender: str) -> str:
    male, female, either = WORDS[key]
    return male if gender == "M" else female if gender == "F" else either


def d(value) -> date | None:
    if not value:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def bg(day: date | None) -> str:
    return day.strftime("%d.%m.%Y") if day else ""


# ---------------------------------------------------------------- working days

def is_working_day(day: date, holidays=frozenset()) -> bool:
    return day.weekday() < 5 and day not in holidays


def add_working_days(start: date, n: int, holidays=frozenset()) -> date:
    """The n-th working day after `start` (start itself does not count). n <= 0 gives `start`."""
    day, left = start, max(0, int(n))
    while left:
        day += timedelta(days=1)
        if is_working_day(day, holidays):
            left -= 1
    return day


def end_of_period(start: date, n: int, unit: str) -> date:
    """Last day of a period of n weeks or n calendar months starting on `start` (inclusive)."""
    if unit == "weeks":
        return start + timedelta(days=7 * n - 1)
    month = start.month - 1 + n
    year, month = start.year + month // 12, month % 12 + 1
    # the day before the same day n months later; when that month is shorter (31.01 + 1 month), its last day
    try:
        return date(year, month, start.day) - timedelta(days=1)
    except ValueError:
        nxt = date(year + (month == 12), month % 12 + 1, 1)
        return nxt - timedelta(days=1)


# ---------------------------------------------------------------- status

# The shortest period a reservation can ask for (lease_reserve.DURATIONS: 1 week = 7 days; a test keeps the two
# equal). A gap between assignments shorter than this fits no reservation, so it is not a day the worker can start.
MIN_PERIOD_DAYS = 7


def first_fit(busy, frm: date, days: int = MIN_PERIOD_DAYS) -> date | None:
    """The first day from `frm` on where `days` days in a row clash with no busy (start, end|None) span: the same
    test period_conflict() applies to a reservation. None when an open-ended span blocks every such period."""
    day = frm
    while True:
        last = day + timedelta(days=days - 1)
        clash = [e for s, e in busy if s <= last and (e is None or e >= day)]
        if not clash:
            return day
        if any(e is None for e in clash):
            return None
        day = max(clash) + timedelta(days=1)


def free_until(busy, start: date) -> date | None:
    """The last free day from `start` on: the day before the first busy (start, end|None) span that is not over
    by `start`. Earlier than `start` when a span covers `start` itself. None: no booking after `start`."""
    nxt = [s for s, e in busy if e is None or e >= start]
    return min(nxt) - timedelta(days=1) if nxt else None


def longest_fit(busy, start: date, durations, cap=None):
    """The (unit, n) of `durations` with the latest end whose period from `start` clashes with no busy span (the
    test period_conflict() applies), never longer than `cap` (a (unit, n), the form's usual default); None when
    not even the shortest fits (battery LEASING-2). lease-runway.js repeats this rule."""
    limit = end_of_period(start, cap[1], cap[0]) if cap else None
    best = None
    for unit, n in durations:
        end = end_of_period(start, n, unit)
        if limit and end > limit:
            continue
        if any(s <= end and (e is None or e >= start) for s, e in busy):
            continue
        if best is None or end > best[0]:
            best = (end, unit, n)
    return (best[1], best[2]) if best else None


@dataclass(frozen=True)
class Status:
    key: str                       # free | working | planned | reserved | preparing | inactive
    label: str                     # what the screen prints, gendered and with its date
    reservable: bool
    preliminary: bool = False      # a reservation now is a preliminary one (documents still in preparation)
    free_from: date | None = None  # first day a new assignment may start; None = not known (open assignment)
    until: date | None = None      # end of the current assignment / of the hold
    arrival: date | None = None    # expected arrival while documents are in preparation
    busy: tuple = ()               # (start, end|None) of current and future assignments, for the period check
    held: bool = False             # a pending reservation by an employer holds the worker (battery S6-07)


def effective_end(end, terminated_on):
    end, term = d(end), d(terminated_on)
    if term and (end is None or term < end):
        return term
    return end


def derive(*, today: date, gender: str = "", stage: str = "", arrival=None, residence_until=None,
           inactive: bool = False, docs_ready_stages=(), inactive_stages=(), assignments=(),
           pending_hold_until=None) -> Status:
    """`assignments`: (start, end_or_None) of every assignment of the worker, terminations already applied.
    `pending_hold_until`: the hold day of a pending reservation, if there is one (an expired one is ignored)."""
    if inactive or (stage and stage in inactive_stages) or (d(residence_until) and d(residence_until) < today):
        return Status("inactive", word("inactive", gender), False)
    # by start, an open end last: two spans on one day must not compare None with a date
    spans = sorted(((d(s), d(e)) for s, e in assignments if d(s)), key=lambda se: (se[0], se[1] or date.max))
    busy = tuple((s, e) for s, e in spans if e is None or e >= today)
    # first free day from today on, walking through back-to-back assignments
    free_from, moved = today, True
    while moved and free_from is not None:
        moved = False
        for s, e in busy:
            if s <= free_from and (e is None or e >= free_from):
                free_from = None if e is None else e + timedelta(days=1)
                moved = True
                break
    hold = d(pending_hold_until)
    held = bool(hold and hold >= today)
    # the first day a reservation of the shortest period fits (S6-01): what the card offers and the check accepts
    fits = first_fit(busy, today)
    current = next(((s, e) for s, e in busy if s <= today), None)
    if current:
        s, e = current
        until = None if free_from is None else free_from - timedelta(days=1)
        label = f"На работа до {bg(until)}" if until else "На работа"
        return Status("working", label, fits is not None and not held, free_from=fits, until=until, busy=busy,
                      held=held)
    if held:
        return Status("reserved", f"{word('reserved', gender)} до {bg(hold)}", False, until=hold, busy=busy,
                      held=True)
    if busy:
        s, e = busy[0]
        label = f"{word('planned', gender)} от {bg(s)}" + (f" до {bg(e)}" if e else "")
        return Status("planned", label, fits is not None, free_from=fits, until=e, busy=busy)
    if stage not in docs_ready_stages:
        arr = d(arrival)
        if arr and arr < today:   # an expected arrival that has passed is out of date: not known, not a start day
            arr = None
        label = "Подготовка документи" + (f" · пристига ~{bg(arr)}" if arr else "")
        return Status("preparing", label, True, preliminary=True, free_from=today, arrival=arr, busy=busy)
    return Status("free", word("free", gender), True, free_from=today, busy=busy)


def period_conflict(status: Status, start: date, end: date) -> tuple | None:
    """The assignment (start, end) a requested period [start, end] would overlap, if any."""
    for s, e in status.busy:
        if s <= end and (e is None or e >= start):
            return (s, e)
    return None


def age(birth, today: date) -> int | None:
    b = d(birth)
    if not b:
        return None
    return today.year - b.year - ((today.month, today.day) < (b.month, b.day))
