"""Stage 2 of leasing: assignments, worked hours, confirmation and lock, extensions, ratings, notices.

Spec 4.5, 5.1, 5.2; docs/leasing.md §2–§4. An assignment is the A2 row (`a2_assignment`) plus the leasing terms
(`a3_assignment`). Its status (Планирано, Активно, Приключило, Прекратено) is derived from the dates on every
read. Hours are stored per assignment, day and hour type (`a3_hours`); the employer confirms a week or a month
(`a3_hours_period`), and a confirmed day is locked: the employer can no longer change it, staff can, but only
with a reason, which goes into the journal with the change.

Worker names come through `lease_source` (the only reader of worker data). Hours are summed as Decimal; money
is not computed here (Stage 3, `lease_calc.py`).
"""
from __future__ import annotations

import calendar
import io
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from . import grammar, lease_db, lease_reserve, lease_source, lease_status

ASSIGNMENT_STATUSES = {"planned": "Планирано", "active": "Активно", "finished": "Приключило",
                       "terminated": "Прекратено"}
PERIOD_KINDS = {"week": "седмица", "month": "месец"}
PERIOD_STATUSES = {"open": "Чака потвърждение", "confirmed": "Потвърдени", "disputed": "Има несъответствие"}
EXTENSION_STATUSES = {"pending": "Чака решение", "approved": "Одобрено", "refused": "Отказано"}
MAX_DAY_HOURS = Decimal("24")

_ASSIGNMENTS = """
SELECT a.id, a.candidate_id, a.employer_id, a.client_employer_id, a.position_title, a.start_date, a.end_date,
       a.notes, t.assignment_id IS NOT NULL AS leasing, coalesce(t.site, '') AS site,
       coalesce(t.work_from, '') AS work_from, coalesce(t.work_to, '') AS work_to,
       coalesce(t.pay_rate, '') AS pay_rate, coalesce(t.bill_rate, '') AS bill_rate, t.terminated_on,
       coalesce(t.terminated_reason, '') AS terminated_reason, t.contract_id, t.reservation_id, t.rate_invited_at,
       coalesce(cl.name, eor.name) AS client_name, eor.name AS eor_name
FROM a2_assignment a
LEFT JOIN a3_assignment t ON t.assignment_id = a.id
LEFT JOIN employer cl ON cl.id = a.client_employer_id
LEFT JOIN employer eor ON eor.id = a.employer_id
"""


# ---------------------------------------------------------------- dates

def month_of(value, today: date) -> str:
    """'YYYY-MM' from a query value; anything else gives the current month."""
    try:
        return datetime.strptime(str(value or ""), "%Y-%m").strftime("%Y-%m")
    except ValueError:
        return today.strftime("%Y-%m")


def month_bounds(ym: str) -> tuple[date, date]:
    y, m = (int(x) for x in ym.split("-"))
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def shift_month(ym: str, n: int) -> str:
    y, m = (int(x) for x in ym.split("-"))
    m += n
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


def week_bounds(day: date) -> tuple[date, date]:
    start = day - timedelta(days=day.weekday())
    return start, start + timedelta(days=6)


def period_bounds(kind: str, start: date) -> tuple[date, date]:
    if kind == "week":
        return week_bounds(start)
    return month_bounds(start.strftime("%Y-%m"))


