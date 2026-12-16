"""Stage 3 of leasing: payroll, deductions, costs carried by Staff Management, invoices (pro forma → approval →
the tax invoice's number and dates → payments), the hours annex, exports and reports (spec 5.3–5.6).

Every amount comes from `lease_calc` (no money arithmetic here). Pay is computed from the hours entered for the
month; an invoice is made from the same hours, and it can be approved only when the employer has accepted the
month (`lease_ops.month_accepted`) and the hours have not changed since the pro forma was made.
"""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from decimal import Decimal

from . import lease_calc, lease_db, lease_ops, lease_reserve, lease_status

MONTHS = ["Януари", "Февруари", "Март", "Април", "Май", "Юни", "Юли", "Август", "Септември", "Октомври",
          "Ноември", "Декември"]
DEDUCTION_LABELS = {"accommodation": "Квартира", "transport": "Транспорт", "advance": "Аванс", "other": "Друго"}
COST_LABELS = {k: DEDUCTION_LABELS[k] for k in lease_calc.COST_KINDS}
INVOICE_STATUSES = {"proforma": "Проформа", "approved": "Одобрена проформа", "issued": "Издадена",
                    "cancelled": "Анулирана"}
PAID_STATES = {"unpaid": "Неплатена", "partly": "Платена частично", "paid": "Платена", "overdue": "Просрочена"}


def month_label(ym: str) -> str:
    y, m = ym.split("-")
    return f"{MONTHS[int(m) - 1]} {y}"


# ---------------------------------------------------------------- settings → lease_calc

def payroll_settings(conn) -> lease_calc.PayrollSettings:
    s = lease_db.settings(conn)
    types = lease_db.hour_types(conn)
    return lease_calc.PayrollSettings.build(
        {t["key"]: t.get("pay_coef", "") for t in types},
        lease_calc.percent(s["employee_contribution_pct"]), lease_calc.percent(s["employer_contribution_pct"]),
        lease_calc.percent(s["income_tax_pct"]), s["min_insurable_income"], s["max_insurable_income"])


def vat_rate(conn):
    return lease_calc.percent(lease_db.setting(conn, "vat_pct"))


def labels(conn) -> dict:
    return {t["key"]: t["label"] for t in lease_db.hour_types(conn)}


# ---------------------------------------------------------------- deductions and costs

def _month_rows(conn, table: str, ym: str):
    if table == "a3_deduction":
        return conn.execute("SELECT * FROM a3_deduction WHERE (mode='once' AND from_month=?) OR (mode='monthly'"
                            " AND from_month<=? AND (to_month IS NULL OR to_month='' OR to_month>=?)) ORDER BY id",
                            (ym, ym, ym)).fetchall()
    return conn.execute("SELECT * FROM a3_cost WHERE month=? ORDER BY id", (ym,)).fetchall()


def deductions_for(conn, ym: str) -> dict[int, list]:
    out: dict[int, list] = {}
    for r in _month_rows(conn, "a3_deduction", ym):
        out.setdefault(r["candidate_id"], []).append(
            lease_calc.Deduction(r["kind"], r["label"] or DEDUCTION_LABELS[r["kind"]], lease_calc.dec(r["amount"])))
    return out


def costs_for(conn, ym: str) -> dict[int, dict]:
    out: dict[int, dict] = {}
    for r in _month_rows(conn, "a3_cost", ym):
        k = out.setdefault(r["candidate_id"], {})
        k[r["kind"]] = lease_calc.total([k.get(r["kind"], Decimal(0)), r["amount"]])
    return out


# ---------------------------------------------------------------- payroll (ведомост)

def payroll(conn, ym: str, today: date) -> dict:
    """One payslip per worker who has hours in the month (all leasing assignments together)."""
    ps = payroll_settings(conn)
    first, last = lease_ops.month_bounds(ym)
    asg = lease_ops.assignments(conn, today, leasing_only=True, overlapping=(first, last))
    hrs = lease_ops.hours_of(conn, [a["id"] for a in asg], first, last)
    used = sorted({t for (_a, _d, t), h in hrs.items() if h})
    problems = lease_calc.validate_settings(ps, used or ["regular"])
    deds, costs = deductions_for(conn, ym), costs_for(conn, ym)
    by_worker: dict[int, list] = {}
    for a in asg:
        by_worker.setdefault(a["candidate_id"], []).append(a)
    rows = []
    for cid, items in by_worker.items():
        parts, owners, missing = [], [], []
        per_type: dict[str, list] = {}
        for a in items:
            mine = {}
            for (aid, _d, t), h in hrs.items():
                if aid == a["id"]:
                    mine.setdefault(t, []).append(h)
            for t, hs in mine.items():
                h = lease_calc.total(hs)
                if not h:
                    continue
                per_type.setdefault(t, []).append(h)
                if not a["pay_rate"]:
                    missing.append(a)
                    continue
                parts.append((t, h, a["pay_rate"]))
                owners.append(a)
        if not per_type:
            continue
        row = {"cid": cid, "worker": items[0]["worker"], "name": items[0]["name"], "ref_no": items[0]["ref_no"],
               "assignments": items, "hours": {t: lease_calc.total(v) for t, v in per_type.items()},
               "slip": None, "owners": owners,
               "error": ("няма ставка на работника в назначение при " + ", ".join(sorted({m["client_name"] or "—" for m in missing})))
               if missing else ""}
        row["hours_total"] = lease_calc.total(row["hours"].values())
        if not problems and not missing:
            try:
                row["slip"] = lease_calc.payslip({}, 0, deds.get(cid, []), ps, more=parts)
            except lease_calc.CalcError as exc:
                row["error"] = str(exc)
        row["costs"] = costs.get(cid, {})
        rows.append(row)
    rows.sort(key=lambda r: r["name"].lower())
    slips = [r["slip"] for r in rows if r["slip"]]
    totals = {k: lease_calc.total(getattr(s, k) for s in slips) for k in
              ("gross", "employee_contributions", "tax", "deductions_total", "net", "shortfall",
               "employer_contributions", "total_cost")} if slips else {}
    return {"rows": rows, "problems": problems, "totals": totals, "types": lease_db.hour_types(conn), "ym": ym}


