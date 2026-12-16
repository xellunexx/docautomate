"""Reservations (spec 4.4): reserve, cancel, refuse, confirm into an assignment. Shared by the portal and staff.

Every write runs inside one `BEGIN IMMEDIATE` transaction: the status is derived again inside it, so two
employers pressing „Резервирай“ for the same worker at the same moment cannot both pass the check, and the
partial unique index (one pending reservation per worker) refuses the second insert even if they did.
"""
from __future__ import annotations

import functools
import sqlite3
import uuid
from datetime import date, timedelta

from . import lease_db, lease_status, lease_workers
from .grammar import months_bg

DURATIONS = [("weeks", n) for n in (1, 2, 3, 4, 6, 8)] + [("months", n) for n in (1, 2, 3, 4, 5, 6, 9, 12)]


def duration_label(n: int, unit: str) -> str:
    if unit == "weeks":
        return f"{n} седмица" if n == 1 else f"{n} седмици"
    return f"{n} {months_bg(n)}"


class Refused(Exception):
    pass


def begin(conn) -> None:
    """Start a write transaction that holds the database until commit (SQLite: RESERVED lock at once)."""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")


def one_writer(step):
    """Review #5: the step reads, checks and writes as one writer (BEGIN IMMEDIATE, `begin`), so two requests at the
    same moment cannot both pass a check that only one of them may pass. Refused (an error text, or a tuple whose
    second item is one) or failed: its transaction is rolled back here, so nothing half-done stays and the database
    is never left locked. Done: the caller commits."""
    @functools.wraps(step)
    def run(conn, *args, **kwargs):
        begin(conn)
        try:
            out = step(conn, *args, **kwargs)
        except Exception:
            conn.rollback()
            raise
        if (out[1] if isinstance(out, tuple) else out):
            conn.rollback()
        return out
    return run


def expire_old(conn, today: date) -> None:
    """Pending reservations whose hold day has passed are „Изтекла“. Shown as such on read anyway (D4); marking
    them here lets a new reservation of the same worker pass the one-pending-per-worker index."""
    conn.execute("UPDATE a3_reservation SET status='expired' WHERE status='pending' AND hold_until<?",
                 (today.isoformat(),))


def hold_until(conn, today: date) -> date:
    return lease_status.add_working_days(today, lease_db.int_setting(conn, "hold_working_days"),
                                         lease_db.holidays(conn))


def shown_status(row, today: date) -> str:
    """pending | confirmed | refused | cancelled | expired, with expiry derived from the hold day."""
    if row["status"] == "pending" and row["hold_until"] < today.isoformat():
        return "expired"
    return row["status"]


def check_period(st: lease_workers.WorkerState, start: date, end: date) -> str:
    """Why this worker cannot be reserved for [start, end], or ''."""
    status = st.status
    if not status.reservable:
        # the reason comes from the state, not from the label: a working worker may be held as well (S6-07)
        if status.held:
            return "вече е резервиран от друг работодател"
        if status.key == "working":
            return "е на работа без крайна дата"
        return "не може да се резервира"
    if status.free_from and start < status.free_from:
        return f"е {lease_status.word('free', st.w.gender).lower()} от {lease_status.bg(status.free_from)}"
    if status.preliminary and status.arrival and start < status.arrival:
        # battery S6-04: a preliminary reservation runs from the day of arrival, never before it
        return f"пристига ~{lease_status.bg(status.arrival)} – началото не може да е преди пристигането"
    clash = lease_status.period_conflict(status, start, end)
    if clash:
        s, e = clash
        return f"е зает от {lease_status.bg(s)}" + (f" до {lease_status.bg(e)}" if e else "")
    return ""


def reserve(conn, *, employer_id: int, contract_id: int | None, link_id: int | None, worker_ids, start: date,
            n: int, unit: str, work_from: str, work_to: str, note: str, today: date, who: str,
            allowed_ids=None) -> tuple[list[int], dict[int, str]]:
    """Reserve each worker for [start, start + n units). Returns (new reservation ids, {worker_id: reason})."""
    if (unit, n) not in DURATIONS:
        raise Refused("Невалидна продължителност")
    if start < today:
        raise Refused("Началната дата е минала")
    end = lease_status.end_of_period(start, n, unit)
    created, refused = [], {}
    batch = uuid.uuid4().hex[:12] if len(worker_ids) > 1 else ""
    begin(conn)
    try:
        expire_old(conn, today)
        sts = lease_workers.states(conn, today, list(worker_ids))
        hold = hold_until(conn, today)
        for wid in worker_ids:
            st = sts.get(wid)
            if st is None or (allowed_ids is not None and wid not in allowed_ids):
                refused[wid] = "не е в списъка ви"
                continue
            reason = check_period(st, start, end)
            if reason:
                refused[wid] = reason
                continue
            try:
                rid = conn.execute(
                    "INSERT INTO a3_reservation (candidate_id, employer_id, contract_id, link_id, start_date,"
                    " duration_n, duration_unit, work_from, work_to, note, preliminary, hold_until, batch, created_by)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (wid, employer_id, contract_id, link_id, start.isoformat(), n, unit, work_from, work_to,
                     note, 1 if st.status.preliminary else 0, hold.isoformat(), batch, who)).lastrowid
            except sqlite3.IntegrityError:
                refused[wid] = "вече е резервиран от друг работодател"
                continue
            created.append(rid)
            lease_db.journal(conn, "create", "a3_reservation", rid, _label(st, start, n, unit), "status", "",
                             "Чака потвърждение" + (" (предварителна)" if st.status.preliminary else ""), who=who)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return created, refused


