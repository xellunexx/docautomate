"""Leasing for staff (/leasing): clients, contracts and their rates, links, the workers' portal profile,
reservations (confirm into an assignment or refuse) and the settings.

Roles (docs/leasing.md, D3): every staff user does the operational work; the settings (and in Stage 3 the
margin report) are for the super user only.
"""
from __future__ import annotations

import io
import json
import secrets
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request, send_from_directory,
                   url_for)

from . import (auth, lease_calc, lease_db, lease_intake, lease_notify, lease_ops, lease_pay, lease_portal,
               lease_reserve, lease_source, lease_status, lease_video, lease_workers)
from .db import get_db
from .grammar import days_bg, parse_date

bp = Blueprint("lease_admin", __name__, url_prefix="/leasing")


def register(app) -> None:
    app.add_template_filter(lease_ops.count_word, "count_word")
    app.register_blueprint(bp)

    @app.context_processor
    def _lease_nav():
        from flask import has_request_context
        if not has_request_context() or not auth.current_user():
            return {}
        try:
            count = lease_notify.staff_notices(get_db(), date.today())["count"]
        except Exception:  # noqa: BLE001  (a menu badge must never break a page)
            count = 0
        return {"lease_nav": {"count": count}}


def files_dir() -> Path:
    p = Path(current_app.config["DATA_DIR"]) / "lease"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _one(sql, *args):
    row = get_db().execute(sql, args).fetchone()
    if row is None:
        abort(404)
    return row


def _changes(db, entity, entity_id, label, before: dict, after: dict) -> None:
    for k, v in after.items():
        old = "" if before.get(k) is None else str(before.get(k))
        new = "" if v is None else str(v)
        if old != new:
            lease_db.journal(db, "update", entity, entity_id, label, k, old, new)


# ---------------------------------------------------------------- home: notices

@bp.get("")
def home():
    db = get_db()
    today = date.today()
    notices = lease_notify.staff_notices(db, today)
    sts = lease_workers.states(db, today)
    counts = {}
    for st in sts.values():
        counts[st.status.key] = counts.get(st.status.key, 0) + 1
    names = {cid: st.w for cid, st in sts.items()}
    return render_template("lease_home.html", n=notices, counts=counts, labels=lease_status.LABELS, names=names,
                           today=today, duration_label=lease_reserve.duration_label, mail_ok=lease_notify.mail_ready(db))


# ---------------------------------------------------------------- clients

CLIENT_FIELDS = [
    ("vat_no", "ДДС номер", "Номер по ДДС на фирмата, за фактурите. Празно, ако фирмата не е регистрирана по ДДС"),
    ("contact_name", "Лице за контакт", "Човекът при работодателя, с когото се уговарят резервациите и часовете"),
    ("contact_email", "Имейл за портала", "На този имейл отиват линкът и кодът за вход в портала"),
    ("contact_phone", "Телефон за контакт", "Телефонът на лицето за контакт"),
    ("public_label", "Описание за другите работодатели", "Как другите работодатели виждат тази фирма в историята на "
     "работника, напр. „Хотел, Слънчев бряг“. Името на фирмата се показва само ако в настройките е избрано „с име“"),
    ("notes", "Бележки", "Само за вас; не се показват в портала"),
]


@bp.get("/clients")
def clients():
    db = get_db()
    rows = db.execute(
        "SELECT e.id, e.name, e.eik, cl.contact_name, cl.contact_email, cl.public_label,"
        " (SELECT count(*) FROM a3_contract c WHERE c.employer_id=e.id) AS ncontracts,"
        " (SELECT count(*) FROM a3_contract c WHERE c.employer_id=e.id AND c.status='signed') AS nsigned"
        " FROM employer e LEFT JOIN a3_client cl ON cl.employer_id=e.id"
        " WHERE cl.employer_id IS NOT NULL OR EXISTS (SELECT 1 FROM a3_contract c WHERE c.employer_id=e.id)"
        " ORDER BY e.name").fetchall()
    taken = {r["id"] for r in rows}
    others = [e for e in db.execute("SELECT id, name FROM employer ORDER BY name") if e["id"] not in taken]
    # links that work today, by the portal's own rule (full and preview counted apart, docs/leasing.md §10)
    working = {}
    for link in db.execute(LINK_SQL).fetchall():
        if lease_portal.link_usable(link, date.today()):
            kind = "preview" if link["is_preview"] else "full"
            working.setdefault(link["employer_id"], {"full": 0, "preview": 0})[kind] += 1
    return render_template("lease_clients.html", rows=rows, others=others, working=working)


@bp.post("/clients/add")
def client_add():
    db = get_db()
    eid = request.form.get("employer_id", type=int)
    e = _one("SELECT id, name, email, phone FROM employer WHERE id=?", eid or 0)
    if not db.execute("SELECT 1 FROM a3_client WHERE employer_id=?", (eid,)).fetchone():
        db.execute("INSERT INTO a3_client (employer_id, contact_email, contact_phone) VALUES (?,?,?)",
                   (eid, e["email"] or "", e["phone"] or ""))
        lease_db.journal(db, "create", "a3_client", eid, e["name"])
        db.commit()
    return redirect(url_for(".client", eid=eid))


@bp.route("/clients/<int:eid>", methods=["GET", "POST"])
def client(eid):
    db = get_db()
    e = _one("SELECT * FROM employer WHERE id=?", eid)
    row = db.execute("SELECT * FROM a3_client WHERE employer_id=?", (eid,)).fetchone()
    values = dict(row) if row else {"contact_email": e["email"], "contact_phone": e["phone"]}
    errors = {}
    if request.method == "POST":
        new = {k: request.form.get(k, "").strip() for k, _, _ in CLIENT_FIELDS}
        if new["contact_email"] and "@" not in new["contact_email"]:
            errors["contact_email"] = "Имейл за портала: невалиден адрес"
        if not errors:
            if row is None:
                db.execute("INSERT INTO a3_client (employer_id) VALUES (?)", (eid,))
                lease_db.journal(db, "create", "a3_client", eid, e["name"])
            db.execute(f"UPDATE a3_client SET {', '.join(k + '=?' for k in new)}, updated_at=datetime('now','localtime')"
                       " WHERE employer_id=?", [*new.values(), eid])
            _changes(db, "a3_client", eid, e["name"], dict(row) if row else {}, new)
            db.commit()
            flash("Данните на клиента са записани.", "ok")
            return redirect(url_for(".client", eid=eid))
        values = {**values, **new}
    contracts = db.execute("SELECT * FROM a3_contract WHERE employer_id=? ORDER BY id DESC", (eid,)).fetchall()
    links = db.execute(LINK_SQL + " WHERE l.employer_id=? ORDER BY l.id DESC", (eid,)).fetchall()
    reservations = db.execute("SELECT * FROM a3_reservation WHERE employer_id=? ORDER BY id DESC LIMIT 50",
                              (eid,)).fetchall()
    names = {w.id: w for w in lease_source.workers(db, [r["candidate_id"] for r in reservations])}
    return render_template("lease_client.html", e=e, values=values, errors=errors,
                           labels={k: (lbl, h) for k, lbl, h in CLIENT_FIELDS},
                           contracts=contracts, links=links, reservations=reservations, names=names,
                           statuses=dict(lease_db.CONTRACT_STATUSES), today=date.today(),
                           link_rows=_link_rows(db, links, date.today()),
                           shown_status=lease_reserve.shown_status, res_labels=lease_db.RESERVATION_STATUSES,
                           invoices=lease_pay.invoices(db, date.today(), client_id=eid), fmt=_fmt)


# ---------------------------------------------------------------- contracts and rates

def _rate_rows(form) -> tuple[list[dict], list[str]]:
    rows, errors = [], []
    positions, types, rates = form.getlist("rate_position"), form.getlist("rate_type"), form.getlist("rate_value")
    seen = set()
    for i, (p, t, v) in enumerate(zip(positions, types, rates), start=1):
        p, t, v = p.strip(), t.strip(), v.strip()
        if not p and not v:
            continue
        if not p or not v:
            errors.append(f"Ставки, ред {i}: попълнете и длъжност, и ставка")
            continue
        try:
            amount = lease_db.parse_money(v)
        except ValueError:
            errors.append(f"Ставки, ред {i}: „{v}“ не е сума")
            continue
        if amount is None or amount < 0:
            errors.append(f"Ставки, ред {i}: ставката трябва да е положително число")
            continue
        key = (lease_db.position_key(p), t or "regular")   # review #12: the same key the rate lookups use
        if key in seen:
            errors.append(f"Ставки, ред {i}: „{p}“ е въведена два пъти за същия вид час")
            continue
        seen.add(key)
        rows.append({"position": p, "hour_type": t, "rate": str(amount)})
    return rows, errors