EXPORT_HEAD = ["№", "Работник", "Месец"]


def _export_rows(conn, pr: dict):
    types = pr["types"]
    head = EXPORT_HEAD + [f"{t['label']}, ч" for t in types] + [
        "Часове общо", "Бруто", "Осигуровки (работник)", "Облагаем доход", "Данък", "Удръжки", "Нето",
        "Неудържано", "Осигуровки (работодател)", "Разход общо"]
    out = [head]
    for r in pr["rows"]:
        s = r["slip"]
        if s is None:
            continue
        out.append([r["ref_no"] or r["cid"], r["name"], pr["ym"]] + [r["hours"].get(t["key"], Decimal(0)) for t in types]
                   + [r["hours_total"], s.gross, s.employee_contributions, s.taxable_base, s.tax, s.deductions_total,
                      s.net, s.shortfall, s.employer_contributions, s.total_cost])
    return out


FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def text_cell(v):
    """A text cell as text, never as a formula (battery S3-04, D2-05): a worker's name such as '=HYPERLINK(...)'
    would otherwise run in the accountant's spreadsheet. A leading apostrophe makes Excel show it as typed."""
    if isinstance(v, str) and v.startswith(FORMULA_START):
        return "'" + v
    return v


def payroll_csv(conn, pr: dict) -> bytes:
    """Semicolon-separated, decimal comma, UTF-8 with BOM (opens in Bulgarian Excel as columns)."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    for row in _export_rows(conn, pr):
        w.writerow([str(v).replace(".", ",") if isinstance(v, Decimal) else text_cell(v) for v in row])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def payroll_xlsx(conn, pr: dict) -> bytes:
    import xlsxwriter
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True, "strings_to_formulas": False})   # text stays text (D2-05)
    ws = wb.add_worksheet("Ведомост")
    bold = wb.add_format({"bold": True, "bg_color": "#EEEEEE", "border": 1})
    num = wb.add_format({"num_format": "#,##0.00"})
    for r, row in enumerate(_export_rows(conn, pr)):
        for c, v in enumerate(row):
            if r == 0:
                ws.write(r, c, v, bold)
            elif isinstance(v, Decimal):
                ws.write_number(r, c, float(v), num)   # display copy for the accountant; the program keeps Decimal
            elif isinstance(v, str):
                ws.write_string(r, c, v)
            else:
                ws.write(r, c, v)
    ws.set_column(0, 0, 8)
    ws.set_column(1, 1, 26)
    ws.set_column(2, 30, 13)
    ws.freeze_panes(1, 2)
    wb.close()
    return buf.getvalue()


# ---------------------------------------------------------------- invoices

def _contract_rates(conn, contract_id) -> dict:
    return lease_db.contract_rates(conn, contract_id)


def invoice_input(conn, client_id: int, ym: str, today: date) -> tuple[list, list, list[str]]:
    """(lease_calc lines, their assignment ids, problems) from the employer's hours in the month."""
    first, last = lease_ops.month_bounds(ym)
    asg = lease_ops.assignments(conn, today, client_id=client_id, leasing_only=True, overlapping=(first, last))
    hrs = lease_ops.hours_of(conn, [a["id"] for a in asg], first, last)
    coefs = {t["key"]: t.get("bill_coef", "") for t in lease_db.hour_types(conn)}
    names = labels(conn)
    lines, aids, problems = [], [], []
    for a in asg:
        rates = _contract_rates(conn, a["contract_id"])
        per = {}
        for (aid, _d, t), h in hrs.items():
            if aid == a["id"] and h:
                per.setdefault(t, []).append(h)
        pos = lease_db.position_key(a["position_title"])
        regular = a["bill_rate"] or rates.get((pos, "regular"), "")
        for t in [x["key"] for x in lease_db.hour_types(conn)] + sorted(set(per) - set(coefs)):
            if t not in per:
                continue
            agreed = regular if t == "regular" else rates.get((pos, t), "")
            if not agreed and not regular:
                problems.append(f"{a['name']}: няма ставка за фактуриране ({a['position_title'] or 'без длъжност'})")
                continue
            if t != "regular" and not agreed and not coefs.get(t):
                # review #3: never bill these hours at the regular rate by default (payroll refuses the same)
                problems.append(f"{a['name']}: „{names.get(t, t)}“ – няма договорена ставка или коефициент за "
                                "фактуриране (Настройки → видове часове)")
                continue
            lines.append(lease_calc.InvoiceLineIn(a["name"], a["position_title"], t, lease_calc.total(per[t]),
                                                  agreed or None, regular or None, coefs.get(t) or None))
            aids.append(a["id"])
    return lines, aids, problems


