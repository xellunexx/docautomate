"""Worker profiles and the employment chain (agent A2).

CV-like worker pages, Nepal employment history and Bulgaria assignments. The assignment row is deliberately
payroll-ready (wage basis, period and expected hours) but this module never calculates pay.
"""
from __future__ import annotations

import json
from datetime import date

from flask import abort, flash, redirect, render_template, request, url_for

from . import auth, db as dbm
from . import forms
from .db import get_db

HISTORY_FIELDS = [
    forms.F("employer_name", "Работодател в Непал", wide=True,
            help="Името на фирмата или организацията, както работникът го е казал. Това е свободен текст, не е фирма от българската база"),
    forms.F("position_title", "Длъжност или работа", help="Например готвач, шофьор, строителен работник"),
    forms.F("location", "Място", help="Град, район или държава, ако работата не е била само в Непал"),
    forms.F("start_date", "От дата", "date", help="Може да остане празно, ако датата не се знае"),
    forms.F("end_date", "До дата", "date", help="Празно означава продължаваща или неизвестна крайна дата"),
    forms.F("description", "Описание", "textarea", wide=True,
            help="Свободен текст: задачи, отговорности, причина за напускане или други сведения от разговора"),
    forms.F("source", "Източник", help="Откъде е сведението: разговор, автобиография, документ"),
]

ASSIGNMENT_FIELDS = [
    forms.F("start_date", "От дата", "date", required=True,
            help="Първият ден, от който работникът е разпределен към тази фирма"),
    forms.F("end_date", "До дата", "date",
            help="Празно означава текущо разпределение. За приключило разпределение въведете последния ден"),
    forms.F("position_title", "Длъжност при разпределението",
            help="Свободен текст. Ако изберете длъжност от базата, това поле може да остане празно"),
    forms.F("wage_basis", "Основа за заплащане",
            help="Само справка за бъдещата фаза на заплащане: сума, ставка или друг текст. Тук не се изчислява нищо"),
    forms.F("wage_currency", "Валута", help="Например лв или евро"),
    forms.F("wage_period", "Период на заплащане",
            help="Свободен текст, например на час, на ден или месечно. Точните правила за заплащане още не са решени"),
    forms.F("hours_per_week", "Часове на седмица",
            help="Справка за бъдещото отчитане на труд. Въведете само число или кратък текст"),
    forms.F("payroll_notes", "Бележки за заплащане", "textarea", wide=True,
            help="Уговорки за аванси, командировъчни, нощни смени и други. Няма изчисления"),
    forms.F("notes", "Бележки", "textarea", wide=True, help="Свободен текст само за справка"),
]


def _one_or_404(sql, *args):
    row = get_db().execute(sql, args).fetchone()
    if row is None:
        abort(404)
    return row


def _insert(table, values):
    cols = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    d = get_db()
    cur = d.execute(f'INSERT INTO "{table}" ({cols}) VALUES ({marks})', list(values.values()))
    if table in auth.AUDITED:
        row = d.execute(f'SELECT * FROM "{table}" WHERE id=?', (cur.lastrowid,)).fetchone()
        auth.log("create", table, cur.lastrowid, auth.record_label(table, row))
    d.commit()
    return cur.lastrowid


def _update(table, row_id, values):
    sets = ", ".join(f"{k}=?" for k in values) + ", updated_at=datetime('now','localtime')"
    d = get_db()
    before = d.execute(f'SELECT * FROM "{table}" WHERE id=?', (row_id,)).fetchone() if table in auth.AUDITED else None
    d.execute(f'UPDATE "{table}" SET {sets} WHERE id=?', [*values.values(), row_id])
    if table in auth.AUDITED:
        auth.log_changes(table, row_id, before, values)
    d.commit()


def overlap_ids(rows) -> set[int]:
    """Rows of one worker whose date intervals intersect. Open end means the interval continues."""
    out = set()
    by_worker = {}
    for row in rows:
        by_worker.setdefault(row["candidate_id"], []).append(row)
    for mine in by_worker.values():
        for i, a in enumerate(mine):
            for b in mine[i + 1:]:
                a_end = a["end_date"] or "9999-12-31"
                b_end = b["end_date"] or "9999-12-31"
                if a["start_date"] <= b_end and b["start_date"] <= a_end:
                    out.update((a["id"], b["id"]))
    return out


