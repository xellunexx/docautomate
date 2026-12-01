"""Idempotent import and linkage of a Staff Management worker batch under one canonical employer.

Design:
  * One canonical `employer` row stores the employer's legal facts (name, ЕИК, address, manager,
    manager ЕГН, role, gender). No employer legal facts are hardcoded in application code or UI.
  * Every worker row in the authoritative CSV is validated, matched idempotently by lookalike-
    normalised passport number (or Cyrillic name + birth date), inserted or linked via foreign key
    `candidate.employer_id`, and given exactly one Staff Management case (`"case"` +
    `a1_case_progress`, recovering `Подаден за апостил` from source status/notes).
  * Re-running the import against the same database creates zero duplicate employers, workers,
    notes or cases, and preserves operator-entered fields (phone, email, notes, later edits).
  * Personal data exposure in logs/output is minimised: full ЕГН values are never printed or
    written to `audit_log`.

Example:
    python -m docautomate.sm_import --database data/docautomate.db \
        --csv data/imports/workers.csv \
        --employer-json data/imports/employer.json --dry-run
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import auth, case_pipeline, importer, pipeline, schedule as sched, sm_seed
from .db import connect, init_db

IMPORT_USER = "импорт Стаф Мениджмънт"

# Cyrillic letters visually identical to Latin letters in passport numbers (e.g. РА0916717 -> PA0916717).
_LOOKALIKE = str.maketrans("АаВЕеКМНОоРрСсТХхуІі", "AaBEeKMHOoPpCcTXxyIi")


def norm_passport(value: str | None) -> str:
    """Canonical passport key for duplicate detection and idempotent matching."""
    s = (value or "").strip().translate(_LOOKALIKE)
    return re.sub(r"\s+", "", s).upper()


def norm_eik(value: str | None) -> str:
    return re.sub(r"\s+", "", (value or "").strip())


def mask_egn(value: str | None) -> str:
    """Mask an EGN so logs and audit rows never print the full identifier."""
    digits = re.sub(r"\s+", "", (value or "").strip())
    if not digits:
        return ""
    if len(digits) <= 4:
        return "*" * len(digits)
    return ("*" * (len(digits) - 4)) + digits[-4:]


@dataclass(frozen=True)
class EmployerSpec:
    name: str
    eik: str
    address: str
    rep_name: str
    rep_egn: str = ""
    rep_role: str = "управител"
    rep_gender: str = ""

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.name.strip():
            errors.append("Работодател: липсва име")
        eik = norm_eik(self.eik)
        if not re.fullmatch(r"\d{9}(\d{4})?", eik):
            errors.append("Работодател: ЕИК трябва да е 9 или 13 цифри")
        if not self.address.strip():
            errors.append("Работодател: липсва седалище и адрес на управление")
        if not self.rep_name.strip():
            errors.append("Работодател: липсва име на управител (МОЛ)")
        egn = re.sub(r"\s+", "", self.rep_egn.strip())
        if egn and not re.fullmatch(r"\d{10}", egn):
            errors.append("Работодател: ЕГН на управителя трябва да е 10 цифри")
        if self.rep_gender not in ("", "M", "F"):
            errors.append("Работодател: невалиден пол на управителя (позволени: '', 'M', 'F')")
        return errors


@dataclass
class BatchStats:
    source_rows: int = 0
    employer_id: int | None = None
    employer_action: str = ""  # created | updated | unchanged
    workers_created: int = 0
    workers_linked: int = 0
    workers_updated: int = 0
    workers_unchanged: int = 0
    cases_created: int = 0
    cases_existing: int = 0
    case_stage_counts: dict = field(default_factory=dict)
    bad_rows: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    dry_run: bool = False

    def summary(self) -> str:
        mode = "ПРОБА (dry-run; нищо не е записано)" if self.dry_run else "ЗАПИС"
        lines = [
            f"Режим: {mode}",
            f"Източник: {self.source_rows} реда",
            f"Каноничен работодател: id={self.employer_id} ({self.employer_action})",
            f"Работници: {self.workers_created} нови, {self.workers_linked} свързани към работодателя, "
            f"{self.workers_updated} допълнени, {self.workers_unchanged} без промяна",
            f"SM случаи: {self.cases_created} нови, {self.cases_existing} съществуващи",
        ]
        if self.case_stage_counts:
            stages = ", ".join(f"{k}: {v}" for k, v in sorted(self.case_stage_counts.items()))
            lines.append(f"Начални SM етапи: {stages}")
        if self.warnings:
            lines.append(f"Предупреждения ({len(self.warnings)}):")
            lines += [f"  - {w}" for w in self.warnings[:25]]
            if len(self.warnings) > 25:
                lines.append(f"  … и още {len(self.warnings) - 25}")
        if self.bad_rows:
            lines.append(f"Проблемни редове ({len(self.bad_rows)}):")
            lines += [f"  - {b}" for b in self.bad_rows[:25]]
        return "\n".join(lines)


class BatchImportError(ValueError):
    """Raised when validation or ambiguity prevents a clean, non-destructive import."""

    def __init__(self, message: str, bad_rows: list[str] | None = None):
        super().__init__(message)
        self.bad_rows = bad_rows or []


def _audit(conn: sqlite3.Connection, action: str, entity: str, entity_id: int,
           label: str, field_name: str = "", old_val: str = "", new_val: str = "") -> None:
    if field_name == "rep_egn":
        old_val = mask_egn(old_val)
        new_val = mask_egn(new_val)
    conn.execute(
        "INSERT INTO audit_log (user_id, username, action, entity, entity_id, label, field, old_value, new_value)"
        " VALUES (NULL,?,?,?,?,?,?,?,?)",
        (IMPORT_USER, action, entity, entity_id, label, field_name, old_val or "", new_val or ""),
    )


def upsert_canonical_employer(conn: sqlite3.Connection, spec: EmployerSpec) -> tuple[int, str]:
    """Create or canonically update the single employer row. Never creates duplicates."""
    errs = spec.validate()
    if errs:
        raise BatchImportError("; ".join(errs), errs)

    clean = {
        "name": spec.name.strip(),
        "eik": norm_eik(spec.eik),
        "address": spec.address.strip(),
        "rep_name": spec.rep_name.strip(),
        "rep_role": (spec.rep_role or "управител").strip(),
        "rep_gender": spec.rep_gender,
        "rep_egn": re.sub(r"\s+", "", spec.rep_egn.strip()),
    }

    rows = conn.execute("SELECT * FROM employer ORDER BY id").fetchall()
    by_eik = [r for r in rows if norm_eik(r["eik"]) == clean["eik"]]
    target_key = importer.name_key(clean["name"])
    by_name = [r for r in rows if r["name"] == clean["name"] or importer.name_key(r["name"]) == target_key]

    if len(by_eik) > 1:
        raise BatchImportError(f"Намерени са повече от един работодатели с ЕИК {clean['eik']} ({len(by_eik)}).")
    if len(by_name) > 1:
        raise BatchImportError(f"Намерени са повече от един работодатели с име „{clean['name']}“ ({len(by_name)}).")
    if by_eik and by_name and by_eik[0]["id"] != by_name[0]["id"]:
        raise BatchImportError(
            f"Несъответствие: ЕИК {clean['eik']} принадлежи на работодател id={by_eik[0]['id']}, "
            f"а името „{clean['name']}“ – на работодател id={by_name[0]['id']}."
        )

    existing = by_eik[0] if by_eik else (by_name[0] if by_name else None)
    if existing is None:
        cur = conn.execute(
            "INSERT INTO employer (name, eik, address, rep_name, rep_role, rep_gender, rep_egn)"
            " VALUES (?,?,?,?,?,?,?)",
            (clean["name"], clean["eik"], clean["address"], clean["rep_name"],
             clean["rep_role"], clean["rep_gender"], clean["rep_egn"]),
        )
        eid = cur.lastrowid
        row = conn.execute("SELECT * FROM employer WHERE id=?", (eid,)).fetchone()
        _audit(conn, "create", "employer", eid, auth.record_label("employer", row))
        return eid, "created"

    eid = existing["id"]
    updates = {}
    for col in ("name", "eik", "address", "rep_name", "rep_role", "rep_egn"):
        if clean[col] and (existing[col] or "") != clean[col]:
            updates[col] = clean[col]
    if clean["rep_gender"] and not (existing["rep_gender"] or ""):
        updates["rep_gender"] = clean["rep_gender"]

    if not updates:
        return eid, "unchanged"

    sets = ", ".join(f"{k}=?" for k in updates)
    conn.execute(
        f"UPDATE employer SET {sets}, updated_at=datetime('now','localtime') WHERE id=?",
        [*updates.values(), eid],
    )
    label = auth.record_label("employer", {**dict(existing), **updates})
    for col, new_val in updates.items():
        _audit(conn, "update", "employer", eid, label, col, existing[col] or "", new_val)
    return eid, "updated"


def _default_sm_case_type(conn: sqlite3.Connection, case_type_id: int | None = None):
    if case_type_id is not None:
        ct = conn.execute("SELECT * FROM case_type WHERE id=?", (case_type_id,)).fetchone()
        if not ct or pipeline.family_key(ct["pipeline_family"]) != pipeline.FAMILY_SM:
            raise BatchImportError("Избраният вид случай не е от процес „Стаф Мениджмънт“.")
        return ct
    ct = conn.execute(
        "SELECT * FROM case_type WHERE pipeline_family='sm' AND residence_period='3 години'"
        " AND is_extension=0 ORDER BY sort_order, id LIMIT 1"
    ).fetchone()
    if not ct:
        raise BatchImportError("Липсва вид случай „Стаф Мениджмънт“ за 3 години.")
    return ct


def _append_note_lines(existing_notes: str, new_lines: list[str]) -> str:
    cur_lines = [ln.strip() for ln in (existing_notes or "").splitlines() if ln.strip()]
    existing_set = set(cur_lines)
    added = [ln.strip() for ln in new_lines if ln.strip() and ln.strip() not in existing_set]
    if not added:
        return existing_notes or ""
    return "\n".join(cur_lines + added)


def _find_matching_candidates(conn: sqlite3.Connection, passport_norm: str,
                              name_cyr: str, dob: str | None) -> list[sqlite3.Row]:
    all_rows = conn.execute("SELECT * FROM candidate ORDER BY id").fetchall()
    if passport_norm:
        by_pp = [r for r in all_rows if norm_passport(r["passport_no"]) == passport_norm]
        if by_pp:
            return by_pp
    if name_cyr and dob:
        return [r for r in all_rows if (r["name_cyr"] or "").strip() == name_cyr and r["birth_date"] == dob]
    return []


def import_sm_batch(
    conn: sqlite3.Connection,
    records: list[dict],
    employer_spec: EmployerSpec,
    *,
    case_type_id: int | None = None,
    open_cases: bool = True,
    dry_run: bool = False,
) -> BatchStats:
    """Validate and idempotently import/link an authoritative SM worker batch in one transaction."""
    auth.init(conn)
    stats = BatchStats(dry_run=dry_run)

    # Filter out completely empty trailing CSV lines while counting genuine source rows.
    non_empty = [
        (idx, rec)
        for idx, rec in enumerate(records, start=2)
        if any(importer._text(v) for k, v in rec.items() if k and not k.startswith("_"))
    ]
    if not non_empty:
        raise BatchImportError("Източникът не съдържа нито един ред с работник.")
    stats.source_rows = len(non_empty)

    # Canonicalise columns and detect date format across the whole source batch.
    canon_rows = []
    for line_no, raw in non_empty:
        rec, extras = importer._canon(raw)
        canon_rows.append((line_no, rec, extras))

    date_samples = [
        importer._text(rec.get(importer.F_DOB))
        for _, rec, _ in canon_rows
    ] + [
        importer._text(rec.get("Дата апостил"))
        for _, rec, _ in canon_rows
    ]
    day_first = importer._detect_day_first(date_samples)

    # Validate every row BEFORE mutating anything.
    seen_passports: dict[str, int] = {}
    seen_name_dob: dict[tuple[str, str], int] = {}
    parsed = []
    for line_no, rec, extras in canon_rows:
        name_cyr = importer._text(rec.get(importer.F_NAME_CYR))
        name_lat = importer._text(rec.get(importer.F_NAME_LAT))
        passport_raw = importer._text(rec.get(importer.F_PASSPORT)).replace(" ", "").upper()
        passport_key = norm_passport(passport_raw)
        dob_raw = importer._text(rec.get(importer.F_DOB))
        dob_iso = importer.to_iso(dob_raw, day_first) if dob_raw else None
        apostille_raw = importer._text(rec.get("Дата апостил"))
        apostille_iso = importer.to_iso(apostille_raw, day_first) if apostille_raw else None

        row_errs = []
        if not (name_cyr or name_lat):
            row_errs.append("липсва име (кирилица и латиница)")
        if not passport_key:
            row_errs.append("липсва номер на паспорт")
        if dob_raw and not dob_iso:
            row_errs.append(f"невалидна дата на раждане „{dob_raw}“")
        if apostille_raw and not apostille_iso:
            row_errs.append(f"невалидна дата апостил „{apostille_raw}“")
        if passport_key and passport_key in seen_passports:
            row_errs.append(f"дублиран паспорт в източника (първо на ред {seen_passports[passport_key]})")
        if name_cyr and dob_iso and (name_cyr, dob_iso) in seen_name_dob:
            row_errs.append(f"дублирано име и дата на раждане (първо на ред {seen_name_dob[(name_cyr, dob_iso)]})")

        if row_errs:
            stats.bad_rows.append(f"ред {line_no}: " + "; ".join(row_errs))
            continue

        seen_passports[passport_key] = line_no
        if name_cyr and dob_iso:
            seen_name_dob[(name_cyr, dob_iso)] = line_no

        if importer._has_cyrillic(name_lat):
            stats.warnings.append(f"ред {line_no}: име на латиница съдържа кирилски букви")
        if importer._has_cyrillic(passport_raw):
            stats.warnings.append(f"ред {line_no}: номер на паспорт съдържа кирилски букви (нормализиран при сверка)")

        status_raw = importer._text(rec.get(importer.F_STATUS))
        if status_raw in sched.ALL_STATUSES:
            cand_status = status_raw
        else:
            cand_status = "Нов"

        note_lines: list[str] = []
        if status_raw and status_raw not in sched.ALL_STATUSES:
            note_lines.append(f"Статус в Airtable: {status_raw}")
        note_lines.extend(extras)

        parsed.append({
            "line_no": line_no,
            "name_cyr": name_cyr,
            "name_lat": name_lat,
            "birth_date": dob_iso,
            "passport_no": passport_raw,
            "passport_key": passport_key,
            "status": cand_status,
            "raw_status": status_raw,
            "note_lines": note_lines,
        })

    if stats.bad_rows:
        raise BatchImportError(
            f"Импортът спря преди запис: намерени са {len(stats.bad_rows)} проблемни реда.",
            stats.bad_rows,
        )

    try:
        emp_id, emp_action = upsert_canonical_employer(conn, employer_spec)
        stats.employer_id = emp_id
        stats.employer_action = emp_action

        sm_ct = _default_sm_case_type(conn, case_type_id) if open_cases else None
        sm_visa = case_pipeline.visa_type_for(sm_ct) if sm_ct else ""
        sm_path = pipeline.path_for(sm_visa, pipeline.FAMILY_SM) if sm_ct else ()
        sm_months = sm_seed.CONTRACT_MONTHS.get(sm_visa, 36) if sm_ct else 36

        for item in parsed:
            matches = _find_matching_candidates(conn, item["passport_key"], item["name_cyr"], item["birth_date"])
            if len(matches) > 1:
                raise BatchImportError(
                    f"ред {item['line_no']}: намерени са {len(matches)} съвпадащи работника в базата "
                    f"(ids={[m['id'] for m in matches]}); импортът спира без запис."
                )

            if not matches:
                notes_val = "\n".join(item["note_lines"])
                cols = {
                    "name_cyr": item["name_cyr"],
                    "name_lat": item["name_lat"],
                    "birth_date": item["birth_date"],
                    "passport_no": item["passport_no"],
                    "status": item["status"],
                    "notes": notes_val,
                    "employer_id": emp_id,
                }
                cols = {k: v for k, v in cols.items() if v not in (None, "")}
                cid = conn.execute(
                    f"INSERT INTO candidate ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                    list(cols.values()),
                ).lastrowid
                row = conn.execute("SELECT * FROM candidate WHERE id=?", (cid,)).fetchone()
                _audit(conn, "create", "candidate", cid, auth.record_label("candidate", row))
                conn.execute(
                    "INSERT INTO status_history (candidate_id, old_status, new_status, changed_by) VALUES (?,'',?,?)",
                    (cid, item["status"], IMPORT_USER),
                )
                stats.workers_created += 1
            else:
                existing = matches[0]
                cid = existing["id"]
                if existing["employer_id"] is not None and existing["employer_id"] != emp_id:
                    raise BatchImportError(
                        f"ред {item['line_no']}: работник id={cid} вече е свързан с друг работодател "
                        f"(employer_id={existing['employer_id']}); импортът не презаписва чужд работодател."
                    )
                updates = {}
                for col in ("name_cyr", "name_lat", "birth_date", "passport_no", "status"):
                    val = item[col]
                    if val not in (None, "") and not existing[col]:
                        updates[col] = val
                merged_notes = _append_note_lines(existing["notes"] or "", item["note_lines"])
                if merged_notes != (existing["notes"] or ""):
                    updates["notes"] = merged_notes
                linked_now = False
                if existing["employer_id"] is None:
                    updates["employer_id"] = emp_id
                    linked_now = True
                if updates:
                    sets = ", ".join(f"{k}=?" for k in updates)
                    conn.execute(
                        f"UPDATE candidate SET {sets}, updated_at=datetime('now','localtime') WHERE id=?",
                        [*updates.values(), cid],
                    )
                    label = auth.record_label("candidate", {**dict(existing), **updates})
                    for col, new_val in updates.items():
                        _audit(conn, "update", "candidate", cid, label, col, str(existing[col] or ""), str(new_val))
                    if linked_now:
                        stats.workers_linked += 1
                    else:
                        stats.workers_updated += 1
                else:
                    stats.workers_unchanged += 1

            if open_cases and sm_ct is not None:
                cand_row = conn.execute("SELECT * FROM candidate WHERE id=?", (cid,)).fetchone()
                existing_case = conn.execute(
                    'SELECT id FROM "case" WHERE candidate_id=? AND employer_id=? AND case_type_id=? LIMIT 1',
                    (cid, emp_id, sm_ct["id"]),
                ).fetchone()
                initial_stage, _src = sm_seed.inferred_status(cand_row, sm_path)
                if existing_case:
                    prog = case_pipeline.ensure_progress(conn, existing_case["id"], initial_stage)
                    stats.cases_existing += 1
                    stats.case_stage_counts[prog["status"]] = stats.case_stage_counts.get(prog["status"], 0) + 1
                else:
                    case_id = conn.execute(
                        'INSERT INTO "case" (candidate_id, employer_id, case_type_id, contract_months)'
                        " VALUES (?,?,?,?)",
                        (cid, emp_id, sm_ct["id"], sm_months),
                    ).lastrowid
                    prog = case_pipeline.ensure_progress(conn, case_id, initial_stage)
                    _audit(conn, "create", "case", case_id, f"случай {case_id}")
                    stats.cases_created += 1
                    stats.case_stage_counts[prog["status"]] = stats.case_stage_counts.get(prog["status"], 0) + 1

        if dry_run:
            conn.rollback()
        else:
            conn.commit()
    except Exception:
        conn.rollback()
        raise

    return stats


def verify_sm_batch(conn: sqlite3.Connection, employer_spec: EmployerSpec, records: list[dict]) -> dict:
    """Read-only post-import invariant check for a canonical employer and its authoritative worker source."""
    eik = norm_eik(employer_spec.eik)
    emp_rows = [
        r for r in conn.execute("SELECT * FROM employer ORDER BY id").fetchall()
        if norm_eik(r["eik"]) == eik or r["name"] == employer_spec.name.strip()
    ]
    non_empty = [
        r for r in records
        if any(importer._text(v) for k, v in r.items() if k and not k.startswith("_"))
    ]
    source_pps = []
    for raw in non_empty:
        rec, _ = importer._canon(raw)
        pp = norm_passport(importer._text(rec.get(importer.F_PASSPORT)))
        if pp:
            source_pps.append(pp)

    if len(emp_rows) != 1:
        return {
            "ok": False,
            "employer_count": len(emp_rows),
            "source_count": len(non_empty),
            "linked_workers": 0,
            "duplicate_workers": 0,
            "missing_source_workers": len(source_pps),
            "sm_cases": 0,
            "duplicate_sm_cases": 0,
        }

    emp = emp_rows[0]
    facts_match = (
        emp["name"] == employer_spec.name.strip()
        and norm_eik(emp["eik"]) == eik
        and emp["address"] == employer_spec.address.strip()
        and emp["rep_name"] == employer_spec.rep_name.strip()
        and (not employer_spec.rep_egn.strip() or (emp["rep_egn"] or "") == re.sub(r"\s+", "", employer_spec.rep_egn))
    )

    linked = conn.execute("SELECT * FROM candidate WHERE employer_id=? ORDER BY id", (emp["id"],)).fetchall()
    pp_counts: dict[str, int] = {}
    for r in linked:
        k = norm_passport(r["passport_no"])
        if k:
            pp_counts[k] = pp_counts.get(k, 0) + 1
    dup_workers = sum(v - 1 for v in pp_counts.values() if v > 1)
    missing = [pp for pp in source_pps if pp not in pp_counts]

    all_cases = conn.execute(
        'SELECT c.candidate_id, c.case_type_id FROM "case" c'
        " JOIN case_type ct ON ct.id=c.case_type_id"
        " WHERE c.employer_id=? AND ct.pipeline_family='sm'",
        (emp["id"],),
    ).fetchall()
    case_pairs: dict[tuple[int, int], int] = {}
    for r in all_cases:
        k = (r["candidate_id"], r["case_type_id"])
        case_pairs[k] = case_pairs.get(k, 0) + 1
    dup_cases = sum(v - 1 for v in case_pairs.values() if v > 1)

    return {
        "ok": facts_match and len(missing) == 0 and dup_workers == 0 and dup_cases == 0 and len(linked) == len(non_empty),
        "employer_count": len(emp_rows),
        "employer_id": emp["id"],
        "employer_name": emp["name"],
        "employer_eik": emp["eik"],
        "employer_address": emp["address"],
        "employer_rep_name": emp["rep_name"],
        "employer_rep_egn_masked": mask_egn(emp["rep_egn"]),
        "employer_rep_egn_exact_match": (not employer_spec.rep_egn.strip())
            or ((emp["rep_egn"] or "") == re.sub(r"\s+", "", employer_spec.rep_egn)),
        "employer_facts_match": facts_match,
        "source_count": len(non_empty),
        "linked_workers": len(linked),
        "duplicate_workers": dup_workers,
        "missing_source_workers": len(missing),
        "sm_cases": len(all_cases),
        "duplicate_sm_cases": dup_cases,
    }


def _open_dry_run_copy(database: Path) -> sqlite3.Connection:
    """Copy `database` into an in-memory SQLite connection so --dry-run touches zero bytes on disk."""
    src = sqlite3.connect(str(database))
    mem = sqlite3.connect(":memory:")
    try:
        src.backup(mem)
    finally:
        src.close()
    mem.row_factory = sqlite3.Row
    mem.execute("PRAGMA foreign_keys = ON")
    return mem


def load_employer_spec(args) -> EmployerSpec:
    data: dict = {}
    if args.employer_json:
        data = json.loads(Path(args.employer_json).read_text(encoding="utf-8-sig"))
    return EmployerSpec(
        name=args.employer_name or data.get("name", ""),
        eik=args.employer_eik or data.get("eik", ""),
        address=args.employer_address or data.get("address", ""),
        rep_name=args.employer_rep_name or data.get("rep_name", ""),
        rep_egn=args.employer_rep_egn or data.get("rep_egn", ""),
        rep_role=args.employer_rep_role or data.get("rep_role", "управител"),
        rep_gender=args.employer_rep_gender if args.employer_rep_gender is not None else data.get("rep_gender", ""),
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Идемпотентен импорт и свързване на работници за Стаф Мениджмънт към един каноничен работодател."
    )
    p.add_argument("--database", required=True, type=Path, help="път към docautomate.db")
    p.add_argument("--csv", required=True, type=Path, help="път към CSV файла с работниците")
    p.add_argument("--employer-json", type=Path, default=None, help="JSON файл с данните на каноничния работодател")
    p.add_argument("--employer-name", default="", help="име на работодателя")
    p.add_argument("--employer-eik", default="", help="ЕИК на работодателя")
    p.add_argument("--employer-address", default="", help="седалище и адрес на управление")
    p.add_argument("--employer-rep-name", default="", help="управител (МОЛ)")
    p.add_argument("--employer-rep-egn", default="", help="ЕГН на управителя")
    p.add_argument("--employer-rep-role", default="", help="длъжност на представляващия (по подразбиране: управител)")
    p.add_argument("--employer-rep-gender", default=None, help="пол на представляващия ('', 'M', 'F')")
    p.add_argument("--case-type-id", type=int, default=None, help="SM вид случай (по подразбиране: 3 години)")
    p.add_argument("--no-cases", action="store_true", help="не отваряй SM случаи, само свържи работниците")
    p.add_argument("--dry-run", action="store_true", help="проба: показва резултата и връща транзакцията назад")
    p.add_argument("--verify", action="store_true", help="провери инвариантите след импорта (или без запис с --dry-run)")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if not args.csv.exists():
        print(f"Грешка: CSV файлът не съществува: {args.csv}", file=sys.stderr)
        return 2
    if not args.database.exists():
        print(f"Грешка: базата не съществува: {args.database}", file=sys.stderr)
        return 2

    spec = load_employer_spec(args)
    records = importer.read_csv(args.csv)
    conn = _open_dry_run_copy(args.database) if args.dry_run else connect(args.database)
    try:
        init_db(conn)
        # In --dry-run mode `conn` is an ephemeral in-memory copy, so running with dry_run=False on it
        # exercises the full migration, write, and optional --verify check without touching disk.
        stats = import_sm_batch(
            conn,
            records,
            spec,
            case_type_id=args.case_type_id,
            open_cases=not args.no_cases,
            dry_run=False,
        )
        if args.dry_run:
            stats.dry_run = True
        print(stats.summary())
        if args.verify:
            report = verify_sm_batch(conn, spec, records)
            print("Проверка:", json.dumps(report, ensure_ascii=False))
            return 0 if report["ok"] else 1
        return 0
    except BatchImportError as exc:
        print(f"Грешка: {exc}", file=sys.stderr)
        for bad in exc.bad_rows[:25]:
            print(f"  - {bad}", file=sys.stderr)
        return 2
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