def _store_invoice(conn, iid: int, inv, aids, types=None) -> bool:
    """Write the totals and the lines of a pro forma. False (nothing written) when the invoice is no longer a pro
    forma: approved lines are never rewritten (review #5)."""
    if conn.execute("UPDATE a3_invoice SET net=?, vat_rate=?, vat=?, gross=?, hours=? WHERE id=? AND status='proforma'",
                    (str(inv.net), str(inv.vat_rate), str(inv.vat), str(inv.gross), str(inv.hours_total), iid)
                    ).rowcount != 1:
        return False
    conn.execute("DELETE FROM a3_invoice_line WHERE invoice_id=?", (iid,))
    for ln, aid in zip(inv.lines, aids):
        conn.execute("INSERT INTO a3_invoice_line (invoice_id, assignment_id, worker, position, hour_type, hours, rate,"
                     " amount, fallback) VALUES (?,?,?,?,?,?,?,?,?)",
                     (iid, aid, ln.worker, ln.position, ln.hour_type, str(ln.hours), str(ln.rate), str(ln.amount),
                      1 if ln.fallback else 0))
    return True


_one_writer = lease_reserve.one_writer   # review #5: read, check and write as one writer (BEGIN IMMEDIATE)


@_one_writer
def make_proforma(conn, client_id: int, ym: str, today: date) -> tuple[int | None, str]:
    """Pro forma from the hours entered so far (made again while it is a pro forma)."""
    vr = vat_rate(conn)
    if vr is None:
        return None, "Няма въведена ставка на ДДС (Настройки)"
    lines, aids, problems = invoice_input(conn, client_id, ym, today)
    if problems:
        return None, "; ".join(problems)
    if not lines:
        return None, no_hours_reason(conn, client_id, ym, today)
    try:
        inv = lease_calc.invoice(lines, vr)
    except lease_calc.CalcError as exc:
        return None, str(exc)
    row = conn.execute("SELECT * FROM a3_invoice WHERE employer_id=? AND period=? AND status<>'cancelled'",
                       (client_id, ym)).fetchone()
    if row is not None and row["status"] != "proforma":
        return None, "За този месец вече има одобрена или издадена фактура"
    from . import auth
    if row is None:
        iid = conn.execute("INSERT INTO a3_invoice (employer_id, period, status, created_by) VALUES (?,?,'proforma',?)",
                           (client_id, ym, auth.username())).lastrowid
        action = "create"
    else:
        iid = row["id"]
        action = "update"
    if not _store_invoice(conn, iid, inv, aids):
        return None, "За този месец вече има одобрена или издадена фактура"
    lease_db.journal(conn, action, "a3_invoice", iid, f"проформа {month_label(ym)}", "сума",
                     row["gross"] if row else "", f"{lease_db.fmt_eur(inv.gross)} евро ({inv.hours_total} ч)")
    return iid, ""


def _month_hours(conn, client_id: int, ym: str, today: date) -> tuple[list, Decimal]:
    """The leasing assignments a pro forma for the month takes (invoice_input's own choice) and their hours in it."""
    first, last = lease_ops.month_bounds(ym)
    asg = lease_ops.assignments(conn, today, client_id=client_id, leasing_only=True, overlapping=(first, last))
    hrs = lease_ops.hours_of(conn, [a["id"] for a in asg], first, last)
    return asg, lease_calc.total(h for h in hrs.values() if h)


def months_to_invoice(conn, today: date, client_id=None) -> list[dict]:
    """Employer and month pairs whose hours a pro forma would take and that have no pro forma or invoice yet (a
    cancelled one does not count). Candidates come from the entered hours; each is then checked with the same
    assignments and hours a pro forma reads, so the list never offers a month the pro forma would refuse as empty."""
    sql = ("SELECT DISTINCT a.client_employer_id AS employer_id, e.name AS employer, substr(h.day, 1, 7) AS period"
           " FROM a3_hours h JOIN a2_assignment a ON a.id=h.assignment_id JOIN a3_assignment t ON t.assignment_id=a.id"
           " JOIN employer e ON e.id=a.client_employer_id"
           " WHERE NOT EXISTS (SELECT 1 FROM a3_invoice i WHERE i.employer_id=a.client_employer_id"
           " AND i.period=substr(h.day, 1, 7) AND i.status<>'cancelled')")
    args = []
    if client_id is not None:
        sql += " AND a.client_employer_id=?"
        args.append(client_id)
    out = []
    for r in conn.execute(sql + " ORDER BY period, e.name", args).fetchall():
        _asg, hours = _month_hours(conn, r["employer_id"], r["period"], today)
        if hours > 0:
            out.append({"employer_id": r["employer_id"], "employer": r["employer"], "period": r["period"],
                        "month": month_label(r["period"]), "hours": hours})
    return out