def _label(st, start: date, n: int, unit: str) -> str:
    return (f"№ {st.w.ref_no or st.w.id} {st.w.name_lat or st.w.name_cyr} — от {lease_status.bg(start)}, "
            f"{duration_label(n, unit)}")


def _pending(conn, rid: int, today: date, employer_id: int | None = None):
    sql, args = "SELECT * FROM a3_reservation WHERE id=?", [rid]
    if employer_id is not None:
        sql += " AND employer_id=?"
        args.append(employer_id)
    row = conn.execute(sql, args).fetchone()
    if row is None:
        return None, "няма такава резервация"
    if shown_status(row, today) != "pending":
        return row, "резервацията вече не чака потвърждение"
    return row, ""


def cancel(conn, rid: int, *, employer_id: int, today: date, who: str) -> str:
    """The employer withdraws its own pending reservation. Returns an error text or ''."""
    begin(conn)
    row, err = _pending(conn, rid, today, employer_id)
    if not err:
        conn.execute("UPDATE a3_reservation SET status='cancelled', decided_at=datetime('now','localtime'),"
                     " decided_by=? WHERE id=?", (who, rid))
        lease_db.journal(conn, "update", "a3_reservation", rid, f"резервация {rid}", "status", "Чака потвърждение",
                         "Отменена от работодателя", who=who)
    conn.commit()
    return err


def refuse(conn, rid: int, *, reason: str, today: date) -> str:
    begin(conn)
    row, err = _pending(conn, rid, today)
    if not err:
        from . import auth
        conn.execute("UPDATE a3_reservation SET status='refused', decided_at=datetime('now','localtime'),"
                     " decided_by=?, decision_note=? WHERE id=?", (auth.username(), reason, rid))
        lease_db.journal(conn, "update", "a3_reservation", rid, f"резервация {rid}", "status", "Чака потвърждение",
                         "Отказана" + (f": {reason}" if reason else ""))
    conn.commit()
    return err


# ---------------------------------------------------------------- assignments

def overlapping(conn, cid: int, start: date, end: date | None, exclude_id: int | None = None):
    """Another assignment of the worker that intersects [start, end] (end None = open), terminations applied."""
    for r in conn.execute("SELECT a.id, a.start_date, a.end_date, t.terminated_on FROM a2_assignment a"
                          " LEFT JOIN a3_assignment t ON t.assignment_id=a.id WHERE a.candidate_id=?", (cid,)):
        if exclude_id is not None and r["id"] == exclude_id:
            continue
        s = lease_status.d(r["start_date"])
        e = lease_status.effective_end(r["end_date"], r["terminated_on"])
        if s is None:
            continue
        if (end is None or s <= end) and (e is None or e >= start):
            return {"id": r["id"], "start": s, "end": e}
    return None


def pending_reservation(conn, cid: int, start: date, end: date | None, today: date, exclude_id: int | None = None,
                        except_employer: int | None = None):
    """A pending, unexpired reservation of the worker whose reserved period intersects [start, end] (end None =
    open), with the employer's name; or None. A new or longer assignment must not silently take a worker an
    employer is still holding (battery S4-06). `except_employer`: that employer's own reservations do not count
    (battery X5: a client extending its own worker is not blocked by its own hold)."""
    for r in conn.execute("SELECT r.*, e.name AS employer FROM a3_reservation r JOIN employer e ON e.id=r.employer_id"
                          " WHERE r.candidate_id=? AND r.status='pending' AND r.hold_until>=?",
                          (cid, today.isoformat())):
        if exclude_id is not None and r["id"] == exclude_id:
            continue
        if except_employer is not None and r["employer_id"] == except_employer:
            continue
        s, e = period_of(r)
        if (end is None or s <= end) and e >= start:
            return r
    return None


