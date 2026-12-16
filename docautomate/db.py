"""SQLite storage. One file, no server: data/docautomate.db next to the app."""
from __future__ import annotations

import re
import sqlite3
from functools import lru_cache
from pathlib import Path

from flask import current_app, g

from .countries import COUNTRIES, COUNTRY_EN

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS country (
    id INTEGER PRIMARY KEY,
    iso3 TEXT UNIQUE,
    name TEXT NOT NULL UNIQUE,             -- short: Узбекистан
    name_official TEXT NOT NULL DEFAULT '',-- Република Узбекистан
    name_ru_gen TEXT NOT NULL DEFAULT '',  -- Республики Узбекистан
    name_ru_instr TEXT NOT NULL DEFAULT '',-- Республикой Узбекистан
    aliases TEXT NOT NULL DEFAULT ''       -- comma separated, lower case
);

CREATE TABLE IF NOT EXISTS employer (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    eik TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    rep_name TEXT NOT NULL DEFAULT '',
    rep_role TEXT NOT NULL DEFAULT 'управител',
    rep_gender TEXT NOT NULL DEFAULT '' CHECK (rep_gender IN ('', 'M', 'F')),
    rep_egn TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS position (
    id INTEGER PRIMARY KEY,
    employer_id INTEGER NOT NULL REFERENCES employer(id) ON DELETE RESTRICT,
    title TEXT NOT NULL,
    title_ru TEXT NOT NULL DEFAULT '',
    nkpd TEXT NOT NULL DEFAULT '',
    occupation_class TEXT NOT NULL DEFAULT '',
    workplace TEXT NOT NULL DEFAULT '',
    reporting_line TEXT NOT NULL DEFAULT '',
    obosnovka TEXT NOT NULL DEFAULT '',
    dh_purpose TEXT NOT NULL DEFAULT '',
    dh_duties TEXT NOT NULL DEFAULT '',
    dh_responsibilities TEXT NOT NULL DEFAULT '',
    dh_rights TEXT NOT NULL DEFAULT '',
    dh_requirements TEXT NOT NULL DEFAULT '',
    dh_conditions TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE (employer_id, title)
);
CREATE INDEX IF NOT EXISTS ix_position_employer ON position(employer_id);

CREATE TABLE IF NOT EXISTS candidate (
    id INTEGER PRIMARY KEY,
    name_cyr TEXT NOT NULL DEFAULT '',
    name_lat TEXT NOT NULL DEFAULT '',
    gender TEXT NOT NULL DEFAULT '' CHECK (gender IN ('', 'M', 'F')),
    birth_date TEXT,
    birth_place TEXT NOT NULL DEFAULT '',
    birth_country_id INTEGER REFERENCES country(id),
    citizenship_id INTEGER REFERENCES country(id),
    passport_no TEXT NOT NULL DEFAULT '',
    passport_issue_date TEXT,
    passport_expiry TEXT,
    passport_issued_by TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    lnch TEXT NOT NULL DEFAULT '',
    address_bg TEXT NOT NULL DEFAULT '',
    marital_status TEXT NOT NULL DEFAULT '',
    education TEXT NOT NULL DEFAULT '',
    specialty TEXT NOT NULL DEFAULT '',
    qualification TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    passport_scan TEXT NOT NULL DEFAULT '',
    airtable_id TEXT UNIQUE,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_candidate_passport ON candidate(passport_no);

CREATE TABLE IF NOT EXISTS case_type (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    legal_ground TEXT NOT NULL DEFAULT '',
    residence_period TEXT NOT NULL DEFAULT '',
    is_extension INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 100,
    -- a1: which document pipeline family owns this case type: sc = Staff Consulting, sm = Staff Management
    pipeline_family TEXT NOT NULL DEFAULT 'sc' CHECK (pipeline_family IN ('sc', 'sm'))
);

CREATE TABLE IF NOT EXISTS doc_template (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    filename TEXT NOT NULL UNIQUE,         -- stored under data/templates/
    is_master INTEGER NOT NULL DEFAULT 0,  -- shipped with the app
    master_key TEXT UNIQUE,                -- manifest file name of a shipped master; never changes
    is_active INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 100,
    placeholders TEXT NOT NULL DEFAULT '',
    uploaded_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS case_type_template (
    case_type_id INTEGER NOT NULL REFERENCES case_type(id) ON DELETE CASCADE,
    template_id INTEGER NOT NULL REFERENCES doc_template(id) ON DELETE CASCADE,
    PRIMARY KEY (case_type_id, template_id)
);

CREATE TABLE IF NOT EXISTS "case" (
    id INTEGER PRIMARY KEY,
    candidate_id INTEGER NOT NULL REFERENCES candidate(id) ON DELETE RESTRICT,
    employer_id INTEGER NOT NULL REFERENCES employer(id) ON DELETE RESTRICT,
    position_id INTEGER REFERENCES position(id) ON DELETE RESTRICT,
    case_type_id INTEGER NOT NULL REFERENCES case_type(id) ON DELETE RESTRICT,
    copied_from_id INTEGER REFERENCES "case"(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT '',
    contract_months INTEGER,
    probation_months INTEGER,
    salary TEXT NOT NULL DEFAULT '',
    currency TEXT NOT NULL DEFAULT 'евро',
    pay_day TEXT NOT NULL DEFAULT '30',
    leave_days INTEGER,
    extra_leave_days INTEGER,
    notice_months INTEGER,
    working_time TEXT NOT NULL DEFAULT '',
    contract_extension INTEGER NOT NULL DEFAULT 0,
    contract_no TEXT NOT NULL DEFAULT '',
    contract_date TEXT,
    start_date TEXT,
    directorate TEXT NOT NULL DEFAULT '',
    notification_email TEXT NOT NULL DEFAULT '',
    staff_count TEXT NOT NULL DEFAULT '',
    foreign_staff_count TEXT NOT NULL DEFAULT '',
    doc_city TEXT NOT NULL DEFAULT '',
    doc_date TEXT,
    reg_no TEXT NOT NULL DEFAULT '',
    reg_date TEXT,
    notes TEXT NOT NULL DEFAULT '',
    airtable_id TEXT UNIQUE,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_case_candidate ON "case"(candidate_id);
CREATE INDEX IF NOT EXISTS ix_case_employer ON "case"(employer_id);

CREATE TABLE IF NOT EXISTS generation (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES "case"(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    folder TEXT NOT NULL,                  -- under data/generated/
    snapshot TEXT NOT NULL DEFAULT ''      -- JSON of the data used
);
CREATE INDEX IF NOT EXISTS ix_generation_case ON generation(case_id);

CREATE TABLE IF NOT EXISTS generated_file (
    id INTEGER PRIMARY KEY,
    generation_id INTEGER NOT NULL REFERENCES generation(id) ON DELETE CASCADE,
    template_name TEXT NOT NULL,
    pdf_name TEXT NOT NULL DEFAULT '',
    docx_name TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT ''
);

-- a1: Staff Management progress is case-centred so the worker profile/employment chain stays untouched.
CREATE TABLE IF NOT EXISTS a1_case_progress (
    case_id INTEGER PRIMARY KEY REFERENCES "case"(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'Нов',
    status_changed_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    in_no TEXT NOT NULL DEFAULT '',
    filed_date TEXT,
    permit_date TEXT,
    visa_interview_date TEXT,
    visa_date TEXT,
    ticket_date TEXT,
    arrival_date TEXT,
    migration_reg_date TEXT,
    lk_submit_date TEXT,
    lk_pickup_date TEXT,
    residence_until TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- a1: manual audit trail of Staff Management case stages.
CREATE TABLE IF NOT EXISTS a1_case_status_history (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES "case"(id) ON DELETE CASCADE,
    old_status TEXT NOT NULL DEFAULT '',
    new_status TEXT NOT NULL,
    changed_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    changed_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_a1_case_status_history_case ON a1_case_status_history(case_id);

-- a1: employer roles are data, not hardcoded firms; a case may link its employer of record to client firms.
CREATE TABLE IF NOT EXISTS a1_employer_role (
    code TEXT PRIMARY KEY,
    label TEXT NOT NULL UNIQUE,
    sort_order INTEGER NOT NULL DEFAULT 100
);

-- a1: additional employers linked to a case in a typed role (the main case employer remains the employer of record).
CREATE TABLE IF NOT EXISTS a1_case_employer (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES "case"(id) ON DELETE CASCADE,
    employer_id INTEGER NOT NULL REFERENCES employer(id) ON DELETE RESTRICT,
    role_code TEXT NOT NULL REFERENCES a1_employer_role(code) ON DELETE RESTRICT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE (case_id, employer_id, role_code)
);
CREATE INDEX IF NOT EXISTS ix_a1_case_employer_case ON a1_case_employer(case_id);
CREATE INDEX IF NOT EXISTS ix_a1_case_employer_employer ON a1_case_employer(employer_id);
"""

DEFAULT_CASE_TYPES = [
    # name, legal ground, residence period, is_extension, sort
    ("Единно разрешение – 3 години (чл. 24и)", "24и", "3 години", 0, 10),
    ("Виза 3 месеца", "", "3 месеца", 0, 20),
    ("Удължаване", "24и", "3 години", 1, 30),
]

# a1: Staff Management case types mirror the same legal residence categories; no employer is named here.
# The prefix is the namespace by which master-template linking finds the SM mirror of an SC type.
A1_SM_TYPE_PREFIX = "Стаф Мениджмънт – "
A1_SM_CASE_TYPES = [
    (A1_SM_TYPE_PREFIX + "Единно разрешение – 3 години (чл. 24и)", "24и", "3 години", 0, 110),
    (A1_SM_TYPE_PREFIX + "Виза 3 месеца", "", "3 месеца", 0, 120),
    (A1_SM_TYPE_PREFIX + "Удължаване", "24и", "3 години", 1, 130),
]

# a1: starter roles. More roles can be added as rows without changing the case/employer tables.
A1_EMPLOYER_ROLES = [
    ("employer_of_record", "Преходен работодател", 10),
    ("client", "Клиентска фирма", 20),
]


def data_dir() -> Path:
    return Path(current_app.config["DATA_DIR"])


@lru_cache(maxsize=512)
def _like_pattern(pattern: str, escape: str | None) -> re.Pattern:
    out, i = [], 0
    while i < len(pattern):
        ch = pattern[i]
        if escape and ch == escape and i + 1 < len(pattern):
            out.append(re.escape(pattern[i + 1].casefold()))
            i += 2
            continue
        out.append(".*" if ch == "%" else "." if ch == "_" else re.escape(ch.casefold()))
        i += 1
    return re.compile("".join(out), re.S)


def unicode_like(pattern, value, escape=None):
    """SQL LIKE that ignores letter case in every alphabet. SQLite's own LIKE folds only A-Z, so a search for
    „виктори“ never found „ВИКТОРИ 2017 ООД“ (client, 16.12.2026): every search of the program goes through LIKE."""
    if pattern is None or value is None:
        return None
    return int(_like_pattern(str(pattern), escape).fullmatch(str(value).casefold()) is not None)


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, detect_types=0)
    conn.row_factory = sqlite3.Row
    conn.create_function("like", 2, unicode_like, deterministic=True)   # replaces the built-in LIKE operator
    conn.create_function("like", 3, unicode_like, deterministic=True)   # ... and LIKE ... ESCAPE
    conn.execute("PRAGMA foreign_keys = ON")
    if __import__("os").environ.get("DOCAUTOMATE_FAST_DB") == "1":
        conn.execute("PRAGMA synchronous = OFF")
        conn.execute("PRAGMA journal_mode = MEMORY")
        conn.execute("PRAGMA temp_store = MEMORY")
    return conn


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = connect(Path(current_app.config["DATABASE"]))
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


VISA_TYPES = ("1 година", "3 години", "3 месеца", "Удължаване")

# The seven attachment fields of a worker (задание, раздел 02) and the employer's one. The order is the order
# of the boxes on the worker page (the client's order, 2026-11-29).
WORKER_ATTACHMENTS = (
    ("passport", "Паспорт и свидетелство за съдимост"),
    ("invitation", "Invitation Letter"),
    ("documents", "Документи"),
    ("permit", "Разрешение Миграция"),
    ("insurance", "Медицинска застраховка"),
    ("visa_interview", "Документи интервю виза"),
    ("nap", "НАП"),
)
# „Заявки“: the employer's request files (copied from Airtable's requests table or uploaded here)
EMPLOYER_ATTACHMENTS = (("company", "Фирмени документи"), ("requests", "Заявки"))

# Unique record numbers start here and never go back, even after a delete.
REF_START = {"worker": 1001, "employer": 101}

STAGE1_SCHEMA = """
CREATE TABLE IF NOT EXISTS employer_address (
    id INTEGER PRIMARY KEY,
    employer_id INTEGER NOT NULL REFERENCES employer(id) ON DELETE CASCADE,
    address TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_employer_address_employer ON employer_address(employer_id);

CREATE TABLE IF NOT EXISTS attachment (
    id INTEGER PRIMARY KEY,
    owner_type TEXT NOT NULL CHECK (owner_type IN ('worker', 'employer')),
    owner_id INTEGER NOT NULL,
    category TEXT NOT NULL,
    stored_name TEXT NOT NULL UNIQUE,      -- under data/attachments/
    original_name TEXT NOT NULL,
    uploaded_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_attachment_owner ON attachment(owner_type, owner_id);

CREATE TABLE IF NOT EXISTS ref_counter (
    kind TEXT PRIMARY KEY,
    last_value INTEGER NOT NULL
);

-- Every manual status change: before, after, when, by whom (задание раздел 03).
CREATE TABLE IF NOT EXISTS status_history (
    id INTEGER PRIMARY KEY,
    candidate_id INTEGER NOT NULL,         -- kept after the worker is deleted
    old_status TEXT NOT NULL DEFAULT '',
    new_status TEXT NOT NULL,
    changed_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    changed_by TEXT NOT NULL DEFAULT '',
    deleted_at TEXT                        -- set when the worker is deleted: the row stays as a record but is
                                           -- never read as the history of a later worker on the same id
);
CREATE INDEX IF NOT EXISTS ix_status_history_candidate ON status_history(candidate_id);

-- One-time data steps already applied to this database.
CREATE TABLE IF NOT EXISTS applied_step (
    name TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
"""

# Two-way Airtable sync (Справки) and the agency constants used by the Заявление.
STAGE2_SCHEMA = """
-- Agency profile: values that are always the same in the generated documents
-- (the consulting firm's representative, phone, e-mail, notification e-mail).
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);

-- Last-synced snapshot per Airtable record: the third point of the three-way
-- merge (remote now vs snapshot vs local now).
CREATE TABLE IF NOT EXISTS sync_state (
    airtable_id TEXT PRIMARY KEY,
    candidate_id INTEGER NOT NULL,
    snapshot TEXT NOT NULL DEFAULT '{}',
    synced_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_sync_state_candidate ON sync_state(candidate_id);

-- Airtable records whose worker was deleted HERE: reading Airtable skips them, so a deleted worker does
-- not come back as a new one (Airtable itself is never written to).
CREATE TABLE IF NOT EXISTS sync_deleted (
    airtable_id TEXT PRIMARY KEY,
    label TEXT NOT NULL DEFAULT '',
    deleted_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS sync_log (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    direction TEXT NOT NULL,             -- pull | push | create | conflict | error
    candidate_id INTEGER,
    airtable_id TEXT,
    field TEXT NOT NULL DEFAULT '',
    local_val TEXT NOT NULL DEFAULT '',
    remote_val TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL DEFAULT '',
    seen INTEGER NOT NULL DEFAULT 0       -- conflict banner: cleared by „Разбрано“
);
"""

# a2_worker_profiles: Nepal employment history and the Bulgarian employment chain. These tables are additive:
# payroll may later hang hours and advances off a2_assignment, but this phase stores only wage-basis text.
A2_SCHEMA = """
CREATE TABLE IF NOT EXISTS a2_employment_history (
    id INTEGER PRIMARY KEY,
    candidate_id INTEGER NOT NULL REFERENCES candidate(id) ON DELETE CASCADE,
    employer_name TEXT NOT NULL,
    position_title TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    start_date TEXT,
    end_date TEXT,
    description TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    CHECK (end_date IS NULL OR start_date IS NULL OR end_date >= start_date)
);
CREATE INDEX IF NOT EXISTS ix_a2_history_candidate ON a2_employment_history(candidate_id, start_date);

CREATE TABLE IF NOT EXISTS a2_assignment (
    id INTEGER PRIMARY KEY,
    candidate_id INTEGER NOT NULL REFERENCES candidate(id) ON DELETE CASCADE,
    employer_id INTEGER NOT NULL REFERENCES employer(id) ON DELETE RESTRICT,       -- employer of record
    client_employer_id INTEGER REFERENCES employer(id) ON DELETE RESTRICT,       -- firm where the work is done; empty means direct/unknown
    position_id INTEGER REFERENCES position(id) ON DELETE SET NULL,
    position_title TEXT NOT NULL DEFAULT '',
    start_date TEXT NOT NULL,
    end_date TEXT,
    wage_basis TEXT NOT NULL DEFAULT '',       -- a2 future payroll hook: amount/basis text, no calculation here
    wage_currency TEXT NOT NULL DEFAULT '',
    wage_period TEXT NOT NULL DEFAULT '',      -- freeform payroll-basis period; empty when unknown
    hours_per_week TEXT NOT NULL DEFAULT '',   -- a2 future payroll hook: expected time basis
    payroll_notes TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    CHECK (end_date IS NULL OR end_date >= start_date)
);
CREATE INDEX IF NOT EXISTS ix_a2_assignment_worker ON a2_assignment(candidate_id, start_date);
CREATE INDEX IF NOT EXISTS ix_a2_assignment_employer ON a2_assignment(employer_id, start_date);
CREATE INDEX IF NOT EXISTS ix_a2_assignment_client ON a2_assignment(client_employer_id, start_date);
"""

# Columns added after v1. ALTER TABLE keeps existing databases and their data.
_ADDED_COLUMNS = {
    "candidate": [
        ("ref_no", "INTEGER"),
        ("employer_id", "INTEGER REFERENCES employer(id) ON DELETE RESTRICT"),
        ("position_id", "INTEGER REFERENCES position(id) ON DELETE SET NULL"),
        ("workplace_address", "TEXT NOT NULL DEFAULT ''"),
        ("residence_address", "TEXT NOT NULL DEFAULT ''"),
        ("visa_type", "TEXT NOT NULL DEFAULT ''"),
        ("contact", "TEXT NOT NULL DEFAULT ''"),
        # Справки (График), задание раздел 03
        ("in_no", "TEXT NOT NULL DEFAULT ''"),
        ("filed_date", "TEXT"),
        ("permit_date", "TEXT"),
        ("visa_interview_date", "TEXT"),
        ("visa_date", "TEXT"),
        ("ticket_date", "TEXT"),
        ("arrival_date", "TEXT"),
        ("migration_reg_date", "TEXT"),
        ("lk_submit_date", "TEXT"),
        ("lk_pickup_date", "TEXT"),
        ("residence_until", "TEXT"),
        ("status_changed_at", "TEXT"),
        # Стаф Мениджмънт only: „Дата апостил“ (schedule.SM_DATE_FIELDS)
        ("apostille_date", "TEXT"),
        # Airtable read-only mirror (aiText/attachment fields kept for display, not editable)
        ("airtable_extra", "TEXT NOT NULL DEFAULT '{}'"),
        # monthly salary when it is not the minimum wage (empty = the minimum wage from the Консултант page)
        ("salary", "TEXT NOT NULL DEFAULT ''"),
        ("email", "TEXT NOT NULL DEFAULT ''"),
    ],
    "employer": [
        ("ref_no", "INTEGER"),
        # English forms for the English half of the documents; empty = transliterated from the Bulgarian
        ("name_en", "TEXT NOT NULL DEFAULT ''"),
        ("address_en", "TEXT NOT NULL DEFAULT ''"),
        ("rep_name_en", "TEXT NOT NULL DEFAULT ''"),
        ("rep_role_en", "TEXT NOT NULL DEFAULT ''"),
    ],
    "country": [
        ("name_en", "TEXT NOT NULL DEFAULT ''"),
        ("embassy", "TEXT NOT NULL DEFAULT ''"),
    ],
    # a1: existing case types are Staff Consulting unless the operator creates/selects an SM type.
    "case_type": [
        ("pipeline_family", "TEXT NOT NULL DEFAULT 'sc' CHECK (pipeline_family IN ('sc', 'sm'))"),
    ],
    # Which workers a template is for, by ISO3 of the country of origin (задание 04):
    # countries = only these; exclude_countries = all except these. Both empty = everyone.
    "doc_template": [
        ("countries", "TEXT NOT NULL DEFAULT ''"),
        ("exclude_countries", "TEXT NOT NULL DEFAULT ''"),
        # 1 = a document for the visa interview: made by „Генерирай документи интервю за виза“ and attached
        # to the worker's „Интервю виза“ files, not part of the main set (on paths that have the interview)
        ("for_interview", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "position": [
        ("obosnovka_ext", "TEXT NOT NULL DEFAULT ''"),
        # job title in English (a translation, typed once per position; not transliterated)
        ("title_en", "TEXT NOT NULL DEFAULT ''"),
        # default monthly base salary for this position (empty = worker/case salary or Консултант min_wage)
        ("salary", "TEXT NOT NULL DEFAULT ''"),
    ],
    # when the worker was first merged with this Airtable record: a person's edit counts as the program's own
    # change (kept over Airtable) only when it is newer than this (airtable_sync._person_changed)
    "sync_state": [
        ("linked_at", "TEXT"),
    ],
    # REPORTS-1: candidate ids are reused by SQLite after a delete; the deleted worker's history is tagged
    "status_history": [
        ("deleted_at", "TEXT"),
    ],
    # a returning worker (client, 16.12.2026): a new case closes the previous season into its case (app.py,
    # _close_season). season = JSON of the worker's status and График values at that moment; the season's files
    # get attachment.case_id. A file with case_id NULL belongs to the worker's current season.
    '"case"': [
        ("season_closed_at", "TEXT"),
        ("season", "TEXT NOT NULL DEFAULT ''"),
    ],
    "attachment": [
        ("case_id", 'INTEGER REFERENCES "case"(id) ON DELETE SET NULL'),
    ],
}


def next_ref(conn: sqlite3.Connection, kind: str) -> int:
    """Next permanent record number for 'worker' or 'employer'. Never reused."""
    table = "candidate" if kind == "worker" else "employer"
    conn.execute("INSERT OR IGNORE INTO ref_counter (kind, last_value) VALUES (?,?)", (kind, REF_START[kind] - 1))
    conn.execute(f"UPDATE ref_counter SET last_value=max(last_value, coalesce((SELECT max(ref_no) FROM {table}), 0))"
                 " + 1 WHERE kind=?", (kind,))
    return conn.execute("SELECT last_value FROM ref_counter WHERE kind=?", (kind,)).fetchone()[0]


# Any insert path (forms, Airtable import, tests) gets its number from the same counter.
_REF_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS trg_{table}_ref AFTER INSERT ON {table} WHEN NEW.ref_no IS NULL BEGIN
    INSERT OR IGNORE INTO ref_counter (kind, last_value) VALUES ('{kind}', {start});
    UPDATE ref_counter SET last_value=max(last_value, coalesce((SELECT max(ref_no) FROM {table}), 0)) + 1
        WHERE kind='{kind}';
    UPDATE {table} SET ref_no=(SELECT last_value FROM ref_counter WHERE kind='{kind}') WHERE id=NEW.id;
END;
"""


def _visa_type_for(case_type_name: str, residence_period: str, is_extension: int) -> str:
    if is_extension:
        return "Удължаване"
    for v in VISA_TYPES:
        if v in (residence_period or "") or v in (case_type_name or ""):
            return v
    return ""


# Added columns whose first appearance runs a one-time data backfill in _migrate (see the blocks at its end).
_BACKFILLED = {("candidate", "status_changed_at"), ("candidate", "employer_id")}


def _pending_mark(table: str, column: str) -> str:
    return f"backfill pending:{table}.{column}"


def _migrate(conn: sqlite3.Connection) -> None:
    """Bring databases created by older versions up to the current schema."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(doc_template)")}
    if "master_key" not in cols:
        conn.execute("ALTER TABLE doc_template ADD COLUMN master_key TEXT")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_doc_template_master_key ON doc_template(master_key)")
        # existing master rows get their key in app.install_masters (matched by file or name)

    conn.executescript(STAGE1_SCHEMA)
    conn.executescript(STAGE2_SCHEMA)
    conn.executescript(A2_SCHEMA)
    for table, columns in _ADDED_COLUMNS.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, decl in columns:
            if name not in have:
                if (table, name) not in _BACKFILLED:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                    continue
                # The new column is committed at once, but the one-time backfill it gates runs further down and
                # is committed only at the end of init_db. A "backfill pending" mark is committed together with
                # the column, so a start that fails in between runs the backfill on the next start.
                if conn.in_transaction:
                    conn.commit()
                conn.execute("BEGIN")
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                conn.execute("INSERT OR IGNORE INTO applied_step (name) VALUES (?)", (_pending_mark(table, name),))
                conn.commit()
    added = {tc for tc in _BACKFILLED
             if conn.execute("SELECT 1 FROM applied_step WHERE name=?", (_pending_mark(*tc),)).fetchone()}
    # records merged before linked_at existed: the moment they were linked (the "new worker" / "linked" line
    # of the sync log), else the first read ever (every older record was merged in it)
    conn.execute(
        "UPDATE sync_state SET linked_at=coalesce("
        "(SELECT min(l.ts) FROM sync_log l WHERE l.airtable_id=sync_state.airtable_id AND l.message IN"
        " ('Нов работник, дошъл от Airtable', 'Свързан със съществуващ запис')),"
        " (SELECT min(ts) FROM sync_log), synced_at) WHERE linked_at IS NULL")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_candidate_ref ON candidate(ref_no)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_employer_ref ON employer(ref_no)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_candidate_employer ON candidate(employer_id)")

    # Every record gets its permanent number, in the order it was created.
    for kind, table in (("employer", "employer"), ("worker", "candidate")):
        for (rid,) in conn.execute(f"SELECT id FROM {table} WHERE ref_no IS NULL ORDER BY id").fetchall():
            conn.execute(f"UPDATE {table} SET ref_no=? WHERE id=?", (next_ref(conn, kind), rid))
        conn.executescript(_REF_TRIGGERS.format(table=table, kind=kind, start=REF_START[kind] - 1))
    # Every new worker starts as „Нов“ and its status clock starts at creation, whatever the insert path.
    conn.executescript("""
CREATE TRIGGER IF NOT EXISTS trg_candidate_status AFTER INSERT ON candidate
WHEN NEW.status='' OR NEW.status_changed_at IS NULL BEGIN
    UPDATE candidate SET status=CASE WHEN status='' THEN 'Нов' ELSE status END,
                         status_changed_at=coalesce(status_changed_at, created_at) WHERE id=NEW.id;
END;
""")

    if ("candidate", "status_changed_at") in added:
        # Statuses from before the График: keep known ones, start the rest as „Нов“ counted from creation.
        from .schedule import ALL_STATUSES
        marks = ",".join("?" * len(ALL_STATUSES))
        # an unknown old status text is kept in the notes, not lost
        conn.execute("UPDATE candidate SET notes=trim(notes || char(10) || 'Стар статус: ' || status)"
                     f" WHERE status<>'' AND status NOT IN ({marks})", ALL_STATUSES)
        conn.execute(f"UPDATE candidate SET status='Нов' WHERE status NOT IN ({marks})", ALL_STATUSES)
        conn.execute("UPDATE candidate SET status_changed_at=CASE WHEN status='Нов' THEN created_at"
                     " ELSE updated_at END")
        conn.execute("DELETE FROM applied_step WHERE name=?", (_pending_mark("candidate", "status_changed_at"),))

    if ("candidate", "employer_id") in added:
        # Before, employer, position and case type lived only on the case. Copy them from each
        # worker's newest case so nothing has to be re-entered.
        for r in conn.execute(
                'SELECT c.candidate_id, c.employer_id, c.position_id, ct.name, ct.residence_period, ct.is_extension'
                ' FROM "case" c JOIN case_type ct ON ct.id=c.case_type_id'
                ' WHERE c.id IN (SELECT max(id) FROM "case" GROUP BY candidate_id)').fetchall():
            conn.execute("UPDATE candidate SET employer_id=?, position_id=?, visa_type=? WHERE id=?",
                         (r[1], r[2], _visa_type_for(r[3], r[4], r[5]), r[0]))
        # Work addresses: one per distinct position workplace, so the new dropdown is not empty.
        for eid, addr in conn.execute(
                "SELECT DISTINCT employer_id, trim(workplace) FROM position WHERE trim(workplace)<>''").fetchall():
            if not conn.execute("SELECT 1 FROM employer_address WHERE employer_id=? AND address=?",
                                (eid, addr)).fetchone():
                conn.execute("INSERT INTO employer_address (employer_id, address) VALUES (?,?)", (eid, addr))
        conn.execute(
            "UPDATE candidate SET workplace_address=coalesce((SELECT trim(p.workplace) FROM position p"
            " WHERE p.id=candidate.position_id), '') WHERE position_id IS NOT NULL AND workplace_address=''")
        conn.execute("DELETE FROM applied_step WHERE name=?", (_pending_mark("candidate", "employer_id"),))


# Default consulting-agency contact details (Заявление: contact phone and email).
AGENCY_DEFAULTS = {
    "agency.phone": "0877018860",
    "agency.email": "staffconsulting.uz@gmail.com",
    "agency.notification_email": "staffconsulting.uz@gmail.com",
}


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    _migrate(conn)
    # a worker deleted before sync_deleted existed left an Airtable link pointing at nobody: treat it as
    # deleted here, so reading Airtable does not create the worker again
    conn.execute("INSERT OR IGNORE INTO sync_deleted (airtable_id, label) SELECT airtable_id, '(изтрит по-рано)'"
                 " FROM sync_state WHERE candidate_id NOT IN (SELECT id FROM candidate)")
    conn.execute("DELETE FROM sync_state WHERE candidate_id NOT IN (SELECT id FROM candidate)")
    # REPORTS-1: history of workers deleted before deleted_at existed (or by any path that skipped the tag).
    # The real delete time of those workers is not known, so their rows get the time of this start (the backfill
    # time) as deleted_at, not the day the worker was deleted.
    retire_status_history(conn)
    for iso3, name, official, ru_gen, ru_instr, aliases in COUNTRIES:
        conn.execute(
            "INSERT OR IGNORE INTO country (iso3, name, name_official, name_ru_gen, name_ru_instr, aliases)"
            " VALUES (?,?,?,?,?,?)",
            (iso3, name, official, ru_gen, ru_instr, ",".join(aliases)),
        )
    # One time (client, 03.12.2026): shorten Nepal's official name to „Република Непал“ / „Republic of Nepal“.
    if not step_done(conn, "nepal_short_official_name_2026_12"):
        npl = conn.execute("SELECT id, aliases FROM country WHERE iso3='NPL'").fetchone()
        if npl:
            alias_list = [a.strip() for a in (npl["aliases"] or "").split(",") if a.strip()]
            if "федерална демократична република непал" not in [a.lower() for a in alias_list]:
                alias_list.append("федерална демократична република непал")
            conn.execute(
                "UPDATE country SET name_official='Република Непал',"
                " name_ru_gen='Республики Непал', name_ru_instr='Республикой Непал',"
                " name_en='Republic of Nepal', aliases=? WHERE id=?",
                (",".join(alias_list), npl["id"]),
            )
    # Default agency contact phone and email (fill when missing, and align existing databases once).
    for k, v in AGENCY_DEFAULTS.items():
        conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?,?)", (k, v))
        conn.execute("UPDATE settings SET value=? WHERE key=? AND trim(value)=''", (v, k))
    if not step_done(conn, "agency_contact_defaults_2026_12"):
        for k, v in AGENCY_DEFAULTS.items():
            conn.execute("INSERT INTO settings (key, value) VALUES (?,?)"
                         " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))
    # The two programs have separate databases and each holds only its own case types (client, 16.12.2026). Both
    # sets used to be seeded into every database, and Стаф Мениджмънт then opened cases on a Стаф Консултинг type.
    # The other program's types go on every start; one that still has cases stays until they are moved.
    from .case_pipeline import instance_family
    family = instance_family()
    own = A1_SM_CASE_TYPES if family == "sm" else DEFAULT_CASE_TYPES
    for name, ground, period, ext, sort in own:
        conn.execute(
            "INSERT OR IGNORE INTO case_type (name, legal_ground, residence_period, is_extension, sort_order,"
            " pipeline_family) VALUES (?,?,?,?,?,?)",
            (name, ground, period, ext, sort, family),
        )
    conn.execute('DELETE FROM case_type WHERE pipeline_family<>? AND NOT EXISTS'
                 ' (SELECT 1 FROM "case" c WHERE c.case_type_id=case_type.id)', (family,))
    for code, label, sort in A1_EMPLOYER_ROLES:
        conn.execute("INSERT OR IGNORE INTO a1_employer_role (code, label, sort_order) VALUES (?,?,?)",
                     (code, label, sort))
    for iso3, (name_en, embassy) in COUNTRY_EN.items():  # only fills what staff left empty
        conn.execute("UPDATE country SET name_en=? WHERE iso3=? AND name_en=''", (name_en, iso3))
        conn.execute("UPDATE country SET embassy=? WHERE iso3=? AND embassy=''", (embassy, iso3))
    conn.commit()


def retire_status_history(conn: sqlite3.Connection, candidate_id: int | None = None) -> None:
    """Tag status_history rows of a deleted worker (REPORTS-1). The rows stay as a record, but SQLite gives the
    next new worker the same id (candidate.id has no AUTOINCREMENT), so every reader of a worker's history skips
    tagged rows. With candidate_id: that worker, called by the delete before the row goes. Without: every row
    whose worker no longer exists (the start-up migration; idempotent); deleted_at is then the backfill time,
    not the real delete time, which is not known."""
    if candidate_id is None:
        conn.execute("UPDATE status_history SET deleted_at=datetime('now','localtime')"
                     " WHERE deleted_at IS NULL AND candidate_id NOT IN (SELECT id FROM candidate)")
    else:
        conn.execute("UPDATE status_history SET deleted_at=datetime('now','localtime')"
                     " WHERE deleted_at IS NULL AND candidate_id=?", (candidate_id,))


def step_done(conn: sqlite3.Connection, name: str) -> bool:
    """True if the one-time step ran before; otherwise records it (the caller then runs it)."""
    if conn.execute("SELECT 1 FROM applied_step WHERE name=?", (name,)).fetchone():
        return True
    conn.execute("INSERT INTO applied_step (name) VALUES (?)", (name,))
    return False


def find_country(conn: sqlite3.Connection, text: str | None):
    """Match a country by ISO3, short name, official name or alias (case-insensitive, trimmed)."""
    if not text:
        return None
    t = text.strip().lower()
    if not t:
        return None
    for row in conn.execute("SELECT * FROM country"):
        names = {row["name"].lower(), row["name_official"].lower(), (row["iso3"] or "").lower()}
        names |= {a.strip().lower() for a in row["aliases"].split(",") if a.strip()}
        if t in names:
            return row
    return None