def no_hours_reason(conn, client_id: int, ym: str, today: date) -> str:
    """Why a month gives no pro forma (operator, 2026-12-05: „Няма часове за този месец“ said nothing about why or
    which months do have hours): no leasing worker at the employer that month, or workers without entered hours;
    then the employer's other months with hours and no invoice."""
    row = conn.execute("SELECT name FROM employer WHERE id=?", (client_id,)).fetchone()
    name = row["name"] if row else "Работодателят"
    asg, _hours = _month_hours(conn, client_id, ym, today)
    if asg:
        who = ", ".join(dict.fromkeys(a["name"] for a in asg))
        text = (f"{name} има работници по преотдаване през {month_label(ym)} ({who}), но за месеца няма въведени "
                "часове – въведете ги в „Часове“.")
    else:
        text = f"{name} няма работник по преотдаване през {month_label(ym)}."
    other = [x["month"] for x in months_to_invoice(conn, today, client_id) if x["period"] != ym]
    return text + (" Месеци с часове без фактура: " + ", ".join(other) + "." if other
                   else " Няма други месеци с часове без фактура.")


def invoice_row(conn, iid: int, client_id=None):
    sql, args = "SELECT i.*, e.name AS employer FROM a3_invoice i JOIN employer e ON e.id=i.employer_id WHERE i.id=?", [iid]
    if client_id is not None:
        sql += " AND i.employer_id=?"
        args.append(client_id)
    return conn.execute(sql, args).fetchone()


@_one_writer
def approve(conn, iid: int, today: date) -> str:
    """Approval only on accepted hours that have not changed since the pro forma was made."""
    from . import auth
    row = invoice_row(conn, iid)
    if row is None or row["status"] != "proforma":
        return "Само проформа може да се одобри"
    if not lease_ops.month_accepted(conn, row["employer_id"], row["period"], today):
        return "Работодателят още не е потвърдил часовете за месеца"
    lines, aids, problems = invoice_input(conn, row["employer_id"], row["period"], today)
    # battery S3-08: the assignment is part of the fingerprint (two workers may share a display name)
    stored = [(r["assignment_id"], r["worker"], r["hour_type"], Decimal(r["hours"]), Decimal(r["rate"]))
              for r in conn.execute("SELECT * FROM a3_invoice_line WHERE invoice_id=? ORDER BY id", (iid,))]
    try:
        now = lease_calc.invoice(lines, Decimal(row["vat_rate"])) if lines and not problems else None
    except lease_calc.CalcError as exc:
        return str(exc)
    fresh = [(aid, ln.worker, ln.hour_type, ln.hours, ln.rate) for ln, aid in zip(now.lines, aids)] if now else []
    if fresh != stored:
        return "Часовете или ставките са сменени след проформата – направете проформата отново"
    if conn.execute("UPDATE a3_invoice SET status='approved', approved_at=datetime('now','localtime'), approved_by=?"
                    " WHERE id=? AND status='proforma'", (auth.username(), iid)).rowcount != 1:
        return "Само проформа може да се одобри"
    lease_db.journal(conn, "update", "a3_invoice", iid, f"проформа {month_label(row['period'])}", "status",
                     "Проформа", "Одобрена")
    _freeze_hours(conn, iid, row["period"], aids, today)
    return ""


def _freeze_hours(conn, iid: int, ym: str, aids: list, today: date) -> None:
    """The hours behind the approved invoice, kept with it: the annex shows them, whatever happens later (review #2)."""
    ids = list(dict.fromkeys(a for a in aids if a is not None))
    first, last = lease_ops.month_bounds(ym)
    names = {a["id"]: a["name"] for a in lease_ops.assignments(conn, today, ids=ids)} if ids else {}
    order = {aid: i for i, aid in enumerate(ids)}
    hrs = lease_ops.hours_of(conn, ids, first, last)
    conn.execute("DELETE FROM a3_invoice_hours WHERE invoice_id=?", (iid,))
    conn.executemany("INSERT INTO a3_invoice_hours (invoice_id, assignment_id, worker, day, hour_type, hours)"
                     " VALUES (?,?,?,?,?,?)",
                     [(iid, aid, names.get(aid, "—"), d, t, format(h.normalize(), "f"))
                      for (aid, d, t), h in sorted(hrs.items(), key=lambda kv: (order[kv[0][0]], kv[0][1], kv[0][2]))
                      if h])


def due_default(conn, row, issue: date) -> date | None:
    r = conn.execute("SELECT c.payment_term_days FROM a3_contract c WHERE c.employer_id=? AND c.status='signed'"
                     " ORDER BY c.id DESC", (row["employer_id"],)).fetchone()
    days = lease_db.parse_int(r[0] if r else None, 4)
    if days is not None:
        return issue + timedelta(days=days)
    return None