@bp.route("/contracts/new", methods=["GET", "POST"])
@bp.route("/contracts/<int:cid>", methods=["GET", "POST"])
def contract(cid=None):
    db = get_db()
    row = _one("SELECT * FROM a3_contract WHERE id=?", cid) if cid else None
    eid = row["employer_id"] if row else request.values.get("employer", type=int)
    e = _one("SELECT id, name FROM employer WHERE id=?", eid or 0)
    values = dict(row) if row else {"status": "draft",
                                    "payment_term_days": lease_db.setting(db, "default_payment_term_days") or ""}
    rates = [dict(r) for r in db.execute("SELECT * FROM a3_contract_rate WHERE contract_id=? ORDER BY position,"
                                         " hour_type", (cid,))] if cid else []
    errors = []
    if request.method == "POST":
        f = request.form
        new = {"number": f.get("number", "").strip(), "status": f.get("status", "draft"),
               "notes": f.get("notes", "").strip()}
        if new["status"] not in dict(lease_db.CONTRACT_STATUSES):
            errors.append("Статус: невалиден избор")
        try:
            new["signed_date"] = parse_date(f.get("signed_date", ""))
        except ValueError:
            errors.append("Дата на подписване: очаква се дд.мм.гггг")
        term = f.get("payment_term_days", "").strip()
        new["payment_term_days"] = lease_db.parse_int(term, 4)          # battery S2-05: '²' or 10^30 gave HTTP 500
        if term and new["payment_term_days"] is None:
            errors.append("Срок на плащане: цял брой дни (до 9999)")
        if not new["number"]:
            errors.append("Номер на договора: задължително поле")
        if new["status"] == "signed" and not new.get("signed_date"):
            errors.append("Подписан договор: попълнете датата на подписване")
        new_rates, rate_errors = _rate_rows(f)
        errors += rate_errors
        if not errors:
            if row is None:
                cid = db.execute("INSERT INTO a3_contract (employer_id, number, status, signed_date, payment_term_days,"
                                 " notes) VALUES (?,?,?,?,?,?)",
                                 (eid, new["number"], new["status"], new["signed_date"], new["payment_term_days"],
                                  new["notes"])).lastrowid
                lease_db.journal(db, "create", "a3_contract", cid, f"договор {new['number']} — {e['name']}", "status",
                                 "", dict(lease_db.CONTRACT_STATUSES)[new["status"]])
                if not db.execute("SELECT 1 FROM a3_client WHERE employer_id=?", (eid,)).fetchone():
                    db.execute("INSERT INTO a3_client (employer_id) VALUES (?)", (eid,))
            else:
                db.execute("UPDATE a3_contract SET number=?, status=?, signed_date=?, payment_term_days=?, notes=?,"
                           " updated_at=datetime('now','localtime') WHERE id=?",
                           (new["number"], new["status"], new["signed_date"], new["payment_term_days"], new["notes"],
                            cid))
                _changes(db, "a3_contract", cid, f"договор {new['number']} — {e['name']}", dict(row), new)
            if new["status"] != "draft":
                _stop_previews(db, cid, new["status"])
            if new["status"] == "terminated":
                # every save, not only the change into „Прекратен“ (battery M-2): a contract an older version left
                # terminated with live links is cleaned up too; _stop_links touches only what is still open
                _stop_links(db, cid)
            old_rates = {(r["position"], r["hour_type"]): r["rate"] for r in rates}
            fresh = {(r["position"], r["hour_type"]): r["rate"] for r in new_rates}
            if old_rates != fresh:
                db.execute("DELETE FROM a3_contract_rate WHERE contract_id=?", (cid,))
                for r in new_rates:
                    db.execute("INSERT INTO a3_contract_rate (contract_id, position, hour_type, rate) VALUES (?,?,?,?)",
                               (cid, r["position"], r["hour_type"], r["rate"]))
                lease_db.journal(db, "update", "a3_contract", cid, f"договор {new['number']} — {e['name']}", "ставки",
                                 _rates_text(old_rates), _rates_text(fresh))
            db.commit()
            flash("Договорът е записан.", "ok")
            return redirect(url_for(".contract", cid=cid))
        values = {**values, **new, "signed_date": f.get("signed_date", "")}
        rates = new_rates
    links = db.execute(LINK_SQL + " WHERE l.contract_id=? ORDER BY l.id DESC", (cid,)).fetchall() if cid else []
    files = db.execute("SELECT * FROM a3_contract_file WHERE contract_id=? ORDER BY id DESC", (cid,)).fetchall() \
        if cid else []
    professions = sorted({st.profession for st in lease_workers.states(db, date.today()).values() if st.profession})
    return render_template("lease_contract.html", e=e, row=row, values=values, rates=rates, errors=errors,
                           statuses=lease_db.CONTRACT_STATUSES, hour_types=lease_db.hour_types(db), links=links,
                           files=files, professions=professions, today=date.today(),
                           link_rows=_link_rows(db, links, date.today()), delivery=_delivery(db, eid) if row else None)


