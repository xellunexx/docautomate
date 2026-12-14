"""Leasing (преотдаване): the a3_ tables, the settings the super user edits, the journal helper.

Leasing runs in the Staff Management instance only (docs/leasing.md, D1). Every number the client may want to
change is a row in a3_setting (D6); the code reads it through `setting()` and never prints a literal instead.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

SCHEMA = """
-- a3: leasing settings, edited by the super user on /leasing/settings (key -> text value)
CREATE TABLE IF NOT EXISTS a3_setting (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);

-- a3: what leasing needs of an employer beyond the base record (spec 6 „Работодател“: ДДС номер, contact)
CREATE TABLE IF NOT EXISTS a3_client (
    employer_id INTEGER PRIMARY KEY REFERENCES employer(id) ON DELETE CASCADE,
    vat_no TEXT NOT NULL DEFAULT '',
    contact_name TEXT NOT NULL DEFAULT '',
    contact_email TEXT NOT NULL DEFAULT '',
    contact_phone TEXT NOT NULL DEFAULT '',
    public_label TEXT NOT NULL DEFAULT '',     -- generalised name other employers see, e.g. „Хотел, Слънчев бряг“
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- a3: the leasing contract with an employer (spec 6 „Договор“)
CREATE TABLE IF NOT EXISTS a3_contract (
    id INTEGER PRIMARY KEY,
    employer_id INTEGER NOT NULL REFERENCES employer(id) ON DELETE RESTRICT,
    number TEXT NOT NULL DEFAULT '',
    signed_date TEXT,
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'signed', 'terminated')),
    payment_term_days INTEGER,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_a3_contract_employer ON a3_contract(employer_id);