@_one_writer
def record_tax_invoice(conn, iid: int, number: str, issue: date | None, due: date | None) -> str:
    """The tax invoice is issued in the accounting program; its number and dates are recorded here. With the
    setting „own_invoice_numbering“ on, the program gives the next number itself."""
    from . import auth
    row = invoice_row(conn, iid)
    if row is None or row["status"] != "approved":
        return "Първо одобрете проформата"
    if lease_db.setting(conn, "own_invoice_numbering") == "on":
        n = lease_db.int_setting(conn, "invoice_next_number")
        number = f"{n:010d}"
        lease_db.set_setting(conn, "invoice_next_number", str(n + 1))
    number = number.strip()
    if not number:
        return "Номер на фактурата: задължително"
    if issue is None:
        return "Дата на издаване: дд.мм.гггг"
    due = due or due_default(conn, row, issue)
    if due is None:
        return "Падеж: дд.мм.гггг (в договора няма срок на плащане)"
    if due < issue:
        return f"Падежът ({lease_status.bg(due)}) е преди датата на издаване ({lease_status.bg(issue)})"
    if conn.execute("SELECT 1 FROM a3_invoice WHERE number=? AND id<>?", (number, iid)).fetchone():
        return f"Фактура № {number} вече е записана"
    if conn.execute("UPDATE a3_invoice SET status='issued', number=?, issue_date=?, due_date=?,"
                    " issued_at=datetime('now','localtime'), issued_by=? WHERE id=? AND status='approved'",
                    (number, issue.isoformat(), due.isoformat(), auth.username(), iid)).rowcount != 1:
        return "Първо одобрете проформата"
    lease_db.journal(conn, "update", "a3_invoice", iid, f"фактура {month_label(row['period'])}", "издадена", "",
                     f"№ {number} от {lease_status.bg(issue)}, падеж {lease_status.bg(due)}")
    return ""


@_one_writer
def add_payment(conn, iid: int, paid_on: date | None, amount_text: str, note: str) -> str:
    """A payment on an issued invoice, or (2026-12-05) on an approved pro forma paid before the invoice is issued; the
    payments stay with the row when the invoice is issued. One writer (battery S3-01): the sum paid so far is read
    under the write lock, so two payments at the same moment cannot both pass the „not over what is left“ check."""
    from . import auth
    row = invoice_row(conn, iid)
    if row is None or row["status"] not in ("approved", "issued"):
        return "Плащане се записва само към одобрена проформа или издадена фактура"
    if paid_on is None:
        return "Дата на плащане: дд.мм.гггг"
    try:
        amount = lease_db.parse_money(amount_text, places=2)   # cents at most, no '1E+1' (battery S3-06)
    except ValueError:
        amount = None
    if amount is None or amount <= 0:
        return "Сума: положително число с най-много 2 знака след запетаята, напр. 7038,00"
    paid = sum((lease_db.money(x[0]) or 0 for x in conn.execute(
        "SELECT amount FROM a3_payment WHERE invoice_id=?", (iid,)).fetchall()), lease_db.money("0"))
    remaining = lease_db.money(row["gross"]) - paid
    if amount > remaining:
        return f"Плащането е над останалата сума: остават {lease_db.fmt_eur(remaining)} евро"
    pid = conn.execute("INSERT INTO a3_payment (invoice_id, paid_on, amount, note, created_by) VALUES (?,?,?,?,?)",
                       (iid, paid_on.isoformat(), str(amount), note.strip(), auth.username())).lastrowid
    label = (f"плащане по фактура № {row['number']}" if row["status"] == "issued"
             else f"плащане по проформа {month_label(row['period'])} – {row['employer']}")
    lease_db.journal(conn, "create", "a3_payment", pid, label, "сума", "",
                     f"{lease_db.fmt_eur(amount)} евро на {lease_status.bg(paid_on)}")
    return ""


def paid_state(conn, row, today: date) -> dict:
    """For an issued invoice or an approved pro forma: paid so far, outstanding, state (unpaid, partly, paid, overdue)
    and last payment. A pro forma has no due date, so it is never overdue."""
    pays = conn.execute("SELECT * FROM a3_payment WHERE invoice_id=? ORDER BY paid_on", (row["id"],)).fetchall()
    paid = lease_calc.total(p["amount"] for p in pays)
    gross = lease_calc.dec(row["gross"] or "0")
    left = lease_calc.total([gross, -paid])
    if left <= 0:
        state = "paid"
    elif row["due_date"] and row["due_date"] < today.isoformat():
        state = "overdue"
    else:
        state = "partly" if paid > 0 else "unpaid"
    return {"paid": paid, "left": left if left > 0 else Decimal("0.00"), "state": state, "label": PAID_STATES[state],
            "last": pays[-1]["paid_on"] if pays else None, "payments": pays}