def days(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def confirm_deadline(conn, ym: str) -> date:
    """The employer confirms a month's hours by this day (setting „hours_confirm_days“ after the month)."""
    return month_bounds(ym)[1] + timedelta(days=lease_db.int_setting(conn, "hours_confirm_days"))


# ---------------------------------------------------------------- assignments

def status_of(start: date | None, end: date | None, terminated_on, today: date) -> str:
    term = lease_status.d(terminated_on)
    if term is not None and term < today:
        return "terminated"
    eff = lease_status.effective_end(end, terminated_on)
    if start and today < start:
        return "planned"
    if eff is not None and eff < today:
        return "finished"
    return "active"


def assignments(conn, today: date, *, client_id=None, ids=None, leasing_only=False, overlapping=None) -> list[dict]:
    """Assignment rows with the worker (through lease_source), dates and derived status.
    overlapping=(start, end): only those that touch the period."""
    sql, args, where = _ASSIGNMENTS, [], []
    if client_id is not None:
        where.append("a.client_employer_id=?")
        args.append(client_id)
    if ids is not None:
        ids = [int(i) for i in ids]
        if not ids:
            return []
        where.append(f"a.id IN ({','.join('?' * len(ids))})")
        args += ids
    if leasing_only:
        where.append("t.assignment_id IS NOT NULL")
    if overlapping is not None:
        s, e = overlapping
        where.append("a.start_date<=? AND min(coalesce(a.end_date,'9999-12-31'),"
                     " coalesce(t.terminated_on,'9999-12-31'))>=?")
        args += [e.isoformat(), s.isoformat()]
    if where:
        sql += " WHERE " + " AND ".join(where)
    rows = conn.execute(sql + " ORDER BY a.start_date, a.id", args).fetchall()
    workers = {w.id: w for w in lease_source.workers(conn, {r["candidate_id"] for r in rows})} if rows else {}
    out = []
    for r in rows:
        start, end = lease_status.d(r["start_date"]), lease_status.d(r["end_date"])
        eff = lease_status.effective_end(r["end_date"], r["terminated_on"])
        key = status_of(start, end, r["terminated_on"], today)
        w = workers.get(r["candidate_id"])
        out.append({**dict(r), "start": start, "end": end, "eff_end": eff, "status": key,
                    "status_label": ASSIGNMENT_STATUSES[key], "worker": w,
                    "name": (w.name_lat or w.name_cyr) if w else "—", "ref_no": w.ref_no if w else None,
                    "days_left": (eff - today).days if eff and key in ("active", "planned") else None})
    return out


def assignment(conn, aid: int, today: date, client_id=None) -> dict | None:
    rows = assignments(conn, today, ids=[aid], client_id=client_id)
    return rows[0] if rows else None


def label(a: dict) -> str:
    return (f"№ {a['ref_no'] or a['candidate_id']} {a['name']} — {a['client_name'] or ''}, "
            f"{lease_status.bg(a['start'])} – {lease_status.bg(a['eff_end']) if a['eff_end'] else 'без край'}")


def update_terms(conn, aid: int, values: dict, today: date) -> str:
    """Site, working hours, pay and billing rate of a leasing assignment; each change journaled."""
    a = assignment(conn, aid, today)
    if a is None or not a["leasing"]:
        return "няма такова назначение"
    for k in ("pay_rate", "bill_rate"):
        try:
            v = lease_db.parse_money(values.get(k))      # plain, bounded (battery S3-03)
        except ValueError:
            return "Ставка: очаква се число, напр. 10,50"
        if v is not None and v <= 0:
            return "Ставка: трябва да е по-голяма от нула"
        values[k] = "" if v is None else str(v)
    wf, wt = (values.get("work_from") or "").strip(), (values.get("work_to") or "").strip()
    def _bad_hhmm(x):
        try:
            h, m = map(int, x.split(":"))
            return not (0 <= h <= 23 and 0 <= m <= 59)
        except ValueError:
            return True
    if bool(wf) != bool(wt) or (wf and (_bad_hhmm(wf) or _bad_hhmm(wt))):
        return "Работно време: попълнете и двете полета във вида чч:мм"
    names = {"site": "обект", "work_from": "работно време от", "work_to": "работно време до",
             "pay_rate": "ставка на работника", "bill_rate": "ставка за фактуриране"}
    for k, field in names.items():
        new = (values.get(k) or "").strip()
        if new != (a[k] or ""):
            conn.execute(f"UPDATE a3_assignment SET {k}=?, updated_at=datetime('now','localtime')"
                         " WHERE assignment_id=?", (new, aid))
            lease_db.journal(conn, "update", "a3_assignment", aid, label(a), field, a[k] or "", new)
    return ""


@lease_reserve.one_writer
def extend(conn, aid: int, new_end: date, today: date, note: str = "", who=None, settled: list | None = None) -> str:
    """New end date, no re-entry (spec 5.1). Refused when it would overlap another assignment of the worker or a
    reservation still waiting for confirmation. One writer (battery S4-01): the overlap is read under the write lock,
    as a reservation's confirmation does, so the two cannot both pass at the same moment. The caller commits.
    `settled`: a list the ids of the client's own pending reservations this extension cancels are added to, so the
    caller can tell staff (`settled_text`, review REV-LEASING-3)."""
    return _extend(conn, aid, new_end, today, note, who, settled)


def settled_text(ids) -> str:
    """The staff message for the client's own pending reservations an extension cancelled (review REV-LEASING-3);
    "" for none."""
    if not ids:
        return ""
    nums = ", ".join(f"№ {i}" for i in ids)
    return (f"Резервация {nums} на същия работодател е отменена: застъпва се с удължаването." if len(ids) == 1
            else f"Резервации {nums} на същия работодател са отменени: застъпват се с удължаването.")


def _extend(conn, aid: int, new_end: date, today: date, note: str = "", who=None, settled: list | None = None) -> str:
    """extend's check and write; the caller holds the write lock."""
    a = assignment(conn, aid, today)
    if a is None:
        return "няма такова назначение"
    if a["terminated_on"]:
        return "назначението е прекратено"
    if a["end"] is not None and new_end <= a["end"]:
        return f"новата крайна дата трябва да е след {lease_status.bg(a['end'])}"
    if a["start"] and new_end < a["start"]:
        return "новата крайна дата е преди началото"
    clash = lease_reserve.overlapping(conn, a["candidate_id"], a["start"], new_end, exclude_id=aid)
    if clash:
        return lease_reserve.overlap_text(clash)
    client = a["client_employer_id"]
    held = lease_reserve.pending_reservation(conn, a["candidate_id"], a["start"] or today, new_end, today,
                                             except_employer=client)
    if held is not None:                       # battery S4-06: never take a worker an employer is still holding
        return lease_reserve.reservation_text(held)
    # battery X5: the client's own hold on its worker does not block its extension. LEASING-7: that hold now
    # overlaps the longer assignment, so it could never be confirmed (`overlapping`); it is settled here, in the same
    # transaction: closed as „Отменена“ with the reason, and the journal of both rows names it
    own = lease_reserve.pending_reservation(conn, a["candidate_id"], a["start"] or today, new_end, today) \
        if client else None
    conn.execute("UPDATE a2_assignment SET end_date=?, updated_at=datetime('now','localtime') WHERE id=?",
                 (new_end.isoformat(), aid))
    lease_db.journal(conn, "update", "a2_assignment", aid, label(a), "крайна дата (удължаване)",
                     lease_status.bg(a["end"]) if a["end"] else "", lease_status.bg(new_end)
                     + (f" — {note}" if note else "")
                     + (f" (резервация № {own['id']} на същия работодател е отменена: застъпва се с удължаването)"
                        if own else ""), who=who)
    if own:
        s, e = lease_reserve.period_of(own)
        why = (f"погълната от удължаване на назначение № {aid} до {lease_status.bg(new_end)}"
               + (f"; заявеният период е до {lease_status.bg(e)} – при нужда удължете отново" if e > new_end else ""))
        from flask import has_request_context
        from . import auth
        by = who if who is not None else (auth.username() if has_request_context() else "")
        conn.execute("UPDATE a3_reservation SET status='cancelled', decided_at=datetime('now','localtime'),"
                     " decided_by=?, decision_note=? WHERE id=? AND status='pending'", (by, why, own["id"]))
        lease_db.journal(conn, "update", "a3_reservation", own["id"], f"резервация {own['id']}", "status",
                         "Чака потвърждение", f"Отменена: {why}", who=who)
        if settled is not None:
            settled.append(own["id"])
    return ""


def terminate(conn, aid: int, on: date, reason: str, today: date) -> str:
    a = assignment(conn, aid, today)
    if a is None or not a["leasing"]:
        return "няма такова назначение"
    if not reason.strip():
        return "Причина: задължително"
    if a["start"] and on < a["start"]:
        return "датата е преди началото на назначението"
    if a["end"] and on > a["end"]:
        return "датата е след края на назначението – няма какво да се прекратява"
    conn.execute("UPDATE a3_assignment SET terminated_on=?, terminated_reason=?,"
                 " updated_at=datetime('now','localtime') WHERE assignment_id=?", (on.isoformat(), reason.strip(), aid))
    lease_db.journal(conn, "update", "a3_assignment", aid, label(a), "прекратено", "",
                     f"{lease_status.bg(on)} — {reason.strip()}")
    return ""


# ---------------------------------------------------------------- extension requests (portal „Удължи“)

@lease_reserve.one_writer
def request_extension(conn, aid: int, client_id: int, new_end: date, note: str, today: date, who: str) -> str:
    """The employer's „Удължи“. One writer (battery S1-03, S4-03, S10-08): the „one pending request per assignment“
    check and the insert run under the write lock, so a double submit leaves one request. The caller commits."""
    a = assignment(conn, aid, today, client_id=client_id)
    if a is None or not a["leasing"]:
        return "няма такова назначение"
    if a["status"] not in ("active", "planned"):
        return "назначението вече е приключило"
    if a["end"] is not None and new_end <= a["end"]:
        return f"новата крайна дата трябва да е след {lease_status.bg(a['end'])}"
    if conn.execute("SELECT 1 FROM a3_extension WHERE assignment_id=? AND status='pending'", (aid,)).fetchone():
        return "вече има заявка за удължаване, която чака решение"
    xid = conn.execute("INSERT INTO a3_extension (assignment_id, employer_id, new_end, note, requested_by)"
                       " VALUES (?,?,?,?,?)", (aid, client_id, new_end.isoformat(), note.strip(), who)).lastrowid
    lease_db.journal(conn, "create", "a3_extension", xid, label(a), "заявка за удължаване", "",
                     f"до {lease_status.bg(new_end)}" + (f" — {note.strip()}" if note.strip() else ""), who=who)
    return ""


@lease_reserve.one_writer
def decide_extension(conn, xid: int, approve: bool, note: str, today: date, settled: list | None = None) -> str:
    """Staff approve (the end date moves) or refuse a request. One writer (battery S4-02): the request is read under
    the write lock and decided only while still pending, so an approval and a refusal at the same moment cannot both
    be recorded. The caller commits. `settled`: as `extend`'s."""
    from . import auth
    x = conn.execute("SELECT * FROM a3_extension WHERE id=?", (xid,)).fetchone()
    if x is None:
        return "няма такава заявка"
    if x["status"] != "pending":
        return "заявката вече е решена"
    if approve:
        err = _extend(conn, x["assignment_id"], lease_status.d(x["new_end"]), today, note or "заявка от работодателя",
                      settled=settled)
        if err:
            return err
    elif not note.strip():
        return "Причина за отказа: задължително"
    if conn.execute("UPDATE a3_extension SET status=?, decided_at=datetime('now','localtime'), decided_by=?,"
                    " decision_note=? WHERE id=? AND status='pending'",
                    ("approved" if approve else "refused", auth.username(), note.strip(), xid)).rowcount != 1:
        return "заявката вече е решена"
    lease_db.journal(conn, "update", "a3_extension", xid, f"заявка за удължаване {xid}", "status", "Чака решение",
                     ("Одобрено" if approve else "Отказано") + (f": {note.strip()}" if note.strip() else ""))
    return ""


# ---------------------------------------------------------------- hours

def hours_of(conn, aids, start: date, end: date) -> dict[tuple, Decimal]:
    """{(assignment_id, 'YYYY-MM-DD', hour_type): hours} for the days in [start, end]."""
    aids = list(aids)
    if not aids:
        return {}
    marks = ",".join("?" * len(aids))
    return {(r[0], r[1], r[2]): Decimal(r[3]) for r in conn.execute(
        f"SELECT assignment_id, day, hour_type, hours FROM a3_hours WHERE assignment_id IN ({marks})"
        " AND day BETWEEN ? AND ?", [*aids, start.isoformat(), end.isoformat()])}


def total_hours(conn, aid: int) -> Decimal:
    return sum((Decimal(r[0]) for r in conn.execute("SELECT hours FROM a3_hours WHERE assignment_id=?", (aid,))),
               Decimal(0))


def confirmed_period(conn, client_id: int, day: date):
    """The confirmed week or month of this employer that covers the day (locks it), or None."""
    week, _ = week_bounds(day)
    return conn.execute(
        "SELECT * FROM a3_hours_period WHERE employer_id=? AND status='confirmed' AND"
        " ((kind='week' AND start=?) OR (kind='month' AND start=?))",
        (client_id, week.isoformat(), day.replace(day=1).isoformat())).fetchone()


def parse_hours(value) -> Decimal | None:
    """'8', '7,5', '' -> Decimal or None. Quarter hours at most; never negative."""
    s = str(value if value is not None else "").strip().replace(",", ".")
    if not s:
        return None
    try:
        h = Decimal(s)
    except InvalidOperation as exc:
        raise ValueError(f"„{value}“ не е число") from exc
    if not h.is_finite() or h < 0 or h > MAX_DAY_HOURS:
        raise ValueError(f"„{value}“: часовете са между 0 и 24")
    if (h * 4) % 1:
        raise ValueError(f"„{value}“: най-малко четвърт час (0,25)")
    return h


def count_word(n, one: str, many: str) -> str:
    """Bulgarian count agreement: 1 ден / 2 дни; non-integral amounts use the counted plural form. The one rule of
    grammar (months_bg / days_bg / years_bg use it too), as the Jinja filter count_word of the lease pages."""
    return grammar._count_bg(n, one, many)


def count_phrase(n, one: str, many: str) -> str:
    return f"{n} {count_word(n, one, many)}"


def saved_days_text(n: int, *, imported: bool = False) -> str:
    counted = count_phrase(n, "ден", "дни")
    if imported:
        return ("Внесен е от Excel: " if n == 1 else "Внесени са от Excel: ") + counted + " с промени."
    return ("Записан е " if n == 1 else "Записани са ") + counted + "."


def fmt_h(h) -> str:
    """8 -> '8', 7.5 -> '7,5', None/0 -> '0'."""
    if not h:
        return "0"
    s = format(h.normalize(), "f")
    return s.replace(".", ",")


def _day_text(types, cells: dict) -> str:
    return ", ".join(f"{t['label']} {fmt_h(cells[t['key']])}" for t in types if cells.get(t["key"])) or "няма"


def invoiced_month(conn, client_id: int, day: date) -> bool:
    """The employer's invoice for the month of `day` is approved or issued: its hours no longer change (review #2)."""
    return conn.execute("SELECT 1 FROM a3_invoice WHERE employer_id=? AND period=? AND status IN ('approved','issued')",
                        (client_id, day.strftime("%Y-%m"))).fetchone() is not None


def check_hours(conn, a: dict, cells: dict, *, staff: bool, reason: str, admin: bool = False,
                today: date | None = None) -> list[str]:
    """Why these cells {(day, type): Decimal|None} cannot be written to assignment a, or []."""
    today = today or date.today()
    types = {t["key"] for t in lease_db.hour_types(conn)}
    errors, per_day = [], {}
    current = hours_of(conn, [a["id"]], min(d for d, _ in cells), max(d for d, _ in cells)) if cells else {}
    for (day, typ), h in cells.items():
        if typ not in types:
            errors.append(f"{lease_status.bg(day)}: непознат вид часове")
            continue
        old = current.get((a["id"], day.isoformat(), typ))
        changed = (old or Decimal(0)) != (h or Decimal(0))
        if h and ((a["start"] and day < a["start"]) or (a["eff_end"] and day > a["eff_end"])):
            errors.append(f"{lease_status.bg(day)} е извън назначението")
            continue
        if h and changed and not staff and day > today:
            # battery S1-04: the employer records work done, never days that have not come yet
            errors.append(f"{lease_status.bg(day)}: денят още не е дошъл – часове се въвеждат за отработени дни")
            continue
        per_day[day] = per_day.get(day, Decimal(0)) + (h or Decimal(0))
        if changed and a["client_employer_id"] and invoiced_month(conn, a["client_employer_id"], day):
            errors.append(f"{lease_status.bg(day)}: фактурата за {day:%m.%Y} е одобрена или издадена – часовете за "
                          "месеца не се променят; поправката се прави в счетоводната програма")
            continue
        if changed and a["client_employer_id"] and confirmed_period(conn, a["client_employer_id"], day):
            if not staff:
                errors.append(f"{lease_status.bg(day)}: часовете са потвърдени и заключени")
            elif not admin:
                errors.append(f"{lease_status.bg(day)}: потвърдени часове се променят само от администратор")
            elif not reason.strip():
                errors.append(f"{lease_status.bg(day)}: потвърдени часове се променят само с причина")
    for day, total in per_day.items():
        others = sum((v for (aid, d, t), v in current.items() if d == day.isoformat() and (day, t) not in cells),
                     Decimal(0))
        if total + others > MAX_DAY_HOURS:
            errors.append(f"{lease_status.bg(day)}: над 24 часа за един ден")
    return sorted(set(errors))


def save_hours(conn, batch, *, staff: bool, reason: str, source: str, who=None, named: bool = False,
               admin: bool = False) -> tuple[int, list[str]]:
    """The one way hours are saved (staff grid, Excel import, employer): check and write as one writer.

    batch: [(assignment, cells)]. The write lock (lease_reserve.begin, BEGIN IMMEDIATE) is taken before the check, so
    an invoice approval – also one writer – waits until this save is committed and then sees the new hours (its own
    gate refuses changed hours), or, approved first, is seen by the check here (re-review of lane L1, item 1).
    Refused: (0, errors), nothing written and the lock released. Done: (days changed, []); the caller commits."""
    lease_reserve.begin(conn)
    try:
        errors = []
        for a, cells in batch:
            errors += [f"{a['name']}: {e}" if named else e
                       for e in check_hours(conn, a, cells, staff=staff, reason=reason, admin=admin)]
        if errors:
            conn.rollback()
            return 0, errors
        return sum(write_hours(conn, a, cells, source=source, who=who, reason=reason) for a, cells in batch), []
    except Exception:
        conn.rollback()
        raise


def write_hours(conn, a: dict, cells: dict, *, source: str, who=None, reason: str = "") -> int:
    """Write checked cells; one journal line per changed day (with the reason when the day was locked). Pages save
    through save_hours, which checks and writes under the write lock."""
    types = lease_db.hour_types(conn)
    by_day: dict[date, dict] = {}
    for (day, typ), h in cells.items():
        by_day.setdefault(day, {})[typ] = h
    changed = 0
    for day, new in sorted(by_day.items()):
        old = {r[0]: Decimal(r[1]) for r in conn.execute(
            "SELECT hour_type, hours FROM a3_hours WHERE assignment_id=? AND day=?", (a["id"], day.isoformat()))}
        merged = {**old, **{k: v for k, v in new.items()}}
        if {k: v for k, v in old.items() if v} == {k: v for k, v in merged.items() if v}:
            continue
        for typ, h in new.items():
            if h:
                conn.execute(
                    "INSERT INTO a3_hours (assignment_id, day, hour_type, hours, source, entered_by) VALUES (?,?,?,?,?,?)"
                    " ON CONFLICT(assignment_id, day, hour_type) DO UPDATE SET hours=excluded.hours,"
                    " source=excluded.source, entered_by=excluded.entered_by, entered_at=datetime('now','localtime')",
                    (a["id"], day.isoformat(), typ, format(h.normalize(), "f"), source, who or _username()))
            else:
                conn.execute("DELETE FROM a3_hours WHERE assignment_id=? AND day=? AND hour_type=?",
                             (a["id"], day.isoformat(), typ))
        locked = a["client_employer_id"] and confirmed_period(conn, a["client_employer_id"], day)
        lease_db.journal(conn, "update", "a3_hours", a["id"], f"часове: {a['name']}, {lease_status.bg(day)}",
                         {"admin": "въведени от служител", "import": "от Excel", "employer": "от работодателя"}[source],
                         _day_text(types, old), _day_text(types, merged)
                         + (f" — причина: {reason.strip()}" if locked and reason.strip() else ""), who=who)
        changed += 1
    return changed


def _username() -> str:
    from flask import has_request_context

    from . import auth
    return auth.username() if has_request_context() else ""


def grid(conn, a: dict, ym: str) -> dict:
    """One assignment, one month: rows per day with the hours per type, lock and in-assignment flags."""
    first, last = month_bounds(ym)
    types = lease_db.hour_types(conn)
    have = hours_of(conn, [a["id"]], first, last)
    rows, totals = [], {t["key"]: Decimal(0) for t in types}
    for day in days(first, last):
        inside = not ((a["start"] and day < a["start"]) or (a["eff_end"] and day > a["eff_end"]))
        cells = {t["key"]: have.get((a["id"], day.isoformat(), t["key"])) for t in types}
        for k, v in cells.items():
            totals[k] += v or 0
        rows.append({"day": day, "inside": inside, "weekend": day.weekday() >= 5, "cells": cells,
                     "locked": bool(a["client_employer_id"] and confirmed_period(conn, a["client_employer_id"], day))})
    return {"types": types, "rows": rows, "totals": totals, "total": sum(totals.values(), Decimal(0))}


def cells_from_form(form, a: dict, ym: str, types) -> tuple[dict, list[str]]:
    """Form fields h-<YYYY-MM-DD>-<type> -> {(day, type): Decimal|None} for the days of the month."""
    first, last = month_bounds(ym)
    cells, errors = {}, []
    for day in days(first, last):
        for t in types:
            name = f"h-{day.isoformat()}-{t['key']}"
            if name not in form:
                continue
            try:
                cells[(day, t["key"])] = parse_hours(form.get(name))
            except ValueError as exc:
                errors.append(f"{lease_status.bg(day)}, {t['label']}: {exc}")
    return cells, errors


def month_summary(conn, client_id: int, ym: str, today: date) -> dict:
    """Mockup 6: per assignment of the employer in the month – working days, hours per type, total."""
    first, last = month_bounds(ym)
    types = lease_db.hour_types(conn)
    rows_a = assignments(conn, today, client_id=client_id, leasing_only=True, overlapping=(first, last))
    have = hours_of(conn, [a["id"] for a in rows_a], first, last)
    rows, totals = [], {t["key"]: Decimal(0) for t in types}
    for a in rows_a:
        per = {t["key"]: Decimal(0) for t in types}
        worked = set()
        for (aid, d, typ), h in have.items():
            if aid == a["id"] and typ in per:
                per[typ] += h
                if h:
                    worked.add(d)
        for k in totals:
            totals[k] += per[k]
        rows.append({"a": a, "per": per, "days": len(worked), "total": sum(per.values(), Decimal(0))})
    return {"types": types, "rows": rows, "totals": totals, "total": sum(totals.values(), Decimal(0)),
            "first": first, "last": last}


def periods(conn, client_id: int, ym: str, today: date) -> dict:
    """The month and its weeks (those that start in the month) with their confirmation state."""
    first, last = month_bounds(ym)
    stored = {(r["kind"], r["start"]): r for r in conn.execute(
        "SELECT * FROM a3_hours_period WHERE employer_id=? AND start BETWEEN ? AND ?",
        (client_id, (first - timedelta(days=6)).isoformat(), last.isoformat()))}
    def one(kind, start):
        s, e = period_bounds(kind, start)
        r = stored.get((kind, s.isoformat()))
        return {"kind": kind, "start": s, "end": e, "row": r, "status": r["status"] if r else "open",
                "label": PERIOD_STATUSES[r["status"] if r else "open"], "ended": e < today}
    weeks = []
    w, _ = week_bounds(first)
    while w <= last:
        weeks.append(one("week", w))
        w += timedelta(days=7)
    deadline = confirm_deadline(conn, ym)
    return {"month": one("month", first), "weeks": weeks, "deadline": deadline,
            "accepted_by_default": lease_db.setting(conn, "unconfirmed_hours_accepted") == "on"}


def month_accepted(conn, client_id: int, ym: str, today: date) -> bool:
    """Hours of the month may be invoiced: confirmed by the employer, or – only when the setting is on – the
    deadline has passed without a dispute (mockup 6 vs. spec 5.4; default off)."""
    p = periods(conn, client_id, ym, today)["month"]
    if p["status"] == "confirmed":
        return True
    return (lease_db.setting(conn, "unconfirmed_hours_accepted") == "on" and p["status"] != "disputed"
            and today > confirm_deadline(conn, ym))


def _period_row(conn, client_id: int, kind: str, start: date):
    conn.execute("INSERT OR IGNORE INTO a3_hours_period (employer_id, kind, start) VALUES (?,?,?)",
                 (client_id, kind, start.isoformat()))
    return conn.execute("SELECT * FROM a3_hours_period WHERE employer_id=? AND kind=? AND start=?",
                        (client_id, kind, start.isoformat())).fetchone()


def _period_label(kind: str, s: date, e: date) -> str:
    return f"часове за {PERIOD_KINDS[kind]} {lease_status.bg(s)} – {lease_status.bg(e)}"


def confirm_period(conn, client_id: int, kind: str, start: date, today: date, who: str) -> str:
    if kind not in PERIOD_KINDS:
        return "невалиден период"
    s, e = period_bounds(kind, start)
    if e >= today:
        return f"периодът свършва на {lease_status.bg(e)} – потвърждава се след това"
    r = _period_row(conn, client_id, kind, s)
    if r["status"] == "confirmed":
        return "часовете за периода вече са потвърдени"
    conn.execute("UPDATE a3_hours_period SET status='confirmed', confirmed_at=datetime('now','localtime'),"
                 " confirmed_by=? WHERE id=?", (who, r["id"]))
    lease_db.journal(conn, "update", "a3_hours_period", r["id"], _period_label(kind, s, e), "status",
                     PERIOD_STATUSES[r["status"]], "Потвърдени (заключени)", who=who)
    return ""


def dispute_period(conn, client_id: int, kind: str, start: date, note: str, who: str) -> str:
    if kind not in PERIOD_KINDS:
        return "невалиден период"
    if not note.strip():
        return "Опишете несъответствието"
    s, e = period_bounds(kind, start)
    r = _period_row(conn, client_id, kind, s)
    if r["status"] == "confirmed":
        return "часовете вече са потвърдени – обадете ни се"
    if r["status"] == "disputed" and (r["dispute_note"] or "") == note.strip()[:2000]:
        # battery S10-07: a repeated submit of the same dispute changes nothing and sends no second mail
        return "това несъответствие вече е изпратено – ще се свържем с вас"
    conn.execute("UPDATE a3_hours_period SET status='disputed', dispute_note=?, disputed_at=datetime('now','localtime')"
                 " WHERE id=?", (note.strip()[:2000], r["id"]))
    lease_db.journal(conn, "update", "a3_hours_period", r["id"], _period_label(kind, s, e), "status",
                     PERIOD_STATUSES[r["status"]], f"Има несъответствие: {note.strip()[:500]}", who=who)
    return ""


def reopen_period(conn, pid: int, reason: str) -> str:
    """Staff: a disputed period is resolved, or a confirmed one is unlocked (with a reason) – back to open."""
    r = conn.execute("SELECT * FROM a3_hours_period WHERE id=?", (pid,)).fetchone()
    if r is None:
        return "няма такъв период"
    if r["status"] == "open":
        return "периодът вече е отворен"
    if not reason.strip():
        return "Причина: задължително"
    s, e = period_bounds(r["kind"], lease_status.d(r["start"]))
    conn.execute("UPDATE a3_hours_period SET status='open' WHERE id=?", (pid,))
    lease_db.journal(conn, "update", "a3_hours_period", pid, _period_label(r["kind"], s, e), "status",
                     PERIOD_STATUSES[r["status"]], f"Отворен отново: {reason.strip()}")
    return ""


# ---------------------------------------------------------------- Excel: template per employer and import

TEMPLATE_HEAD = ["№ назначение", "Работник", "Длъжност", "Дата"]


def excel_template(conn, client_id: int, ym: str, today: date) -> bytes:
    """One row per assignment and day of the month inside the assignment, filled with what is already entered."""
    import xlsxwriter
    first, last = month_bounds(ym)
    types = lease_db.hour_types(conn)
    rows_a = assignments(conn, today, client_id=client_id, leasing_only=True, overlapping=(first, last))
    have = hours_of(conn, [a["id"] for a in rows_a], first, last)
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    ws = wb.add_worksheet("Часове")
    bold = wb.add_format({"bold": True, "bg_color": "#EEEEEE", "border": 1})
    datef = wb.add_format({"num_format": "dd.mm.yyyy"})
    ws.write(0, 0, f"Часове за {first:%m.%Y}. Попълнете само колоните с часовете (числа, напр. 8 или 7,5). "
                   "Не сменяйте първите четири колони.")
    head = TEMPLATE_HEAD + [t["label"] for t in types]
    for c, text in enumerate(head):
        ws.write(2, c, text, bold)
    r = 3
    for a in rows_a:
        for day in days(max(first, a["start"]), min(last, a["eff_end"] or last)):
            ws.write_number(r, 0, a["id"])
            ws.write_string(r, 1, a["name"] or "")                # text, never a formula (battery D2-05)
            ws.write_string(r, 2, a["position_title"] or "")
            ws.write_datetime(r, 3, datetime(day.year, day.month, day.day), datef)
            for c, t in enumerate(types, start=4):
                h = have.get((a["id"], day.isoformat(), t["key"]))
                if h:
                    ws.write_number(r, c, float(h))   # display only; the import reads the cell back as text
            r += 1
    ws.set_column(0, 0, 13)
    ws.set_column(1, 2, 24)
    ws.set_column(3, 3, 12)
    ws.set_column(4, 3 + len(types), 12)
    ws.freeze_panes(3, 0)
    wb.close()
    return buf.getvalue()


def _cell_date(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v or "").strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def _cell_hours(v):
    if v is None or isinstance(v, str):
        return parse_hours(v)
    if isinstance(v, bool):
        raise ValueError(f"„{v}“ не е число")
    # Excel keeps numbers as binary floats; hours are quarter hours at most, so round to 0.01 first
    return parse_hours(f"{Decimal(str(v)).quantize(Decimal('0.01'))}")


def read_import(conn, client_id: int, ym: str, data: bytes, today: date, admin: bool = False) -> tuple[dict, list[str]]:
    """Excel file -> ({assignment_id: {(day, type): hours}}, errors). Nothing is written here."""
    from openpyxl import load_workbook
    first, last = month_bounds(ym)
    types = lease_db.hour_types(conn)
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        return {}, ["Файлът не е Excel (.xlsx)"]
    ws = wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    head_at = next((i for i, r in enumerate(rows) if r and str(r[0] or "").strip() == TEMPLATE_HEAD[0]), None)
    if head_at is None:
        return {}, ["Не е намерен редът със заглавията („№ назначение“ …) – използвайте шаблона от програмата"]
    head = [str(x or "").strip() for x in rows[head_at]]
    cols = {}
    for t in types:
        if t["label"] in head:
            cols[t["key"]] = head.index(t["label"])
    if not cols:
        return {}, ["Няма колони с видове часове („Редовни“ …)"]
    mine = {a["id"]: a for a in assignments(conn, today, client_id=client_id, leasing_only=True)}
    out, errors = {}, []
    for n, r in enumerate(rows[head_at + 1:], start=head_at + 2):
        if not r or all(x in (None, "") for x in r):
            continue
        try:
            aid = int(r[0])
        except (TypeError, ValueError):
            errors.append(f"Ред {n}: № назначение липсва или не е число")
            continue
        if aid not in mine:
            errors.append(f"Ред {n}: назначение {aid} не е на този работодател")
            continue
        day = _cell_date(r[3] if len(r) > 3 else None)
        if day is None or not (first <= day <= last):
            errors.append(f"Ред {n}: датата не е от {first:%m.%Y}")
            continue
        for key, c in cols.items():
            try:
                h = _cell_hours(r[c] if c < len(r) else None)
            except ValueError as exc:
                errors.append(f"Ред {n}: {exc}")
                continue
            out.setdefault(aid, {})[(day, key)] = h
    if not errors:
        for aid, cells in out.items():
            errors += [f"{mine[aid]['name']}: {e}"
                       for e in check_hours(conn, mine[aid], cells, staff=True, reason="", admin=admin)
                       if "причина" not in e]
    return out, errors


# ---------------------------------------------------------------- ratings (spec 4.5)

def can_rate(a: dict) -> bool:
    return bool(a["leasing"]) and a["status"] in ("finished", "terminated")


def rate(conn, aid: int, client_id: int, stars, comment: str, today: date, who: str) -> str:
    a = assignment(conn, aid, today, client_id=client_id)
    if a is None or not a["leasing"]:
        return "няма такова назначение"
    if not can_rate(a):
        return "оценява се след края на назначението"
    try:
        stars = int(stars)
    except (TypeError, ValueError):
        stars = 0
    if not 1 <= stars <= 5:
        return "Изберете оценка от 1 до 5"
    if conn.execute("SELECT 1 FROM a3_rating WHERE assignment_id=?", (aid,)).fetchone():
        return "работникът вече е оценен за това назначение"
    comment = comment.strip()[:1000]
    conn.execute("INSERT INTO a3_rating (assignment_id, stars, comment, rated_by) VALUES (?,?,?,?)",
                 (aid, stars, comment, who))
    lease_db.journal(conn, "create", "a3_rating", aid, label(a), "оценка", "",
                     f"{stars}/5" + (f" — {comment}" if comment else ""), who=who)
    return ""


def set_comment_hidden(conn, aid: int, hidden: bool, reason: str = "") -> str:
    from . import auth
    r = conn.execute("SELECT * FROM a3_rating WHERE assignment_id=?", (aid,)).fetchone()
    if r is None:
        return "няма такава оценка"
    if bool(r["hidden"]) == hidden:
        return ""
    conn.execute("UPDATE a3_rating SET hidden=?, hidden_by=?, hidden_at=datetime('now','localtime'), hidden_reason=?"
                 " WHERE assignment_id=?", (1 if hidden else 0, auth.username(), reason.strip(), aid))
    lease_db.journal(conn, "update", "a3_rating", aid, f"оценка на назначение {aid}", "коментар",
                     "видим" if hidden else "скрит",
                     ("скрит" + (f": {reason.strip()}" if reason.strip() else "")) if hidden else "видим")
    return ""


# ---------------------------------------------------------------- notices (spec 5.1) and the daily job

def delete_refusal(conn, assignment_ids, *, worker: bool = False) -> str:
    """Why these A2 assignments may not be deleted, or '' (review #1). A leasing assignment with worked hours or
    invoice lines keeps them: deleting it would lose the hours and leave its invoices without their annex. The
    trigger a3_keep_worked_assignment refuses the same in the database."""
    ids = [int(i) for i in assignment_ids]
    if not ids:
        return ""
    marks = ",".join("?" * len(ids))
    hours = conn.execute(f"SELECT count(*) FROM a3_hours WHERE assignment_id IN ({marks})", ids).fetchone()[0]
    lines = conn.execute(f"SELECT count(*) FROM a3_invoice_line WHERE assignment_id IN ({marks})", ids).fetchone()[0]
    if not hours and not lines:
        return ""
    what = " и ".join(x for x in ("с отработени часове" if hours else "", "във фактура" if lines else "") if x)
    who = "Работникът има преотдаване" if worker else "Това разпределение е преотдаване"
    return (f"{who} {what} – не може да се изтрие: часовете и фактурите се пазят. Прекратете назначението от "
            "„Преотдаване → Кой къде работи“; ако е въведено по грешка и няма фактура, първо изтрийте часовете му.")


def notices(conn, today: date) -> dict:
    """Endings and document expiries inside the notice window, extension requests, disputed hours."""
    n = lease_db.int_setting(conn, "notice_days")
    until = today + timedelta(days=n)
    live = [a for a in assignments(conn, today, leasing_only=True) if a["status"] in ("active", "planned")]
    pending_x = {r["assignment_id"] for r in conn.execute("SELECT assignment_id FROM a3_extension WHERE status='pending'")}
    ending = [a for a in live if a["eff_end"] and today <= a["eff_end"] <= until and a["id"] not in pending_x]
    expiring, seen = [], set()
    for a in live:
        w = a["worker"]
        r = lease_status.d(w.residence_until) if w else None
        if r and r <= until and w.id not in seen:
            seen.add(w.id)
            expiring.append({"a": a, "until": r, "passed": r < today})
    extensions = conn.execute(
        "SELECT x.*, e.name AS employer FROM a3_extension x JOIN employer e ON e.id=x.employer_id"
        " WHERE x.status='pending' ORDER BY x.id").fetchall()
    disputes = conn.execute(
        "SELECT p.*, e.name AS employer FROM a3_hours_period p JOIN employer e ON e.id=p.employer_id"
        " WHERE p.status='disputed' ORDER BY p.disputed_at").fetchall()
    return {"ending": ending, "expiring": expiring, "extensions": extensions, "disputes": disputes, "days": n}


def rating_invites_due(conn, today: date) -> list[dict]:
    """Finished leasing assignments not rated and not invited yet, ended inside the notice window (an old
    backlog is never mailed when mail is set up later)."""
    since = today - timedelta(days=lease_db.int_setting(conn, "notice_days"))
    rated = {r[0] for r in conn.execute("SELECT assignment_id FROM a3_rating")}
    return [a for a in assignments(conn, today, leasing_only=True)
            if can_rate(a) and a["id"] not in rated and not a["rate_invited_at"] and a["eff_end"]
            and a["eff_end"] >= since]


def client_email(conn, client_id: int) -> str:
    r = conn.execute("SELECT contact_email FROM a3_client WHERE employer_id=?", (client_id,)).fetchone()
    if r and (r[0] or "").strip():
        return r[0].strip()
    r = conn.execute("SELECT contact_email FROM a3_link WHERE employer_id=? AND active=1 AND contact_email<>''"
                     " ORDER BY id DESC", (client_id,)).fetchone()
    return r[0].strip() if r else ""


def daily(conn, now: datetime) -> dict:
    """Once a day (called by the mail scheduler every minute; runs once per day): invite employers to rate
    finished assignments and mail staff the new notices. Without a mailbox nothing is sent or marked; the
    notices are always on /leasing and the invitations in the portal."""
    from flask import render_template

    from . import lease_notify
    today = now.date()
    done = {"invited": 0, "notices": 0}
    if not lease_notify.mail_ready(conn):
        return done
    if conn.execute("SELECT 1 FROM a3_notice_sent WHERE kind='run' AND ref=0 AND due=?",
                    (today.isoformat(),)).fetchone():
        return done
    conn.execute("INSERT INTO a3_notice_sent (kind, ref, due) VALUES ('run', 0, ?)", (today.isoformat(),))
    conn.commit()
    from . import mailer
    name = lease_db.portal_name(conn)
    for a in rating_invites_due(conn, today):
        to = client_email(conn, a["client_employer_id"])
        if not to:
            continue
        html = render_template("lease_mail_rate.html", a=a, brand=name, base=lease_notify.base_url(conn))
        ok, _ = mailer.deliver(conn, [to], f"{name}: оценете работника {a['name']}", html, "lease_rate", str(a["id"]))
        if ok:
            conn.execute("UPDATE a3_assignment SET rate_invited_at=datetime('now','localtime') WHERE assignment_id=?",
                         (a["id"],))
            conn.commit()
            done["invited"] += 1
    n = notices(conn, today)
    new = []
    for a in n["ending"]:
        if _first_time(conn, "ending", a["id"], a["eff_end"]):
            new.append(("ending", a))
    for x in n["expiring"]:
        if _first_time(conn, "expiring", x["a"]["candidate_id"], x["until"]):
            new.append(("expiring", x))
    to = lease_notify.staff_recipients(conn)
    if new and to:
        html = render_template("lease_mail_notice.html", items=new, days=n["days"], brand=name,
                               base=lease_notify.base_url(conn))
        ok, _ = mailer.deliver(conn, to, f"{name}: известия за назначения и документи", html, "lease_notice",
                               today.isoformat())
        if ok:
            for kind, item in new:
                ref, due = (item["id"], item["eff_end"]) if kind == "ending" else (item["a"]["candidate_id"], item["until"])
                conn.execute("INSERT OR IGNORE INTO a3_notice_sent (kind, ref, due) VALUES (?,?,?)",
                             (kind, ref, due.isoformat()))
            conn.commit()
            done["notices"] = len(new)
    return done


def _first_time(conn, kind: str, ref: int, due: date) -> bool:
    return not conn.execute("SELECT 1 FROM a3_notice_sent WHERE kind=? AND ref=? AND due=?",
                            (kind, ref, due.isoformat())).fetchone()


def scheduled(conn, now: datetime) -> None:
    """Hook for mailer.start_scheduler (runs inside the app context). Only where leasing is on."""
    from flask import current_app
    if current_app.config.get("LEASING"):
        daily(conn, now)


def _register_job() -> None:
    from . import mailer
    if scheduled not in mailer.JOBS:
        mailer.JOBS.append(scheduled)


_register_job()