def reservation_text(r) -> str:
    s, e = period_of(r)
    return (f"Работникът е резервиран от {r['employer']} за {lease_status.bg(s)} – {lease_status.bg(e)} (резервация "
            f"№ {r['id']}, чака потвърждение). Първо потвърдете или откажете резервацията.")


def overlap_text(clash) -> str:
    return (f"Работникът вече има назначение от {lease_status.bg(clash['start'])}"
            + (f" до {lease_status.bg(clash['end'])}" if clash["end"] else " без крайна дата")
            + ". Две назначения на един работник не може да се застъпват.")


def confirm(conn, rid: int, *, employer_of_record_id: int, position: str, site: str, start: date, end: date,
            work_from: str, work_to: str, pay_rate, bill_rate, notes: str, today: date) -> tuple[int | None, str]:
    """A pending reservation becomes an assignment (A2 row + leasing terms). Returns (assignment id, error)."""
    from . import auth
    if end < start:
        return None, "Крайната дата е преди началната."
    begin(conn)
    try:
        row, err = _pending(conn, rid, today)
        if not err:
            err = _confirm_refusal(conn, row, start, today)
        if err:
            conn.rollback()
            return None, err
        clash = overlapping(conn, row["candidate_id"], start, end)
        if clash:
            conn.rollback()
            return None, overlap_text(clash)
        aid = conn.execute(
            "INSERT INTO a2_assignment (candidate_id, employer_id, client_employer_id, position_title, start_date,"
            " end_date, notes) VALUES (?,?,?,?,?,?,?)",
            (row["candidate_id"], employer_of_record_id, row["employer_id"], position, start.isoformat(),
             end.isoformat(), notes)).lastrowid
        conn.execute(
            "INSERT INTO a3_assignment (assignment_id, reservation_id, contract_id, site, work_from, work_to,"
            " pay_rate, bill_rate) VALUES (?,?,?,?,?,?,?,?)",
            (aid, rid, row["contract_id"], site, work_from, work_to, str(pay_rate or ""), str(bill_rate or "")))
        conn.execute("UPDATE a3_reservation SET status='confirmed', decided_at=datetime('now','localtime'),"
                     " decided_by=?, assignment_id=? WHERE id=?", (auth.username(), aid, rid))
        lease_db.journal(conn, "update", "a3_reservation", rid, f"резервация {rid}", "status", "Чака потвърждение",
                         "Потвърдена")
        lease_db.journal(conn, "create", "a3_assignment", aid,
                         f"назначение {aid}: {lease_status.bg(start)} – {lease_status.bg(end)}", "", "",
                         f"обект: {site}; длъжност: {position}")
        conn.commit()
        return aid, ""
    except Exception:
        conn.rollback()
        raise


def _confirm_refusal(conn, row, start: date, today: date) -> str:
    """Why a pending reservation cannot become an assignment starting on `start`, or '' (read inside the lock):

    - its contract is no longer signed (battery S2-02: the same rule the portal applies to links);
    - the worker is inactive now, or still preparing documents and arrives after `start` (S4-05, S6-04);
    - the start is before the reserved period (S2-04, S4-05): an assignment never begins before what the employer
      reserved, so it cannot reach back into months whose hours or invoices are settled."""
    if row["contract_id"]:
        c = conn.execute("SELECT number, status FROM a3_contract WHERE id=?", (row["contract_id"],)).fetchone()
        if c is None or c["status"] != "signed":
            label = dict(lease_db.CONTRACT_STATUSES).get(c["status"], c["status"]) if c else "изтрит"
            return (f"Договорът на резервацията ({c['number'] if c else '—'}) вече не е подписан, а е „{label}“ – "
                    "резервацията не може да се потвърди")
    st = lease_workers.state(conn, row["candidate_id"], today, with_holds=False)
    if st is None or st.status.key == "inactive":
        return "Работникът вече е неактивен – резервацията не може да се потвърди"
    if st.status.preliminary and st.status.arrival and start < st.status.arrival:
        return (f"Работникът пристига ~{lease_status.bg(st.status.arrival)} – назначението не може да започне преди "
                "пристигането")
    reserved_start, _reserved_end = period_of(row)
    if start < reserved_start:
        return (f"Началото е преди резервирания период (от {lease_status.bg(reserved_start)}) – назначението започва "
                "най-рано от началото на резервацията")
    return ""


def period_of(row) -> tuple[date, date]:
    start = lease_status.d(row["start_date"])
    return start, lease_status.end_of_period(start, row["duration_n"], row["duration_unit"])


def next_day(day: date) -> date:
    return day + timedelta(days=1)
