"""Pipeline of a worker: „Следваща стъпка“ (next step).

The задание (03) says the status changes only by hand. The pipeline keeps that rule: nothing moves
by itself. When staff press „Следваща стъпка“, the app checks what the next status needs, shows
what is missing, generates the documents when the step calls for it, and only then sets the
status (as a manual change, with history).

Everything below marked DEFAULT is a choice the задание leaves open (see docs/pipeline.md). The
tables are plain data, so a default is changed in one place.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from . import schedule as sched
from .grammar import days_bg

# DEFAULT: the path of each visa type through the 11 statuses of the задание.
PATHS = {
    "3 години": sched.STATUSES,
    "1 година": sched.STATUSES,
    # Seasonal work up to 90 days goes through the Employment Agency, not a Migration permit.
    "3 месеца": tuple(s for s in sched.STATUSES if s != "Подаден Миграция"),
    # The worker is already in Bulgaria: no legalisation, visa or arrival.
    "Удължаване": ("Нов", "Готови документи", "Подаден Миграция", "Подаден АЗ", "Получено разрешение", "Работещ"),
}
FILING_STATUSES = sched.FILING_STATUSES

# a1: case families. `sc` is Staff Consulting and uses PATHS unchanged. `sm` is Staff Management:
# the leased worker's documents are legalised by apostille before the same permit/visa chain.
FAMILY_SC = "sc"
FAMILY_SM = "sm"
FAMILY_LABELS = {FAMILY_SC: "Стаф Консултинг", FAMILY_SM: "Стаф Мениджмънт"}
APOSTILLE_STATUS = sched.APOSTILLE_STATUS
LEGALISATION_STATUS = sched.LEGALISATION_STATUS


def _with_apostille(path: tuple) -> tuple:
    return tuple(APOSTILLE_STATUS if s == LEGALISATION_STATUS else s for s in path)


SM_PATHS = {
    "3 години": _with_apostille(PATHS["3 години"]),
    "1 година": _with_apostille(PATHS["1 година"]),
    # Seasonal/extension SM cases do not pass through the original legalisation step, so they do
    # not get an apostille stage either; this can be changed here when a future batch needs it.
    "3 месеца": PATHS["3 месеца"],
    "Удължаване": PATHS["Удължаване"],
}
FAMILY_PATHS = {FAMILY_SC: PATHS, FAMILY_SM: SM_PATHS}
FAMILY_THRESHOLDS = {
    FAMILY_SC: sched.THRESHOLDS,
    # Apostille starts from the same operational expectation as legalisation until the operator
    # supplies a different statutory/business service level.
    FAMILY_SM: {**sched.THRESHOLDS, APOSTILLE_STATUS: sched.THRESHOLDS[LEGALISATION_STATUS]},
}
ENTRY_STATUSES = (LEGALISATION_STATUS, APOSTILLE_STATUS)


def thresholds_for(family: str = FAMILY_SC) -> dict:
    return FAMILY_THRESHOLDS[family_key(family)]

# DEFAULT: upcoming dates shown as deadlines, and how far ahead.
UPCOMING_DAYS = 14
UPCOMING = (("visa_interview_date", "Интервю за виза"), ("ticket_date", "Самолетен билет"),
            ("arrival_date", "Пристигане"), ("lk_submit_date", "Подаване на ЛК"),
            ("lk_pickup_date", "Взимане на ЛК"))
PASSPORT_WARN_DAYS = 180  # DEFAULT: warn when the passport expires within six months
STALL_DAYS = 3            # Xel, 26.11.2026: warn after 3 days without movement (in the app only)


def family_key(family: str | None) -> str:
    return family if family in FAMILY_PATHS else FAMILY_SC


def stalled_days(w: dict, today: date | None = None, *, family: str = FAMILY_SC) -> int | None:
    """Days without a status change when that is STALL_DAYS or more and the worker still has a next step."""
    if not next_status(w.get("status") or "", w.get("visa_type") or "", family=family):
        return None
    d = sched.days_in_status(w.get("status"), w.get("status_changed_at"), w.get("created_at"), today,
                             w.get("status_entered_at"))
    return d if d is not None and d >= STALL_DAYS else None


def instance_family() -> str:
    """The case family of the running instance: Стаф Мениджмънт walks the apostille path."""
    return FAMILY_SM if sched.sm_instance() else FAMILY_SC


def family_for(status: str, visa_type: str, family: str | None = None) -> str:
    """The path family of one worker: the running instance's (or the given) family when the worker's status is on
    that path, else Стаф Консултинг. On SM a worker can still be in „Изпратен легализация“, which only the SC path
    has (REP-1). The dashboard and the worker profile both use this, so they show the same next step."""
    family = family_key(family or instance_family())
    return family if (status or "") in path_for(visa_type or "", family) else FAMILY_SC


def stalled(rows, today: date | None = None, family: str | None = None) -> list[dict]:
    """Workers without movement for STALL_DAYS or more, longest first (dashboard list). The path is the one of
    the running instance unless `family` is given, so SM's „Подаден за апостил“ has its next step (D8-09); a
    status that path does not have falls back to the SC path (family_for)."""
    out = []
    for r in rows:
        fam = family_for(r["status"], r["visa_type"], family)
        if (n := stalled_days(dict(r), today, family=fam)) is not None:
            out.append({"r": r, "days": n, "next": next_status(r["status"], r["visa_type"], fam)})
    return sorted(out, key=lambda x: -x["days"])


@dataclass
class Check:
    ok: bool
    text: str
    hard: bool = True          # a failed hard check blocks the step; a soft one only warns
    link: str = ""             # where to fix it (anchor or URL), filled in by the view
    blank: bool = False        # a template field that will print as „……“ (shown folded)
    miss: str = ""             # wording when the check fails, if different from `text`
    auto: bool = False         # required by „Пусни процеса“ (the one-click run) even when soft for the button

    @property
    def stops_run(self) -> bool:
        return not self.ok and (self.hard or self.auto)

    @property
    def label(self) -> str:
        return self.text if self.ok or not self.miss else self.miss


@dataclass
class Step:
    current: str
    path: tuple
    next: str | None
    checks: list = field(default_factory=list)
    generate: bool = False     # the step generates the documents of the visa type
    note: str = ""
    manual: str = ""           # why the one-click run stops here: no data shows the step happened

    @property
    def run_blockers(self) -> list:
        """Checks that stop „Пусни процеса“ at this step."""
        return [c for c in self.checks if c.stops_run]

    @property
    def blocked(self) -> bool:
        return any(not c.ok and c.hard for c in self.checks)

    @property
    def warnings(self) -> list:
        return [c for c in self.checks if not c.ok and not c.hard]


def path_for(visa_type: str, family: str = FAMILY_SC) -> tuple:
    paths = FAMILY_PATHS[family_key(family)]
    return paths.get(visa_type or "", paths.get("3 години", sched.STATUSES))


def next_status(status: str, visa_type: str, family: str = FAMILY_SC) -> str | None:
    path = path_for(visa_type, family)
    if status not in path:
        return None
    i = path.index(status)
    return path[i + 1] if i + 1 < len(path) else None


def _any_day(value) -> date | None:
    """A stored date in ISO or in Bulgarian dd.mm.yyyy form (REP-4: a future dd.mm.yyyy date is not proof)."""
    d = sched._day(value)
    if d is None and value:
        try:
            d = datetime.strptime(str(value).strip()[:10], "%d.%m.%Y").date()
        except ValueError:
            return None
    return d


def _filled(w, key) -> bool:
    return bool((w.get(key) or "").strip()) if isinstance(w.get(key), str) else w.get(key) is not None


def plan_step(w: dict, *, attachments: set, doc_plan: dict | None, position: dict | None,
              iso3: str = "", today: date | None = None, family: str = FAMILY_SC) -> Step:
    """What „Следваща стъпка“ would do for worker `w` now. Pure: reads only what it is given."""
    today = today or date.today()
    family = family_key(family)
    visa = w.get("visa_type") or ""
    status = w.get("status") or "Нов"
    path = path_for(visa, family)
    step = Step(status, path, next_status(status, visa, family))
    if status not in path:
        step.note = (f"Статус „{status}“ е извън процеса за тип виза „{visa or '—'}“."
                     " Сменете статуса ръчно от графика.")
        return step
    if step.next is None:
        step.note = "Работникът е на последния етап. Следете срока на пребиваване."
        return step
    nxt, c = step.next, step.checks

    def need(key, label, hard=True, link=None, auto=False):
        link = link or (f"#s-{key}" if key in sched.EDITABLE else "#schedule")
        c.append(Check(_filled(w, key), f"Попълнено: {label}", hard, link, miss=f"Не е попълнено: {label}",
                       auto=auto))

    def happened(key, label, hard=True, auto=False):
        """A date that proves a past event: filled in and not in the future (a planned date is not proof)."""
        link = f"#s-{key}" if key in sched.EDITABLE else "#schedule"
        d = _any_day(w.get(key))
        ok = _filled(w, key) and (d is None or d <= today)
        miss = (f"Датата „{label}“ е в бъдещето – събитието още не е станало" if _filled(w, key)
                else f"Не е попълнено: {label}")
        c.append(Check(ok, f"Попълнено: {label}", hard, link, miss=miss, auto=auto))

    def attach(cat, label, hard=False, auto=False):
        c.append(Check(cat in attachments, f"Прикачен файл: {label}", hard, "#attachments",
                       miss=f"Няма прикачен файл: {label}", auto=auto))

    if nxt in ENTRY_STATUSES:
        need("visa_type", "Тип виза", link="#cand-form")
        need("employer_id", "Работодател", link="#cand-form")
        need("position_id", "Длъжност", link="#cand-form")
        attach("passport", "Паспорт и свидетелство за съдимост", auto=True)
    elif nxt == "Готови документи":
        need("visa_type", "Тип виза", link="#cand-form")
        need("employer_id", "Работодател", link="#cand-form")
        need("position_id", "Длъжност", link="#cand-form")
        pos = position or {}
        if visa != "3 месеца":
            text = ((pos.get("obosnovka_ext") or pos.get("obosnovka")) if visa == "Удължаване"
                    else pos.get("obosnovka"))
            c.append(Check(bool((text or "").strip()), "Обосновката на длъжността е написана", True, "position-ai",
                           miss="Обосновката на длъжността е празна (напишете я в длъжността)"))
        c.append(Check(bool((pos.get("dh_duties") or "").strip()), "Длъжностната характеристика е написана",
                       True, "position-ai", miss="Длъжностната характеристика е празна (напишете я в длъжността)"))
        if doc_plan is not None:
            if doc_plan.get("error"):
                c.append(Check(False, doc_plan["error"], True, "#documents"))
            for t in doc_plan.get("templates", []):
                miss = [label for _, label in t["missing"]]
                c.append(Check(not miss, f"„{t['t']['name']}“: " + ("всички данни са попълнени" if not miss else
                               "липсва " + ", ".join(miss[:6]) + (" …" if len(miss) > 6 else "")
                               ), False, "#documents", blank=True))
        step.generate = True
    elif nxt in FILING_STATUSES and not any(s in FILING_STATUSES for s in path[:path.index(nxt)]):
        # the first filing of this path: the incoming number and date are known now
        need("in_no", "Входящ номер")
        happened("filed_date", "Дата на входиране")
        step.generate = True   # the control sheet carries the incoming number
    elif nxt in FILING_STATUSES:
        # DEFAULT: no field records the filing at the Employment Agency, so the run asks a person
        step.manual = (f"Няма поле, от което програмата да разбере, че работникът е „{nxt}“. Натиснете „Следваща стъпка: {nxt}“,"
                       " когато е направено, и пуснете процеса пак.")
    elif nxt == "Получено разрешение":
        happened("permit_date", "Получено разрешение Миграция")
        attach("permit", "Разрешение Миграция")
    elif nxt == "Интервю за виза":
        need("visa_interview_date", "Интервю за виза")
        attach("insurance", "Медицинска застраховка")
        if visa == "3 години" and iso3 in ("IND", "NPL"):
            attach("invitation", "Invitation Letter")
        attach("visa_interview", "Документи интервю виза")
    elif nxt == "Преминал интервю":
        d = sched._day(w.get("visa_interview_date"))
        c.append(Check(bool(d and d <= today), "Датата на интервюто за виза е минала", False, "#s-visa_interview_date",
                       miss="Датата на интервюто за виза още не е минала или липсва", auto=True))
    elif nxt == "Получена виза":
        happened("visa_date", "Получена виза")
    elif nxt == "Пристигане България":
        happened("arrival_date", "Дата на пристигане")
        need("ticket_date", "Самолетен билет", hard=False)
    elif nxt == "Работещ":
        if visa == "Удължаване":
            need("residence_until", "Срок на пребиваване", hard=False, auto=True)
        else:
            happened("migration_reg_date", "Регистрация Миграция", hard=False, auto=True)
            attach("nap", "НАП")
    return step


def deadlines(w: dict, today: date | None = None, *, family: str = FAMILY_SC) -> list[tuple[str, str, str]]:
    """(level, text, anchor) for the deadlines panel: level is 'red', 'orange', 'yellow' or ''."""
    today = today or date.today()
    family = family_key(family)
    out = []
    info = sched.addition_info(w, today)
    status = w.get("status") or ""
    thresholds = thresholds_for(family)
    if status in thresholds and info["days_in_status"] is not None:
        orange, red = thresholds[status]
        d = info["days_in_status"]
        colour = "red" if d > red else ("orange" if d > orange else "")
        if colour == "red":
            out.append(("red", f"{d} {days_bg(d)} в „{status}“: над червения праг ({red} {days_bg(red)}).",
                        "#schedule"))
        elif colour == "orange":
            out.append(("orange", f"{d} {days_bg(d)} в „{status}“: над оранжевия праг ({orange}); червено след {red}.",
                        "#schedule"))
        else:
            out.append(("", f"{d} {days_bg(d)} в „{status}“; оранжево след {orange}.", "#schedule"))
    stall = stalled_days(w, today, family=family)
    if stall is not None:
        out.insert(0, ("orange", f"Без движение {stall} {days_bg(stall)} (предупреждение след {STALL_DAYS}). "
                                 f"Следващата стъпка е"
                                 f" „{next_status(status, w.get('visa_type') or '', family)}“.", "#pipeline"))
    for key, label in UPCOMING:
        day = sched._day(w.get(key))
        if day and today <= day <= today + timedelta(days=UPCOMING_DAYS):
            left = (day - today).days
            when = "днес" if left == 0 else ("утре" if left == 1 else f"след {left} {days_bg(left)}")
            out.append(("orange" if left <= 2 else "", f"{label}: {day:%d.%m.%Y} ({when}).", "#schedule"))
    exp = sched._day(w.get("passport_expiry"))
    if exp:
        left = (exp - today).days
        if left < 0:
            out.append(("red", f"Паспортът е изтекъл на {exp:%d.%m.%Y}.", "#cand-form"))
        elif left <= PASSPORT_WARN_DAYS:
            out.append(("orange", f"Паспортът изтича на {exp:%d.%m.%Y} (след {left} {days_bg(left)}).", "#cand-form"))
    rd, band = info["residence_days"], info["residence_band"]
    if rd is not None:
        if rd < 0:
            out.append(("red", "Срокът на пребиваване е изтекъл.", "#schedule"))
        elif band in ("red", "orange", "yellow"):
            out.append((band, f"Пребиваването изтича след {rd} {days_bg(rd)}. Помислете за удължаване.", "#schedule"))
    return out
