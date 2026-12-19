"""Email candidate self-intake questionnaire (/intake/<token>) -> Branded CV PDF -> office@staffconsulting-bg.com.

Security:
- Token stored as SHA-256 hash (`a3_worker_intake`), expires automatically, CSRF protected (`csrf` cookie + field).
- Completely isolated from staff `session` and employer portal `naem_sid`.
- Uploaded photos/licences are re-encoded through PIL as plain JPEGs; recommendation PDFs require `%PDF-` magic.
- Never queries `candidate` or `a2_employment_history` directly (`tests/test_lease_source.py`).
"""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import re
import secrets
from datetime import date, datetime, timedelta
from itertools import zip_longest
from pathlib import Path

from flask import (Blueprint, abort, current_app, make_response, render_template, request, send_from_directory)

from . import lease_cv, lease_db, lease_notify, lease_source, lease_video, profiles
from .db import get_db

bp = Blueprint("lease_intake", __name__, url_prefix="/intake")

DEFAULT_NOTIFY_EMAIL = "office@staffconsulting-bg.com"
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_RECOMMENDATIONS = 10
EDUCATION_FIELDS = ("highest_education", "school_name", "year_finished")

POSITIONS = [
    "Kitchen helper", "Dishwasher", "Waiter", "Housekeeping", "Cleaner",
    "General worker", "Construction worker", "Warehouse worker", "Other",
]

EDUCATION_LEVELS = [
    "No formal education",
    "Primary",
    "Secondary – SEE/SLC",
    "Higher secondary +2",
    "Vocational training",
    "Bachelor",
    "Master",
]

LANGUAGE_LEVELS = ["None", "Basic", "Good", "Fluent"]

# The client's own wording (Xel, 19.12.2026). "General worker" and "Other" have no list on purpose: those workers
# describe their skills in "Other skills". A skill text is the checkbox value, so each text appears only once.
POSITION_SKILLS: dict[str, list[str]] = {
    "Kitchen helper": [
        "Washing, peeling, cutting and chopping vegetables, fruit and meat",
        "Basic food preparation (salads, sauces, side dishes, marinating)",
        "Following simple recipes and portioning under the cook's direction",
        "Receiving, unpacking and storing deliveries (FIFO rotation)",
        "Labeling and dating food in fridges and storage",
        "Dishwashing by hand and by machine",
        "Cleaning workstations, equipment, floors and storage areas",
        "Following food safety and HACCP hygiene rules",
        "Waste sorting and disposal",
    ],
    "Dishwasher": [
        "Washing dishes, glasses, cutlery, pots and pans by hand and by machine",
        "Running an industrial dishwasher: loading, choosing the right cycle, unloading, changing water and detergent",
        "Sorting dishes and putting clean items back in the right places",
        "Checking that dishes are spotless and sending back any that aren't",
        "Reporting chipped or broken items",
        "Cleaning the dishwashing area, sinks, floors and drains",
        "Taking out garbage, sorting waste and recycling",
        "Using cleaning chemicals safely and in the correct doses",
        "Following hygiene and HACCP rules",
        "Helping clean the kitchen at the end of the shift",
    ],
    "Waiter": [
        "Greeting guests, seating them and handing out menus",
        "Explaining the menu, daily specials and drinks, and making recommendations",
        "Taking orders accurately and passing them to the kitchen and bar",
        "Serving food and drinks correctly and on time",
        "Setting and clearing tables, re-setting for new guests",
        "Carrying several plates and full trays safely",
        "Checking on guests during the meal and handling requests",
        "Preparing bills, taking cash and card payments, giving correct change",
        "Using a POS system and card terminal",
        "Closing out the shift and handing over the cash",
    ],
    "Housekeeping": [
        "Cleaning and tidying guest rooms after check-out and during guests' stays",
        "Making beds and changing bed linen and towels",
        "Cleaning and disinfecting bathrooms: toilet, shower, bathtub, sink, mirrors",
        "Vacuuming, mopping floors and dusting furniture",
        "Emptying bins and replacing bin bags",
        "Restocking amenities: soap, shampoo, toilet paper, tea and coffee, minibar",
        "Checking the room against the hotel's cleaning standard before handing it over",
        "Cleaning corridors, the lobby, staircases, lifts and public toilets",
        "Cleaning windows and glass surfaces",
        "Sorting dirty linen and taking it to the laundry",
        "Folding and storing clean linen and towels",
        "Keeping the housekeeping trolley stocked and organized",
    ],
    "Cleaner": [
        "Cleaning offices, shops, warehouses, factories and public buildings",
        "Vacuuming, sweeping and mopping floors",
        "Dusting and wiping desks, furniture, shelves and surfaces",
        "Cleaning and disinfecting toilets, washrooms and kitchens",
        "Cleaning windows, glass doors and mirrors",
        "Emptying bins, sorting waste and recycling",
        "Restocking toilet paper, soap and paper towels",
        "Cleaning staircases, corridors, entrances and lifts",
        "Machine floor cleaning: scrubber-dryers, floor polishers",
        "Carpet and upholstery cleaning",
        "Cleaning after construction or renovation",
        "Cleaning outdoor areas: parking lots, sidewalks, building entrances",
    ],
    "Construction worker": [
        "Preparing and cleaning the construction site",
        "Digging trenches and foundations, and backfilling",
        "Mixing concrete, mortar and plaster by hand and with a mixer",
        "Pouring and leveling concrete",
        "Carrying and moving building materials around the site",
        "Helping skilled workers (masons, carpenters, steel fixers, plasterers)",
        "Basic masonry: laying bricks and blocks under supervision",
        "Assembling and dismantling scaffolding and formwork",
        "Demolition and removal of debris",
        "Using hand tools: shovels, trowels, hammers, levels, measuring tape",
        "Using power tools: drills, angle grinders, concrete vibrators, jackhammers",
        "Working with wheelbarrows, concrete mixers and compactors",
        "Reading basic measurements and markings",
    ],
    "Warehouse worker": [
        "Loading and unloading trucks and containers",
        "Receiving goods: checking quantities and condition against delivery notes",
        "Storing goods in the right locations and keeping the warehouse organized",
        "Picking and packing orders according to pick lists",
        "Labeling, wrapping (stretch film) and palletizing goods",
        "Preparing shipments for dispatch",
        "Rotating stock (FIFO) and helping with inventory counts",
        "Using hand pallet jacks and trolleys",
        "Using handheld barcode scanners",
        "Working with packing materials and wrapping machines",
        "Operating a forklift or electric pallet truck (if licensed)",
    ],
}

CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
    "font-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'; object-src 'none'"
)


def sha(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def _files_dir() -> Path:
    p = Path(current_app.config["DATA_DIR"]) / "lease"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _intake_dir() -> Path:
    p = _files_dir() / "intake"
    p.mkdir(parents=True, exist_ok=True)
    return p


def create_invite(conn, *, candidate_id: int | None = None, email: str = "", valid_days: int = 14, created_by: str = "") -> tuple[int, str]:
    raw_token = secrets.token_urlsafe(24)
    exp = (datetime.now() + timedelta(days=max(1, min(90, int(valid_days))))).strftime("%Y-%m-%d %H:%M:%S")
    iid = conn.execute(
        "INSERT INTO a3_worker_intake (token_hash, token_tail, candidate_id, invite_email, status, expires_at, created_by)"
        " VALUES (?,?,?,?,'pending',?,?)",
        (sha(raw_token), raw_token[-6:], candidate_id, (email or "").strip(), exp, created_by or ""),
    ).lastrowid
    return int(iid), raw_token


def notify_email_address(conn) -> str:
    val = (lease_db.setting(conn, "intake_notify_email") or "").strip()
    return val if "@" in val else DEFAULT_NOTIFY_EMAIL


def _store_intake_image(intake_id: int, kind: str, upload) -> tuple[str, str, int, str]:
    import tempfile

    from . import mrz
    raw = upload.read()
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise ValueError(f"{kind}: image missing or larger than 10 MB")
    # decoded in a bounded child process (mrz.open_image), never in the web process
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        src = Path(tmp) / "upload"
        src.write_bytes(raw)
        del raw
        try:
            img = mrz.open_image(src, 1200)
        except mrz.MrzError as exc:
            raise ValueError({"too_big": f"{kind}: the image is too large, upload a smaller one",
                              "busy": f"{kind}: the server is busy, try again in a moment",
                              "timeout": f"{kind}: the image is too large, upload a smaller one",
                              "failed": f"{kind}: the image could not be processed, try again later",
                              }.get(exc.kind, f"{kind}: upload a valid JPG or PNG image")) from exc
    out_buf = io.BytesIO()
    img.save(out_buf, "JPEG", quality=85)
    jpeg_bytes = out_buf.getvalue()
    name = f"intake-{intake_id}-{kind}-{secrets.token_hex(8)}.jpg"
    (_intake_dir() / name).write_bytes(jpeg_bytes)
    rel = f"intake/{name}"
    return rel, "image/jpeg", len(jpeg_bytes), hashlib.sha256(jpeg_bytes).hexdigest()


def _store_recommendation_file(intake_id: int, upload) -> tuple[str, str, int, str]:
    raw = upload.read()
    if not raw or len(raw) > MAX_PDF_BYTES:
        raise ValueError("Recommendation letter: file is empty or larger than 10 MB")
    if raw.lstrip()[:8].startswith(b"%PDF-"):
        name = f"intake-{intake_id}-rec-{secrets.token_hex(8)}.pdf"
        (_intake_dir() / name).write_bytes(raw)
        return f"intake/{name}", "application/pdf", len(raw), hashlib.sha256(raw).hexdigest()
    # Allow JPG/PNG scan re-encoded cleanly through PIL
    return _store_intake_image(intake_id, "rec", io.BytesIO(raw) if isinstance(upload, bytes) else _BytesUpload(raw))


class _BytesUpload:
    def __init__(self, data: bytes):
        self._data = data

    def read(self) -> bytes:
        return self._data


def _parse_work_experience(form) -> list[dict]:
    titles = form.getlist("job_title")
    companies = form.getlist("job_company")
    countries = form.getlist("job_country")
    froms = form.getlist("job_from")
    tos = form.getlist("job_to")
    stills = set(form.getlist("job_still"))
    duties_list = form.getlist("job_duties")
    n = max(len(titles), len(companies), len(countries), len(froms), len(tos), len(duties_list), 0)
    jobs = []
    for i in range(n):
        t = (titles[i] if i < len(titles) else "").strip()
        co = (companies[i] if i < len(companies) else "").strip()
        ct = (countries[i] if i < len(countries) else "").strip()
        fr = (froms[i] if i < len(froms) else "").strip()
        to = (tos[i] if i < len(tos) else "").strip()
        du = (duties_list[i] if i < len(duties_list) else "").strip()
        sw = str(i) in stills or to.lower() == "still working"
        if not any((t, co, ct, fr, to, du)):
            continue
        jobs.append({
            "job_title": t,
            "company": co,
            "country": ct,
            "from_date": fr,
            "to_date": "Still working" if sw else to,
            "still_working": sw,
            "duties": du,
        })
    return jobs


def _parse_education(form) -> list[dict]:
    rows = zip_longest(*(form.getlist(k) for k in EDUCATION_FIELDS), fillvalue="")
    return [e for e in (dict(zip(EDUCATION_FIELDS, (v.strip() for v in r))) for r in rows) if any(e.values())]


def _parse_ym(raw: str) -> tuple[int, int] | None:
    s = (raw or "").strip()
    if not s:
        return None
    m = re.fullmatch(r"(\d{4})", s)
    if m:
        return int(m.group(1)), 0
    m = re.fullmatch(r"(\d{1,2})[./-](\d{4})", s)
    if m:
        return int(m.group(2)), int(m.group(1))
    m = re.fullmatch(r"(\d{4})[./-](\d{1,2})", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    return (-1, -1)


def _validate_date_str(raw: str, label: str, max_year: int) -> tuple[tuple[int, int] | None, str | None]:
    ym = _parse_ym(raw)
    if ym is None:
        return None, None
    y, mo = ym
    if y == -1:
        return None, f"{label}: Use YYYY or MM/YYYY format."
    if y < 1950 or y > max_year:
        return None, f"{label}: Year cannot be after {max_year} (or before 1950)."
    if mo != 0 and not (1 <= mo <= 12):
        return None, f"{label}: Month must be between 01 and 12."
    return ym, None


def build_answers_from_request(form) -> tuple[dict, list[str]]:
    errors: list[str] = []
    max_year = date.today().year
    positions = [p for p in form.getlist("positions") if p in POSITIONS]
    pos_other = (form.get("position_other") or "").strip()
    first = (form.get("first_name") or "").strip()
    surname = (form.get("surname") or "").strip()
    email = (form.get("email") or "").strip()
    whatsapp = (form.get("whatsapp") or "").strip()
    agreed = bool(form.get("confirm_agreed"))

    if not positions and not pos_other:
        errors.append("Section 1: Please choose at least one desired position.")
    if not first or not surname:
        errors.append("Section 2: First name(s) and Surname are required.")
    if email and "@" not in email:
        errors.append("Section 2: Please enter a valid email address.")
    if not agreed:
        errors.append("Section 7: Please confirm that the information is true and agree to CV sharing.")

    education = _parse_education(form)
    for idx, edu in enumerate(education, start=1):
        _ym_fin, err_fin = _validate_date_str(edu["year_finished"], f"Section 3 (Education #{idx}, Year finished)", max_year)
        if err_fin:
            errors.append(err_fin)

    raw_courses_flag = (form.get("has_courses") or "").strip().lower()
    course_descs = [c.strip() for c in form.getlist("course_desc") if c.strip()]
    legacy_courses = (form.get("courses") or "").strip()
    if raw_courses_flag:
        has_courses = raw_courses_flag == "yes"
    else:
        has_courses = bool(course_descs or legacy_courses)
    if has_courses:
        courses_list = course_descs if course_descs else ([legacy_courses] if legacy_courses else [])
        courses_joined = "; ".join(courses_list)
    else:
        courses_list = []
        courses_joined = ""

    jobs = _parse_work_experience(form)
    for idx, job in enumerate(jobs, start=1):
        ym_fr, err_fr = _validate_date_str(job["from_date"], f"Section 4 (Employer #{idx} From)", max_year)
        if err_fr:
            errors.append(err_fr)
        ym_to = None
        if not job.get("still_working"):
            ym_to, err_to = _validate_date_str(job["to_date"], f"Section 4 (Employer #{idx} To)", max_year)
            if err_to:
                errors.append(err_to)
        if ym_fr and ym_to and (ym_fr[0] * 100 + (ym_fr[1] or 1)) > (ym_to[0] * 100 + (ym_to[1] or 12)):
            errors.append(f"Section 4 (Employer #{idx}): 'From' date cannot be after 'To' date.")

    has_licence = (form.get("driving_licence") or "no").strip().lower() == "yes"
    answers = {
        "desired_job": {
            "positions": positions,
            "position_other": pos_other,
            "salary_eur_net": (form.get("salary_eur_net") or "").strip(),
            "overtime_weekends": (form.get("overtime_weekends") or "no").strip().lower() == "yes",
        },
        "personal": {
            "first_name": first,
            "surname": surname,
            "date_of_birth": (form.get("date_of_birth") or "").strip(),
            "gender": (form.get("gender") or "").strip(),
            "nationality": (form.get("nationality") or "").strip(),
            "height_cm": (form.get("height_cm") or "").strip(),
            "weight_kg": (form.get("weight_kg") or "").strip(),
            "shoe_size": (form.get("shoe_size") or "").strip(),
            "clothing_size": (form.get("clothing_size") or "").strip(),
            "whatsapp": whatsapp,
            "email": email,
        },
        "education": {
            **(education[0] if education else dict.fromkeys(EDUCATION_FIELDS, "")),
            "more_education": education[1:],
            "has_courses": has_courses,
            "courses_list": courses_list,
            "courses": courses_joined,
        },
        "work_experience": jobs,
        "visa_refused_eu": (form.get("visa_refused_eu") or "no").strip().lower() == "yes",
        "visa_refused_note": (form.get("visa_refused_note") or "").strip(),
        "skills": {
            "matched_skills": [s.strip() for s in form.getlist("matched_skills") if s.strip()],
            "other_skills": (form.get("other_skills") or "").strip(),
            "english_level": (form.get("english_level") or "None").strip(),
            "hindi_level": (form.get("hindi_level") or "").strip(),
            "other_languages": (form.get("other_languages") or "").strip(),
            "driving_licence": has_licence,
            "driving_category": (form.get("driving_category") or "").strip() if has_licence else "",
            "healthy_fit": (form.get("healthy_fit") or "no").strip().lower() == "yes",
            "bio": (form.get("bio") or "").strip(),
        },
        "confirmation": {
            "agreed": agreed,
            "media_consent": bool(form.get("media_consent")),
            "confirmed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
    }
    return answers, errors


def generate_cv_for_intake(conn, intake_id: int, answers: dict, files_dir: Path) -> tuple[str, bytes]:
    rows = conn.execute(
        "SELECT kind, stored_name FROM a3_worker_intake_file WHERE intake_id=? ORDER BY id",
        (intake_id,),
    ).fetchall()
    photo_rel = next((r["stored_name"] for r in rows if r["kind"] == "photo"), "")
    has_licence = any(r["kind"] in ("licence", "licence_front", "licence_back") for r in rows)
    rec_count = sum(1 for r in rows if r["kind"] == "recommendation")
    cert_count = sum(1 for r in rows if r["kind"] == "certificate")
    photo_path = lease_video.clean_rel_path(files_dir, photo_rel) if photo_rel else None

    cv_dir = files_dir / "cv"
    cv_dir.mkdir(parents=True, exist_ok=True)
    cv_name = f"intake-{intake_id}-cv-{secrets.token_hex(6)}.pdf"
    cv_out = cv_dir / cv_name
    pdf_bytes = lease_cv.generate_worker_cv(
        answers,
        photo_path=photo_path,
        recommendation_count=rec_count,
        certificate_count=cert_count,
        licence_verified=has_licence,
        out_path=cv_out,
    )
    rel = f"cv/{cv_name}"
    old = conn.execute("SELECT generated_cv_file FROM a3_worker_intake WHERE id=?", (intake_id,)).fetchone()
    if old and old["generated_cv_file"] and old["generated_cv_file"] != rel:
        lease_video.delete_stored(files_dir, old["generated_cv_file"])
    conn.execute("UPDATE a3_worker_intake SET generated_cv_file=? WHERE id=?", (rel, intake_id))
    return rel, pdf_bytes


def approve_intake(conn, intake_id: int, files_dir: Path, who: str = "") -> int:
    """Approve an intake submission, attach/create candidate record, and hydrate `a3_worker` + history."""
    row = conn.execute("SELECT * FROM a3_worker_intake WHERE id=?", (intake_id,)).fetchone()
    if row is None:
        raise ValueError("Intake not found")
    answers = json.loads(row["answers_json"] or "{}")
    cid = profiles.apply_intake_to_candidate(conn, row["candidate_id"], answers)

    # Copy generated CV + photo into `a3_worker` canonical files
    files = conn.execute(
        "SELECT kind, stored_name FROM a3_worker_intake_file WHERE intake_id=? ORDER BY id",
        (intake_id,),
    ).fetchall()
    photo_src_rel = next((f["stored_name"] for f in files if f["kind"] == "photo"), "")
    new_photo = ""
    if photo_src_rel:
        src = lease_video.clean_rel_path(files_dir, photo_src_rel)
        if src:
            new_photo = f"{cid}-photo-{secrets.token_hex(8)}.jpg"
            (files_dir / new_photo).write_bytes(src.read_bytes())

    cv_src_rel = row["generated_cv_file"] or ""
    if not cv_src_rel:
        cv_src_rel, _ = generate_cv_for_intake(conn, intake_id, answers, files_dir)
    new_cv = ""
    cv_src = lease_video.clean_rel_path(files_dir, cv_src_rel)
    if cv_src:
        new_cv = f"{cid}-cv-{secrets.token_hex(8)}.pdf"
        (files_dir / new_cv).write_bytes(cv_src.read_bytes())

    p1 = answers.get("desired_job") or {}
    p6 = answers.get("skills") or {}
    p7 = answers.get("confirmation") or {}
    jobs = answers.get("work_experience") or []

    langs = []
    if p6.get("english_level") and p6["english_level"] != "None":
        langs.append(f"English ({p6['english_level']})")
    if p6.get("hindi_level") and p6["hindi_level"] != "None":
        langs.append(f"Hindi ({p6['hindi_level']})")
    if p6.get("other_languages"):
        langs.append(p6["other_languages"])
    lang_str = ", ".join(langs)
    prof_str = ", ".join(p1.get("positions") or [])[:100]
    exp_parts = [f"{j.get('job_title', '')} ({j.get('country', '')})" for j in jobs[:2] if j.get("job_title")]
    exp_str = "; ".join(exp_parts)

    if not conn.execute("SELECT 1 FROM a3_worker WHERE candidate_id=?", (cid,)).fetchone():
        conn.execute("INSERT INTO a3_worker (candidate_id) VALUES (?)", (cid,))
    cur = conn.execute("SELECT * FROM a3_worker WHERE candidate_id=?", (cid,)).fetchone()

    updates = {
        "intake_id": intake_id,
    }
    if prof_str and not (cur["profession"] or "").strip():
        updates["profession"] = prof_str
    if exp_str:
        updates["experience"] = exp_str
    if lang_str:
        updates["languages"] = lang_str
    if new_photo:
        if cur["photo_file"]:
            lease_video.delete_stored(files_dir, cur["photo_file"])
        updates["photo_file"] = new_photo
    if new_cv:
        if cur["cv_file"]:
            lease_video.delete_stored(files_dir, cur["cv_file"])
        updates["cv_file"] = new_cv
    if p7.get("media_consent") and not (cur["media_consent_at"] or "").strip():
        updates["media_consent_at"] = p7.get("confirmed_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        updates["media_consent_revoked_at"] = ""

    set_sql = ", ".join(f"{k}=?" for k in updates) + ", updated_at=datetime('now','localtime')"
    conn.execute(f"UPDATE a3_worker SET {set_sql} WHERE candidate_id=?", [*updates.values(), cid])
    conn.execute(
        "UPDATE a3_worker_intake SET candidate_id=?, status='approved', approved_at=datetime('now','localtime'),"
        " approved_by=?, updated_at=datetime('now','localtime') WHERE id=?",
        (cid, who or "staff", intake_id),
    )
    lease_db.journal(conn, "update", "a3_worker_intake", intake_id, f"Анкета #{intake_id}", "status",
                     row["status"], f"approved -> candidate #{cid}", who=who or None)
    return cid


def _csrf_token(token_hash: str) -> str:
    secret = current_app.config["SECRET_KEY"].encode("utf-8")
    return hmac.new(secret, f"intake:{token_hash}".encode("utf-8"), hashlib.sha256).hexdigest()[:32]


@bp.after_request
def _headers(resp):
    resp.headers.setdefault("Content-Security-Policy", CSP)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    resp.headers.setdefault("Cache-Control", "no-store")
    return resp


@bp.get("/static/<path:name>")
def asset(name):
    allowed = {"lease-intake.js", "brand-sm.css", "brand/staff-management-light.svg"}
    if name not in allowed:
        abort(404)
    return send_from_directory(Path(__file__).resolve().parent / "static", name, max_age=3600)


@bp.route("/<token>", methods=["GET", "POST"])
def form(token):
    db = get_db()
    th = sha(token)
    row = db.execute("SELECT * FROM a3_worker_intake WHERE token_hash=?", (th,)).fetchone()
    if row is None:
        abort(404)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if row["expires_at"] and row["expires_at"] < now_str and row["status"] == "pending":
        return make_response(render_template("lease_intake.html", expired=True, done=False, row=row), 410)
    if row["status"] in ("submitted", "approved"):
        return render_template("lease_intake.html", expired=False, done=True, row=row,
                               notify_to=notify_email_address(db))

    # a link made for one person (a worker or an email) closes after its submit; a shared one is open until it expires
    shared = row["candidate_id"] is None and not row["invite_email"]
    expected_csrf = _csrf_token(th)
    errors: list[str] = []
    form_data: dict = {}

    if request.method == "POST":
        posted_csrf = (request.form.get("csrf") or "").strip()
        if not hmac.compare_digest(posted_csrf, expected_csrf):
            abort(403)
        answers, errors = build_answers_from_request(request.form)
        form_data = answers

        files_saved: list[tuple[str, str, str, str, int, str]] = []
        photo = request.files.get("passport_photo")
        if photo and photo.filename:
            try:
                rel, mime, sz, digest = _store_intake_image(row["id"], "photo", photo)
                files_saved.append(("photo", rel, photo.filename, mime, sz, digest))
            except ValueError as exc:
                errors.append(str(exc))

        if answers["education"]["has_courses"]:
            certs = [f for f in request.files.getlist("course_cert_file") if f and f.filename]
            if len(certs) > MAX_RECOMMENDATIONS:
                errors.append(f"Section 3: Please upload at most {MAX_RECOMMENDATIONS} certificates.")
            else:
                for cf in certs:
                    try:
                        rel, mime, sz, digest = _store_recommendation_file(row["id"], cf)
                        files_saved.append(("certificate", rel, cf.filename, mime, sz, digest))
                    except ValueError as exc:
                        errors.append(str(exc))

        if answers["skills"]["driving_licence"]:
            for field_name, kind_name in (
                ("licence_front", "licence_front"),
                ("licence_back", "licence_back"),
                ("licence_photo", "licence"),
            ):
                lic = request.files.get(field_name)
                if lic and lic.filename:
                    try:
                        rel, mime, sz, digest = _store_intake_image(row["id"], kind_name, lic)
                        files_saved.append((kind_name, rel, lic.filename, mime, sz, digest))
                    except ValueError as exc:
                        errors.append(str(exc))

        recs = [f for f in request.files.getlist("recommendations") if f and f.filename]
        if len(recs) > MAX_RECOMMENDATIONS:
            errors.append(f"Section 6: Please upload at most {MAX_RECOMMENDATIONS} recommendation letters.")
        else:
            for rf in recs:
                try:
                    rel, mime, sz, digest = _store_recommendation_file(row["id"], rf)
                    files_saved.append(("recommendation", rel, rf.filename, mime, sz, digest))
                except ValueError as exc:
                    errors.append(str(exc))

        if not errors:
            iid = row["id"]
            if shared:
                # every submit is a questionnaire of its own; the same page sent twice (double click, refresh) counts once
                form_id = request.form.get("form_id") or secrets.token_hex(16)
                cur = db.execute(
                    "INSERT OR IGNORE INTO a3_worker_intake (token_hash, token_tail, expires_at, created_by) VALUES (?,?,?,?)",
                    (sha(f"{th}:{form_id}"), row["token_tail"], row["expires_at"], row["created_by"]),
                )
                if not cur.rowcount:
                    for _kind, rel, *_rest in files_saved:
                        lease_video.delete_stored(_files_dir(), rel)
                    return render_template("lease_intake.html", expired=False, done=True, row=row,
                                           notify_to=notify_email_address(db))
                iid = cur.lastrowid
            for kind, rel, orig, mime, sz, digest in files_saved:
                db.execute(
                    "INSERT INTO a3_worker_intake_file (intake_id, kind, stored_name, original_name, mime, size, sha256)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (iid, kind, rel, orig[:160], mime, sz, digest),
                )
            db.execute(
                "UPDATE a3_worker_intake SET answers_json=?, status='submitted',"
                " submitted_at=datetime('now','localtime'), updated_at=datetime('now','localtime') WHERE id=?",
                (json.dumps(answers, ensure_ascii=False), iid),
            )
            _rel_cv, cv_bytes = generate_cv_for_intake(db, iid, answers, _files_dir())
            db.commit()

            to_addr = notify_email_address(db)
            full_name = f"{answers['personal']['first_name']} {answers['personal']['surname']}".strip()
            cv_filename = f"CV-StaffManagement-{iid}.pdf"

            def _on_mail(conn, ok):
                if ok:
                    conn.execute("UPDATE a3_worker_intake SET notify_sent_at=datetime('now','localtime'), notify_error='' WHERE id=?", (iid,))
                else:
                    conn.execute("UPDATE a3_worker_intake SET notify_error='delivery-failed' WHERE id=?", (iid,))
                conn.commit()

            sent = lease_notify.send_later(
                f"Worker Questionnaire & CV: {full_name}",
                "lease_mail_intake.html",
                [to_addr],
                "lease_intake",
                f"intake-{iid}",
                on_result=_on_mail,
                attachments=[(cv_filename, cv_bytes, "application/pdf")],
                answers=answers,
                intake_id=iid,
                rec_count=sum(1 for f in files_saved if f[0] == "recommendation"),
            )
            if not sent:
                db.execute("UPDATE a3_worker_intake SET notify_error=? WHERE id=?", (f"queued-for:{to_addr}", iid))
                db.commit()

            return render_template("lease_intake.html", expired=False, done=True, row=row, notify_to=to_addr)

    return render_template(
        "lease_intake.html",
        expired=False,
        done=False,
        row=row,
        csrf=expected_csrf,
        form_id=secrets.token_hex(16),
        js_version=sha((Path(__file__).resolve().parent / "static" / "lease-intake.js").read_text("utf-8"))[:12],
        errors=errors,
        form_data=form_data,
        positions=POSITIONS,
        education_levels=EDUCATION_LEVELS,
        language_levels=LANGUAGE_LEVELS,
        position_skills=POSITION_SKILLS,
        max_year=date.today().year,
    )


def register(app) -> None:
    app.register_blueprint(bp)
