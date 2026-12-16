"""The ONE reader of worker personal data for the leasing code (docs/leasing.md, D1).

The Staff Management instance's own base („База Работници“, the Staff Management cases) is the "current system"
of the spec, section 3: one database, so a new worker appears in leasing at once and nothing is copied. To keep
that choice reversible (a sync from another system could replace this file), the rest of the leasing code never
queries the worker tables itself and never writes them. tests/test_lease_source.py checks both.

What leaves this module is what leasing needs, nothing more: names, birth date, gender (for Свободен/Свободна),
country, the documents stage, arrival and residence dates, the base position and employer, the CV (Nepal
history without the free-text notes). Passport, address, phone, personal numbers and attachments never do.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Worker:
    id: int
    ref_no: int | None
    name_lat: str
    name_cyr: str
    gender: str
    birth_date: str | None
    country: str
    base_position: str
    base_employer_id: int | None
    stage: str                 # documents stage: the newest Staff Management case's stage, else the worker's status
    arrival_date: str | None   # „Дата на пристигане“ (before arrival: the expected arrival)
    residence_until: str | None


_WORKERS = """
SELECT c.id, c.ref_no, c.name_lat, c.name_cyr, c.gender, c.birth_date, c.status, c.arrival_date,
       c.residence_until, c.employer_id, co.name AS country, p.title AS base_position,
       pr.status AS sm_status, pr.arrival_date AS sm_arrival, pr.residence_until AS sm_residence
FROM candidate c
LEFT JOIN country co ON co.id = c.citizenship_id
LEFT JOIN position p ON p.id = c.position_id
LEFT JOIN (
    SELECT ca.candidate_id, x.status, x.arrival_date, x.residence_until
    FROM "case" ca
    JOIN a1_case_progress x ON x.case_id = ca.id
    WHERE ca.id IN (SELECT max(ca2.id) FROM "case" ca2 JOIN case_type ct ON ct.id = ca2.case_type_id
                    WHERE ct.pipeline_family = 'sm' GROUP BY ca2.candidate_id)
) pr ON pr.candidate_id = c.id
"""


EXCLUDED_STAGES = frozenset({"нов", "отказ"})


def is_excluded_stage(stage: str | None) -> bool:
    return (stage or "").strip().casefold() in EXCLUDED_STAGES


def _pick_stage(sm_status: str | None, cand_status: str | None) -> str:
    """Prefer the Staff Management case stage, unless it is still at untouched default 'Нов' while
    the worker's base status has progressed (or is rejected)."""
    sm = (sm_status or "").strip()
    cs = (cand_status or "").strip()
    if not sm:
        return cs
    if sm.casefold() == "нов" and cs and cs.casefold() != "нов":
        return cs
    return sm


def _worker(r) -> Worker:
    return Worker(
        id=r["id"], ref_no=r["ref_no"], name_lat=r["name_lat"] or "", name_cyr=r["name_cyr"] or "",
        gender=r["gender"] or "", birth_date=r["birth_date"], country=r["country"] or "",
        base_position=r["base_position"] or "", base_employer_id=r["employer_id"],
        stage=_pick_stage(r["sm_status"], r["status"]),
        arrival_date=r["sm_arrival"] or r["arrival_date"],
        residence_until=r["sm_residence"] or r["residence_until"])


def workers(conn, ids=None, *, include_excluded: bool = False) -> list[Worker]:
    sql, args = _WORKERS, []
    if ids is not None:
        ids = [int(i) for i in ids]
        if not ids:
            return []
        sql += f" WHERE c.id IN ({','.join('?' * len(ids))})"
        args = ids
    rows = [_worker(r) for r in conn.execute(sql + " ORDER BY c.name_lat, c.id", args)]
    if include_excluded:
        return rows
    return [w for w in rows if not is_excluded_stage(w.stage)]


def worker(conn, cid: int, *, include_excluded: bool = False) -> Worker | None:
    found = workers(conn, [cid], include_excluded=include_excluded)
    return found[0] if found else None


def all_candidates_for_matching(conn) -> list[dict]:
    """Read-only lookup of all candidates (including excluded stages) for video/invitation ingest matching."""
    return [dict(r) for r in conn.execute(
        "SELECT id, ref_no, name_lat, name_cyr, status FROM candidate ORDER BY id")]


def cv(conn, cid: int) -> list[dict]:
    """Work before Bulgaria (A2's Nepal history): employer, position, place, period, newest first (as a CV reads).
    The free-text description and the source are left out: they may hold notes from the interview that are not
    for an employer."""
    return [dict(r) for r in conn.execute(
        "SELECT employer_name, position_title, location, start_date, end_date FROM a2_employment_history"
        " WHERE candidate_id=? ORDER BY coalesce(start_date, '') DESC, id DESC", (cid,))]


def stages(conn) -> list[str]:
    """Every documents stage a worker can be in, for the settings lists."""
    from . import pipeline, schedule
    seen = list(schedule.ALL_STATUSES)
    for paths in pipeline.FAMILY_PATHS.values():
        for path in paths.values():
            for s in path:
                if s not in seen:
                    seen.append(s)
    return seen