def invoices(conn, today: date, client_id=None) -> list[dict]:
    sql = "SELECT i.*, e.name AS employer FROM a3_invoice i JOIN employer e ON e.id=i.employer_id WHERE i.status<>'cancelled'"
    args = []
    if client_id is not None:
        sql += " AND i.employer_id=?"
        args.append(client_id)
    out = []
    for r in conn.execute(sql + " ORDER BY i.period DESC, i.id DESC", args):
        x = {"r": r, "label": INVOICE_STATUSES[r["status"]], "month": month_label(r["period"]), "pay": None,
             "pro": None, "accepted": lease_ops.month_accepted(conn, r["employer_id"], r["period"], today)}
        if r["status"] == "issued":
            x["pay"] = paid_state(conn, r, today)
        elif r["status"] == "approved":
            # payments on the pro forma (2026-12-05) are shown apart: what is to pay and the unpaid list stay invoices
            x["pro"] = paid_state(conn, r, today)
        out.append(x)
    return out


# ---------------------------------------------------------------- PDFs: the pro forma / invoice data and the hours annex

def _font():
    from pathlib import Path

    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for cand in ("C:/Windows/Fonts/calibri.ttf", "C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/segoeui.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if Path(cand).exists():
            pdfmetrics.registerFont(TTFont("LeaseFont", cand))
            return "LeaseFont"
    return "Helvetica"


def _pdf(title: str, intro: list[str], head: list[str], rows: list[list], foot: list[str]) -> bytes:
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    font = _font()
    st = ParagraphStyle("t", fontName=font, fontSize=9, leading=11)
    h1 = ParagraphStyle("h", parent=st, fontSize=14, leading=17, spaceAfter=6)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm,
                            bottomMargin=14 * mm, title=title)
    story = [Paragraph(escape(title), h1)] + [Paragraph(escape(x), st) for x in intro] + [Spacer(1, 6)]
    data = [[Paragraph(f"<b>{escape(h)}</b>", st) for h in head]] + [[Paragraph(escape(str(c)), st) for c in r] for r in rows]
    t = Table(data, repeatRows=1, splitInRow=1)   # a row taller than a page continues on the next one
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#999999")),
                           ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEEEEE")),
                           ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story += [t, Spacer(1, 6)] + [Paragraph(escape(x), st) for x in foot]
    doc.build(story)
    return buf.getvalue()


def _h(v) -> str:
    return lease_ops.fmt_h(lease_calc.dec(v))


def doc_name(row) -> str:
    """What the PDFs call the document: an issued invoice's PDFs hold its data, not the tax invoice, which the
    accounting program issues (Q12; review #4, re-review item 2); before that it is a pro forma."""
    return f"Данни за фактура № {row['number']}" if row["status"] == "issued" else "Проформа"


def invoice_doc(conn, row) -> dict:
    """The words of the invoice PDF. It is a data document, not the tax invoice (Q12; review #4): the tax invoice
    is issued in the accounting program, so an issued invoice's PDF says „Данни за фактура № …“."""
    labels_ = labels(conn)
    brand = lease_db.portal_name(conn)
    lines = conn.execute("SELECT * FROM a3_invoice_line WHERE invoice_id=? ORDER BY id", (row["id"],)).fetchall()
    vat_pct = f"{lease_calc.as_percent(row['vat_rate']):f}".replace(".", ",")
    title = f"{doc_name(row)} – {month_label(row['period'])}"
    intro = [f"Доставчик: {brand}", f"Получател: {row['employer']}"]
    if row["status"] == "issued":
        intro.append(f"Дата: {lease_status.bg(lease_status.d(row['issue_date']))} · падеж: "
                     f"{lease_status.bg(lease_status.d(row['due_date']))}")
        intro.append("Данъчната фактура се издава от счетоводната програма.")
    else:
        intro.append("Проформа – не е данъчна фактура.")
    rows = [[ln["worker"], ln["position"], labels_.get(ln["hour_type"], ln["hour_type"]), _h(ln["hours"]),
             lease_db.fmt_eur(ln["rate"]) + (" *" if ln["fallback"] else ""), lease_db.fmt_eur(ln["amount"])] for ln in lines]
    foot = [f"Без ДДС: {lease_db.fmt_eur(row['net'])} евро",
            f"ДДС {vat_pct}%: {lease_db.fmt_eur(row['vat'])} евро",
            f"Общо: {lease_db.fmt_eur(row['gross'])} евро"]
    if any(ln["fallback"] for ln in lines):
        foot.append("* редовната ставка по договора, умножена по коефициента за вида часове (няма отделна договорена ставка)")
    return {"title": title, "intro": intro, "head": ["Работник", "Длъжност", "Вид", "Часове", "Ставка, евро", "Сума, евро"],
            "rows": rows, "foot": foot}


def invoice_pdf(conn, row) -> bytes:
    doc = invoice_doc(conn, row)
    return _pdf(doc["title"], doc["intro"], doc["head"], doc["rows"], doc["foot"])


def annex_data(conn, row) -> dict:
    """The hours annex of an invoice: cells (worker, day, hour type, hours) in the order of the invoice lines.
    Approved or issued: the hours frozen at approval (review #2); a pro forma: the hours entered so far."""
    inv_lines = conn.execute("SELECT assignment_id, worker, hours FROM a3_invoice_line WHERE invoice_id=? ORDER BY id",
                             (row["id"],)).fetchall()
    lost: dict[str, list] = {}       # lines whose assignment was deleted before review #1 closed that path
    for r in inv_lines:
        if r["assignment_id"] is None:
            lost.setdefault(r["worker"], []).append(r["hours"])
    frozen = conn.execute("SELECT * FROM a3_invoice_hours WHERE invoice_id=? ORDER BY id", (row["id"],)).fetchall()
    if row["status"] in ("approved", "issued") and frozen:
        cells = [((r["assignment_id"], r["worker"]), lease_status.d(r["day"]), r["hour_type"], lease_calc.dec(r["hours"]))
                 for r in frozen]
    else:
        aids = list(dict.fromkeys(r["assignment_id"] for r in inv_lines if r["assignment_id"] is not None))
        first, last = lease_ops.month_bounds(row["period"])
        names = {a["id"]: a["name"] for a in lease_ops.assignments(conn, date.today(), ids=aids)} if aids else {}
        order = {aid: i for i, aid in enumerate(aids)}
        hrs = lease_ops.hours_of(conn, aids, first, last)
        cells = [((aid, names.get(aid, "—")), lease_status.d(d), t, h)
                 for (aid, d, t), h in sorted(hrs.items(), key=lambda kv: (order[kv[0][0]], kv[0][1], kv[0][2])) if h]
    return {"cells": [(who[1], d, t, h) for who, d, t, h in cells], "keys": [who for who, *_rest in cells],
            "total": row["hours"], "lost": lost, "frozen": bool(frozen) and row["status"] in ("approved", "issued")}


def annex_doc(conn, row) -> dict:
    """The words and rows of the „Приложение“ PDF: hours per worker and day of the month, by hour type."""
    types = lease_db.hour_types(conn)
    data = annex_data(conn, row)
    grid: dict[tuple, dict] = {}
    for key, (_name, d, t, h) in zip(data["keys"], data["cells"]):
        grid.setdefault(key, {}).setdefault(d, {})[t] = h
    rows = []
    for (_aid, name), by_day in grid.items():
        for d in sorted(by_day):
            rows.append([name, lease_status.bg(d)] + [_h(by_day[d][t["key"]]) if by_day[d].get(t["key"]) else ""
                                                      for t in types])
        per = [lease_calc.total(v.get(t["key"], 0) for v in by_day.values()) for t in types]
        rows.append([name + " – общо", ""] + [_h(p) for p in per])
    title = f"Приложение: отработени часове – {month_label(row['period'])}"
    intro = [f"{row['employer']} · {doc_name(row)}"]
    foot = [f"Общо часове: {_h(row['hours'])}"] + [
        f"{w}: {_h(lease_calc.total(hs))} ч по фактурата без назначение (изтрито) – часовете по дни не са налични"
        for w, hs in data["lost"].items()]
    return {"title": title, "intro": intro, "head": ["Работник", "Ден"] + [t["label"] for t in types], "rows": rows,
            "foot": foot}


def annex_pdf(conn, row) -> bytes:
    """Приложение: hours per worker and day of the month, by hour type (the employer's confirmed report)."""
    doc = annex_doc(conn, row)
    return _pdf(doc["title"], doc["intro"], doc["head"], doc["rows"], doc["foot"])


# ---------------------------------------------------------------- reports (spec 5.6)

def margin_report(conn, months: list[str], today: date) -> dict:
    """Margin per worker-month (lease_calc.margin: invoice lines of the worker minus gross pay, employer
    contributions and the costs carried less what was recovered), then by employer (the worker's costs shared
    by the gross earned at each employer) and by month. Revenue counts invoices that are not cancelled."""
    by_worker, by_employer, by_month, missing = {}, {}, {}, []
    for ym in months:
        pr = payroll(conn, ym, today)
        if pr["problems"]:
            missing.append(f"{month_label(ym)}: {pr['problems'][0]}")
            continue
        lines = conn.execute(
            "SELECT l.*, i.employer_id, e.name AS employer FROM a3_invoice_line l JOIN a3_invoice i ON i.id=l.invoice_id"
            " JOIN employer e ON e.id=i.employer_id WHERE i.period=? AND i.status<>'cancelled'", (ym,)).fetchall()
        known = {ln["assignment_id"] for ln in lines if ln["assignment_id"] is not None}
        asg_worker = {a["id"]: a["candidate_id"] for a in lease_ops.assignments(conn, today, ids=known)} if known else {}
        # a line whose assignment is gone (review #1): its revenue counts, under the line's worker, with no known cost
        orphans: dict[tuple, list] = {}
        for ln in lines:
            if ln["assignment_id"] is None:
                orphans.setdefault((ln["worker"], ln["employer_id"], ln["employer"]), []).append(ln["amount"])
        for (wname, eid, ename), amounts in orphans.items():
            m = lease_calc.margin(lease_calc.total(amounts), [], {})
            by_worker.setdefault((None, f"{wname} (без назначение)"), []).append(m)
            by_month.setdefault(ym, []).append(m)
            by_employer.setdefault((eid, ename), []).append((m.invoice_net, lease_calc.total([])))
            missing.append(f"{month_label(ym)}: {wname} – {lease_db.fmt_eur(m.invoice_net)} евро по фактура без "
                           "назначение (изтрито); разходът не е известен")
        for r in pr["rows"]:
            s = r["slip"]
            if s is None:
                continue
            mine = [ln for ln in lines if asg_worker.get(ln["assignment_id"]) == r["cid"]]
            revenue = lease_calc.total(ln["amount"] for ln in mine)
            m = lease_calc.margin(revenue, [s], r["costs"])
            key = (r["cid"], r["name"])
            by_worker.setdefault(key, []).append(m)
            by_month.setdefault(ym, []).append(m)
            # by employer: each employer's revenue, minus the worker's month cost shared by the gross earned there
            emps = sorted({(ln["employer_id"], ln["employer"]) for ln in mine} | {(a["client_employer_id"], a["client_name"]) for a in r["owners"]})
            earned = []
            for eid, _n in emps:
                amounts = [ln.amount for ln, a in zip(s.lines, r["owners"]) if a["client_employer_id"] == eid]
                earned.append(lease_calc.total(amounts))
            cost = lease_calc.total([s.gross, s.employer_contributions, m.net_extra_costs])
            for (eid, ename), share in zip(emps, lease_calc.apportion(cost, earned)):
                rev = lease_calc.total(ln["amount"] for ln in mine if ln["employer_id"] == eid)
                by_employer.setdefault((eid, ename), []).append((rev, share))

    def fold(ms):
        return {"revenue": lease_calc.total(m.invoice_net for m in ms), "gross": lease_calc.total(m.gross_pay for m in ms),
                "contributions": lease_calc.total(m.employer_contributions for m in ms),
                "extra": lease_calc.total(m.net_extra_costs for m in ms), "margin": lease_calc.total(m.margin for m in ms)}
    emp_rows = []
    for (eid, name), pairs in sorted(by_employer.items(), key=lambda kv: (kv[0][1] or "").lower()):
        rev = lease_calc.total(p[0] for p in pairs)
        cost = lease_calc.total(p[1] for p in pairs)
        emp_rows.append({"name": name, "revenue": rev, "cost": cost, "margin": lease_calc.total([rev, -cost])})
    return {"workers": [{"name": k[1], **fold(v)} for k, v in sorted(by_worker.items(), key=lambda kv: kv[0][1].lower())],
            "employers": emp_rows, "months": [{"ym": k, "label": month_label(k), **fold(v)} for k, v in sorted(by_month.items())],
            "missing": missing}


def freeing(conn, today: date, days_: int) -> list:
    """Workers at work whose assignment ends inside the next `days_` days (spec 5.6: 30/60), as (state, the day
    after the end, the day the worker is booked again or None). The end is the assignment's (`Status.until`,
    back-to-back assignments joined), not `free_from`, the first day a reservation fits, which the portal uses
    (battery P-5). The day listed is the first from which the shortest reservation fits (`lease_status.first_fit`,
    LEASING-1): a follow-up booked so soon that no reservation fits in between moves it to the follow-up's end
    (review REV-LEASING-1), and the worker is listed only while his last busy day (the day before) is inside the
    window, the same rule as the assignment end above (R3V-LEASING-1: an end on day 30 is in the 30-day list); an
    open-ended follow-up (no such day) leaves him out. A booking after that day is named, so the report never
    calls a booked worker simply free."""
    from . import lease_workers
    until = today + timedelta(days=days_)
    out = []
    for st in lease_workers.states(conn, today).values():
        if st.status.key == "working" and st.status.until and st.status.until <= until:
            day = lease_status.first_fit(st.status.busy, st.status.until + timedelta(days=1))
            if day is None or day - timedelta(days=1) > until:
                continue
            last = lease_status.free_until(st.status.busy, day)
            out.append((st, day, last + timedelta(days=1) if last is not None else None))
    return sorted(out, key=lambda x: (x[1], x[0].w.id))


def unpaid(conn, today: date) -> list[dict]:
    return [x for x in invoices(conn, today) if x["pay"] and x["pay"]["state"] != "paid"]


def paid_proformas(conn, today: date) -> list[dict]:
    """Approved pro formas paid in full whose invoice is not issued yet (the leasing home page reminds of them)."""
    out = []
    for r in conn.execute("SELECT i.*, e.name AS employer FROM a3_invoice i JOIN employer e ON e.id=i.employer_id"
                          " WHERE i.status='approved' AND EXISTS (SELECT 1 FROM a3_payment p WHERE p.invoice_id=i.id)"
                          " ORDER BY i.period, i.id"):
        pay = paid_state(conn, r, today)
        if pay["state"] == "paid":
            out.append({"r": r, "month": month_label(r["period"]), "pay": pay})
    return out