def _leasing_delete_refusal(conn, aids) -> str:
    """a3: where leasing is on, an assignment with worked hours or invoice lines is not deleted (review #1)."""
    from flask import current_app
    if not current_app.config.get("LEASING"):
        return ""
    from . import lease_ops
    return lease_ops.delete_refusal(conn, aids)


def _leasing_overlap(conn, cid: int, start: str, end: str | None, exclude_id: int | None) -> str:
    """a3: where leasing is on (Staff Management), two assignments of one worker may not overlap (spec 5.1):
    the save is refused with the reason. Elsewhere A2's rule stays: allowed and flagged."""
    from flask import current_app
    if not current_app.config.get("LEASING"):
        return ""
    from . import lease_reserve
    clash = lease_reserve.overlapping(conn, cid, date.fromisoformat(start), date.fromisoformat(end) if end else None,
                                      exclude_id=exclude_id)
    return lease_reserve.overlap_text(clash) if clash else ""


def is_current(row, on_date=None) -> bool:
    day = on_date or date.today().isoformat()
    return row["start_date"] <= day and (not row["end_date"] or row["end_date"] >= day)


ASSIGNMENT_SELECT = (
    "SELECT a.*, c.name_cyr AS worker, c.name_lat AS worker_lat, c.ref_no AS worker_ref,"
    " e.name AS employer, ce.name AS client, p.title AS position_catalog"
    " FROM a2_assignment a"
    " JOIN candidate c ON c.id=a.candidate_id"
    " JOIN employer e ON e.id=a.employer_id"
    " LEFT JOIN employer ce ON ce.id=a.client_employer_id"
    " LEFT JOIN position p ON p.id=a.position_id"
)


def role_labels(conn) -> dict:
    """Display labels of the two structural employer roles, editable through A1's role table."""
    rows = conn.execute("SELECT code, label FROM a1_employer_role").fetchall()
    labels = {r["code"]: r["label"] for r in rows}
    return {
        "employer_of_record": labels.get("employer_of_record", "Работодател по трудов договор"),
        "client": labels.get("client", "Фирма на обекта"),
    }


def assignment_rows(conn, employer_id=None, worker_id=None, on_date=None, include_all=False, firm_role=None):
    """Assignments, optionally only the ones current on `on_date` (default today), filterable by firm/worker."""
    sql, where, args = ASSIGNMENT_SELECT, [], []
    if not include_all:
        day = on_date or date.today().isoformat()
        where.append("a.start_date<=? AND (a.end_date IS NULL OR a.end_date>=?)")
        args += [day, day]
    if employer_id:
        if firm_role == "employer_of_record":
            where.append("a.employer_id=?")
            args.append(employer_id)
        elif firm_role == "client":
            where.append("a.client_employer_id=?")
            args.append(employer_id)
        else:
            where.append("(a.employer_id=? OR a.client_employer_id=?)")
            args += [employer_id, employer_id]
    if worker_id:
        where.append("a.candidate_id=?")
        args.append(worker_id)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY e.name, ce.name, c.name_cyr, a.start_date"
    return conn.execute(sql, args).fetchall()


def _profile_data(cid):
    d = get_db()
    worker = d.execute(
        "SELECT ca.*, co.name AS citizenship, bc.name AS birth_country, e.name AS employer, p.title AS position"
        " FROM candidate ca LEFT JOIN country co ON co.id=ca.citizenship_id"
        " LEFT JOIN country bc ON bc.id=ca.birth_country_id"
        " LEFT JOIN employer e ON e.id=ca.employer_id LEFT JOIN position p ON p.id=ca.position_id"
        " WHERE ca.id=?", (cid,)).fetchone()
    if worker is None:
        abort(404)
    files = {}
    for a in d.execute("SELECT * FROM attachment WHERE owner_type='worker' AND owner_id=? AND case_id IS NULL"
                       " ORDER BY uploaded_at, id",
                       (cid,)):
        files.setdefault(a["category"], []).append(a)
    history = d.execute("SELECT * FROM a2_employment_history WHERE candidate_id=?"
                        " ORDER BY coalesce(start_date, ''), id", (cid,)).fetchall()
    assignments = d.execute(ASSIGNMENT_SELECT + " WHERE a.candidate_id=? ORDER BY a.start_date, a.id",
                            (cid,)).fetchall()
    return worker, files, history, assignments