def _upload_name(upload) -> str:
    """The name the file was uploaded with, without any folder part (shown on the page and offered on opening)."""
    name = (upload.filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    return name[:200] or "договор.pdf"


@bp.post("/contracts/<int:cid>/file")
def contract_file_upload(cid):
    """The signed contract as a PDF. A replacement adds a row: the older files stay listed and can still be opened."""
    db = get_db()
    c = _one("SELECT c.*, e.name AS employer FROM a3_contract c JOIN employer e ON e.id=c.employer_id WHERE c.id=?",
             cid)
    upload = request.files.get("file")
    if not upload or not upload.filename:
        flash("Файл на договора: изберете файл.", "error")
        return redirect(url_for(".contract", cid=cid))
    data = upload.read()
    if not data.startswith(b"%PDF-"):
        flash("Файл на договора: качете файл PDF.", "error")
        return redirect(url_for(".contract", cid=cid))
    original = _upload_name(upload)
    stored = f"contract-{cid}-{secrets.token_hex(8)}.pdf"
    (files_dir() / stored).write_bytes(data)
    prev = db.execute("SELECT original_name FROM a3_contract_file WHERE contract_id=? ORDER BY id DESC LIMIT 1",
                      (cid,)).fetchone()
    db.execute("INSERT INTO a3_contract_file (contract_id, file, original_name, size, uploaded_by) VALUES (?,?,?,?,?)",
               (cid, stored, original, len(data), auth.username()))
    lease_db.journal(db, "update", "a3_contract", cid, f"договор {c['number']} — {c['employer']}", "файл на договора",
                     prev["original_name"] if prev else "", original)
    db.commit()
    flash("Файлът на договора е качен." + (" По-старият остава в списъка." if prev else ""), "ok")
    return redirect(url_for(".contract", cid=cid))


@bp.get("/contracts/<int:cid>/file/<int:fid>")
def contract_file(cid, fid):
    """Opens one uploaded file of the contract in the browser (shown, not saved). Office only: the portal has no route
    to these files."""
    f = _one("SELECT * FROM a3_contract_file WHERE id=? AND contract_id=?", fid, cid)
    return send_from_directory(files_dir(), f["file"], mimetype="application/pdf", as_attachment=False,
                               download_name=f["original_name"] or "договор.pdf", max_age=0)


def _rates_text(rates: dict) -> str:
    return "; ".join(f"{p}{' / ' + t if t else ''}: {v}" for (p, t), v in sorted(rates.items()))


# ---------------------------------------------------------------- links

def _new_token() -> str:
    return secrets.token_urlsafe(32)


def _link_url(token: str) -> str:
    db = get_db()
    base = lease_notify.base_url(db)
    path = url_for("lease_portal.enter", token=token)
    return (base + path) if base else url_for("lease_portal.enter", token=token, _external=True)


LINK_SQL = ("SELECT l.*, e.name AS employer, c.number AS contract_number, c.status AS contract_status,"
            " (p.link_id IS NOT NULL) AS is_preview FROM a3_link l JOIN employer e ON e.id=l.employer_id"
            " JOIN a3_contract c ON c.id=l.contract_id LEFT JOIN a3_link_preview p ON p.link_id=l.id")


def _link_reach(db, link, sts) -> tuple[str, int]:
    """Who a link sees, in words, and how many workers that is today."""
    mode, profs, _picked = lease_workers.link_rules(db, link)
    what = (", ".join(sorted(profs)) or "избрани професии") if mode == "professions" else \
        "избрани ръчно" if mode == "picked" else "всички работници"
    return what, len(lease_workers.visible(db, link, sts))


def _link_rows(db, links, today: date) -> list[dict]:
    """The rows of `lease_links_list.html` (contract and client page): the state and the reach worded once, by
    `lease_portal.link_state` and `_link_reach` (docs/leasing.md §11)."""
    if not links:
        return []
    sts = lease_workers.states(db, today)
    rows = []
    for link in links:
        tone, text = lease_portal.link_state(link, today)
        what, n = _link_reach(db, link, sts)
        rows.append({"l": link, "tone": tone, "state": text, "reach": what, "n": n})
    return rows


def _delivery(db, employer_id: int) -> tuple[str, str]:
    """Where the next link of this client goes (said under the generate buttons, before the click): the same e-mail
    and the same mail check that `link_new` and `_show_new_link` use."""
    client = db.execute("SELECT contact_email FROM a3_client WHERE employer_id=?", (employer_id,)).fetchone()
    email = (client["contact_email"] if client else "") or ""
    if not email:
        return "warn", "Клиентът няма имейл за портала: линкът ще се покаже, за да го пратите сами."
    if not lease_notify.mail_ready(db):
        return "warn", f"Пощата не е настроена: линкът ще се покаже, за да го пратите сами на {email}."
    return "ok", f"Ще го изпратим на {email}; линкът ще се покаже и тук, за да го копирате."


def _link_mail(link, url: str, brand: str, until: str) -> tuple[str, str, dict, str]:
    """Subject, template, context and a plain text of the link's mail: the same words go out by mail or, when the
    program cannot send, into the staff member's own mail program („Напиши имейл“)."""
    ctx = {"url": url, "brand": brand, "employer": link["employer"]}
    if link["is_preview"]:
        text = (f"Здравейте,\n\nЕто линк за преглед на работниците на {brand}. Важи до {until}:\n{url}\n\n"
                "Резервация се прави след подписан договор.\n")
        return f"Линк за преглед на работниците – {brand}", "lease_mail_preview.html", {**ctx, "until": until}, text
    text = (f"Здравейте,\n\nЕто вашия личен линк към {brand}:\n{url}\n\nПри първо отваряне на всяко устройство "
            "потвърждавате имейла си с еднократен код.\n")
    return f"Вашият линк към {brand}", "lease_mail_link.html", ctx, text


def _show_new_link(link_id: int, token: str, renewed: bool):
    """The full link is shown once, right after it is made; afterwards only its last characters."""
    db = get_db()
    link = _one(LINK_SQL + " WHERE l.id=?", link_id)
    url = _link_url(token)
    until = lease_status.bg(lease_status.d(link["valid_until"])) if link["valid_until"] else ""
    subject, template, ctx, text = _link_mail(link, url, lease_db.portal_name(db), until)
    sent = False
    if link["contact_email"]:
        sent = lease_notify.send_later(subject, template, [link["contact_email"]], "lease_link", str(link_id), **ctx)
    mailto = (f"mailto:{quote(link['contact_email'], safe='@')}?subject={quote(subject, safe='')}"
              f"&body={quote(text, safe='')}") if link["contact_email"] and not sent else ""
    return render_template("lease_link_created.html", link=link, url=url, sent=sent, renewed=renewed,
                           mail_ok=lease_notify.mail_ready(db), until=until, mailto=mailto)


@bp.post("/contracts/<int:cid>/link")
def link_new(cid):
    """A full link on a signed contract; with kind=preview, a preview link on a draft (docs/leasing.md §10)."""
    db = get_db()
    c = _one("SELECT c.*, e.name AS employer FROM a3_contract c JOIN employer e ON e.id=c.employer_id WHERE c.id=?",
             cid)
    preview = request.form.get("kind") == "preview"
    if preview and c["status"] != "draft":
        flash("Линк за преглед се прави само за договор в „Чернова“. За подписан договор натиснете „Генерирай линк“.",
              "error")
        return redirect(url_for(".contract", cid=cid))
    if not preview and c["status"] != "signed":
        flash("Линк се прави само за подписан договор. Сменете статуса на „Подписан“ и запишете.", "error")
        return redirect(url_for(".contract", cid=cid))
    client = db.execute("SELECT contact_email FROM a3_client WHERE employer_id=?", (c["employer_id"],)).fetchone()
    token = _new_token()
    until = lease_db.preview_until(db, date.today()) if preview else None
    lid = db.execute("INSERT INTO a3_link (contract_id, employer_id, token_hash, token_tail, contact_email, valid_until,"
                     " created_by) VALUES (?,?,?,?,?,?,?)",
                     (cid, c["employer_id"], _sha(token), token[-6:], (client["contact_email"] if client else ""),
                      until.isoformat() if until else None, auth.username())).lastrowid
    if preview:
        db.execute("INSERT INTO a3_link_preview (link_id) VALUES (?)", (lid,))
    lease_db.journal(db, "create", "a3_link", lid, f"линк …{token[-6:]} — {c['employer']}", "", "",
                     f"нов линк за преглед (до {lease_status.bg(until)}, вижда: всички)" if preview
                     else "нов линк (вижда: всички)")
    db.commit()
    return _show_new_link(lid, token, renewed=False)


def _stop_previews(db, cid: int, status: str) -> None:
    """A contract that is no longer a draft stops its preview links at once and ends their sessions, so a preview
    never turns into a full link, even if the contract goes back to draft (docs/leasing.md §10). The stop is for
    good: the preview is marked closed and cannot be resumed or renewed (battery S2-06)."""
    label = dict(lease_db.CONTRACT_STATUSES)[status]
    db.execute("UPDATE a3_link_preview SET closed_at=datetime('now','localtime') WHERE closed_at IS NULL AND link_id IN"
               " (SELECT id FROM a3_link WHERE contract_id=?)", (cid,))
    for r in db.execute(LINK_SQL + " WHERE l.contract_id=? AND l.active=1 AND p.link_id IS NOT NULL", (cid,)).fetchall():
        db.execute("UPDATE a3_link SET active=0, updated_at=datetime('now','localtime') WHERE id=?", (r["id"],))
        db.execute("DELETE FROM a3_portal_session WHERE link_id=?", (r["id"],))
        lease_db.journal(db, "update", "a3_link", r["id"], f"линк …{r['token_tail']} — {r['employer']}", "active",
                         "активен", f"спрян: договорът вече е „{label}“ (линк за преглед)")


def _stop_links(db, cid: int) -> None:
    """A terminated contract stops every link of it at once and ends their sessions (battery S2-03): signing the
    contract again later does not revive an old link or an open session; staff resume or renew a link on purpose."""
    for r in db.execute(LINK_SQL + " WHERE l.contract_id=? AND l.active=1", (cid,)).fetchall():
        db.execute("UPDATE a3_link SET active=0, updated_at=datetime('now','localtime') WHERE id=?", (r["id"],))
        lease_db.journal(db, "update", "a3_link", r["id"], f"линк …{r['token_tail']} — {r['employer']}", "active",
                         "активен", "спрян: договорът е прекратен")
    db.execute("DELETE FROM a3_portal_session WHERE link_id IN (SELECT id FROM a3_link WHERE contract_id=?)", (cid,))


def _sha(token: str) -> str:
    from .lease_portal import sha
    return sha(token)


VISIBILITY = (("all", "Всички работници"), ("professions", "Само избрани професии"), ("picked", "Само ръчно избрани"))


@bp.route("/links/<int:lid>", methods=["GET", "POST"])
def link(lid):
    db = get_db()
    today = date.today()
    row = _one(LINK_SQL + " WHERE l.id=?", lid)
    label = f"линк …{row['token_tail']} — {row['employer']}"
    last_day = lease_db.preview_last_day(db, today) if row["is_preview"] else None
    sts = lease_workers.states(db, today)
    _mode, profs, picked = lease_workers.link_rules(db, row)
    errors = []
    if request.method == "POST":
        f = request.form
        vis = f.get("visibility", "all")
        if vis not in dict(VISIBILITY):
            errors.append("Кои работници вижда: невалиден избор")
        email = f.get("contact_email", "").strip()
        if email and "@" not in email:
            errors.append("Имейл: невалиден адрес")
        try:
            valid_until = parse_date(f.get("valid_until", ""))
        except ValueError:
            errors.append("Валиден до: очаква се дд.мм.гггг")
            valid_until = row["valid_until"]
        if last_day:
            if not valid_until:
                errors.append("Валиден до: задължително за линк за преглед")
            elif valid_until > last_day.isoformat():
                max_days = lease_db.int_setting(db, 'preview_max_days')
                errors.append(f"Валиден до: линкът за преглед важи най-много "
                              f"{max_days} {days_bg(max_days)} – до {lease_status.bg(last_day)}")
        new_profs = {p for p in f.getlist("profession") if p.strip()}
        new_picked = set()
        for raw in f.getlist("worker"):
            if lease_db.parse_int(raw) in sts:
                new_picked.add(lease_db.parse_int(raw))
        if vis == "professions" and not new_profs:
            errors.append("Изберете поне една професия или друг начин")
        if vis == "picked" and not new_picked:
            errors.append("Изберете поне един работник или друг начин")
        if not errors:
            db.execute("UPDATE a3_link SET visibility=?, contact_email=?, valid_until=?,"
                       " updated_at=datetime('now','localtime') WHERE id=?", (vis, email, valid_until, lid))
            if email != (row["contact_email"] or ""):
                # review #10: the devices were confirmed with the old address; the new one confirms with a new code
                db.execute("DELETE FROM a3_portal_session WHERE link_id=?", (lid,))
            _changes(db, "a3_link", lid, label, dict(row), {"visibility": vis, "contact_email": email,
                                                            "valid_until": valid_until})
            if new_profs != profs:
                db.execute("DELETE FROM a3_link_profession WHERE link_id=?", (lid,))
                db.executemany("INSERT INTO a3_link_profession (link_id, profession) VALUES (?,?)",
                               [(lid, p) for p in sorted(new_profs)])
                lease_db.journal(db, "update", "a3_link", lid, label, "професии", ", ".join(sorted(profs)),
                                 ", ".join(sorted(new_profs)))
            if new_picked != picked:
                db.execute("DELETE FROM a3_link_worker WHERE link_id=?", (lid,))
                db.executemany("INSERT INTO a3_link_worker (link_id, candidate_id) VALUES (?,?)",
                               [(lid, w) for w in sorted(new_picked)])
                lease_db.journal(db, "update", "a3_link", lid, label, "работници", _refs(sts, picked),
                                 _refs(sts, new_picked))
            db.commit()
            flash("Линкът е записан. Работодателят вижда промяната веднага.", "ok")
            return redirect(url_for(".link", lid=lid))
        profs, picked = new_profs, new_picked
    sessions = db.execute("SELECT * FROM a3_portal_session WHERE link_id=? AND verified_at IS NOT NULL"
                          " AND expires_at>datetime('now','localtime') ORDER BY last_seen DESC", (lid,)).fetchall()
    codes = db.execute("SELECT * FROM a3_portal_code WHERE link_id=? AND delivery='staff' AND used_at IS NULL"
                       " AND expires_at>=datetime('now','localtime') AND attempts<? ORDER BY id DESC",
                       (lid, lease_db.int_setting(db, "code_attempts"))).fetchall()
    workers = sorted((st for st in sts.values() if st.status.key != "inactive"), key=lambda s: s.w.name_lat)
    return render_template("lease_link.html", row=row, errors=errors, visibility=VISIBILITY, profs=profs,
                           picked=picked, professions=sorted({s.profession for s in sts.values() if s.profession}),
                           workers=workers, sessions=sessions, codes=codes, reach=_link_reach(db, row, sts),
                           usable=lease_portal.link_usable(row, today), last_day=last_day,
                           state=lease_portal.link_state(row, today),
                           preview_full=lease_portal.preview_card(db) == "full")


def _refs(sts, ids) -> str:
    return ", ".join(f"№ {sts[i].w.ref_no or i}" if i in sts else str(i) for i in sorted(ids))


@bp.post("/links/<int:lid>/<action>")
def link_action(lid, action):
    db = get_db()
    row = _one("SELECT l.*, e.name AS employer, p.closed_at AS preview_closed, (p.link_id IS NOT NULL) AS is_preview,"
               " c.status AS contract_status FROM a3_link l JOIN employer e ON e.id=l.employer_id"
               " JOIN a3_contract c ON c.id=l.contract_id LEFT JOIN a3_link_preview p ON p.link_id=l.id WHERE l.id=?",
               lid)
    label = f"линк …{row['token_tail']} — {row['employer']}"
    if action in ("resume", "renew") and row["preview_closed"]:
        # battery S2-06: a preview stopped because its contract was signed stays stopped
        flash("Линкът за преглед е спрян завинаги: договорът му вече не е чернова. Направете нов линк.", "error")
        return redirect(url_for(".link", lid=lid))
    if action in ("resume", "renew") and row["contract_status"] != ("draft" if row["is_preview"] else "signed"):
        # LEASING-5: the rule of link_new, so staff never switch on (or mail) a link its contract does not allow;
        # a terminated contract keeps no active link (M-2)
        status = dict(lease_db.CONTRACT_STATUSES).get(row["contract_status"], row["contract_status"])
        flash(("Линкът за преглед работи само докато договорът е „Чернова“" if row["is_preview"]
               else "Линкът работи само при подписан договор") + f"; този договор е „{status}“. "
              + ("Направете нов линк." if row["is_preview"] else "Първо сменете статуса на „Подписан“ и запишете."),
              "error")
        return redirect(url_for(".link", lid=lid))
    if action == "suspend":
        db.execute("UPDATE a3_link SET active=0, updated_at=datetime('now','localtime') WHERE id=?", (lid,))
        db.execute("DELETE FROM a3_portal_session WHERE link_id=?", (lid,))   # ends every open session at once
        lease_db.journal(db, "update", "a3_link", lid, label, "active", "активен", "спрян")
        db.commit()
        flash("Линкът е спрян. Работодателят вече не може да влезе; отворените сесии са прекратени.", "ok")
    elif action == "resume":
        db.execute("UPDATE a3_link SET active=1, updated_at=datetime('now','localtime') WHERE id=?", (lid,))
        lease_db.journal(db, "update", "a3_link", lid, label, "active", "спрян", "активен")
        db.commit()
        flash("Линкът е пуснат отново. Работодателят потвърждава имейла си с нов код.", "ok")
    elif action == "renew":
        token = _new_token()
        db.execute("UPDATE a3_link SET token_hash=?, token_tail=?, active=1, updated_at=datetime('now','localtime')"
                   " WHERE id=?", (_sha(token), token[-6:], lid))
        db.execute("DELETE FROM a3_portal_session WHERE link_id=?", (lid,))
        lease_db.journal(db, "update", "a3_link", lid, label, "линк", f"…{row['token_tail']}",
                         f"…{token[-6:]} (подновен; старият не работи)")
        db.commit()
        return _show_new_link(lid, token, renewed=True)
    else:
        abort(404)
    return redirect(url_for(".link", lid=lid))


# ---------------------------------------------------------------- workers (portal profile)

@bp.get("/workers")
def workers():
    db = get_db()
    today = date.today()
    sts = lease_workers.states(db, today)
    f_status = request.args.get("status", "")
    q = request.args.get("q", "").strip().lower()
    rows = []
    for st in sorted(sts.values(), key=lambda s: (s.w.name_lat or s.w.name_cyr).lower()):
        if f_status and st.status.key != f_status:
            continue
        if q and q not in f"{st.w.name_lat} {st.w.name_cyr} {st.profession} {st.w.ref_no}".lower():
            continue
        rows.append(st)
    return render_template("lease_workers.html", rows=rows, labels=lease_status.LABELS, f_status=f_status, q=q,
                           total=len(sts))


PROFILE_FIELDS = [
    ("profession", "Професия в портала", "Как работодателите търсят работника, напр. Готвач, Камериерка. Празно = "
     "длъжността му в „База Работници“"),
    ("experience", "Опит", "Кратко, напр. „7 г. в кухня“. Вижда се в профила в портала"),
    ("languages", "Езици", "Напр. „хинди, английски (основно)“. Вижда се в профила в портала"),
    ("video_url", "Видео представяне (адрес)", "Връзка към видео, което работодателят може да отвори. Само адрес, "
     "започващ с https://"),
]


@bp.route("/workers/<int:cid>", methods=["GET", "POST"])
def worker(cid):
    db = get_db()
    today = date.today()
    st = lease_workers.state(db, cid, today)
    if st is None:
        abort(404)
    p = st.profile
    errors = []
    if request.method == "POST":
        f = request.form
        new = {k: f.get(k, "").strip() for k, _, _ in PROFILE_FIELDS}
        new["hidden"] = 1 if f.get("hidden") else 0
        new["inactive"] = 1 if f.get("inactive") else 0
        new["inactive_reason"] = f.get("inactive_reason", "").strip()
        new["video_url"] = f.get("video_url", "").strip()
        if new["video_url"] and not new["video_url"].startswith("https://"):
            errors.append("Видео представяне: адресът трябва да започва с https://")
        photo, cv = request.files.get("photo"), request.files.get("cv")
        video_up, inv_up = request.files.get("video_file"), request.files.get("invitation_file")
        stored = {}
        if photo and photo.filename:
            try:
                stored["photo_file"] = _store_photo(cid, photo)
            except ValueError as exc:
                errors.append(str(exc))
        if cv and cv.filename:
            try:
                stored["cv_file"] = _store_pdf(cid, cv)
            except ValueError as exc:
                errors.append(str(exc))
        if video_up and video_up.filename:
            try:
                stored["video_file"] = lease_video.store_video(files_dir(), cid, video_up.read(), video_up.filename)
                stored["media_consent_at"] = p.get("media_consent_at") or date.today().isoformat()
            except ValueError as exc:
                errors.append(str(exc))
        if inv_up and inv_up.filename:
            try:
                stored["invitation_file"] = lease_video.store_invitation(files_dir(), cid, inv_up.read())
            except ValueError as exc:
                errors.append(str(exc))
        if f.get("drop_photo"):
            stored["photo_file"] = ""
        if f.get("drop_cv"):
            stored["cv_file"] = ""
        if f.get("drop_video"):
            stored["video_file"] = ""
            stored["video_subtitles_file"] = ""
        if f.get("drop_invitation"):
            stored["invitation_file"] = ""
        revoke_chk = bool(f.get("revoke_media_consent"))
        if revoke_chk and not (p.get("media_consent_revoked_at") or "").strip():
            stored["media_consent_revoked_at"] = date.today().isoformat()
        elif not revoke_chk and (p.get("media_consent_revoked_at") or "").strip():
            stored["media_consent_revoked_at"] = ""
        if not errors:
            new.update(stored)
            if not db.execute("SELECT 1 FROM a3_worker WHERE candidate_id=?", (cid,)).fetchone():
                db.execute("INSERT INTO a3_worker (candidate_id) VALUES (?)", (cid,))
            db.execute(f"UPDATE a3_worker SET {', '.join(k + '=?' for k in new)}, updated_at=datetime('now','localtime')"
                       " WHERE candidate_id=?", [*new.values(), cid])
            label = f"№ {st.w.ref_no or cid} {st.w.name_lat or st.w.name_cyr}"
            _changes(db, "a3_worker", cid, label, p, new)
            for key in ("photo_file", "cv_file", "video_file", "video_subtitles_file", "invitation_file"):
                if key in stored and p.get(key) and p.get(key) != stored[key]:
                    lease_video.delete_stored(files_dir(), p[key])
            db.commit()
            flash("Профилът в портала е записан.", "ok")
            return redirect(url_for(".worker", cid=cid))
        p = {**p, **new}
    reservations = db.execute("SELECT r.*, e.name AS employer FROM a3_reservation r JOIN employer e"
                              " ON e.id=r.employer_id WHERE r.candidate_id=? ORDER BY r.id DESC", (cid,)).fetchall()
    assignments = db.execute(
        "SELECT a.*, t.site, t.terminated_on, e.name AS client FROM a2_assignment a"
        " LEFT JOIN a3_assignment t ON t.assignment_id=a.id LEFT JOIN employer e ON e.id=a.client_employer_id"
        " WHERE a.candidate_id=? ORDER BY a.start_date DESC", (cid,)).fetchall()
    card = lease_workers.portal_cards(db, {cid: st}, today, with_cv=True)[0]
    return render_template("lease_worker.html", st=st, p=p, errors=errors, fields=PROFILE_FIELDS,
                           reservations=reservations, assignments=assignments, card=card, today=today,
                           shown_status=lease_reserve.shown_status, res_labels=lease_db.RESERVATION_STATUSES,
                           duration_label=lease_reserve.duration_label,
                           video_type=lease_video.video_mime(p.get("video_file") or ""))


def _store_photo(cid: int, upload) -> str:
    """Re-encode as JPEG: whatever was uploaded, what is served is a plain picture without hidden data. The
    upload is decoded in a bounded child process (mrz.open_image), never in the web process."""
    import tempfile

    from . import mrz
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        src = Path(tmp) / "upload"
        upload.save(str(src))
        try:
            img = mrz.open_image(src, 800)
        except mrz.MrzError as exc:
            if exc.kind in ("format", "damaged"):
                raise ValueError("Снимка: файлът не е снимка (JPG или PNG)") from exc
            raise ValueError(f"Снимка: {exc}") from exc
    name = f"{cid}-photo-{secrets.token_hex(8)}.jpg"
    img.save(files_dir() / name, "JPEG", quality=85)
    return name


def _store_pdf(cid: int, upload) -> str:
    data = upload.read()
    if not data.startswith(b"%PDF-"):
        raise ValueError("Автобиография: качете файл PDF")
    name = f"{cid}-cv-{secrets.token_hex(8)}.pdf"
    (files_dir() / name).write_bytes(data)
    return name


@bp.get("/workers/<int:cid>/watch")
def worker_watch(cid):
    db = get_db()
    st = lease_workers.state(db, cid, date.today())
    if st is None or not (st.profile.get("video_file") or "").strip():
        abort(404)
    p = st.profile
    subs = (url_for(".worker_file", cid=cid, kind="subtitles")
            if (p.get("video_subtitles_file") or "").strip() else "")
    return render_template(
        "lease_worker_watch.html",
        st=st,
        video_src=url_for(".worker_file", cid=cid, kind="video", raw=1),
        video_type=lease_video.video_mime(p["video_file"]),
        subtitles_src=subs,
    )


@bp.get("/workers/<int:cid>/<kind>")
def worker_file(cid, kind):
    column = {
        "photo": "photo_file",
        "cv": "cv_file",
        "video": "video_file",
        "subtitles": "video_subtitles_file",
        "invitation": "invitation_file",
    }.get(kind)
    if column is None:
        abort(404)
    if kind == "video" and request.args.get("raw") != "1" and request.headers.get("Sec-Fetch-Dest") == "document":
        return redirect(url_for(".worker_watch", cid=cid))
    row = get_db().execute(f"SELECT {column} FROM a3_worker WHERE candidate_id=?", (cid,)).fetchone()
    if not row or not row[0]:
        abort(404)
    rel = row[0]
    root = files_dir()
    resolved = lease_video.clean_rel_path(root, rel)
    if resolved is None:
        abort(404)
    rel_posix = resolved.relative_to(root.resolve()).as_posix()
    kwargs = {"as_attachment": (kind == "cv"), "conditional": (kind == "video"), "max_age": 0}
    if kind == "subtitles":
        kwargs["mimetype"] = "text/vtt; charset=utf-8"
    resp = send_from_directory(root, rel_posix, **kwargs)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


# ---------------------------------------------------------------- reservations

RES_TABS = (("pending", "Чакащи"), ("confirmed", "Потвърдени"), ("closed", "Изтекли, отказани, отменени"))


@bp.get("/reservations")
def reservations():
    db = get_db()
    today = date.today()
    tab = request.args.get("tab", "pending")
    tab = tab if tab in dict(RES_TABS) else "pending"
    rows = db.execute("SELECT r.*, e.name AS employer FROM a3_reservation r JOIN employer e ON e.id=r.employer_id"
                      " ORDER BY r.id DESC").fetchall()
    out = []
    for r in rows:
        shown = lease_reserve.shown_status(r, today)
        group = "pending" if shown == "pending" else "confirmed" if shown == "confirmed" else "closed"
        if group == tab:
            out.append((r, shown))
    names = {w.id: w for w in lease_source.workers(db, [r["candidate_id"] for r, _ in out])}
    counts = {k: 0 for k, _ in RES_TABS}
    for r in rows:
        shown = lease_reserve.shown_status(r, today)
        counts["pending" if shown == "pending" else "confirmed" if shown == "confirmed" else "closed"] += 1
    return render_template("lease_reservations.html", rows=out, tab=tab, tabs=RES_TABS, names=names, counts=counts,
                           labels=lease_db.RESERVATION_STATUSES, duration_label=lease_reserve.duration_label)


def _employer_of_record(db, w) -> int | None:
    configured = lease_db.setting(db, "employer_of_record_id")
    if lease_db.parse_int(configured) is not None and db.execute("SELECT 1 FROM employer WHERE id=?", (int(configured),)).fetchone():
        return int(configured)
    return w.base_employer_id


def _contract_rate(db, contract_id, position: str):
    return lease_db.contract_rates(db, contract_id).get((lease_db.position_key(position), "regular"))


@bp.route("/reservations/<int:rid>", methods=["GET", "POST"])
def reservation(rid):
    db = get_db()
    today = date.today()
    r = _one("SELECT r.*, e.name AS employer, c.number AS contract_number FROM a3_reservation r"
             " JOIN employer e ON e.id=r.employer_id LEFT JOIN a3_contract c ON c.id=r.contract_id WHERE r.id=?", rid)
    st = lease_workers.state(db, r["candidate_id"], today, with_holds=False)   # the worker apart from holds
    start, end = lease_reserve.period_of(r)
    profession = st.profession if st else ""
    values = {"employer_of_record_id": _employer_of_record(db, st.w) if st else None, "position": profession,
              "site": "", "start_date": start.isoformat(), "end_date": end.isoformat(), "work_from": r["work_from"],
              "work_to": r["work_to"], "pay_rate": lease_db.setting(db, "default_pay_rate"),
              "bill_rate": _contract_rate(db, r["contract_id"], profession) or "", "notes": r["note"]}
    errors = []
    if request.method == "POST":
        f = request.form
        values = {k: f.get(k, "").strip() for k in values}
        eor = f.get("employer_of_record_id", type=int)
        if not eor or not db.execute("SELECT 1 FROM employer WHERE id=?", (eor,)).fetchone():
            errors.append("Работодател по трудов договор: изберете фирма")
        s_date = e_date = None
        try:
            s_date, e_date = lease_status.d(parse_date(values["start_date"])), lease_status.d(parse_date(values["end_date"]))
        except ValueError:
            pass
        if not s_date or not e_date:
            errors.append("Начало и край: очаква се дд.мм.гггг")
        pay = bill = None
        try:
            pay, bill = lease_db.parse_money(values["pay_rate"]), lease_db.parse_money(values["bill_rate"])
        except ValueError:
            errors.append("Ставките трябва да са числа, напр. 3,20")
        if pay is None or bill is None:
            errors.append("Попълнете и двете ставки: на работника и за фактуриране")
        elif pay <= 0 or bill <= 0:
            errors.append("Ставките трябва да са по-големи от нула")
        from .lease_portal import _hhmm
        wf, wt = _hhmm(values["work_from"]), _hhmm(values["work_to"])
        if wf is None or wt is None or bool(wf) != bool(wt) or (wf and wf >= wt):
            errors.append("Работно време: оставете и двете полета празни или ги попълнете във вида чч:мм, като началото е преди края")
        if not values["position"]:
            errors.append("Длъжност: задължително поле")
        if not errors:
            aid, err = lease_reserve.confirm(
                db, rid, employer_of_record_id=eor, position=values["position"], site=values["site"], start=s_date,
                end=e_date, work_from=wf, work_to=wt, pay_rate=pay, bill_rate=bill, notes=values["notes"], today=today)
            if err:
                errors.append(err)
            else:
                flash("Резервацията е потвърдена и вече е назначение.", "ok")
                return redirect(url_for(".reservation", rid=rid))
        values["employer_of_record_id"] = eor
    sites = [x["address"] for x in db.execute("SELECT address FROM employer_address WHERE employer_id=?"
                                              " ORDER BY sort_order, id", (r["employer_id"],))]
    return render_template(
        "lease_reservation.html", r=r, st=st, shown=lease_reserve.shown_status(r, today), errors=errors,
        values=values, labels=lease_db.RESERVATION_STATUSES, start=start, end=end, sites=sites,
        employers=db.execute("SELECT id, name FROM employer ORDER BY name").fetchall(),
        duration_label=lease_reserve.duration_label)


@bp.post("/reservations/<int:rid>/refuse")
def reservation_refuse(rid):
    db = get_db()
    _one("SELECT id FROM a3_reservation WHERE id=?", rid)
    err = lease_reserve.refuse(db, rid, reason=request.form.get("reason", "").strip()[:300], today=date.today())
    flash(err[:1].upper() + err[1:] + "." if err else "Резервацията е отказана. Работникът е свободен.",
          "error" if err else "ok")
    return redirect(url_for(".reservation", rid=rid))


# ---------------------------------------------------------------- settings (super user)

@bp.route("/settings", methods=["GET", "POST"])
@auth.super_required
def settings():
    db = get_db()
    s = lease_db.settings(db)
    stages = lease_source.stages(db)
    errors = []
    if request.method == "POST":
        f = request.form
        new = {}
        for key, label, kind, _default, _help in lease_db.SETTINGS:
            if kind == "stages":
                new[key] = "\n".join(x for x in stages if x in f.getlist(key))
                continue
            raw = f.get(key, "").strip()
            if kind == "int":
                if lease_db.parse_int(raw, 10) is None:     # battery S2-05: '²' passed isdigit() and broke int()
                    errors.append(f"{label}: цяло число")
                    continue
                if key in lease_db.SETTING_BOUNDS and not (
                        lease_db.SETTING_BOUNDS[key][0] <= int(raw) <= lease_db.SETTING_BOUNDS[key][1]):
                    errors.append(f"{label}: от {lease_db.SETTING_BOUNDS[key][0]} до {lease_db.SETTING_BOUNDS[key][1]}")
                    continue
            elif kind == "money" and raw:
                try:
                    if lease_db.parse_money(raw) is None or lease_db.parse_money(raw) < 0:
                        raise ValueError
                    raw = str(lease_db.parse_money(raw))
                except ValueError:
                    errors.append(f"{label}: число, напр. 3,20")
                    continue
            elif kind == "percent" and raw:
                try:
                    if lease_db.parse_money(raw) is None or not (0 <= lease_db.parse_money(raw) < 100):
                        raise ValueError
                    raw = str(lease_db.parse_money(raw))
                except ValueError:
                    errors.append(f"{label}: процент от 0 до 100, напр. 13,78")
                    continue
            elif kind.startswith("choice:") and raw not in kind[7:].split("/"):
                errors.append(f"{label}: невалиден избор")
                continue
            elif kind == "dates":
                days = []
                for line in lease_db.lines(raw):
                    try:
                        days.append(parse_date(line))
                    except ValueError:
                        errors.append(f"{label}: „{line}“ не е дата (дд.мм.гггг)")
                raw = "\n".join(sorted(set(days)))
            elif kind == "employer" and raw and not (lease_db.parse_int(raw) is not None and db.execute(
                    "SELECT 1 FROM employer WHERE id=?", (lease_db.parse_int(raw),)).fetchone()):
                errors.append(f"{label}: невалиден избор")
                continue
            new[key] = raw
        types = _hour_types_from(f, lease_db.hour_types(db), errors)
        if not errors:
            for k, v in new.items():
                lease_db.set_setting(db, k, v)
            lease_db.set_setting(db, "hour_types", json.dumps(types, ensure_ascii=False))
            db.commit()
            flash("Настройките са записани.", "ok")
            return redirect(url_for(".settings"))
        s = {**s, **new}
    return render_template("lease_settings.html", hour_types=lease_db.hour_types(db), s=s, settings=lease_db.SETTINGS, stages=stages, errors=errors,
                           employers=db.execute("SELECT id, name FROM employer ORDER BY name").fetchall(),
                           choice_labels={"generalised": "обобщено", "name": "с име", "date": "дата", "age": "възраст",
                                          "off": "не", "on": "да", "short": "кратка", "full": "пълна"})


# ---------------------------------------------------------------- Stage 2: „Кой къде работи“ (spec 5.1)

def _date(value) -> date | None:
    try:
        return lease_status.d(parse_date((value or "").strip())) if (value or "").strip() else None
    except ValueError:
        return None


def _clients(db):
    return db.execute("SELECT DISTINCT e.id, e.name FROM employer e JOIN a2_assignment a ON a.client_employer_id=e.id"
                      " JOIN a3_assignment t ON t.assignment_id=a.id ORDER BY e.name").fetchall()


BOARD_FILTERS = [("current", "Активни и планирани"), ("active", "Активни"), ("planned", "Планирани"),
                 ("finished", "Приключили"), ("terminated", "Прекратени"), ("all", "Всички")]


@bp.get("/assignments")
def assignments():
    db = get_db()
    today = date.today()
    view = request.args.get("view", "list") if request.args.get("view") in ("list", "calendar") else "list"
    by = request.args.get("by", "worker") if request.args.get("by") in ("worker", "employer") else "worker"
    f_status = request.args.get("status", "current")
    f_status = f_status if f_status in dict(BOARD_FILTERS) else "current"
    client = request.args.get("client", type=int)
    ym = lease_ops.month_of(request.args.get("m"), today)
    cal = None
    if view == "calendar":
        first, last = lease_ops.month_bounds(ym)
        rows = lease_ops.assignments(db, today, client_id=client, overlapping=(first, last))
        month_days = list(lease_ops.days(first, last))
        lines: dict = {}
        for a in rows:
            key = (a["name"], a["candidate_id"]) if by == "worker" else (a["client_name"] or "—", a["client_employer_id"] or 0)
            line = lines.setdefault(key, {d: [] for d in month_days})
            for d in month_days:
                if a["start"] <= d and (a["eff_end"] is None or d <= a["eff_end"]):
                    line[d].append(a)
        cal = {"days": month_days, "lines": sorted(lines.items(), key=lambda kv: kv[0][0].lower()), "today": today}
        rows = []
    else:
        rows = lease_ops.assignments(db, today, client_id=client)
        if f_status == "current":
            rows = [a for a in rows if a["status"] in ("active", "planned")]
        elif f_status != "all":
            rows = [a for a in rows if a["status"] == f_status]
    return render_template("lease_assignments.html", rows=rows, cal=cal, view=view, by=by, f_status=f_status,
                           filters=BOARD_FILTERS, client=client, clients=_clients(db), ym=ym,
                           prev=lease_ops.shift_month(ym, -1), next=lease_ops.shift_month(ym, 1),
                           soon=lease_db.int_setting(db, "notice_days"))


@bp.route("/assignments/<int:aid>", methods=["GET", "POST"])
def assignment(aid):
    db = get_db()
    today = date.today()
    a = lease_ops.assignment(db, aid, today)
    if a is None:
        abort(404)
    errors = []
    if request.method == "POST":
        f = request.form
        action = f.get("action", "")
        err = ""
        settled = []                    # the client's own reservations an extension cancels (REV-LEASING-3)
        if action == "terms":
            err = lease_ops.update_terms(db, aid, {k: f.get(k, "") for k in
                                                   ("site", "work_from", "work_to", "pay_rate", "bill_rate")}, today)
            done = "Условията са записани."
        elif action == "extend":
            new_end = _date(f.get("new_end"))
            err = "Нова крайна дата: дд.мм.гггг" if new_end is None else \
                lease_ops.extend(db, aid, new_end, today, f.get("note", "").strip(), settled=settled)
            done = " ".join(filter(None, ("Назначението е удължено.", lease_ops.settled_text(settled))))
        elif action == "terminate":
            on = _date(f.get("terminated_on"))
            err = "Дата на прекратяване: дд.мм.гггг" if on is None else \
                lease_ops.terminate(db, aid, on, f.get("terminated_reason", ""), today)
            done = "Назначението е прекратено."
        else:
            abort(400)
        if err:
            db.rollback()
            errors.append(err[:1].upper() + err[1:])
        else:
            db.commit()
            flash(done, "ok")
            return redirect(url_for(".assignment", aid=aid))
        a = lease_ops.assignment(db, aid, today)
    extensions = db.execute("SELECT * FROM a3_extension WHERE assignment_id=? ORDER BY id DESC", (aid,)).fetchall()
    rating = db.execute("SELECT * FROM a3_rating WHERE assignment_id=?", (aid,)).fetchone()
    return render_template("lease_assignment.html", a=a, errors=errors, extensions=extensions, rating=rating,
                           total=lease_ops.fmt_h(lease_ops.total_hours(db, aid)), statuses=lease_ops.EXTENSION_STATUSES,
                           ym=today.strftime("%Y-%m"))


@bp.post("/extensions/<int:xid>/<action>")
def extension_decide(xid, action):
    if action not in ("approve", "refuse"):
        abort(404)
    db = get_db()
    x = _one("SELECT * FROM a3_extension WHERE id=?", xid)
    settled = []                        # the client's own reservations the extension cancels (REV-LEASING-3)
    err = lease_ops.decide_extension(db, xid, action == "approve", request.form.get("note", ""), date.today(),
                                     settled=settled)
    if err:
        db.rollback()
        flash(err[:1].upper() + err[1:], "error")
    else:
        db.commit()
        flash(" ".join(filter(None, ("Удължаването е одобрено." if action == "approve" else "Заявката е отказана.",
                                     lease_ops.settled_text(settled)))), "ok")
    return redirect(url_for(".assignment", aid=x["assignment_id"]))


# ---------------------------------------------------------------- Stage 2: hours (spec 5.2)

@bp.get("/hours")
def hours():
    db = get_db()
    today = date.today()
    clients = _clients(db)
    client = request.args.get("client", type=int)
    if client is None and clients:
        client = clients[0]["id"]
    ym = lease_ops.month_of(request.args.get("m"), today)
    summary = periods = None
    if client:
        summary = lease_ops.month_summary(db, client, ym, today)
        periods = lease_ops.periods(db, client, ym, today)
    return render_template("lease_hours.html", clients=clients, client=client, ym=ym, s=summary, p=periods,
                           prev=lease_ops.shift_month(ym, -1), next=lease_ops.shift_month(ym, 1),
                           fmt_h=lease_ops.fmt_h, statuses=lease_ops.PERIOD_STATUSES)


@bp.route("/hours/<int:aid>", methods=["GET", "POST"])
def hours_grid(aid):
    db = get_db()
    today = date.today()
    a = lease_ops.assignment(db, aid, today)
    if a is None or not a["leasing"]:
        abort(404)
    ym = lease_ops.month_of(request.values.get("m"), today)
    errors, reason = [], request.form.get("reason", "")
    if request.method == "POST":
        cells, errors = lease_ops.cells_from_form(request.form, a, ym, lease_db.hour_types(db))
        if not errors:
            n, errors = lease_ops.save_hours(db, [(a, cells)], staff=True, reason=reason, source="admin",
                                             admin=bool(auth.current_user() and auth.current_user()["is_super"]))
        if not errors:
            db.commit()
            flash(lease_ops.saved_days_text(n) if n else "Нищо не е променено.", "ok")
            return redirect(url_for(".hours_grid", aid=aid, m=ym))
    return render_template("lease_hours_grid.html", a=a, ym=ym, gr=lease_ops.grid(db, a, ym), errors=errors,
                           reason=reason, prev=lease_ops.shift_month(ym, -1), next=lease_ops.shift_month(ym, 1),
                           fmt_h=lease_ops.fmt_h)


@bp.get("/hours/template")
def hours_template():
    db = get_db()
    client = request.args.get("client", type=int)
    e = _one("SELECT id, name FROM employer WHERE id=?", client)
    ym = lease_ops.month_of(request.args.get("m"), date.today())
    data = lease_ops.excel_template(db, e["id"], ym, date.today())
    from flask import send_file
    return send_file(io.BytesIO(data), as_attachment=True, download_name=f"chasove-{e['id']}-{ym}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.post("/hours/import")
def hours_import():
    db = get_db()
    today = date.today()
    client = request.form.get("client", type=int)
    _one("SELECT id FROM employer WHERE id=?", client)
    ym = lease_ops.month_of(request.form.get("m"), today)
    reason = request.form.get("reason", "")
    upload = request.files.get("file")
    back = redirect(url_for(".hours", client=client, m=ym))
    if not upload or not upload.filename:
        flash("Изберете файл (.xlsx).", "error")
        return back
    data = upload.read(5 * 1024 * 1024 + 1)
    if len(data) > 5 * 1024 * 1024:
        flash("Файлът е над 5 MB.", "error")
        return back
    is_admin = bool(auth.current_user() and auth.current_user()["is_super"])
    by_aid, errors = lease_ops.read_import(db, client, ym, data, today, admin=is_admin)
    mine = {a["id"]: a for a in lease_ops.assignments(db, today, client_id=client, leasing_only=True)}
    n = 0
    if not errors:
        n, errors = lease_ops.save_hours(db, [(mine[aid], cells) for aid, cells in by_aid.items()], staff=True,
                                         reason=reason, source="import", named=True, admin=is_admin)
    if errors:
        flash("Нищо не е записано. " + "; ".join(errors[:12]) + (" …" if len(errors) > 12 else ""), "error")
        return back
    db.commit()
    flash(lease_ops.saved_days_text(n, imported=True), "ok")
    return back


@bp.post("/hours/periods/<int:pid>/reopen")
def hours_reopen(pid):
    db = get_db()
    p = _one("SELECT * FROM a3_hours_period WHERE id=?", pid)
    if p["status"] == "confirmed" and not bool(auth.current_user() and auth.current_user()["is_super"]):
        abort(403)
    err = lease_ops.reopen_period(db, pid, request.form.get("reason", ""))
    if err:
        flash(err[:1].upper() + err[1:], "error")
    else:
        db.commit()
        flash("Периодът е отворен отново.", "ok")
    return redirect(url_for(".hours", client=p["employer_id"], m=p["start"][:7]))


# ---------------------------------------------------------------- Stage 2: ratings (spec 4.5)

@bp.get("/ratings")
def ratings():
    db = get_db()
    today = date.today()
    rows = db.execute("SELECT * FROM a3_rating ORDER BY rated_at DESC").fetchall()
    by_aid = {a["id"]: a for a in lease_ops.assignments(db, today, ids=[r["assignment_id"] for r in rows])} if rows else {}
    return render_template("lease_ratings.html", rows=rows, by_aid=by_aid)


@bp.post("/ratings/<int:aid>/<action>")
def rating_comment(aid, action):
    if action not in ("hide", "show"):
        abort(404)
    db = get_db()
    _one("SELECT 1 FROM a3_rating WHERE assignment_id=?", aid)
    err = lease_ops.set_comment_hidden(db, aid, action == "hide", request.form.get("reason", ""))
    if err:
        flash(err, "error")
    else:
        db.commit()
        flash("Коментарът е скрит от портала." if action == "hide" else "Коментарът се вижда отново.", "ok")
    return redirect(url_for(".ratings"))


def _hour_types_from(form, current: list, errors: list) -> list:
    """The hour types' labels and coefficients from the settings form (ht-<key>-label/pay/bill)."""
    out = []
    for t in current:
        k = t["key"]
        label = (form.get(f"ht-{k}-label", t["label"]) or "").strip() or t["label"]
        row = {"key": k, "label": label}
        for part, name in (("pay", "pay_coef"), ("bill", "bill_coef")):
            raw = (form.get(f"ht-{k}-{part}", t.get(name, "")) or "").strip()
            if k == "regular" and part == "pay":
                raw = "1"                       # the regular rate itself; lease_calc requires 1
            try:
                v = lease_db.parse_money(raw)
                if v is not None and v <= 0:
                    raise ValueError
            except ValueError:
                errors.append(f"{label}: коефициентът е число над 0, напр. 1,5")
                v = None
            row[name] = "" if v is None else str(v)
        out.append(row)
    return out


# ---------------------------------------------------------------- Stage 3: payroll, deductions, invoices, reports

def _fmt(v) -> str:
    return lease_db.fmt_eur(v) if v not in (None, "") else ""


@bp.get("/payroll")
def payroll():
    db = get_db()
    today = date.today()
    ym = lease_ops.month_of(request.args.get("m") or lease_ops.shift_month(today.strftime("%Y-%m"), -1), today)
    return render_template("lease_payroll.html", pr=lease_pay.payroll(db, ym, today), ym=ym,
                           month=lease_pay.month_label(ym), prev=lease_ops.shift_month(ym, -1),
                           next=lease_ops.shift_month(ym, 1), fmt=_fmt, fmt_h=lease_ops.fmt_h)


@bp.get("/payroll/export.<fmt>")
def payroll_export(fmt):
    if fmt not in ("csv", "xlsx"):
        abort(404)
    db = get_db()
    today = date.today()
    ym = lease_ops.month_of(request.args.get("m"), today)
    pr = lease_pay.payroll(db, ym, today)
    if pr["problems"]:
        flash("Ведомостта не може да се смята: " + "; ".join(pr["problems"]), "error")
        return redirect(url_for(".payroll", m=ym))
    from flask import send_file
    if fmt == "csv":
        return send_file(io.BytesIO(lease_pay.payroll_csv(db, pr)), as_attachment=True,
                         download_name=f"vedomost-{ym}.csv", mimetype="text/csv")
    return send_file(io.BytesIO(lease_pay.payroll_xlsx(db, pr)), as_attachment=True, download_name=f"vedomost-{ym}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _month_field(value) -> str | None:
    v = (value or "").strip()
    if not v:
        return None
    try:
        return date.fromisoformat(v + "-01").strftime("%Y-%m")
    except ValueError:
        return ""


@bp.route("/deductions", methods=["GET", "POST"])
def deductions():
    db = get_db()
    today = date.today()
    errors = []
    workers = lease_source.workers(db)
    known = {w.id for w in workers}
    if request.method == "POST":
        f = request.form
        what = f.get("what")
        cid = f.get("worker", type=int)
        if cid not in known:
            errors.append("Работник: изберете от списъка")
        try:
            amount = lease_db.parse_money(f.get("amount"), places=2)
        except ValueError:
            amount = None
        if amount is None or amount <= 0:
            errors.append("Сума: положително число, напр. 200,00")
        if what == "deduction":
            kind, mode = f.get("kind"), f.get("mode")
            frm, to = _month_field(f.get("from_month")), _month_field(f.get("to_month"))
            if kind not in lease_pay.DEDUCTION_LABELS or mode not in ("monthly", "once"):
                errors.append("Вид: невалиден избор")
            if not frm or to == "" or (to and to < frm):
                errors.append("Месеци: „от“ е задължителен, „до“ не може да е преди него")
            if not errors:
                did = db.execute("INSERT INTO a3_deduction (candidate_id, kind, label, amount, mode, from_month, to_month,"
                                 " created_by) VALUES (?,?,?,?,?,?,?,?)",
                                 (cid, kind, f.get("label", "").strip(), str(amount), mode, frm,
                                  None if mode == "once" else to, auth.username())).lastrowid
                lease_db.journal(db, "create", "a3_deduction", did, f"удръжка: работник {cid}", "сума", "",
                                 f"{lease_pay.DEDUCTION_LABELS[kind]} {lease_db.fmt_eur(amount)} евро, "
                                 + ("еднократно " + frm if mode == "once" else f"всеки месец от {frm}" + (f" до {to}" if to else "")))
        elif what == "cost":
            kind, month = f.get("kind"), _month_field(f.get("month"))
            if kind not in lease_pay.COST_LABELS:
                errors.append("Вид: невалиден избор")
            if not month:
                errors.append("Месец: задължително")
            if not errors:
                xid = db.execute("INSERT INTO a3_cost (candidate_id, month, kind, amount, note, created_by) VALUES (?,?,?,?,?,?)",
                                 (cid, month, kind, str(amount), f.get("note", "").strip(), auth.username())).lastrowid
                lease_db.journal(db, "create", "a3_cost", xid, f"разход на фирмата: работник {cid}", "сума", "",
                                 f"{lease_pay.COST_LABELS[kind]} {lease_db.fmt_eur(amount)} евро за {month}")
        else:
            abort(400)
        if not errors:
            db.commit()
            flash("Записано.", "ok")
            return redirect(url_for(".deductions"))
    names = {w.id: f"№ {w.ref_no or w.id} {w.name_lat or w.name_cyr}" for w in workers}
    return render_template("lease_deductions.html", errors=errors, workers=workers, names=names,
                           kinds=lease_pay.DEDUCTION_LABELS, cost_kinds=lease_pay.COST_LABELS, ym=today.strftime("%Y-%m"),
                           deductions=db.execute("SELECT * FROM a3_deduction ORDER BY id DESC").fetchall(),
                           costs=db.execute("SELECT * FROM a3_cost ORDER BY month DESC, id DESC").fetchall(), fmt=_fmt)


@bp.post("/deductions/<int:did>/stop")
def deduction_stop(did):
    db = get_db()
    d = _one("SELECT * FROM a3_deduction WHERE id=?", did)
    last = lease_ops.shift_month(date.today().strftime("%Y-%m"), -1)
    if d["mode"] != "monthly" or d["to_month"]:
        abort(400)
    db.execute("UPDATE a3_deduction SET to_month=? WHERE id=?", (max(last, d["from_month"]), did))
    lease_db.journal(db, "update", "a3_deduction", did, f"удръжка {did}", "до месец", "", max(last, d["from_month"]))
    db.commit()
    flash("Удръжката е спряна.", "ok")
    return redirect(url_for(".deductions"))


# ---------------------------------------------------------------- changing a deduction or a cost (2026-12-05)

EDIT_FIELDS = {"kind": "вид", "label": "описание", "amount": "сума", "from_month": "от месец", "to_month": "до месец",
               "month": "месец", "note": "бележка"}


def _deduction_text(kind, amount, mode, frm, to) -> str:
    return (f"{lease_pay.DEDUCTION_LABELS[kind]} {lease_db.fmt_eur(amount)} евро, "
            + ("еднократно " + frm if mode == "once" else f"всеки месец от {frm}" + (f" до {to}" if to else "")))


def _edit_target(what, rid):
    """(table, row, label for the history, kind labels, first month) of a deduction or a company cost."""
    if what not in ("deduction", "cost"):
        abort(404)
    table = "a3_deduction" if what == "deduction" else "a3_cost"
    row = dict(_one(f"SELECT * FROM {table} WHERE id=?", rid))
    label = (f"удръжка: работник {row['candidate_id']}" if what == "deduction"
             else f"разход на фирмата: работник {row['candidate_id']}")
    kinds = lease_pay.DEDUCTION_LABELS if what == "deduction" else lease_pay.COST_LABELS
    first = row["from_month"] if what == "deduction" else row["month"]
    return table, row, label, kinds, first


def _journal_changes(db, table, rid, label, kinds, before: dict, after: dict) -> None:
    for k, v in after.items():
        old, new = before.get(k), v
        if k == "kind":
            old, new = kinds.get(old, old), kinds.get(new, new)
        old, new = "" if old is None else str(old), "" if new is None else str(new)
        if old != new:
            lease_db.journal(db, "update", table, rid, label, EDIT_FIELDS.get(k, k), old, new)


@bp.route("/deductions/<what>/<int:rid>", methods=["GET", "POST"])
def deduction_edit(what, rid):
    """One deduction or company cost, changed after it was entered. A monthly deduction with months already passed
    changes from a chosen month (this month or later): the old row ends the month before and a new row starts, so the
    past months keep their amounts. A monthly deduction that has not started, a one-off deduction and a company cost
    change in place. Every change is a line in the change history."""
    db = get_db()
    now = date.today().strftime("%Y-%m")
    table, row, label, kinds, first = _edit_target(what, rid)
    monthly = what == "deduction" and row["mode"] == "monthly"
    split = monthly and row["from_month"] < now                              # some of its months have passed
    over = monthly and bool(row["to_month"]) and row["to_month"] < now        # all of them have
    names = {w.id: f"№ {w.ref_no or w.id} {w.name_lat or w.name_cyr}" for w in lease_source.workers(db)}
    v = {**row, "effective": now, "month": first}
    errors = []
    if request.method == "POST":
        if over:
            flash("Всички месеци на тази удръжка са минали – тя не се променя.", "error")
            return redirect(url_for(".deduction_edit", what=what, rid=rid))
        f = request.form
        kind = f.get("kind")
        if kind not in kinds:
            errors.append("Вид: невалиден избор")
        try:
            amount = lease_db.parse_money(f.get("amount"), places=2)
        except ValueError:
            amount = None
        if amount is None or amount <= 0:
            errors.append("Сума: положително число, напр. 200,00")
        text = f.get("label" if what == "deduction" else "note", "").strip()
        new = {"kind": kind, ("label" if what == "deduction" else "note"): text,
               "amount": str(amount) if amount is not None else f.get("amount", "")}
        if split:
            to = _month_field(f.get("to_month"))
            effective = _month_field(f.get("effective"))
            same = kind == row["kind"] and text == row["label"] and amount is not None \
                and amount == lease_db.money(row["amount"])
            if to == "":
                errors.append("До месец: невалиден месец")
            if same:
                if to and to < lease_ops.shift_month(now, -1):
                    errors.append(f"До месец: удръжката не може да спре в минали месеци – най-рано "
                                  f"{lease_ops.shift_month(now, -1)} (след миналия месец)")
            else:
                if not effective:
                    errors.append("Промяната важи от: изберете месец")
                elif effective < now:
                    errors.append(f"Промяната важи от: не по-рано от текущия месец ({now}) – миналите месеци остават, "
                                  "както са")
                elif row["to_month"] and effective > row["to_month"]:
                    errors.append(f"Промяната важи от: удръжката свършва в {row['to_month']}; за по-късни месеци "
                                  "добавете нова удръжка")
                if to and effective and to < effective:
                    errors.append("До месец: не може да е преди „Промяната важи от“")
            v = {**v, **new, "to_month": to if to is not None else "", "effective": f.get("effective", "")}
            if not errors:
                if same and to == row["to_month"]:
                    flash("Няма промяна.", "ok")
                    return redirect(url_for(".deductions"))
                if same:
                    db.execute("UPDATE a3_deduction SET to_month=? WHERE id=?", (to, rid))
                    _journal_changes(db, table, rid, label, kinds, row, {"to_month": to})
                else:
                    end = lease_ops.shift_month(effective, -1)
                    db.execute("UPDATE a3_deduction SET to_month=? WHERE id=?", (end, rid))
                    _journal_changes(db, table, rid, label, kinds, row, {"to_month": end})
                    nid = db.execute("INSERT INTO a3_deduction (candidate_id, kind, label, amount, mode, from_month,"
                                     " to_month, created_by) VALUES (?,?,?,?, 'monthly', ?,?,?)",
                                     (row["candidate_id"], kind, text, str(amount), effective, to,
                                      auth.username())).lastrowid
                    lease_db.journal(db, "create", table, nid, label, "сума", "",
                                     _deduction_text(kind, amount, "monthly", effective, to)
                                     + f" (промяна на удръжка {rid}; до {end} остава старата)")
                db.commit()
                flash("Удръжката е променена от " + (effective if not same else "края ѝ") + ".", "ok")
                return redirect(url_for(".deductions"))
        else:
            if monthly:
                frm, to = _month_field(f.get("from_month")), _month_field(f.get("to_month"))
                if not frm or to == "" or (to and to < frm):
                    errors.append("Месеци: „от“ е задължителен, „до“ не може да е преди него")
                new.update({"from_month": frm, "to_month": to})
            else:
                month = _month_field(f.get("month"))
                if not month:
                    errors.append("Месец: задължително")
                new["from_month" if what == "deduction" else "month"] = month
            v = {**v, **new, "month": f.get("month", first)}
            if not errors:
                db.execute(f"UPDATE {table} SET {', '.join(k + '=?' for k in new)} WHERE id=?", [*new.values(), rid])
                _journal_changes(db, table, rid, label, kinds, row, new)
                db.commit()
                flash("Записано.", "ok")
                return redirect(url_for(".deductions"))
    return render_template("lease_deduction_edit.html", what=what, row=row, v=v, kinds=kinds, errors=errors,
                           worker=names.get(row["candidate_id"], "—"), split=split, over=over, now=now,
                           deletable=first >= now, fmt=_fmt,
                           text=(_deduction_text(row["kind"], row["amount"], row["mode"], row["from_month"],
                                                 row["to_month"]) if what == "deduction" else
                                 f"{kinds[row['kind']]} {lease_db.fmt_eur(row['amount'])} евро за {row['month']}"))


@bp.post("/deductions/<what>/<int:rid>/delete")
def deduction_delete(what, rid):
    """Only while none of the row's months has passed: a passed month may already be in a payroll."""
    db = get_db()
    now = date.today().strftime("%Y-%m")
    table, row, label, kinds, first = _edit_target(what, rid)
    if first < now:
        flash("Изтрива се само докато нито един от месеците ѝ не е минал. Променете я или я спрете.", "error")
        return redirect(url_for(".deduction_edit", what=what, rid=rid))
    text = (_deduction_text(row["kind"], row["amount"], row["mode"], row["from_month"], row["to_month"])
            if what == "deduction" else f"{kinds[row['kind']]} {lease_db.fmt_eur(row['amount'])} евро за {row['month']}")
    db.execute(f"DELETE FROM {table} WHERE id=?", (rid,))
    lease_db.journal(db, "delete", table, rid, label, "сума", text, "")
    db.commit()
    flash("Изтрито.", "ok")
    return redirect(url_for(".deductions"))


def _invoices_page(db, today, errors=(), client_sel=None, ym=None, hours_url=None):
    """The invoices page; a refused pro forma is shown on it with the chosen employer and month still selected.
    „Чакат проформа“: finished months with hours and no pro forma or invoice (the current month is still running)."""
    this_month = today.strftime("%Y-%m")
    return render_template("lease_invoices.html", rows=lease_pay.invoices(db, today), clients=_clients(db),
                           errors=list(errors), client_sel=client_sel, hours_url=hours_url,
                           ym=ym or lease_ops.shift_month(this_month, -1),
                           waiting=[x for x in lease_pay.months_to_invoice(db, today) if x["period"] < this_month],
                           fmt=_fmt, fmt_h=lambda v: lease_ops.fmt_h(lease_db.money(v)))


@bp.get("/invoices")
def invoices():
    return _invoices_page(get_db(), date.today())


@bp.post("/invoices/new")
def invoice_new():
    db = get_db()
    today = date.today()
    client = request.form.get("client", type=int)
    _one("SELECT id FROM employer WHERE id=?", client)
    ym = lease_ops.month_of(request.form.get("m"), today)
    iid, err = lease_pay.make_proforma(db, client, ym, today)
    if err:
        db.rollback()
        first, last = lease_ops.month_bounds(ym)
        workers = lease_ops.assignments(db, today, client_id=client, leasing_only=True, overlapping=(first, last))
        return _invoices_page(db, today, errors=[err], client_sel=client, ym=ym,
                              hours_url=url_for(".hours", client=client, m=ym) if workers else None)
    db.commit()
    flash("Проформата е готова.", "ok")
    return redirect(url_for(".invoice", iid=iid))


@bp.route("/invoices/<int:iid>", methods=["GET", "POST"])
def invoice(iid):
    db = get_db()
    today = date.today()
    r = lease_pay.invoice_row(db, iid)
    if r is None:
        abort(404)
    errors = []
    if request.method == "POST":
        f = request.form
        action = f.get("action")
        if action == "approve":
            err = lease_pay.approve(db, iid, today)
        elif action == "issue":
            err = lease_pay.record_tax_invoice(db, iid, f.get("number", ""), _date(f.get("issue_date")), _date(f.get("due_date")))
        elif action == "pay":
            err = lease_pay.add_payment(db, iid, _date(f.get("paid_on")), f.get("amount", ""), f.get("note", ""))
        else:
            abort(400)
        if err:
            db.rollback()
            errors.append(err)
        else:
            db.commit()
            flash("Записано.", "ok")
            return redirect(url_for(".invoice", iid=iid))
        r = lease_pay.invoice_row(db, iid)
    return render_template(
        "lease_invoice.html", r=r, errors=errors, month=lease_pay.month_label(r["period"]),
        label=lease_pay.INVOICE_STATUSES[r["status"]], labels=lease_pay.labels(db),
        lines=db.execute("SELECT * FROM a3_invoice_line WHERE invoice_id=? ORDER BY id", (iid,)).fetchall(),
        pay=lease_pay.paid_state(db, r, today) if r["status"] in ("approved", "issued") else None,
        accepted=lease_ops.month_accepted(db, r["employer_id"], r["period"], today),
        own_numbering=lease_db.setting(db, "own_invoice_numbering") == "on",
        vat_pct=f"{lease_calc.as_percent(r['vat_rate'] or '0'):f}".replace(".", ","), fmt=_fmt,
        fmt_h=lambda v: lease_ops.fmt_h(lease_db.money(v)))


@bp.get("/invoices/<int:iid>/<kind>.pdf")
def invoice_file(iid, kind):
    if kind not in ("pdf", "annex"):
        abort(404)
    db = get_db()
    r = lease_pay.invoice_row(db, iid)
    if r is None:
        abort(404)
    data = lease_pay.invoice_pdf(db, r) if kind == "pdf" else lease_pay.annex_pdf(db, r)
    from flask import send_file
    name = f"{'faktura' if kind == 'pdf' else 'chasove'}-{r['period']}-{iid}.pdf"
    return send_file(io.BytesIO(data), mimetype="application/pdf", download_name=name)


@bp.get("/reports")
@auth.super_required
def reports():
    db = get_db()
    today = date.today()
    last = lease_ops.shift_month(today.strftime("%Y-%m"), -1)
    m_to = lease_ops.month_of(request.args.get("to") or last, today)
    m_from = lease_ops.month_of(request.args.get("from") or lease_ops.shift_month(m_to, -2), today)
    if m_from > m_to:
        m_from = m_to
    months, m = [], m_from
    while m <= m_to and len(months) < 24:
        months.append(m)
        m = lease_ops.shift_month(m, 1)
    return render_template("lease_reports.html", rep=lease_pay.margin_report(db, months, today), m_from=m_from,
                           m_to=m_to, freeing=[(n, lease_pay.freeing(db, today, n)) for n in (30, 60)],
                           unpaid=lease_pay.unpaid(db, today), fmt=_fmt)


# ---------------------------------------------------------------- candidate self-intake questionnaires

@bp.get("/intake")
def intake_list():
    db = get_db()
    rows_raw = db.execute("SELECT * FROM a3_worker_intake ORDER BY id DESC").fetchall()
    rows = []
    for r in rows_raw:
        ans = json.loads(r["answers_json"] or "{}")
        p2 = ans.get("personal") or {}
        fn = " ".join(x for x in ((p2.get("first_name") or "").strip(), (p2.get("surname") or "").strip()) if x)
        fc = db.execute("SELECT count(*) FROM a3_worker_intake_file WHERE intake_id=?", (r["id"],)).fetchone()[0]
        rows.append({**dict(r), "full_name": fn, "file_count": fc})
    created_url = ""
    if request.args.get("tok"):
        base = lease_notify.base_url(db) or request.host_url.rstrip("/")
        created_url = f"{base}/intake/{request.args['tok']}"
    cands = lease_source.all_candidates_for_matching(db)
    return render_template(
        "lease_admin_intake.html",
        rows=rows,
        candidates=cands,
        created_url=created_url,
        notify_email=lease_intake.notify_email_address(db),
    )


@bp.post("/intake")
def intake_create():
    db = get_db()
    cid = request.form.get("candidate_id", type=int) or None
    email = (request.form.get("invite_email") or "").strip()
    days = request.form.get("valid_days", type=int) or 14
    user = auth.current_user()
    who = user["full_name"] if user else ""
    _iid, tok = lease_intake.create_invite(db, candidate_id=cid, email=email, valid_days=days, created_by=who)
    db.commit()
    flash("Линкът за анкетата е готов.", "ok")
    return redirect(url_for(".intake_list", tok=tok))


@bp.get("/intake/<int:iid>")
def intake_detail(iid):
    db = get_db()
    row = _one("SELECT * FROM a3_worker_intake WHERE id=?", iid)
    answers = json.loads(row["answers_json"] or "{}")
    files = db.execute("SELECT * FROM a3_worker_intake_file WHERE intake_id=? ORDER BY id", (iid,)).fetchall()
    return render_template(
        "lease_admin_intake_detail.html",
        row=row,
        answers=answers,
        files=files,
        notify_email=lease_intake.notify_email_address(db),
    )


@bp.post("/intake/<int:iid>/regen-cv")
def intake_regen_cv(iid):
    db = get_db()
    row = _one("SELECT * FROM a3_worker_intake WHERE id=?", iid)
    answers = json.loads(row["answers_json"] or "{}")
    lease_intake.generate_cv_for_intake(db, iid, answers, files_dir())
    db.commit()
    flash("Автобиографията (PDF) е генерирана наново.", "ok")
    return redirect(url_for(".intake_detail", iid=iid))


@bp.post("/intake/<int:iid>/approve")
def intake_approve(iid):
    db = get_db()
    user = auth.current_user()
    who = user["full_name"] if user else ""
    cid = lease_intake.approve_intake(db, iid, files_dir(), who=who)
    db.commit()
    flash("Анкетата е одобрена и прехвърлена в профила на работника.", "ok")
    return redirect(url_for(".worker", cid=cid))


@bp.get("/intake/<int:iid>/file/<kind>")
def intake_file(iid, kind):
    db = get_db()
    row = _one("SELECT * FROM a3_worker_intake WHERE id=?", iid)
    root = files_dir()
    rel = ""
    as_att = False
    if kind == "cv":
        rel = row["generated_cv_file"]
        as_att = False
    elif kind == "att":
        fid = request.args.get("fid", type=int) or 0
        f = _one("SELECT stored_name FROM a3_worker_intake_file WHERE id=? AND intake_id=?", fid, iid)
        rel = f["stored_name"]
    else:
        abort(404)
    resolved = lease_video.clean_rel_path(root, rel)
    if resolved is None:
        abort(404)
    resp = send_from_directory(root, resolved.relative_to(root.resolve()).as_posix(), as_attachment=as_att, max_age=0)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp
