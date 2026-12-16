"""Workers as leasing sees them: base data (through lease_source), the leasing profile, the derived status,
what a link may see, and the allow-listed card the portal shows (docs/leasing.md §5)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from . import lease_db, lease_source, lease_status

PROFILE_DEFAULTS = {"profession": "", "experience": "", "languages": "", "video_url": "",
                    "video_file": "", "video_subtitles_file": "", "invitation_file": "",
                    "media_consent_at": "", "media_consent_revoked_at": "", "photo_file": "",
                    "cv_file": "", "intake_id": None, "hidden": 0, "inactive": 0,
                    "inactive_reason": ""}

# The ONLY keys a portal page receives about a worker (spec 4.2; never passport, address, phone, personal
# numbers, base attachments, pay rate, or who else reserved). tests/test_lease_portal.py renders every portal
# page and fails if a forbidden value appears.
PORTAL_FIELDS = ("id", "name", "initials", "born", "profession", "country", "status_key", "status_label",
                 "reservable", "preliminary", "free_from", "arrival", "docs_valid_to", "photo", "cv",
                 "experience", "languages", "video_url", "video_file", "video_subtitles_file",
                 "media_consent_revoked", "in_bg_since", "history", "rating", "rating_count",
                 "employers_rated", "previous", "first_in_bg", "busy")


@dataclass
class WorkerState:
    w: lease_source.Worker
    profile: dict
    status: lease_status.Status

    @property
    def profession(self) -> str:
        return (self.profile.get("profession") or "").strip() or self.w.base_position


def profiles(conn, ids=None) -> dict[int, dict]:
    sql, args = "SELECT * FROM a3_worker", []
    if ids is not None:
        sql += f" WHERE candidate_id IN ({','.join('?' * len(ids))})"
        args = list(ids)
    return {r["candidate_id"]: {**PROFILE_DEFAULTS, **dict(r)} for r in conn.execute(sql, args)}


def assignment_spans(conn, ids=None) -> dict[int, list]:
    sql = ("SELECT a.id, a.candidate_id, a.start_date, a.end_date, t.terminated_on FROM a2_assignment a"
           " LEFT JOIN a3_assignment t ON t.assignment_id = a.id")
    args = []
    if ids is not None:
        sql += f" WHERE a.candidate_id IN ({','.join('?' * len(ids))})"
        args = list(ids)
    out: dict[int, list] = {}
    for r in conn.execute(sql, args):
        end = lease_status.effective_end(r["end_date"], r["terminated_on"])
        start = lease_status.d(r["start_date"])
        if start and (end is None or end >= start):
            out.setdefault(r["candidate_id"], []).append((start, end))
    return out


def pending_holds(conn, today: date) -> dict[int, str]:
    return {r[0]: r[1] for r in conn.execute(
        "SELECT candidate_id, hold_until FROM a3_reservation WHERE status='pending' AND hold_until>=?",
        (today.isoformat(),))}


def states(conn, today: date, ids=None, with_holds: bool = True) -> dict[int, WorkerState]:
    """Derived status per worker. with_holds=False leaves pending reservations out: what the worker is apart
    from them (expected arrival, free from), which a page about those very reservations needs."""
    s = lease_db.settings(conn)
    ready, gone = set(lease_db.lines(s["docs_ready_stages"])), set(lease_db.lines(s["inactive_stages"]))
    base = lease_source.workers(conn, ids)
    wanted = [w.id for w in base]
    profs, spans = profiles(conn, wanted), assignment_spans(conn, wanted)
    holds = pending_holds(conn, today) if with_holds else {}
    out = {}
    for w in base:
        p = profs.get(w.id, dict(PROFILE_DEFAULTS))
        st = lease_status.derive(
            today=today, gender=w.gender, stage=w.stage, arrival=w.arrival_date, residence_until=w.residence_until,
            inactive=bool(p.get("inactive")), docs_ready_stages=ready, inactive_stages=gone,
            assignments=spans.get(w.id, []), pending_hold_until=holds.get(w.id))
        out[w.id] = WorkerState(w, p, st)
    return out


def state(conn, cid: int, today: date, with_holds: bool = True) -> WorkerState | None:
    return states(conn, today, [cid], with_holds).get(cid)


# ---------------------------------------------------------------- what a link may see

def link_rules(conn, link) -> tuple[str, set, set]:
    profs = {r[0] for r in conn.execute("SELECT profession FROM a3_link_profession WHERE link_id=?", (link["id"],))}
    picked = {r[0] for r in conn.execute("SELECT candidate_id FROM a3_link_worker WHERE link_id=?", (link["id"],))}
    return link["visibility"], profs, picked


def visible(conn, link, all_states: dict[int, WorkerState]) -> dict[int, WorkerState]:
    """Workers the link may see: never inactive or hidden ones; then all / by profession / hand-picked."""
    mode, profs, picked = link_rules(conn, link)
    out = {}
    for cid, st in all_states.items():
        if st.status.key == "inactive" or st.profile.get("hidden"):
            continue
        if mode == "professions" and st.profession not in profs:
            continue
        if mode == "picked" and cid not in picked:
            continue
        out[cid] = st
    return out


# ---------------------------------------------------------------- previous assignments through Staff Management

def previous(conn, ids, today: date, by_name: bool) -> dict[int, list[dict]]:
    """Leasing assignments that have started, per worker: who (generalised or by name), period, rating."""
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    rows = conn.execute(
        "SELECT a.id, a.candidate_id, a.client_employer_id, a.start_date, a.end_date, a.position_title,"
        " t.terminated_on,"
        " e.name AS client_name, coalesce(cl.public_label, '') AS public_label"
        " FROM a2_assignment a JOIN a3_assignment t ON t.assignment_id = a.id"
        " LEFT JOIN employer e ON e.id = a.client_employer_id"
        " LEFT JOIN a3_client cl ON cl.employer_id = a.client_employer_id"
        f" WHERE a.candidate_id IN ({marks}) AND a.start_date <= ? ORDER BY a.start_date DESC",
        [*ids, today.isoformat()]).fetchall()
    ratings = _ratings(conn, [r["id"] for r in rows])
    out: dict[int, list[dict]] = {}
    for r in rows:
        end = lease_status.effective_end(r["end_date"], r["terminated_on"])
        start = lease_status.d(r["start_date"])
        if by_name:
            who = r["client_name"] or "Работодател в България"
        else:
            who = r["public_label"] or "Работодател в България"
        rt = ratings.get(r["id"])
        out.setdefault(r["candidate_id"], []).append({
            "assignment_id": r["id"], "who": who, "position": r["position_title"] or "",
            "period": _period(start, end, today), "start": start, "end": end,
            "stars": rt["stars"] if rt else None, "comment": rt["comment"] if rt and not rt["hidden"] else "",
            # who rated, as an identity for counting raters (never shown): the firm, or this assignment alone
            # when the firm is not recorded. Not the display label: firms that share a label are still two.
            "rater": (r["client_employer_id"] if r["client_employer_id"] is not None else f"a{r['id']}") if rt else "",
            "hours": format(rt["hours"].normalize(), "f").replace(".", ",") if rt and rt["hours"] else None,
        })
    return out


def _ratings(conn, assignment_ids) -> dict[int, dict]:
    """The employer's rating of each assignment (a3_rating) with the hours worked on it (a3_hours)."""
    if not assignment_ids:
        return {}
    from decimal import Decimal
    marks = ",".join("?" * len(assignment_ids))
    out = {r["assignment_id"]: dict(r) for r in conn.execute(
        f"SELECT assignment_id, stars, comment, hidden FROM a3_rating WHERE assignment_id IN ({marks})",
        list(assignment_ids))}
    for aid, h in conn.execute(f"SELECT assignment_id, hours FROM a3_hours WHERE assignment_id IN ({marks})",
                               list(assignment_ids)):
        if aid in out:
            out[aid]["hours"] = out[aid].get("hours", Decimal(0)) + Decimal(h)
    for r in out.values():
        r.setdefault("hours", None)
    return out


def _period(start: date | None, end: date | None, today: date) -> str:
    if not start:
        return ""
    if end is None or end >= today:
        return f"от {start:%m.%Y}"
    if start.year == end.year:
        return f"{start:%m}–{end:%m.%Y}"
    return f"{start:%m.%Y}–{end:%m.%Y}"


# ---------------------------------------------------------------- the portal card (allow-list)

def initials(name: str) -> str:
    parts = [p for p in (name or "").replace("-", " ").split() if p]
    return "".join(p[0] for p in parts[:2]).upper() or "?"


def short_name(name: str) -> str:
    """„Ramesh Kumar“ → „Ramesh K.“: the first name and the family name's first letter (a prospect's short card)."""
    parts = (name or "").split()
    if not parts:
        return "—"
    return parts[0] if len(parts) == 1 else f"{parts[0]} {parts[-1][0]}."


def portal_cards(conn, sts: dict[int, WorkerState], today: date, with_cv: bool = False,
                 preview: str | None = None) -> list[dict]:
    """`preview`: None for a client; „short“ or „full“ for a prospect's preview link (docs/leasing.md §10). A prospect
    never sees firm names, whatever the setting; the short card also leaves out the family name, the birth date, the
    photo, the CV, the video, work before Bulgaria, the rating comments and the hours. The keys stay the same, so a
    template cannot reach a value the card left out."""
    s = lease_db.settings(conn)
    by_name = s["previous_employer_display"] == "name"
    short = preview == "short"
    prev = previous(conn, list(sts), today, by_name and not preview)
    started = {cid for cid, spans in assignment_spans(conn, list(sts)).items() if any(s <= today for s, _e in spans)}
    cards = []
    for cid, st in sts.items():
        w, p, status = st.w, st.profile, st.status
        hist = prev.get(cid, [])
        if short:
            hist = [dict(h, comment="", hours=None) for h in hist]
        stars = [h["stars"] for h in hist if h["stars"]]
        born = ""
        if short or s["birth_display"] == "age":
            a = lease_status.age(w.birth_date, today)
            born = f"{a} г." if a is not None else ""
        elif w.birth_date:
            born = f"{lease_status.word('born', w.gender)} {lease_status.bg(lease_status.d(w.birth_date))}"
        arrival = lease_status.d(w.arrival_date)
        name = short_name(w.name_lat) if short else (w.name_lat or "—")
        card = {
            "id": cid, "name": name, "initials": initials(name if short else w.name_lat), "born": born,
            "profession": st.profession, "country": w.country, "status_key": status.key,
            "status_label": status.label, "reservable": status.reservable, "preliminary": status.preliminary,
            "free_from": status.free_from, "arrival": status.arrival,
            # (start, end|None) of the worker's current and future assignments: dates only, never whose (LEASING-2:
            # the reservation form's default period ends before the next one)
            "busy": status.busy,
            "docs_valid_to": lease_status.d(w.residence_until).strftime("%m.%Y") if w.residence_until and
            lease_status.d(w.residence_until) else "",
            "media_consent_revoked": bool((p.get("media_consent_revoked_at") or "").strip()),
            "photo": bool(p.get("photo_file")) and not short and not (p.get("media_consent_revoked_at") or "").strip(),
            "cv": bool(p.get("cv_file")) and not short,
            "experience": p.get("experience") or "", "languages": p.get("languages") or "",
            "video_url": "" if (short or (p.get("media_consent_revoked_at") or "").strip()) else (p.get("video_url") or ""),
            "video_file": "" if (short or (p.get("media_consent_revoked_at") or "").strip()) else (p.get("video_file") or ""),
            "video_subtitles_file": "" if (short or (p.get("media_consent_revoked_at") or "").strip()) else (p.get("video_subtitles_file") or ""),
            "in_bg_since": arrival.strftime("%m.%Y") if arrival and arrival <= today and status.key != "preparing" else "",
            "history": lease_source.cv(conn, cid) if with_cv and not short else [],
            "rating": (sum(stars) / len(stars)) if stars else None, "rating_count": len(stars),
            "employers_rated": len({h["rater"] for h in prev.get(cid, []) if h["stars"]}),
            "previous": hist,
            # no assignment in Bulgaria has started, leasing or not: only then is „Първо назначение“ true (S6-02)
            "first_in_bg": cid not in started,
        }
        assert set(card) == set(PORTAL_FIELDS)
        cards.append(card)
    return cards