def _parse_relation(form, errors):
    def number(name, label, required=False):
        raw = (form.get(name) or "").strip()
        if not raw:
            if required:
                errors[name] = f"{label}: задължително поле"
            return None
        try:
            return int(raw)
        except ValueError:
            errors[name] = f"{label}: невалиден избор"
            return None
    return (number("employer_id", "Работодател по трудов договор", required=True),
            number("client_employer_id", "Фирма на обекта"),
            number("position_id", "Длъжност от базата"))


def register(app) -> None:
    @app.get("/workers/<int:cid>/profile")
    def worker_profile(cid):
        worker, files, history, assignments = _profile_data(cid)
        return render_template(
            "worker_profile.html", row=worker, files=files, attach_groups=dbm.WORKER_ATTACHMENTS,
            history=history, assignments=assignments, overlaps=overlap_ids(assignments),
            today=date.today().isoformat(), role_labels=role_labels(get_db()))

    @app.route("/workers/<int:cid>/history/new", methods=["GET", "POST"])
    @app.route("/workers/<int:cid>/history/<int:hid>/edit", methods=["GET", "POST"])
    def employment_history_edit(cid, hid=None):
        d = get_db()
        worker = _one_or_404("SELECT id, ref_no, name_cyr, name_lat FROM candidate WHERE id=?", cid)
        row = _one_or_404("SELECT * FROM a2_employment_history WHERE id=? AND candidate_id=?", hid, cid) if hid else None
        values = dict(row) if row else {}
        errors = {}
        if request.method == "POST":
            try:
                data = forms.parse_form(HISTORY_FIELDS, request.form)
                if data.get("start_date") and data.get("end_date") and data["end_date"] < data["start_date"]:
                    raise forms.FormError({"end_date": "До дата: не може да е преди началната дата"})
                data["candidate_id"] = cid
                if row:
                    data.pop("candidate_id")
                    _update("a2_employment_history", hid, data)
                else:
                    _insert("a2_employment_history", data)
                flash("Трудовата история е записана.", "ok")
                return redirect(url_for("worker_profile", cid=cid) + "#nepal")
            except forms.FormError as exc:
                errors = exc.errors
                values = {**values, **request.form.to_dict()}
        return render_template("employment_history_edit.html", worker=worker, row=row, values=values,
                               errors=errors, fields=HISTORY_FIELDS)

    @app.post("/workers/<int:cid>/history/<int:hid>/delete")
    def employment_history_delete(cid, hid):
        d = get_db()
        row = _one_or_404("SELECT * FROM a2_employment_history WHERE id=? AND candidate_id=?", hid, cid)
        label = auth.record_label("a2_employment_history", row)
        d.execute("DELETE FROM a2_employment_history WHERE id=?", (row["id"],))
        auth.log("delete", "a2_employment_history", row["id"], label, "",
                 json.dumps(dict(row), ensure_ascii=False, default=str), "")
        d.commit()
        flash("Записът от трудовата история е изтрит.", "ok")
        return redirect(url_for("worker_profile", cid=cid) + "#nepal")

    def _assignment_form_data():
        d = get_db()
        return {
            "employers": d.execute("SELECT id, name FROM employer ORDER BY name").fetchall(),
            "positions": d.execute("SELECT p.id, p.title, p.employer_id, e.name AS employer"
                                   " FROM position p JOIN employer e ON e.id=p.employer_id"
                                   " ORDER BY e.name, p.title").fetchall(),
            "role_labels": role_labels(d),
        }

    @app.route("/workers/<int:cid>/assignments/new", methods=["GET", "POST"])
    def assignment_new(cid):
        return _assignment_edit(cid, None)

    @app.route("/assignments/<int:aid>/edit", methods=["GET", "POST"])
    def assignment_edit(aid):
        row = _one_or_404("SELECT * FROM a2_assignment WHERE id=?", aid)
        return _assignment_edit(row["candidate_id"], row)

    def _assignment_edit(cid, row):
        d = get_db()
        worker = _one_or_404("SELECT id, ref_no, name_cyr, name_lat FROM candidate WHERE id=?", cid)
        values = dict(row) if row else {}
        errors = {}
        if request.method == "POST":
            try:
                data, errs = {}, {}
                try:
                    data = forms.parse_form(ASSIGNMENT_FIELDS, request.form)
                except forms.FormError as exc:
                    errs.update(exc.errors)
                employer_id, client_id, position_id = _parse_relation(request.form, errs)
                if employer_id and not d.execute("SELECT 1 FROM employer WHERE id=?", (employer_id,)).fetchone():
                    errs["employer_id"] = "Работодател по трудов договор: няма такъв запис"
                if client_id and not d.execute("SELECT 1 FROM employer WHERE id=?", (client_id,)).fetchone():
                    errs["client_employer_id"] = "Фирма на обекта: няма такъв запис"
                if position_id and not d.execute("SELECT 1 FROM position WHERE id=?", (position_id,)).fetchone():
                    errs["position_id"] = "Длъжност от базата: няма такъв запис"
                if data.get("start_date") and data.get("end_date") and data["end_date"] < data["start_date"]:
                    errs["end_date"] = "До дата: не може да е преди началната дата"
                if not errs and data.get("start_date"):
                    clash = _leasing_overlap(d, cid, data["start_date"], data.get("end_date"), row["id"] if row else None)
                    if clash:
                        errs["start_date"] = clash
                if errs:
                    raise forms.FormError(errs)
                data.update({"candidate_id": cid, "employer_id": employer_id,
                             "client_employer_id": client_id, "position_id": position_id})
                if row:
                    data.pop("candidate_id")
                    _update("a2_assignment", row["id"], data)
                else:
                    _insert("a2_assignment", data)
                flash("Разпределението е записано.", "ok")
                return redirect(url_for("worker_profile", cid=cid) + "#bulgaria")
            except forms.FormError as exc:
                errors = exc.errors
                values = {**values, **request.form.to_dict()}
        return render_template("assignment_edit.html", worker=worker, row=row, values=values, errors=errors,
                               fields=ASSIGNMENT_FIELDS, **_assignment_form_data())

    @app.post("/assignments/<int:aid>/delete")
    def assignment_delete(aid):
        d = get_db()
        row = _one_or_404("SELECT * FROM a2_assignment WHERE id=?", aid)
        why = _leasing_delete_refusal(d, [aid])   # a3: hours and invoices of a leasing assignment are kept
        if why:
            flash(why, "error")
            return redirect(url_for("worker_profile", cid=row["candidate_id"]) + "#bulgaria")
        label = auth.record_label("a2_assignment", row)
        d.execute("DELETE FROM a2_assignment WHERE id=?", (aid,))
        auth.log("delete", "a2_assignment", aid, label, "",
                 json.dumps(dict(row), ensure_ascii=False, default=str), "")
        d.commit()
        flash("Разпределението е изтрито.", "ok")
        return redirect(url_for("worker_profile", cid=row["candidate_id"]) + "#bulgaria")

    @app.get("/assignments")
    def assignment_board():
        d = get_db()
        employer_id = request.args.get("employer", type=int)
        worker_id = request.args.get("worker", type=int)
        firm_role = request.args.get("firm_role") if request.args.get("firm_role") in {"employer_of_record", "client"} else None
        include_all = request.args.get("scope") == "all"
        rows = assignment_rows(d, employer_id=employer_id, worker_id=worker_id, include_all=include_all,
                               firm_role=firm_role)
        worker_ids = sorted({row["candidate_id"] for row in rows})
        if worker_ids:
            marks = ", ".join("?" for _ in worker_ids)
            overlap_rows = d.execute(ASSIGNMENT_SELECT + f" WHERE a.candidate_id IN ({marks})",
                                     worker_ids).fetchall()
            overlaps = overlap_ids(overlap_rows)
        else:
            overlaps = set()
        return render_template(
            "assignment_board.html", rows=rows, overlaps=overlaps, include_all=include_all,
            f_employer=employer_id, f_worker=worker_id, f_firm_role=firm_role, today=date.today().isoformat(),
            employers=d.execute("SELECT id, name FROM employer ORDER BY name").fetchall(),
            workers=d.execute("SELECT id, ref_no, name_cyr, name_lat FROM candidate ORDER BY name_cyr").fetchall(),
            role_labels=role_labels(d))