-- a3: the signed contract as a PDF (operator, 2026-12-05). A replacement adds a row; the older files stay. The file
-- itself is in DATA_DIR/lease; only the office reads it (lease_admin.contract_file).
CREATE TABLE IF NOT EXISTS a3_contract_file (
    id INTEGER PRIMARY KEY,
    contract_id INTEGER NOT NULL REFERENCES a3_contract(id) ON DELETE CASCADE,
    file TEXT NOT NULL,                         -- stored name in DATA_DIR/lease
    original_name TEXT NOT NULL DEFAULT '',     -- the name it was uploaded with
    size INTEGER NOT NULL DEFAULT 0,
    uploaded_by TEXT NOT NULL DEFAULT '',
    uploaded_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_a3_contract_file_contract ON a3_contract_file(contract_id);

-- a3: billing rate (EUR/h without VAT) per position and hour type; empty hour type = the regular rate
CREATE TABLE IF NOT EXISTS a3_contract_rate (
    id INTEGER PRIMARY KEY,
    contract_id INTEGER NOT NULL REFERENCES a3_contract(id) ON DELETE CASCADE,
    position TEXT NOT NULL,
    hour_type TEXT NOT NULL DEFAULT '',
    rate TEXT NOT NULL,
    UNIQUE (contract_id, position, hour_type)
);

-- a3: the employer's personal link (spec 6 „Линк за достъп“). Only the SHA-256 of the token is kept.
CREATE TABLE IF NOT EXISTS a3_link (
    id INTEGER PRIMARY KEY,
    contract_id INTEGER NOT NULL REFERENCES a3_contract(id) ON DELETE RESTRICT,
    employer_id INTEGER NOT NULL REFERENCES employer(id) ON DELETE RESTRICT,
    token_hash TEXT NOT NULL UNIQUE,
    token_tail TEXT NOT NULL DEFAULT '',        -- last characters, so staff can tell links apart
    contact_email TEXT NOT NULL DEFAULT '',
    visibility TEXT NOT NULL DEFAULT 'all' CHECK (visibility IN ('all', 'professions', 'picked')),
    active INTEGER NOT NULL DEFAULT 1,
    valid_until TEXT,
    email_confirmed_at TEXT,
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS a3_link_profession (
    link_id INTEGER NOT NULL REFERENCES a3_link(id) ON DELETE CASCADE,
    profession TEXT NOT NULL,
    PRIMARY KEY (link_id, profession)
);
CREATE TABLE IF NOT EXISTS a3_link_worker (
    link_id INTEGER NOT NULL REFERENCES a3_link(id) ON DELETE CASCADE,
    candidate_id INTEGER NOT NULL REFERENCES candidate(id) ON DELETE CASCADE,
    PRIMARY KEY (link_id, candidate_id)
);
-- a3: a preview link for a prospect (docs/leasing.md §10): a row marks the link. It works while its contract is a
-- draft and up to its end date, shows only the worker cards and cannot reserve. A link without a row is a full link.
CREATE TABLE IF NOT EXISTS a3_link_preview (
    link_id INTEGER PRIMARY KEY REFERENCES a3_link(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    closed_at TEXT                              -- stopped because its contract left the draft: never resumed
);

-- a3: a browser that opened a link. Only the SHA-256 of the cookie value is kept.
CREATE TABLE IF NOT EXISTS a3_portal_session (
    id INTEGER PRIMARY KEY,
    link_id INTEGER NOT NULL REFERENCES a3_link(id) ON DELETE CASCADE,
    sid_hash TEXT NOT NULL UNIQUE,
    csrf TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    verified_at TEXT,
    expires_at TEXT NOT NULL,
    last_seen TEXT,
    ip TEXT NOT NULL DEFAULT '',
    notice TEXT NOT NULL DEFAULT ''             -- one message for the next page (the portal never uses flash)
);
CREATE INDEX IF NOT EXISTS ix_a3_portal_session_link ON a3_portal_session(link_id);

-- a3: one-time e-mail codes. code_plain is kept only when no mail is set up (staff pass it on by hand).
CREATE TABLE IF NOT EXISTS a3_portal_code (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES a3_portal_session(id) ON DELETE CASCADE,
    link_id INTEGER NOT NULL REFERENCES a3_link(id) ON DELETE CASCADE,
    code_hash TEXT NOT NULL,
    code_plain TEXT NOT NULL DEFAULT '',
    delivery TEXT NOT NULL DEFAULT 'mail' CHECK (delivery IN ('mail', 'staff')),
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    expires_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    used_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_a3_portal_code_link ON a3_portal_code(link_id, created_at);

-- a3: what the portal shows of a worker beyond the base record (spec 4.2) and the manual „Неактивен“ flag
CREATE TABLE IF NOT EXISTS a3_worker (
    candidate_id INTEGER PRIMARY KEY REFERENCES candidate(id) ON DELETE CASCADE,
    profession TEXT NOT NULL DEFAULT '',
    experience TEXT NOT NULL DEFAULT '',
    languages TEXT NOT NULL DEFAULT '',
    video_url TEXT NOT NULL DEFAULT '',
    video_file TEXT NOT NULL DEFAULT '',
    video_subtitles_file TEXT NOT NULL DEFAULT '',
    invitation_file TEXT NOT NULL DEFAULT '',
    media_consent_at TEXT NOT NULL DEFAULT '',
    media_consent_revoked_at TEXT NOT NULL DEFAULT '',
    photo_file TEXT NOT NULL DEFAULT '',
    cv_file TEXT NOT NULL DEFAULT '',
    intake_id INTEGER,
    hidden INTEGER NOT NULL DEFAULT 0,
    inactive INTEGER NOT NULL DEFAULT 0,
    inactive_reason TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- a3: worker email self-intake questionnaire + office dossier & consent record
CREATE TABLE IF NOT EXISTS a3_worker_intake (
    id INTEGER PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    token_tail TEXT NOT NULL DEFAULT '',
    candidate_id INTEGER REFERENCES candidate(id) ON DELETE SET NULL,
    invite_email TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'submitted', 'approved', 'rejected')),
    expires_at TEXT NOT NULL,
    submitted_at TEXT,
    approved_at TEXT,
    approved_by TEXT NOT NULL DEFAULT '',
    answers_json TEXT NOT NULL DEFAULT '{}',
    generated_cv_file TEXT NOT NULL DEFAULT '',
    notify_sent_at TEXT,
    notify_error TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_a3_worker_intake_cand ON a3_worker_intake(candidate_id);

CREATE TABLE IF NOT EXISTS a3_worker_intake_file (
    id INTEGER PRIMARY KEY,
    intake_id INTEGER NOT NULL REFERENCES a3_worker_intake(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('photo', 'licence', 'licence_front', 'licence_back', 'certificate', 'recommendation')),
    stored_name TEXT NOT NULL,
    original_name TEXT NOT NULL DEFAULT '',
    mime TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS ix_a3_intake_file_intake ON a3_worker_intake_file(intake_id, kind);

-- a3: a reservation (spec 6 „Резервация“). „Изтекла“ is derived: pending and the hold day has passed.
CREATE TABLE IF NOT EXISTS a3_reservation (
    id INTEGER PRIMARY KEY,
    candidate_id INTEGER NOT NULL REFERENCES candidate(id) ON DELETE CASCADE,
    employer_id INTEGER NOT NULL REFERENCES employer(id) ON DELETE RESTRICT,
    contract_id INTEGER REFERENCES a3_contract(id) ON DELETE SET NULL,
    link_id INTEGER REFERENCES a3_link(id) ON DELETE SET NULL,
    start_date TEXT NOT NULL,
    duration_n INTEGER NOT NULL CHECK (duration_n > 0),
    duration_unit TEXT NOT NULL CHECK (duration_unit IN ('weeks', 'months')),
    work_from TEXT NOT NULL DEFAULT '',
    work_to TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    preliminary INTEGER NOT NULL DEFAULT 0,
    hold_until TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'confirmed', 'refused', 'cancelled', 'expired')),
    batch TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    decided_at TEXT,
    decided_by TEXT NOT NULL DEFAULT '',
    decision_note TEXT NOT NULL DEFAULT '',
    assignment_id INTEGER REFERENCES a2_assignment(id) ON DELETE SET NULL
);
-- one pending reservation per worker: of two employers pressing „Резервирай“ at once, exactly one wins
CREATE UNIQUE INDEX IF NOT EXISTS ux_a3_reservation_pending ON a3_reservation(candidate_id) WHERE status='pending';
CREATE INDEX IF NOT EXISTS ix_a3_reservation_employer ON a3_reservation(employer_id, status);

-- a3: leasing terms of an assignment (spec 5.1). The assignment itself is the A2 row.
CREATE TABLE IF NOT EXISTS a3_assignment (
    assignment_id INTEGER PRIMARY KEY REFERENCES a2_assignment(id) ON DELETE CASCADE,
    reservation_id INTEGER REFERENCES a3_reservation(id) ON DELETE SET NULL,
    contract_id INTEGER REFERENCES a3_contract(id) ON DELETE SET NULL,
    site TEXT NOT NULL DEFAULT '',
    work_from TEXT NOT NULL DEFAULT '',
    work_to TEXT NOT NULL DEFAULT '',
    pay_rate TEXT NOT NULL DEFAULT '',          -- EUR/h to the worker (never shown to the employer)
    bill_rate TEXT NOT NULL DEFAULT '',         -- EUR/h to the employer, regular hours
    terminated_on TEXT,
    terminated_reason TEXT NOT NULL DEFAULT '',
    rate_invited_at TEXT,                       -- the employer was mailed the invitation to rate (Stage 2)
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- Stage 2: worked hours per assignment, day and hour type (spec 5.2)
CREATE TABLE IF NOT EXISTS a3_hours (
    id INTEGER PRIMARY KEY,
    assignment_id INTEGER NOT NULL REFERENCES a2_assignment(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    hour_type TEXT NOT NULL,                    -- key from the setting hour_types (regular, overtime, …)
    hours TEXT NOT NULL,                        -- Decimal as text, quarter hours at most
    source TEXT NOT NULL CHECK (source IN ('admin','import','employer')),
    entered_by TEXT NOT NULL DEFAULT '',
    entered_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE (assignment_id, day, hour_type)
);
CREATE INDEX IF NOT EXISTS ix_a3_hours_day ON a3_hours(day);

-- the employer's weekly and monthly confirmation; a confirmed period locks its days
CREATE TABLE IF NOT EXISTS a3_hours_period (
    id INTEGER PRIMARY KEY,
    employer_id INTEGER NOT NULL REFERENCES employer(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('week','month')),
    start TEXT NOT NULL,                        -- Monday of the week / first day of the month
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','confirmed','disputed')),
    confirmed_at TEXT, confirmed_by TEXT NOT NULL DEFAULT '',
    dispute_note TEXT NOT NULL DEFAULT '', disputed_at TEXT,
    UNIQUE (employer_id, kind, start)
);

-- one rating per finished assignment (spec 4.5)
CREATE TABLE IF NOT EXISTS a3_rating (
    assignment_id INTEGER PRIMARY KEY REFERENCES a2_assignment(id) ON DELETE CASCADE,
    stars INTEGER NOT NULL CHECK (stars BETWEEN 1 AND 5),
    comment TEXT NOT NULL DEFAULT '',
    hidden INTEGER NOT NULL DEFAULT 0,          -- the comment is hidden by staff; the stars still count
    rated_by TEXT NOT NULL DEFAULT '',
    rated_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    hidden_by TEXT NOT NULL DEFAULT '', hidden_at TEXT, hidden_reason TEXT NOT NULL DEFAULT ''
);

-- the employer's „Удължи“ request; staff approve (new end date) or refuse
CREATE TABLE IF NOT EXISTS a3_extension (
    id INTEGER PRIMARY KEY,
    assignment_id INTEGER NOT NULL REFERENCES a2_assignment(id) ON DELETE CASCADE,
    employer_id INTEGER NOT NULL REFERENCES employer(id) ON DELETE CASCADE,
    new_end TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','refused')),
    requested_by TEXT NOT NULL DEFAULT '',
    requested_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    decided_at TEXT, decided_by TEXT NOT NULL DEFAULT '', decision_note TEXT NOT NULL DEFAULT ''
);

-- Stage 3: deductions from the worker's pay and costs Staff Management carries (spec 5.3, 5.5)
CREATE TABLE IF NOT EXISTS a3_deduction (
    id INTEGER PRIMARY KEY,
    candidate_id INTEGER NOT NULL REFERENCES candidate(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('accommodation','transport','advance','other')),
    label TEXT NOT NULL DEFAULT '',
    amount TEXT NOT NULL,                       -- EUR, Decimal as text
    mode TEXT NOT NULL CHECK (mode IN ('monthly','once')),
    from_month TEXT NOT NULL,                   -- YYYY-MM (the month of a one-off deduction)
    to_month TEXT,                              -- YYYY-MM or NULL = until stopped
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS a3_cost (
    id INTEGER PRIMARY KEY,
    candidate_id INTEGER NOT NULL REFERENCES candidate(id) ON DELETE CASCADE,
    month TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('accommodation','transport','other')),
    amount TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- Stage 3: invoices per employer and month: pro forma -> approved -> issued (number and dates from the
-- accounting program) -> payments. Lines are frozen at approval.
CREATE TABLE IF NOT EXISTS a3_invoice (
    id INTEGER PRIMARY KEY,
    employer_id INTEGER NOT NULL REFERENCES employer(id) ON DELETE RESTRICT,
    period TEXT NOT NULL,                       -- YYYY-MM
    status TEXT NOT NULL DEFAULT 'proforma' CHECK (status IN ('proforma','approved','issued','cancelled')),
    net TEXT NOT NULL DEFAULT '0', vat_rate TEXT NOT NULL DEFAULT '0', vat TEXT NOT NULL DEFAULT '0',
    gross TEXT NOT NULL DEFAULT '0', hours TEXT NOT NULL DEFAULT '0',
    number TEXT, issue_date TEXT, due_date TEXT,
    created_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    approved_by TEXT NOT NULL DEFAULT '', approved_at TEXT,
    issued_by TEXT NOT NULL DEFAULT '', issued_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_a3_invoice_period ON a3_invoice(employer_id, period) WHERE status<>'cancelled';
CREATE UNIQUE INDEX IF NOT EXISTS ux_a3_invoice_number ON a3_invoice(number) WHERE number IS NOT NULL;
CREATE TABLE IF NOT EXISTS a3_invoice_line (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES a3_invoice(id) ON DELETE CASCADE,
    assignment_id INTEGER REFERENCES a2_assignment(id) ON DELETE SET NULL,
    worker TEXT NOT NULL, position TEXT NOT NULL DEFAULT '', hour_type TEXT NOT NULL,
    hours TEXT NOT NULL, rate TEXT NOT NULL, amount TEXT NOT NULL, fallback INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS a3_payment (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES a3_invoice(id) ON DELETE CASCADE,
    paid_on TEXT NOT NULL,
    amount TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

-- what the daily job already mailed (so a notice goes out once)
CREATE TABLE IF NOT EXISTS a3_notice_sent (
    kind TEXT NOT NULL,
    ref INTEGER NOT NULL,
    due TEXT NOT NULL,
    sent_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    PRIMARY KEY (kind, ref, due)
);

-- review #1: an assignment with worked hours or invoice lines is never deleted, whatever path the delete takes (the
-- A2 page, deleting the worker, a script). The pages refuse first with the reason (lease_ops.delete_refusal).
CREATE TRIGGER IF NOT EXISTS a3_keep_worked_assignment BEFORE DELETE ON a2_assignment
WHEN EXISTS (SELECT 1 FROM a3_hours WHERE assignment_id = OLD.id)
  OR EXISTS (SELECT 1 FROM a3_invoice_line WHERE assignment_id = OLD.id)
BEGIN
    SELECT RAISE(ABORT, 'a3: an assignment with worked hours or invoice lines is not deleted');
END;

-- review #2: the hours behind an invoice, frozen at its approval; the hours annex is built from them
CREATE TABLE IF NOT EXISTS a3_invoice_hours (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES a3_invoice(id) ON DELETE CASCADE,
    assignment_id INTEGER REFERENCES a2_assignment(id) ON DELETE SET NULL,
    worker TEXT NOT NULL,
    day TEXT NOT NULL,
    hour_type TEXT NOT NULL,
    hours TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_a3_invoice_hours_invoice ON a3_invoice_hours(invoice_id);

-- review #15: an invoice's lines and payments and a worker's deductions are read by their parent; the trigger of
-- review #1 looks lines up by assignment
CREATE INDEX IF NOT EXISTS ix_a3_invoice_line_invoice ON a3_invoice_line(invoice_id);
CREATE INDEX IF NOT EXISTS ix_a3_invoice_line_assignment ON a3_invoice_line(assignment_id);
CREATE INDEX IF NOT EXISTS ix_a3_payment_invoice ON a3_payment(invoice_id);
CREATE INDEX IF NOT EXISTS ix_a3_deduction_candidate ON a3_deduction(candidate_id);
"""

# Hour types: key, label. Coefficients are settings (spec 5.2, mockup 6). Defaults (turn 4, Q8): the statutory
# minimums in force on 2026-12-04 – overtime on a working day 1,5 (КТ чл. 262, ал. 1, т. 1), work on an official holiday
# 2 (КТ чл. 264). Night work has no coefficient: the law adds an amount per hour (НСОРЗ чл. 8), so it stays empty. The
# billing coefficients equal the pay ones until the client agrees otherwise (an assumption for the operator).
# Sources and dates: docs/lease-calc.md.
DEFAULT_HOUR_TYPES = [
    {"key": "regular", "label": "Редовни", "pay_coef": "1", "bill_coef": ""},
    {"key": "overtime", "label": "Извънредни", "pay_coef": "1.5", "bill_coef": "1.5"},
    {"key": "night", "label": "Нощни", "pay_coef": "", "bill_coef": ""},
    {"key": "holiday", "label": "Празнични", "pay_coef": "2", "bill_coef": "2"},
]

# (key, label, kind, default, help). kind: int | percent | money | bool | choice:<a>/<b> | text | dates | stages | employer
SETTINGS = [
    ("hold_working_days", "Срок на резервацията (работни дни)", "int", "2",
     "Колко работни дни работникът се пази за работодателя, докато резервацията бъде потвърдена. Заданието казва 2, "
     "образците на портала – 5. Порталът показва числото оттук"),
    ("holidays", "Празници (неработни дни)", "dates", "",
     "Дати, които не се броят за работни дни при срока на резервацията, по една на ред (дд.мм.гггг). Събота и неделя "
     "не се броят никога. Програмата не попълва празници сама"),
    ("soon_days", "„Свободни до … дни“ в портала", "int", "30",
     "Броячът и филтърът в портала за работници, които се освобождават до толкова дни"),
    ("notice_days", "Известие преди край (дни)", "int", "30",
     "Колко дни преди края на назначение и преди изтичане на виза или разрешение се показва известие"),
    ("previous_employer_display", "Предишни работодатели в портала", "choice:generalised/name", "generalised",
     "„обобщено“ показва описанието на клиента (напр. „Хотел, Слънчев бряг“), „с име“ – името на фирмата"),
    ("birth_display", "Рождена дата в портала", "choice:date/age", "date",
     "„дата“ показва рождената дата, „възраст“ – само годините"),
    ("docs_ready_stages", "Етапи с готови документи", "stages", "Пристигане България\nРаботещ",
     "Работник в някой от тези етапи (етапът на случая „Стаф Мениджмънт“, иначе статусът му) е с готови документи и "
     "може да е „Свободен“. Другите са „Подготовка документи“"),
    ("inactive_stages", "Етапи, при които работникът е неактивен", "stages", "Нов\nОтказ",
     "Работник в някой от тези етапи не се вижда в портала и не може да се резервира"),
    ("employer_of_record_id", "Работодател по трудов договор (плаща осигуровките)", "employer", "",
     "Фирмата, която има трудовия договор с работника и затова плаща осигуровките му при всяко назначение "
     "(осигурителят, КСО чл. 5). Празно = работодателят на работника в „База Работници“ – основният работодател в "
     "случая му. Може да се смени при потвърждаване"),
    ("hours_confirm_days", "Срок за потвърждение на часовете (дни след месеца)", "int", "5",
     "До кой ден след края на месеца работодателят потвърждава часовете в портала (5 = до 5-о число). Порталът "
     "показва датата"),
    ("unconfirmed_hours_accepted", "Непотвърдени часове се приемат след срока", "choice:off/on", "off",
     "„да“: ако работодателят не потвърди и не посочи несъответствие до срока, часовете се смятат за приети и "
     "порталът го казва. „не“: фактура се прави само от потвърдени часове (заданието)"),
    ("default_pay_rate", "Ставка на работника по подразбиране (евро/ч)", "money", "",
     "Попълва се сама при потвърждаване на резервация; може да се смени за всяко назначение"),
    ("employee_contribution_pct", "Осигуровки за сметка на работника (%)", "percent", "13.78",
     "Процент от осигурителния доход, който се удържа от заплатата. По подразбиране законовите вноски към "
     "4.12.2026: пенсии 6,58 + универсален пенсионен фонд 2,2 + общо заболяване и майчинство 1,4 + безработица 0,4 + "
     "здравни 3,2 = 13,78 (КСО чл. 6 и чл. 157, ЗЗО чл. 40). Може да се смени. Празно = ведомостта не се смята"),
    ("employer_contribution_pct", "Осигуровки за сметка на работодателя (%)", "percent", "19.02",
     "Процент от осигурителния доход, който плаща фирмата. Влиза в разхода и в маржа. По подразбиране към "
     "4.12.2026: пенсии 8,22 + универсален пенсионен фонд 2,8 + общо заболяване и майчинство 2,1 + безработица 0,6 + "
     "трудова злополука 0,5 + здравни 4,8 = 19,02. Трудовата злополука 0,5 е за дейност 78 „Наемане и предоставяне "
     "на работна сила“; при друга основна дейност на фирмата е различна"),
    ("income_tax_pct", "Данък върху доходите (%)", "percent", "10",
     "Процент от брутото минус осигуровките на работника. По подразбиране 10 (ЗДДФЛ)"),
    ("min_insurable_income", "Минимален осигурителен доход (евро/месец)", "money", "",
     "Осигуровките се смятат поне върху тази сума за целия месец, ако в месеца има работа. Празно = без минимум. "
     "Законът дава минимум по група професии (за дейност 78 от 1.08.2026: от 620,20 до 936,00 евро) и го прилага "
     "за отработените дни; едно число за цял месец би надвзело от работник с непълен месец, затова по "
     "подразбиране е празно"),
    ("max_insurable_income", "Максимален осигурителен доход (евро/месец)", "money", "2300",
     "Осигуровките се смятат най-много върху тази сума. По подразбиране 2 300 евро (от 1.08.2026, Закон за "
     "бюджета на ДОО за 2026 г.). Празно = без максимум"),
    ("vat_pct", "ДДС (%)", "percent", "20",
     "Ставката на ДДС във фактурите към работодателите. По подразбиране 20 (ЗДДС чл. 66)"),
    ("own_invoice_numbering", "Номера на фактурите от програмата", "choice:off/on", "off",
     "„не“: номерът и датата на данъчната фактура се въвеждат от счетоводната програма. „да“: програмата дава "
     "сама следващия номер"),
    ("invoice_next_number", "Следващ номер на фактура", "int", "1",
     "Само ако номерата са от програмата: номерът на следващата фактура (10 цифри с водещи нули)"),
    ("code_minutes", "Код за потвърждение – валиден (минути)", "int", "10",
     "Колко минути важи кодът, изпратен на работодателя при първо отваряне на линка (от 5 до 60)"),
    ("code_attempts", "Код за потвърждение – опити", "int", "5", "Колко грешни опита се допускат за един код (от 3 до 10)"),
    ("codes_per_hour", "Кодове на час за един линк", "int", "5",
     "Колко кода може да се поискат за един линк за един час. Пази от налучкване (от 1 до 20)"),
    ("device_days", "Помни потвърденото устройство (дни)", "int", "30",
     "След толкова дни работодателят пак потвърждава имейла си с код на това устройство (от 1 до 180)"),
    ("portal_name", "Име в портала", "text", "",
     "Името на фирмата горе в портала и в писмата до работодателите. Празно = името на програмата"),
    ("preview_days", "Линк за преглед – валиден (дни)", "int", "14",
     "Линкът за преглед (за фирма с договор в „Чернова“) важи толкова дни от деня, в който е направен. Срокът се "
     "сменя на страницата на линка (от 1 до 90)"),
    ("preview_max_days", "Линк за преглед – най-много (дни)", "int", "30",
     "Краят на линка за преглед може да е най-много толкова дни след днешния ден (от 1 до 90)"),
    ("preview_card", "Карта на работника в линка за преглед", "choice:short/full", "short",
     "„кратка“: името и първата буква на фамилията, възраст, без снимка, автобиография, видео, опит преди България и "
     "коментари. „пълна“: като за клиент. И в двата случая предишните работодатели са само обобщено и резервация няма"),
    ("portal_contact", "Контакт в линка за преглед", "text", "",
     "Телефон или имейл, който фирмата с линк за преглед вижда, за да се свърже с вас. Празно = не се показва"),
    ("intake_notify_email", "Имейл за анкети от кандидати", "text", "office@staffconsulting-bg.com",
     "Имейл адрес, на който се изпращат всички попълнени анкети от работници и автоматично генерираните автобиографии"),
]
SETTING_KEYS = {s[0] for s in SETTINGS}
DEFAULTS = {s[0]: s[3] for s in SETTINGS}
DEFAULTS["hour_types"] = json.dumps(DEFAULT_HOUR_TYPES, ensure_ascii=False)

# entity -> label for История на промените (merged into auth.ENTITY_LABELS)
ENTITY_LABELS = {
    "a3_client": "Клиент (преотдаване)", "a3_contract": "Договор за преотдаване", "a3_link": "Линк за работодател",
    "a3_reservation": "Резервация", "a3_assignment": "Назначение", "a3_worker": "Профил в портала",
    "a3_setting": "Настройка на преотдаването", "a3_portal": "Вход в портала",
    "a3_hours": "Отработени часове", "a3_hours_period": "Потвърждение на часове", "a3_rating": "Оценка",
    "a3_extension": "Удължаване", "a3_deduction": "Удръжка", "a3_cost": "Разход на фирмата",
    "a3_invoice": "Фактура", "a3_payment": "Плащане по фактура", "a3_worker_intake": "Анкета на кандидат",
}

CONTRACT_STATUSES = (("draft", "Чернова"), ("signed", "Подписан"), ("terminated", "Прекратен"))
RESERVATION_STATUSES = {"pending": "Чака потвърждение", "confirmed": "Потвърдена", "refused": "Отказана",
                        "cancelled": "Отменена", "expired": "Изтекла"}


def enabled() -> bool:
    """Leasing is on in the Staff Management instance (D1), or when DOCAUTOMATE_LEASING says so."""
    v = os.environ.get("DOCAUTOMATE_LEASING", "").strip().lower()
    if v in ("0", "no", "off", "false"):
        return False
    if v in ("1", "yes", "on", "true"):
        return True
    from . import portal
    return portal.instance_key() == "stafconsult"


def init(conn) -> None:
    conn.executescript(SCHEMA)
    # columns added after the table first shipped (CREATE TABLE IF NOT EXISTS leaves an existing table as it was)
    if "closed_at" not in {r[1] for r in conn.execute("PRAGMA table_info(a3_link_preview)")}:
        conn.execute("ALTER TABLE a3_link_preview ADD COLUMN closed_at TEXT")
    w_cols = {r[1] for r in conn.execute("PRAGMA table_info(a3_worker)")}
    for col, ddl in (
        ("video_file", "TEXT NOT NULL DEFAULT ''"),
        ("video_subtitles_file", "TEXT NOT NULL DEFAULT ''"),
        ("invitation_file", "TEXT NOT NULL DEFAULT ''"),
        ("media_consent_at", "TEXT NOT NULL DEFAULT ''"),
        ("media_consent_revoked_at", "TEXT NOT NULL DEFAULT ''"),
        ("intake_id", "INTEGER"),
    ):
        if col not in w_cols:
            conn.execute(f"ALTER TABLE a3_worker ADD COLUMN {col} {ddl}")
    f_sql = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='a3_worker_intake_file'").fetchone()
    if f_sql and "licence_front" not in (f_sql[0] or ""):
        conn.executescript(
            """
            CREATE TABLE a3_worker_intake_file_new (
                id INTEGER PRIMARY KEY,
                intake_id INTEGER NOT NULL REFERENCES a3_worker_intake(id) ON DELETE CASCADE,
                kind TEXT NOT NULL CHECK (kind IN ('photo', 'licence', 'licence_front', 'licence_back', 'certificate', 'recommendation')),
                stored_name TEXT NOT NULL,
                original_name TEXT NOT NULL DEFAULT '',
                mime TEXT NOT NULL DEFAULT '',
                size INTEGER NOT NULL DEFAULT 0,
                sha256 TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
            );
            INSERT INTO a3_worker_intake_file_new SELECT * FROM a3_worker_intake_file;
            DROP TABLE a3_worker_intake_file;
            ALTER TABLE a3_worker_intake_file_new RENAME TO a3_worker_intake_file;
            CREATE INDEX IF NOT EXISTS ix_a3_intake_file_intake ON a3_worker_intake_file(intake_id, kind);
            """
        )
    stop_left_open_links(conn)


BACKFILL_WHO = "Система (обновяване)"


def stop_left_open_links(conn) -> None:
    """One-time cleanup at start-up for rows older versions left open (battery M-2), the same rules the contract
    page now applies on every save: a terminated contract has no active link and no portal session (S2-03), and a
    preview link of a contract that is no longer a draft is closed for good, stopped, without sessions (S2-06).
    Idempotent: it touches only rows still open, so once they are closed it finds nothing and writes nothing."""
    label = dict(CONTRACT_STATUSES)
    rows = conn.execute(
        "SELECT l.id, l.active, l.token_tail, e.name AS employer, c.status, (p.link_id IS NOT NULL) AS is_preview,"
        " p.closed_at FROM a3_link l JOIN a3_contract c ON c.id=l.contract_id JOIN employer e ON e.id=l.employer_id"
        " LEFT JOIN a3_link_preview p ON p.link_id=l.id"
        " WHERE (c.status='terminated' AND (l.active=1 OR EXISTS (SELECT 1 FROM a3_portal_session s"
        "        WHERE s.link_id=l.id)))"
        "    OR (p.link_id IS NOT NULL AND c.status!='draft' AND (p.closed_at IS NULL OR l.active=1))").fetchall()
    for r in rows:
        if r["is_preview"] and r["status"] != "draft":
            conn.execute("UPDATE a3_link_preview SET closed_at=coalesce(closed_at, datetime('now','localtime'))"
                         " WHERE link_id=?", (r["id"],))
        conn.execute("UPDATE a3_link SET active=0, updated_at=datetime('now','localtime') WHERE id=? AND active=1",
                     (r["id"],))
        conn.execute("DELETE FROM a3_portal_session WHERE link_id=?", (r["id"],))
        why = ("договорът е прекратен" if r["status"] == "terminated"
               else f"договорът вече е „{label[r['status']]}“ (линк за преглед)")
        journal(conn, "update", "a3_link", r["id"], f"линк …{r['token_tail']} — {r['employer']}", "active",
                "активен" if r["active"] else "спрян", f"спрян при обновяване: {why}", who=BACKFILL_WHO)


# ---------------------------------------------------------------- settings

def setting(conn, key: str) -> str:
    row = conn.execute("SELECT value FROM a3_setting WHERE key=?", (key,)).fetchone()
    return row[0] if row is not None else DEFAULTS.get(key, "")


def settings(conn) -> dict:
    out = dict(DEFAULTS)
    out.update({r[0]: r[1] for r in conn.execute("SELECT key, value FROM a3_setting")})
    return out


def position_key(name) -> str:
    """A position as contract rates are matched (review #12): spaces trimmed and collapsed, any case – Cyrillic
    included (SQLite's lower() folds only ASCII, so the match is made here)."""
    return " ".join((name or "").split()).casefold()


def contract_rates(conn, contract_id) -> dict:
    """{(position_key, hour type): rate} of a contract; the empty hour type is „regular“; the first row wins."""
    out: dict = {}
    if contract_id:
        for r in conn.execute("SELECT position, hour_type, rate FROM a3_contract_rate WHERE contract_id=? ORDER BY id",
                              (contract_id,)):
            out.setdefault((position_key(r["position"]), r["hour_type"] or "regular"), r["rate"])
    return out


# review #9: the portal's security settings stay inside these (lowest, highest): 0 attempts would lock every
# employer out, 1000 would remove the guess limit
SETTING_BOUNDS = {"code_minutes": (5, 60), "code_attempts": (3, 10), "codes_per_hour": (1, 20), "device_days": (1, 180),
                  "preview_days": (1, 90), "preview_max_days": (1, 90),
                  # battery S4-04: a hold of 10^8 working days overflowed the date (HTTP 500 on every reservation)
                  "hold_working_days": (0, 30), "notice_days": (0, 365)}


def parse_int(raw, digits: int = 9) -> int | None:
    """A whole number typed in a form: ASCII digits only, at most `digits` of them; anything else None.
    (str.isdigit() also accepts '²' or Arabic-Indic digits, which int() then refuses or SQLite cannot hold.)"""
    s = str(raw if raw is not None else "").strip()
    return int(s) if re.fullmatch(r"[0-9]{1,%d}" % digits, s) else None


def int_setting(conn, key: str) -> int:
    try:
        value = int(setting(conn, key))
    except ValueError:
        value = int(DEFAULTS[key])
    if key in SETTING_BOUNDS:                  # a value saved before the bounds is read inside them
        lo, hi = SETTING_BOUNDS[key]
        value = max(lo, min(hi, value))
    return value


def preview_last_day(conn, today: date) -> date:
    """The latest end date a preview link may have today (docs/leasing.md §10)."""
    return today + timedelta(days=int_setting(conn, "preview_max_days"))


def preview_until(conn, today: date) -> date:
    """A new preview link's end date: the setting's days, never past the maximum."""
    return min(today + timedelta(days=int_setting(conn, "preview_days")), preview_last_day(conn, today))


def set_setting(conn, key: str, value: str, who: str = "") -> None:
    old = setting(conn, key)
    if old == value:
        return
    conn.execute("INSERT INTO a3_setting (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, value))
    journal(conn, "update", "a3_setting", None, key, key, old, value, who=who or None)


def hour_types(conn) -> list[dict]:
    try:
        rows = json.loads(setting(conn, "hour_types") or "[]")
    except ValueError:
        rows = []
    return [r for r in rows if r.get("key")] or DEFAULT_HOUR_TYPES


def lines(value: str) -> list[str]:
    return [x.strip() for x in (value or "").splitlines() if x.strip()]


def holidays(conn) -> set[date]:
    out = set()
    for x in lines(setting(conn, "holidays")):
        try:
            out.add(date.fromisoformat(x))
        except ValueError:
            continue
    return out


def portal_name(conn) -> str:
    name = setting(conn, "portal_name").strip()
    return name or "Staff Management"


# ---------------------------------------------------------------- money

def money(value) -> Decimal | None:
    """Text from a form or the database -> Decimal (comma or point), None when empty. Never float."""
    if value is None:
        return None
    if isinstance(value, float):
        raise TypeError("money: float is not allowed")
    s = str(value).strip().replace(" ", "").replace(",", ".")
    if not s:
        return None
    try:
        d = Decimal(s)
    except InvalidOperation as exc:
        raise ValueError(f"невалидна сума: {value!r}") from exc
    if not d.is_finite():
        raise ValueError(f"невалидна сума: {value!r}")
    return d


MONEY_MAX = Decimal("1000000")                 # one amount or rate typed in a form; far above any real one
_PLAIN_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")


def parse_money(value, *, places: int | None = None, maximum: Decimal = MONEY_MAX) -> Decimal | None:
    """An amount or rate typed in a form (battery S3-03, S3-06): plain decimal only (comma or point, ASCII digits,
    no exponent such as '1E+1'), at most `maximum` in size and, when `places` is given, at most that many decimals.
    None when empty; ValueError with the reason otherwise. `money` stays the reader of stored values."""
    if value is None:
        return None
    if isinstance(value, float):
        raise TypeError("money: float is not allowed")
    s = str(value).strip().replace(" ", "").replace(",", ".")
    if not s:
        return None
    if not _PLAIN_NUMBER.fullmatch(s):
        raise ValueError(f"невалидна сума: {value!r}")
    d = Decimal(s)
    if abs(d) > maximum:
        raise ValueError(f"сумата е над {fmt_eur(maximum)}")
    if places is not None and d != d.quantize(Decimal(1).scaleb(-places)):
        raise ValueError(f"най-много {places} знака след десетичната запетая")
    return d


def fmt_eur(value) -> str:
    """Decimal -> „1 234,50“ (Bulgarian grouping and decimal comma)."""
    if value in (None, ""):
        return ""
    d = value if isinstance(value, Decimal) else money(value)
    if d is None:
        return ""
    try:
        q = d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)   # review #8: as every stored amount is rounded
    except InvalidOperation:                   # battery S3-03: too many digits to show in cents – shown as stored
        return str(d)
    sign = "-" if q < 0 else ""
    whole, frac = f"{abs(q):.2f}".split(".")
    groups = []
    while whole:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    return f"{sign}{' '.join(groups)},{frac}"


# ---------------------------------------------------------------- journal (the existing История на промените)

def journal(conn, action, entity, entity_id, label="", field="", old="", new="", who=None) -> None:
    """One line in audit_log. `who` names a portal visitor („Работодател: …“); otherwise the signed-in user."""
    from flask import has_request_context

    from . import auth
    user = auth.current_user() if has_request_context() and who is None else None
    username = who if who is not None else (auth.username() if has_request_context() else "")
    conn.execute(
        "INSERT INTO audit_log (user_id, username, action, entity, entity_id, label, field, old_value, new_value)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (user["id"] if user else None, username, action, entity, entity_id, label, field,
         "" if old is None else str(old), "" if new is None else str(new)))