def apply_intake_to_candidate(conn, cid: int | None, answers: dict) -> int:
    """Create (if unlinked) or enrich a candidate row and append repeatable Section 4 work history.

    Kept in `profiles.py` (outside `lease_*.py`) to preserve `tests/test_lease_source.py` table-boundary checks.
    """
    p2 = answers.get("personal") or {}
    p3 = answers.get("education") or {}
    p1 = answers.get("desired_job") or {}
    first = (p2.get("first_name") or "").strip()
    surname = (p2.get("surname") or "").strip()
    full_name = " ".join(x for x in (first, surname) if x) or "New Worker"
    g_raw = (p2.get("gender") or "").strip().upper()
    gender = "M" if g_raw.startswith("M") else "F" if g_raw.startswith("F") else ""
    bdate = (p2.get("date_of_birth") or "").strip() or None
    phone = (p2.get("whatsapp") or "").strip()
    edu = (p3.get("highest_education") or "").strip()
    spec = ", ".join(p1.get("positions") or [])[:120]

    if cid is None:
        country_id = None
        nat = (p2.get("nationality") or "").strip().lower()
        if nat:
            row = conn.execute(
                "SELECT id FROM country WHERE lower(name)=? OR lower(aliases) LIKE ?",
                (nat, f"%{nat}%"),
            ).fetchone()
            if row:
                country_id = row["id"]
        cid = conn.execute(
            "INSERT INTO candidate (name_lat, gender, birth_date, citizenship_id, phone, education,"
            " specialty, status) VALUES (?,?,?,?,?,?,?,'Готови документи')",
            (full_name, gender, bdate, country_id, phone, edu, spec),
        ).lastrowid
    else:
        cur = conn.execute("SELECT phone, education, specialty FROM candidate WHERE id=?", (cid,)).fetchone()
        if cur:
            conn.execute(
                "UPDATE candidate SET phone=CASE WHEN phone='' THEN ? ELSE phone END,"
                " education=CASE WHEN education='' THEN ? ELSE education END,"
                " specialty=CASE WHEN specialty='' THEN ? ELSE specialty END,"
                " updated_at=datetime('now','localtime') WHERE id=?",
                (phone, edu, spec, cid),
            )

    existing = {
        (
            (r["employer_name"] or "").strip().lower(),
            (r["position_title"] or "").strip().lower(),
            (r["start_date"] or "").strip(),
        )
        for r in conn.execute(
            "SELECT employer_name, position_title, start_date FROM a2_employment_history WHERE candidate_id=?",
            (cid,),
        ).fetchall()
    }
    for job in (answers.get("work_experience") or []):
        emp = (job.get("company") or "").strip()
        pos = (job.get("job_title") or "").strip()
        loc = (job.get("country") or "").strip()
        frm = (job.get("from_date") or "").strip() or None
        to = None if job.get("still_working") else ((job.get("to_date") or "").strip() or None)
        duties = (job.get("duties") or "").strip()
        sig = (emp.lower(), pos.lower(), frm or "")
        if not (emp or pos) or sig in existing:
            continue
        existing.add(sig)
        conn.execute(
            "INSERT INTO a2_employment_history (candidate_id, employer_name, position_title, location,"
            " start_date, end_date, description, source) VALUES (?,?,?,?,?,?,?,'анкета')",
            (cid, emp, pos, loc, frm, to, duties),
        )
    return int(cid)

