# Leasing (преотдаване на работници) — design of lane L1

Staff Management leases workers to Bulgarian employers by the hour. This document is the design the code
follows: the decisions, the data model, how the statuses are derived, the URL map, the settings, the
security rules and the acceptance checklist (one line per sentence of the client's spec,
`sm-expansion/leasing-sources/spec-technical-assignment.txt`). Written before the code (2026-12-04) and
updated at the end of every stage.

## 1. Decisions (taken by the orchestrator; not reopened)

| # | Decision | Where it shows in the code |
|---|---|---|
| D1 | Built inside Docautomate, runs in the Staff Management instance (`DOCAUTOMATE_PORTAL_KEY=stafconsult`, data folder `data-stafconsult`). That instance **is** the "current system" of spec section 3: one database, no sync job, a new worker appears at once. Every read of worker personal data goes through `lease_source.py`; no other leasing module queries `candidate`, `country`, `attachment`, `a1_case_progress`, `a2_employment_history`, and the leasing code never writes them. | `lease_source.py`; test `test_only_lease_source_reads_the_worker_tables_and_no_leasing_module_writes_them` (`tests/test_lease_source.py`) scans the SQL of every `lease_*.py`. |
| D2 | Reuse before adding: `candidate` = worker, `employer` = employer, `a2_assignment` = assignment (employer of record + client firm = the leasing employer), `audit_log` (История на промените) = journal, `mailer.py` sends mail, gendered words like `grammar.py`. New tables are `a3_*`. | §3 |
| D3 | Roles: spec „Администратор“ = super user (everything, incl. margin and settings); spec „User“ = ordinary staff user (everything operational, no margin report, no settings); „Работодател“ = portal visitor with a link, never a staff login. Workers have no access. | `auth.super_required` on settings and margin; portal blueprint has its own session. |
| D4 | Worker statuses of spec 4.3 are **derived on read** (documents stage, reservations, assignments, one manual "inactive" flag). Nothing is stored, so nothing goes stale; an expired reservation frees the worker without a timer. | `lease_status.py` (pure). |
| D5 | Money is EUR, `Decimal`, never float. No pay or invoice arithmetic outside `lease_calc.py` (lane L2 contract; written on this branch by L1 because L2 is not running — operator note 2026-12-04). | Stage 3. |
| D6 | Every number the client may change is a setting edited by the super user (§6). Portal text prints the setting, never a literal number. | `lease_db.SETTINGS`, `/leasing/settings`. |
| D7 | Interface in Bulgarian, tone of the existing program; every page and field has its help entry. | `lease_help.py` registers into `help.PAGES`; `tests/test_lease_help.py`. |

Also decided by this lane (reversible, listed as open questions in the report):

- **Leasing is switched on per instance**: on when the instance key is `stafconsult`, or when
  `DOCAUTOMATE_LEASING=1`; off with `DOCAUTOMATE_LEASING=0`. The Staff Consulting instance shows nothing of it
  and its database gets no `a3_` tables.
- **Overlapping assignments** (spec 5.1 vs. the A2 operator decision): where leasing is on, a save that would
  make two assignments of one worker overlap is **refused** (both on the A2 assignment form and on leasing
  confirmation/extension). Existing overlapping rows still load and stay flagged. Where leasing is off
  (Staff Consulting), A2's "allow and flag" stays. No existing test had to change for this.
- **Expected arrival** („Очаквана дата на пристигане“): the existing field „Дата на пристигане“ is used —
  on the worker's newest Staff Management case (`a1_case_progress.arrival_date`), else on the worker
  (`candidate.arrival_date`). While the documents stage is before arrival, that date is the expected arrival.
- **Employer of record** on a leasing assignment: the setting „Работодател по трудов договор (плаща
  осигуровките)“; when empty, the worker's own employer in the base (`candidate.employer_id`). The admin can change
  it on the confirmation form. Turn 4, Q5 („този който плаща осигуровките“): no field of the base says who pays;
  the employer on the labour contract is the insurer who pays (КСО чл. 5, ал. 1; чл. 6, ал. 3), and on the PC copy
  `candidate.employer_id` is the main employer of the worker's case for 48 of 48 workers (one firm, role
  „Преходен работодател“). Behaviour kept, label and help say it (`bbbefbd`); whether that firm keeps paying while a
  worker is leased is asked in `docs/leasing-turn4-design.md`, C5.

Stage 2 decisions (this lane; reversible):

- **Hours** are stored per assignment, day and hour type, in quarter hours at most, 24 per day at most. A
  day is **locked** when the employer has confirmed the week or the month that holds it; the employer can no
  longer change it, staff can only with a reason, which is written into the journal with the change. A
  disputed period stays open; staff mark it resolved („Отвори отново“, reason required), and can unlock a
  confirmed period the same way.
- A week or a month is confirmed only after it has ended. The month deadline shown in the portal is the
  setting „hours_confirm_days“ after the month (default 5 → 05.12 for November, mockup 6).
- **Unconfirmed hours** count as accepted only when the setting is on, after the deadline, and only if the
  month is not disputed (`lease_ops.month_accepted`, used by Stage 3).
- **Notices** (spec 5.1): an assignment that ends inside „notice_days“ (30) without a pending extension; a
  worker on a live assignment whose „Срок на пребиваване“ (`residence_until`) ends inside the window. The base
  keeps no separate expiry date for the visa D or the work permit (only their issue dates), so the residence
  date is the one watched — open question. Notices are on /leasing and in the menu badge; when a mailbox is
  set up a daily job mails each one once (`a3_notice_sent`).
- **Ratings**: one per finished (or terminated) leasing assignment, 1–5 + optional comment; the employer is
  invited in the portal („Приключили – оценете работника“) and, with a mailbox, by one mail sent by the daily
  job for assignments that ended inside the notice window (an old backlog is never mailed). Staff hide a
  comment; the stars stay. The profile shows the hours worked on the rated assignment.
- **Extension**: the employer asks („Удължи“, new end date), staff approve (the end date changes; refused if it
  would overlap) or refuse with a reason. Staff can also extend directly.
- **Excel**: the template (per employer and month) has one row per assignment and day inside it; the import
  checks the whole file and writes nothing when any row is wrong (another employer's assignment, a date
  outside the month, a bad number, over 24 h a day, a locked day without a reason). `openpyxl` was added to
  read it (the only new dependency; `xlsxwriter` only writes).

The worker's card in the portal (operator, 2026-12-05: „the card has to be real interactive module, video, data,
cv, history“ — on the portal, not the office):

- **The video plays inside the card.** A YouTube address plays in YouTube's privacy player
  (`www.youtube-nocookie.com/embed/<id>`; the frame sends only the portal's origin as referrer, which YouTube asks
  embedding pages for — not measured here); a link to a video file (`.mp4 .m4v .webm .ogv .ogg`) plays in the browser's player; anything else stays a
  button to a new tab. Only an https address with a plain host name and no user name or password is used at all
  (`lease_portal.video_link`, `video_embed`).
- **The portal's security policy opens per page, for one source.** The card's page adds `frame-src 'self'
  https://www.youtube-nocookie.com` or `media-src 'self' <the file's server>`; every other portal response keeps
  `lease_portal.CSP` unchanged.
- **The CV opens inside the card**: `/naem/rabotnik/<id>/cv/view` sends the same file inline, framable only by
  the portal's own pages (`X-Frame-Options: SAMEORIGIN`, `frame-ancestors 'self'`); the download `/cv` is unchanged.
  Both answer only for a worker the employer's link shows.
- **The photo opens large** (CSS `:target`, no script) and **work before Bulgaria is newest first**
  (`lease_source.cv`). Test: `tests/test_lease_card.py`.

The operator's five fixes of 2026-12-05 (designs approved as proposed, „Yes, build 1–5“):

- **Radio buttons** (link visibility, the portal's stars) are sized like checkboxes in `lease.css`: the shared
  `style.css` sizes every input like a text field and resets only checkboxes (headless Chrome at 1400 px: before
  186×38 and 33×38, after 16×16; `demo-data/radio-*.txt`). The same gap in `style.css` for a future radio elsewhere
  is the main program's file, left to its owner. Test: `tests/test_lease_ui.py`.
- **Invoice and hours PDFs open in a new tab** in the office and in the portal (`target="_blank" rel="noopener"`;
  the files were already sent inline). Test: `tests/test_lease_ui.py`.
- **The signed contract as a file.** Table `a3_contract_file` (one row per upload; the files are
  `DATA_DIR/lease/contract-<id>-<random>.pdf`, PDF checked by its header). „Отвори договора“ opens the newest in a
  new tab; older files stay listed under „По-стари версии“. Every upload is a line in the contract's change history
  („файл на договора“). Office only: the route is behind the staff login, a file answers only under its own
  contract's address, the portal links none. Test: `tests/test_lease_contract_file.py`.
- **Changing a deduction or a company cost** (`/leasing/deductions/<deduction|cost>/<id>`). A monthly deduction with
  passed months changes from a chosen month (this month or later): the old row ends the month before, a new row
  starts, so a passed month's payroll keeps its amount; changing only „До месец“ keeps one row and cannot end inside
  passed months. A monthly deduction that has not started, a one-off deduction and a cost change in place.
  „Изтрий“ only while none of the row's months has passed. Every change is journaled. „A month has passed“ means
  it is before the current calendar month; payroll months are not frozen in the program, so this is the guard.
  Test: `tests/test_lease_deduction_edit.py`.
- **Paying the pro forma first.** A payment can be recorded on an approved pro forma (`lease_pay.add_payment`);
  when it is paid in full (and has at least one payment) its page shows „Издай фактура“ at the top — the number
  from the accounting program or the program's own numbering — and the payments stay with the row when it is
  issued. The portal shows the pro forma „Платена дд.мм“, then the invoice; the portal's „За плащане“ and the
  unpaid report still count issued invoices only. The leasing home page lists paid pro formas („проформата е
  платена на … – издайте фактурата“) until the invoice is issued, and counts them in the menu badge. The old order
  (issue, then payments) is unchanged. Whether the law sets a deadline for the invoice after an advance payment is
  for the accountant — not checked, not shown. Test: `tests/test_lease_proforma_pay.py`.

A refused pro forma says why (operator, 2026-12-05): with no billable line `make_proforma` answers „<работодател>
няма работник по преотдаване през <месец>“ or „… има работници … (имена), но за месеца няма въведени часове“ (with a
link to the hours), then „Месеци с часове без фактура: …“ (`lease_pay.no_hours_reason`, `months_to_invoice`). The
invoices page keeps the chosen employer and month and lists „Чакат проформа“: finished months with hours and no pro
forma or invoice (a cancelled one does not count), each checked with the assignments and hours a pro forma reads.
Test: `tests/test_lease_invoice_months.py`.

Stage 3 decisions (this lane; reversible):

- **All money arithmetic is in `lease_calc`** (the L2 contract, built by this lane per the operator note): Decimal
  only, each line rounded once (half up), totals are sums of rounded lines. `lease_pay` only gathers the inputs
  and stores the results.
- **Statutory values are defaults, never fixed** (turn 4, Q8). Contributions (employee, employer), income tax,
  the maximum insurable income and VAT are settings typed as percents or euros; the hour types' pay and billing
  coefficients too. Their defaults are the values in force on 2026-12-04, fetched from official sources
  (`docs/lease-calc.md` § 4, each with act, article, source and dates); the minimum insurable income and the night
  coefficient stay empty (§ 4.3). While a rate the month needs is empty the payroll is not computed, the export
  refuses and a pro forma without VAT is refused.
- **Payroll**: one payslip per worker and month over all his leasing assignments in the month, each part at that
  assignment's pay rate × the hour type's coefficient. A worker with hours on an assignment without a pay rate is
  flagged and not computed (no default is guessed).
- **Deductions** (accommodation, transport, advance, other): monthly from a month, until a month or until
  stopped, or once. They never make the net negative; what does not fit is shown as „Неудържано“ and is **not**
  carried to the next month (open question). **Costs carried by Staff Management** per worker and month
  (accommodation, transport, other) are kept apart; a deduction of the same kind recovers that cost in the
  margin, at most up to it.
- **Invoice** per employer and month. The pro forma is made from the hours entered so far and can be made again
  while it is a pro forma. Approval needs the month accepted (`lease_ops.month_accepted`) **and** the hours and
  rates unchanged since the pro forma; the lines are then frozen. Billing rate: the assignment's, else the
  contract's for the position; another hour type at the contract's rate for that type, else the regular rate ×
  the type's billing coefficient (marked * on the pages and the PDF).
- **The tax invoice** is issued in the accounting program; its number and dates are typed in (default). With the
  setting „Номера на фактурите от програмата“ the program gives the next number itself (10 digits). The due date
  defaults to the issue date plus the contract's payment term. One number is used once.
- **Payments** are recorded per invoice (part payments allowed); unpaid / partly paid / paid / overdue are derived.
- **PDFs** (reportlab, a system font with Cyrillic): the pro forma or invoice data and the hours annex. They are
  not the legal tax invoice and carry no logo (mockup 7 says they should — open question).
- **Reports** are for the super user only: margin by month, worker and employer (a worker's month cost is shared
  between employers by the gross earned at each, largest remainder), workers freeing in 30/60 days, unpaid and
  overdue invoices. Revenue counts every invoice that is not cancelled, pro formas included, so a month shows
  before it is invoiced (open question).

## 2. Spec objects → tables

| Spec object (section 6) | Table(s) | Notes |
|---|---|---|
| Работник | `candidate` (read only, via `lease_source`) + `a3_worker` | `a3_worker`: profession, experience, languages, video link, photo, CV file, manual „Неактивен“ flag + reason, „не се показва в портала“. Name, birth date, gender, citizenship, documents stage, arrival, residence-until come from the base. Nepal experience = `a2_employment_history` (read only). |
| Работодател | `employer` + `a3_client` | `a3_client` (1:1, additive): ДДС номер, contact person, contact e-mail and phone for the portal, generalised public label („Хотел, Слънчев бряг“). Firm, ЕИК, address stay in `employer`. |
| Договор | `a3_contract`, `a3_contract_rate` | number, signed date, status Чернова/Подписан/Прекратен, payment term (days); billing rates per position and hour type (empty hour type = regular). |
| Линк за достъп | `a3_link`, `a3_link_worker`, `a3_link_profession` | token stored only as SHA-256; created, valid until, active; visibility: all / by profession / hand-picked. Belongs to a contract; works only while the contract is „Подписан“. |
| — (portal security) | `a3_portal_session`, `a3_portal_code` | session cookie stored as SHA-256; one-time e-mail codes. |
| Резервация | `a3_reservation` | worker, employer, link, contract, start date, duration (weeks/months), working hours from–to, note, hold until, preliminary yes/no, stored status pending/confirmed/refused/cancelled (+ „Изтекла“ derived). |
| Назначение | `a2_assignment` + `a3_assignment` | `a2_assignment`: worker, employer of record, client firm, position, from, to. `a3_assignment` (1:1): site/address, working hours, pay rate, billing rate, reservation, contract, „Прекратено“ mark. Planned/Active/Finished are derived from the dates. |
| Отработени часове | `a3_hours`, `a3_hours_period` | per assignment × day × hour type; source admin/import/employer. `a3_hours_period`: the employer's weekly and monthly confirmation, „Има несъответствие“ note, lock. |
| Оценка | `a3_rating` | one per assignment, 1–5, comment, hidden yes/no. |
| (extra) удължаване | `a3_extension` | the employer's „Удължи“ request; the admin approves. |
| (extra) ведомост | computed from hours (Stage 3) | `lease_pay.payroll`, not stored; export to Excel/CSV. |
| (extra) удръжки | `a3_deduction` | accommodation, transport, advance, other; monthly (from–to or until stopped) or once. |
| (extra) разходи на фирмата | `a3_cost` | accommodation, transport, other carried by Staff Management per worker and month (margin). |
| (extra) фактура | `a3_invoice`, `a3_invoice_line`, `a3_payment` | pro forma → approved → recorded tax invoice (number/date/due from the accounting program) → payments. |
| (extra) настройки | `a3_setting` | key/value, §6. |
| (extra) журнал | `audit_log` | new entity types `a3_*` in `auth.ENTITY_LABELS`; employer actions are logged with user „Работодател: <firm>“. |

## 3. Worker status (derived, spec 4.3)

Evaluated in this order for a worker on a given day (`lease_status.derive`):

| # | Condition | Status shown | Portal | Reservable |
|---|---|---|---|---|
| 1 | manual „Неактивен“ flag, or the base stage is in the setting „Етапи = неактивен“ (default Отказ, Уволнен, Избягал), or the residence/permit date („Срок на пребиваване“) is before the day | Неактивен | hidden | no |
| 2 | an assignment (any, leasing or not, not terminated) covers the day | На работа до *край* | yes, with free-from = end + 1 | yes, from free-from (no end → not reservable) |
| 3 | a future assignment exists (planned) | На работа от *начало* до *край* | yes | yes, from free-from |
| 4 | a pending reservation whose hold has not passed | Резервиран/а до *hold until* | yes, never who reserved | no |
| 5 | the documents stage is not in the setting „Етапи = готови документи“ (default Пристигане България, Работещ) | Подготовка документи · пристига ~*дата* | yes | yes, as a preliminary reservation |
| 6 | otherwise | Свободен / Свободна | yes | yes |

Reservation status: stored `pending`, `confirmed`, `refused`, `cancelled`; a `pending` row whose hold day
has passed is shown as „Изтекла“ (derived). When a new reservation is written for the same worker, older
expired rows are first marked `expired` in the same transaction; a partial unique index allows only one
`pending` row per worker, so two employers pressing „Резервирай“ at the same moment cannot both win.

Assignment status: `terminated` mark → Прекратено; else today < start → Планирано; start ≤ today ≤ end →
Активно; today > end → Приключило.

Working days = Monday to Friday minus the holidays the super user lists (shipped empty). The hold of a
reservation made on day *d* lasts until the end of the *N*-th working day after *d* (N = setting).

## 4. URL map

Portal (employer; prefix `/naem`, the only prefix the main instance passes to the Staff Management instance
without the chooser cookie):

| URL | Page |
|---|---|
| `GET /naem/l/<token>` | link entry: checks the token, opens a portal session, sends to the code page (a preview link, §10, then reaches only `/naem/`, `/naem/rabotnik/<id>`, the code pages and `/naem/izhod`; every other portal address answers 403) |
| `GET/POST /naem/kod` | e-mail confirmation with a one-time code |
| `GET /naem/` | Работници (catalogue): variant A cards / variant B table, filters, counters |
| `GET /naem/rabotnik/<id>` | worker profile + reservation form |
| `POST /naem/rezervacia` | reserve one or several workers |
| `GET /naem/rezervacii` | Моите резервации (Активни / Потвърдени / Изтекли и отказани) |
| `POST /naem/rezervacii/<id>/otkaz` | employer cancels a pending reservation |
| `GET /naem/pri-nas` | Работници при нас (Stage 2) |
| `POST /naem/naznachenie/<id>/udalzhi`, `/otsenka` | extension request, rating (Stage 2) |
| `GET/POST /naem/chasove` | Отработени часове: view, enter, confirm, dispute (Stage 2) |
| `GET /naem/fakturi`, `/naem/fakturi/<id>.pdf`, `/naem/fakturi/<id>/chasove.pdf` | Фактури (Stage 3) |
| `POST /naem/izhod` | leave the portal on this device |
| `GET /naem/static/<file>` | the portal's styles and help script |

Staff (prefix `/leasing`, behind the normal login of the Staff Management instance):

| URL | Page |
|---|---|
| `/leasing` | Преотдаване: notices (pending reservations, extension requests, disputes, endings and expiries in the notice window, codes to pass on by hand) |
| `/leasing/clients`, `/leasing/clients/<employer_id>` | clients: leasing data, contracts, links |
| `/leasing/contracts/new`, `/leasing/contracts/<id>` | contract with rates |
| `POST /leasing/contracts/<id>/link` (+ `kind=preview`) | a full link on a signed contract; a preview link on a draft (§10) |
| `/leasing/links/<id>` (+ `/new`, `/suspend`, `/renew`, `/resume`) | link: visibility, suspend, renew |
| `/leasing/workers`, `/leasing/workers/<cid>` | workers with derived status; leasing profile |
| `/leasing/reservations`, `/leasing/reservations/<id>` | reservations; confirm (→ assignment) or refuse; reserve on behalf |
| `/leasing/assignments` (+ `?view=calendar&by=worker|employer`), `/leasing/assignments/<id>` | Кой къде работи; terms, extension, termination (Stage 2) |
| `/leasing/hours` | hours per employer and month: entry, Excel template and import, unlock with reason (Stage 2) |
| `/leasing/ratings` | ratings, hide a comment (Stage 2) |
| `/leasing/payroll` (+ `/export.csv`, `/export.xlsx`), `/leasing/deductions` | payroll per month, deductions and costs (Stage 3) |
| `/leasing/invoices` (+ `/new`, `/<id>`, `/<id>/pdf.pdf`, `/<id>/annex.pdf`) | pro forma, approval, tax invoice data, payments (Stage 3) |
| `/leasing/reports` | margin, freeing in 30/60 days, unpaid invoices — super user (Stage 3) |
| `/leasing/settings` | settings (super user) |

## 5. Security and privacy (each line has a test)

- Link token: 32 random bytes (`secrets.token_urlsafe(32)`), only SHA-256 stored, shown once on creation;
  suspend and renew end every session of the link at once.
- A preview link (§10) works only while its contract is a draft and up to its end date (`link_usable`, one rule for
  both kinds); it reaches an allow-list of portal pages (the test walks the whole URL map); the short card leaves out
  the family name, birth date, photo, CV, video, work before Bulgaria, comments, hours and firm names; signing or
  terminating the contract stops it and ends its sessions (`tests/test_lease_preview.py`).
- First open on a device: the contact e-mail is confirmed with a 6-digit one-time code (life, attempts and
  codes per hour are settings). Without SMTP the code is shown to staff on the link page to pass on by
  hand; nothing depends on mail.
- The employer session is its own cookie `naem_sid` (HttpOnly, SameSite=Lax, Secure when opened through the
  tunnel); the portal never touches Flask's `session` (no `flash`), so the staff cookie is never set by it;
  staff pages never read `naem_sid`.
- Every portal query carries the link's employer and the link's visible workers; another employer's
  reservation, assignment, hours or invoice by id gives 404.
- What an employer sees of a worker is an allow-list (`lease_source.PORTAL_FIELDS`): Latin name, birth date
  or age, profession, status and free-from date, country, photo, experience, languages, month the documents
  are valid to, previous assignments through Staff Management with ratings, video link, CV. Never passport,
  address, phone, personal numbers, base attachments, pay rate, who else reserved.
- Portal forms carry a CSRF token bound to the portal session; state changes are POST only.
- Portal responses: `Cache-Control: no-store`, `Referrer-Policy: no-referrer` (the token is in the first
  URL), `X-Frame-Options: DENY`, a Content-Security-Policy without inline script.
- Routing: `portal.py` (main instance) passes `/naem` and `/naem/...` to the Staff Management instance
  whatever the chooser cookie says; only the `naem_sid` cookie goes there and only `naem_sid` may come back.

## 6. Settings (`/leasing/settings`, super user)

| Key | Default | Why this default |
|---|---|---|
| hold_working_days | 2 | spec 4.4 (mockups say 5 — Q2: answered, one point back to the operator, §9) |
| holidays | empty | never invent holidays |
| hour types (key, label, pay coefficient, billing coefficient) | Редовни (1), Извънредни (1,5 / 1,5), Нощни (empty), Празнични (2 / 2) | spec 5.2 + mockup 6; КТ чл. 262 and 264; night work is an amount per hour (НСОРЗ чл. 8); billing = pay is an assumption (`docs/lease-calc.md` § 4) |
| employee_contribution_pct, employer_contribution_pct, income_tax_pct (percent); max_insurable_income (euro) | 13,78; 19,02; 10; 2 300 | statutory on 2026-12-04 (`docs/lease-calc.md` § 4); 19,02 assumes activity 78 |
| min_insurable_income (euro) | empty | the law's minimum is per profession group and per day worked; one monthly number would over-charge a part month (`docs/lease-calc.md` § 4.3) |
| vat_pct | 20 | ЗДДС чл. 66 |
| (payment term) | — | not a setting: the contract carries it; due date = issue date + term |
| notice_days | 30 | spec 5.1 |
| hours_confirm_days (days after the month for the employer's confirmation) | 5 | mockup 6 (05.12 for November) |
| unconfirmed_hours_accepted | off | spec 5.4 says invoices come from confirmed hours |
| previous_employer_display | generalised | mockups; spec 4.5 says by name — Q3: confirmed as a setting (§9) |
| birth_display | date | spec 4.2 example; „age“ possible |
| docs_ready_stages | Пристигане България, Работещ | Q4: default kept (§9) |
| inactive_stages | Отказ, Уволнен, Избягал | the base system's leaving statuses |
| employer_of_record_id | empty = worker's base employer | Q5: answered (§9) |
| code_minutes / code_attempts / codes_per_hour / device_days | 10 / 5 / 5 / 30 | security parameters |
| own_invoice_numbering | off | the accounting program issues tax invoices |
| invoice_next_number | 1 | used only with own numbering (10 digits) |
| portal_name | the instance's program name | shown in the portal header |
| preview_days / preview_max_days | 14 / 30 | a preview link's length and its latest end date (§10, P3) |
| preview_card | short | what a prospect sees of a worker (§10, P1) |
| portal_contact | empty | the contact line on the preview pages (§10, P4) |

## 7. Acceptance checklist (one line per spec sentence)

The spec's own "acceptance" and "open questions" sections (it points to a section 8) are missing from the
document; this list replaces them. Stage = where it is built. Status is filled in as each stage ends.

| # | Spec | Requirement (short) | Stage | Status |
|---|---|---|---|---|
| A1 | 1 | Whole cycle: free workers shown to the client → worker's pay and client's invoice | 1–3 | done — catalogue → reservation → assignment → hours → payroll and invoice (`test_invoice_pro_forma_approval_on_accepted_unchanged_hours_then_number_dates_and_payments`) |
| A2 | 1 | Worker and employer are both charged by the hour | 2–3 | done — pay: hours × the assignment's pay rate × coefficient; invoice: hours × billing rate |
| A3 | 1 | Portal: after a signed contract the employer gets a link, browses profiles, reserves | 1 | done — `test_lease_portal.py` (link, code, catalogue, reserve) |
| A4 | 1 | Client profile: who and when reserved, invoices, other relevant information | 1–3 | done — client page: contracts, links, reservations and its invoices |
| A5 | 1 | Operations: who works where and until when; pay, invoice, hours, documents, revenue and costs | 2–3 | done — board, hours, payroll, invoices, reports (revenue and costs); documents stay in the worker's base profile |
| A6 | 1 | Worker data is not entered again; it comes from the current system | 1 | done — `lease_source.py` reads the base live; `test_a_new_worker_in_the_base_appears_in_leasing_at_once` |
| A7 | 1 | Portal and operations share the data: confirmed reservation → assignment; hours → pay and invoice | 1–3 | done — the same `a3_hours` rows give the payroll and the invoice |
| A8 | 2 | Workers have no access in the first version | 1 | done — no worker login exists |
| A9 | 2 | Администратор: sees everything; employers, contracts, links; approves reservations; hours; pay and invoices; reports and margin | 1–3 | done — staff pages for every object; reports and settings for the super user |
| A10 | 2 | Работодател: sees only the profiles allowed for its link and its own assignments, hours, invoices; filters, reserves, confirms hours, rates | 1–3 | done — portal pages scoped by employer (404 for another employer's reservation, assignment, hours, invoice, PDF) |
| A11 | 2 | User: as the administrator without reports/margin | 1–3 | done — an ordinary user gets 403 on settings and reports (`test_reports_are_for_the_super_user_only_and_show_margin_freeing_and_unpaid`) |
| A12 | 2 | Every action (reservation, status change, hours change, invoice) is journaled: who, when, what | 1–3 | done — reservations, assignments, extensions, hours (with reasons), ratings, deductions, costs, invoices (made, approved, issued), payments, settings; a leasing assignment with hours or invoice lines is never deleted (the A2 delete and the worker delete refuse it, the trigger `a3_keep_worked_assignment` refuses every other path), so its hours and their journal stay (review #1) |
| A13 | 3 | Current system = truth for personal data and documents; new = truth for assignments, hours, pay, invoices | 1 | done — personal data read from the base, never written (`test_lease_source.py`) |
| A14 | 3 | Pulled: three names (Latin and Cyrillic), birth date, citizenship | 1 | done in code — leasing reads `candidate.gender` and `candidate.citizenship_id`, the two fields the passport reader (`/mrz`) fills on the worker form (turn 4, B3, test across that boundary). The PC copy has them empty for 48 of 48 workers: the Staff Management batch import has no sex or citizenship column and no passport was read there. Filling them is a main-program change: design C6 |
| A15 | 3 | Pulled: documents status (visa D, work permit, ЕРПР) and validity dates | 1 | partly — documents stage and „валидни до“ (residence); visa D and permit dates not shown separately |
| A16 | 3 | Pulled: the worker's unique id linking the two systems | 1 | done — candidate id (and № ref) is the key; no second id |
| A17 | 3 | Expected arrival date comes from the old system | 1 | done — `arrival_date` of the newest Staff Management case, else of the worker |
| A18 | 3 | Sync at least hourly + „Синхронизирай сега“ | 1 | not needed (D1: one database, read live; no sync job) — open question Q1 |
| A19 | 3 | Sync by API, else Excel/CSV, else database link | 1 | not needed (D1) — open question Q1 |
| A20 | 3 | A new worker appears automatically as „Подготовка документи“ | 1 | done — a new worker is „Подготовка документи“ at once (`test_lease_source.py`) |
| A21 | 4.1 | Contract marked „Подписан“ → link with one button, sent by e-mail to the contact | 1 | done — one button on a signed contract; mail with the link (`test_with_mail_set_up_the_link_the_code_and_the_notice_go_by_mail`) |
| A22 | 4.1 | Link unique per employer; suspend or renew any time | 1 | done — a link per contract with one button; every click makes a new link, so a contract can have several active links, each with its own contact e-mail and visibility; suspend / resume / renew end that link's sessions at once, and so does a new contact e-mail (review #10, #17) |
| A23 | 4.1 | First open: one-time e-mail code against forwarded links | 1 | done — 6-digit code by mail (staff see it when no mail is set up), rate limited |
| A24 | 4.1 | Admin chooses which workers each link sees: all free / professions / hand-picked | 1 | done — all / by profession / hand-picked (`test_link_visibility_all_by_profession_and_hand_picked`) |
| A25 | 4.2 | A card per worker; filters by profession, status, free-from date | 1 | done — cards (A) and table (B) on one page; filters profession, status, free from, rating |
| A26 | 4.2 | Card fields: name, birth date (or age), profession, status, free from, previous employers in Bulgaria (only through SM), rating of each, video link, CV | 1 | done — all fields; the card's stars come from the same ratings as the profile (the card itself is not asserted by a test) |
| A27 | 4.2 | Full profile: photo, experience, languages, assignment history with ratings | 1 | done — photo, experience, languages, history, ratings with employer and hours (`test_rating_after_the_end_shows_in_the_profile_with_hours_and_staff_can_hide_the_comment`) |
| A28 | 4.3 | Five statuses with their visibility and reservability | 1 | done — `lease_status.derive`, `test_lease_status.py` |
| A29 | 4.3 | Statuses change by themselves: expired reservation → free; start of assignment → at work; end → free | 1–2 | done — derived on every read (hold expiry, assignment start and end); `test_board_lists_and_calendars_assignments_with_derived_status` |
| A30 | 4.4 | „Резервирай“: start date, weeks/months, note, working hours from–to | 1 | done — start date, weeks/months list, note, working hours |
| A31 | 4.4 | Worker becomes „Резервиран до дата“ at once; hold 2 working days by default, set by the admin | 1 | done — „Резервиран/а до“ at once; hold setting, default 2 working days |
| A32 | 4.4 | Admin is notified, confirms or refuses; confirmation → assignment | 1 | done — staff mail + badge; confirm (assignment) or refuse with reason |
| A33 | 4.4 | Unconfirmed by the end of the hold → expires, worker free again | 1 | done — expiry derived; row marked on the next write |
| A34 | 4.4 | Employer sees its reservations and their status | 1 | done — „Моите резервации“ tabs |
| A35 | 4.5 | After every assignment the employer is invited to rate 1–5 with an optional comment | 2 | done — portal „Приключили – оценете работника“ + one invitation mail by the daily job |
| A36 | 4.5 | Average and individual ratings in the profile with the rating employer's name | 2 | done — average and each rating in the profile, with the employer (generalised or by name, setting) |
| A37 | 4.5 | Admin can hide an unsuitable comment | 2 | done — `/leasing/ratings` hide/show with reason, journaled; stars stay |
| A38 | 5.1 | Assignment fields: worker, employer, site, position, start, end, pay rate, billing rate, status (Планирано, Активно, Приключило, Прекратено) | 2 | done — A2 row + a3 terms; status Планирано/Активно/Приключило/Прекратено derived from dates |
| A39 | 5.1 | No two overlapping assignments of one worker: the save is refused | 2 | done — refused on confirmation, extension and the A2 form where leasing is on |
| A40 | 5.1 | „Кой къде работи“: list and calendar, by worker and by employer | 2 | done — `/leasing/assignments` list + month calendar by worker or employer |
| A41 | 5.1 | Notice 30 days before an assignment ends and before a visa or permit expires | 2 | partly — assignment end and residence date („Срок на пребиваване“); no separate visa/permit expiry in the base |
| A42 | 5.1 | Extension with a new end date, without re-entry | 2 | done — staff „Удължи“ and the employer's request → approval |
| A43 | 5.2 | Hours per day: regular, overtime | 2 | done — per day, four configurable hour types (regular, overtime, night, holiday) |
| A44 | 5.2 | Entry by the admin, Excel import (template per employer), the employer in the portal | 2 | done — staff grid, Excel template + import (all or nothing), employer grid in the portal |
| A45 | 5.2 | Employer confirms weekly and monthly; confirmed is locked; only the admin changes it, with a reason in the journal | 2 | done — week and month confirmation, lock, staff change with reason in the journal; dispute note; a month whose invoice is approved or issued is locked for staff, the Excel import and the employer alike — corrections go through the accounting program (review #2) |
| A46 | 5.3 | Pay from hours and hourly rate | 3 | done — `lease_calc.payslip` from `lease_pay.payroll` (`test_payroll_waits_for_the_rates_then_computes_each_worker_and_exports`) |
| A47 | 5.3 | Contributions and tax from gross at the current rates, as settings | 3 | done — rates are settings (percent / euro); empty → not computed; defaults are the statutory values on 2026-12-04, with sources (turn 4, `docs/lease-calc.md` § 4) |
| A48 | 5.3 | Deductions per worker: accommodation, transport, advances, other; monthly or once | 3 | done — /leasing/deductions; net never negative, the rest shown as „Неудържано“ |
| A49 | 5.3 | Monthly payroll per worker (hours by type, gross, contributions, tax, deductions, net) + Excel/CSV export | 3 | done — /leasing/payroll with Excel and CSV export |
| A50 | 5.4 | Invoice = confirmed hours × billing rate, per hour type where rates differ | 3 | done — lines per worker × hour type; agreed rate per type, else regular × billing coefficient (marked *); a type with neither an agreed rate nor a billing coefficient stops the pro forma, naming the worker and the type (review #3); positions are matched trimmed and in any case (review #12) |
| A51 | 5.4 | Rates per employer and position | 1 | done — contract rates per position (and hour type, used in Stage 3) |
| A52 | 5.4 | Monthly period; pro forma → admin approval → invoice with VAT | 3 | done — pro forma → approval only on accepted, unchanged hours → tax invoice data with VAT → payments |
| A53 | 5.4 | Annex with hours per worker | 3 | done — „Приложение“ PDF (staff and portal), hours per worker and day by type; from approval on it is built from the hours frozen with the invoice (`a3_invoice_hours`), so it matches the invoice; a line that lost its assignment is listed with its total (review #1, #2) |
| A54 | 5.4 | Tax invoice may stay in the accounting program; the system gives its data | 3 | done — number and dates typed from the accounting program; own numbering as a setting |
| A55 | 5.5 | Example: 168 h × 3.20 / 10.00, 240 contributions, 200 accommodation → margin 702.40 | 3 | done — `test_the_spec_example_gives_the_margin_702_40_end_to_end` (reports page shows 702,40) and `tests/test_lease_calc.py` |
| A56 | 5.5 | Margin deducts employer contributions, deductions and accommodation/transport carried by SM | 3 | done — `lease_calc.margin`: employer contributions, costs carried less what deductions recovered |
| A57 | 5.6 | Margin by employer, worker, month | 3 | done — /leasing/reports by month, worker, employer; the revenue of a line whose assignment is gone shows as „(без назначение)“ instead of a crash (review #1) |
| A58 | 5.6 | Workers freeing in the next 30/60 days | 3 | done — /leasing/reports „Освобождават се до 30 / 60 дни“ |
| A59 | 5.6 | Unpaid and overdue invoices | 3 | done — /leasing/reports and the invoice list (unpaid, partly paid, overdue) |
| A60 | 6 | Eight objects, extended but not merged; plus payroll, invoice, deductions, settings, journal | 1–3 | done — the eight objects plus extension, payroll, deductions, costs, invoice, payments, settings, journal |
| A61 | 7 | Three stages, portal first | 1–3 | done — three stages in order, portal first, each committed apart |

## 8. Status per stage

(Updated at the end of each stage.)

**Stage 1 — employer portal (2026-12-04).** Built: clients, contracts with rates, links (one button, mail,
suspend/resume/renew), e-mail code entry, worker profiles for the portal (profession, experience, languages,
video, photo, CV), the catalogue in cards and table, worker page, reservation (one or many), „Моите резервации“,
staff approval into an assignment, refusal, expiry, settings, help for every page. Security lines of §5 each have
a test; eight of the gates were broken on purpose one at a time and each break was caught by its test.
Demo on a copy of the PC's `data-stafconsult` database: `demo-data/stage1/` (gitignored); differences from the
mockups are listed in REPORT.md, „L1 report“.

**Stage 2 — assignments and hours (2026-12-04).** Built: „Кой къде работи“ (list, month calendar by worker or
employer), assignment page (terms, extension, termination, the employer's extension requests), hours per
employer and month (staff grid, Excel template and import, week/month confirmation, lock, change with reason,
dispute, reopen), ratings (portal, staff hide), notices on /leasing and the daily mail job, portal „Работници при
нас“ and „Отработени часове“ (summary like mockup 6, employer day grid), the overlap rule on the A2 form where
leasing is on. Seven Stage 2 gates broken on purpose one at a time; each caught by its test. Demo:
`demo-data/stage2/`.

**Stage 3 — pay and invoices (2026-12-04).** Built: `lease_calc` (the L2 job, done here per the operator note),
payroll per month with Excel/CSV, deductions and costs carried, invoices per employer and month (pro forma,
approval on accepted and unchanged hours, the tax invoice's number and dates or own numbering, payments, PDFs of
the data and the hours annex), the portal „Фактури“ page (mockup 7), the client page's invoices, reports for the
super user (margin by month, worker, employer; freeing in 30/60 days; unpaid and overdue). Twelve Stage 3 gates
broken on purpose one at a time; each caught by its test. Demo: `demo-data/stage3/`.

**Review fixes (2026-12-04).** An independent review (`leasing-L1-review.md`, outside the repo; verdict „merge
after fixes“, 17 defects) asked for seven fix groups. All seven are built, one commit each, plus one commit that
brings the help texts in line: `1bdb8c7`, `f51ee57`, `897c465`, `b16d522`, `b2b384a`, `06ca588`, `8245a01`,
`d422ccf`. 15 of the 17 tests in `tests/test_lease_review.py` were run red, for the reason the review gives,
before their fix; the other two guard what must keep working and passed before and after.
Lines A12, A22, A45, A50, A53 and A57 above are reworded to what the code now does. Review items outside the fix
list stay open; they are listed in REPORT.md, „Review fixes“.

## 9. Open questions — status after the operator's answers (turn 4, 2026-12-04)

The questions are listed with their defaults in REPORT.md („Open questions for the operator“); his words are in
REPORT.md, „Turn 4“. Designs that need his decision first: `docs/leasing-turn4-design.md`.

| Q | Topic | Status |
|---|---|---|
| Q1 | one database, read live | answered: confirmed — the Staff Management instance's own database, no sync, no copy of the worker register; issued invoices and the change log keep the worker's name (REPORT.md, „Personal data in the portal“) |
| Q2 | reservation hold | answered; two readings (the hold's length or the assignment's probation term) — back to him, design C2 |
| Q3 | previous employers in the portal | answered: default confirmed (a setting, generalised) |
| Q4 | stages that mean „ready“ | answered: default kept (his words say what „ready“ means; the stages are asked again in the design) |
| Q5 | employer of record | answered: the one who pays the social contributions — B2 |
| Q6 | visa D and work-permit expiry | answered: the base keeps and shows every expiry date — design C3 |
| Q7 | unconfirmed hours after the deadline | answer expected 2026-12-05; default unchanged |
| Q8 | statutory values | answered: fetched from official sources — B1, `docs/lease-calc.md` |
| Q9 | deductions that do not fit in the net | answer expected 2026-12-05; default unchanged |
| Q10 | revenue in the margin report | still open |
| Q11 | tax invoice numbers | still open |
| Q12 | the invoice PDF and logo | still open |
| Q13 | cancelling an invoice | answered: needed, with every consequence — design C1 |
| Q14 | birth line in the portal | answered: default confirmed (the date) |
| Q15 | hours confirmation deadline | answered: default confirmed (5 days) |
| Q16 | gender, citizenship, position empty | answered: the passport states the sex — B3 |

## 10. A preview link for prospects (designed and built 2026-12-05)

Written on `19e4c7a` after the operator asked how a potential employer gets a link to the worker cards, and then
„Yes, write it up“. **Built with the defaults of §10.7** after his „Build with defaults“; what was built and how it
was measured is in §10.8. §10.1–§10.7 are the design as approved; where the build differs in a detail, §10.3 says
so.

### 10.1 What is built today (read from the code at `19e4c7a`)

- A link belongs to a contract: `a3_link.contract_id` is `NOT NULL` (`lease_db.py:73`), and so is
  `a3_portal_session.link_id` (`lease_db.py:100`).
- A link is made only for a signed contract: `link_new` refuses anything else with „Линк се прави само за подписан
  договор“ (`lease_admin.py:339`); the button „Генерирай линк“ is shown only on a signed contract
  (`lease_contract.html:56`).
- A link works only while its contract is signed, it is active and its end date has not passed: `link_usable`
  (`lease_portal.py:106`), checked on entry (`enter`, `lease_portal.py:212`) and on every portal request (`_gate`,
  through `SESSION_SQL`, which joins the contract, `lease_portal.py:87`). The staff link page works out the same
  rule a second time, in its own words (`lease_admin.py:429`).
- Test: `tests/test_lease_portal.py::test_a_draft_contract_gives_no_link_and_a_terminated_one_closes_it` (run
  2026-12-05: 1 passed).
- A leasing client is an employer of the main program: „Клиенти и договори“ offers only rows of `employer`
  (`lease_admin.py:104`, `client_add` at `:109`). There is no client that exists only in leasing.
- The portal's menu has five pages (`lease_portal_base.html:18-22`); the header shows „Договор № …“ (`:27`).
- What a client sees of a worker is listed in REPORT.md, „Personal data in the portal (Q1, GDPR)“: Latin name,
  birth date or age, photo, CV, video, work before Bulgaria, previous leasing employers with stars and comments. With
  the setting `previous_employer_display` = name, previous employers are shown by firm name
  (`lease_workers.py:130-133`).
- Schema changes in leasing have all been new tables: `lease_db.init` only runs the `CREATE TABLE IF NOT EXISTS`
  script (`lease_db.py:444`). Leasing has no step that adds a column to a table that already exists.

So a company that has signed nothing cannot see a single worker today, by design (spec A3: „after a signed contract
the employer gets a link“).

### 10.2 Proposal: a preview link on a draft contract

**The office's steps**

1. Add the company as an employer in the main program („База Работодатели“), as every leasing client is added today.
2. „Клиенти и договори“ → add it as a client and fill „Имейл за портала“.
3. „+ Нов договор“ with status „Чернова“ and a number such as „Оферта 12/2026“. The rates typed there are the offered
   prices; leave them empty to show no prices.
4. On the draft contract, a new button **„Линк за преглед“**. It makes the link and shows it once; with mail set
   up, it also sends it to the client's e-mail, with its own text. The link page asks which workers it shows (all /
   by profession / picked, as today) and its end date: by default today + 14 days, never later than today + 30
   (both are settings).
5. The prospect opens the link and confirms the e-mail with the one-time code, as a client does today.
6. If the contract is signed: on save, every preview link of that contract stops (its sessions are ended and a
   journal line is written), and the office presses „Генерирай линк“ for the full link, as today. If it is not
   signed, the link stops on its end date; „Спри“ stops it earlier.

**What the prospect sees** (default: the short card, question P1)

| | A client (today, unchanged) | A prospect (short card) |
|---|---|---|
| Menu | Работници, Моите резервации, Работници при нас, Отработени часове, Фактури | only „Работници“ |
| Header | firm · „Договор № …“ | firm · „Преглед до дд.мм.гггг“, plus one line: reserving is possible after a signed contract, and the office's contact (question P4) |
| Name | full Latin name | first name and the first letter of the family name („Ramesh K.“) |
| Birth | date or age (setting) | age only |
| Profession, country, status, free from, arrival, documents valid to, in Bulgaria since, experience, languages | shown | shown |
| Photo, video, CV | shown | not shown; the photo and CV addresses answer 403 |
| Work before Bulgaria | shown | not shown („Опит“ stays) |
| Previous leasing employers | generalised or by name (setting) | always generalised, with position, period and stars; no comments, no hours |
| Price | the contract's rate | the draft's rate, marked „по оферта, без ДДС“ (question P2) |
| Reserve | buttons and forms | none |

### 10.3 How it would be built

- **Table** `a3_link_preview (link_id INTEGER PRIMARY KEY REFERENCES a3_link(id) ON DELETE CASCADE, created_at)`:
  a row marks a link as a preview. This is a new table, like every leasing schema change so far, so no column is
  added to a table that already exists. Links already in the base have no row, so they stay full links and nothing
  changes for them.
- **One rule.** `link_usable` reads the row's preview flag by name: full link → contract signed; preview → contract
  draft. Both kinds also need the link to be active and before its end date. `SESSION_SQL` and `enter` select the
  flag with a `LEFT JOIN`. A query that forgets the flag raises an error instead of quietly treating a preview as a
  full link. The staff link page calls the same function instead of working out the rule again
  (`lease_admin.py:429`).
- **Two guards on signing.** The rule above closes a preview the moment its contract is no longer a draft. The
  contract save also sets its preview links inactive and ends their sessions, so a preview never turns into a full
  link, even if the contract goes back to draft.
- **What is closed to a preview fails closed.** An allow-list in `_gate`: a preview session may use only `home`,
  `worker`, `code`, `code_send`, `logout` (plus `enter` and `asset`, open as today). Every other portal address
  answers 403 with „Това е преглед: резервация се прави след подписан договор“. A portal page added later is
  closed to previews until someone adds it to the list. With the full card (P1 b), `photo`, `cv` and `cv_view` join
  the list.
- **Cards.** `lease_workers.portal_cards(…, preview="short" | "full")` (built with this argument instead of
  `short=True`, so the full card can drop firm names too) fills the same keys (`PORTAL_FIELDS`) with the reduced
  values above, so the templates cannot reach a hidden value. The search filters on the shown name, so the hidden
  family name cannot be found by searching. The templates hide the reserve buttons and forms and
  the menu entries for a preview.
- **Staff pages:** the button on a draft contract posts to the existing `/contracts/<id>/link` with
  `kind=preview`, so the menu (`_lease_nav.html`) needs no change. The link page and the client page show
  „преглед до …“ instead of „договорът не е подписан“. The created-link page says which kind it is.
- **Mail:** a new `lease_mail_preview.html`: a link to look at the workers until a given date; reserving comes after a
  signed contract; do not forward the link.
- **Settings** (built as four, so both numbers of P3 can be changed): `preview_days` (14, from 1 to 90: a new
  link's length), `preview_max_days` (30, from 1 to 90: the latest end date, counted from today), `preview_card`
  (short / full, default short) and `portal_contact` (text, empty = not shown).
- **Journal:** „нов линк за преглед (до дд.мм.гггг, вижда: …)“; the stop on signing; device confirmations as
  today (`a3_portal`).
- **Help:** entries for the new button, the link kinds, the settings and the preview line in the portal. The help
  sweep (`test_lease_help.lease_pages`) visits the new states.

### 10.4 Tests it needs (each run red before its change)

1. A preview link is made only on a draft contract; the full link still only on a signed one (the existing test
   stays).
2. With a preview session, every `lease_portal` address in `app.url_map` that is not on the allow-list answers 403,
   GET and POST. The test walks the URL map, so a new route is covered without editing it.
3. A preview stops: after its end date (404 on entry, 403 on pages), when the contract is signed, when it is
   terminated; signing also ends its sessions and writes the journal line.
4. The short card: the family name, the birth date, the photo, the CV, the video, rating comments and firm names
   (with `previous_employer_display` = name) are absent from the list and the worker page. This uses the
   `SECRETS` approach of `test_portal_pages_never_show_a_forbidden_field`.
5. The end date is required and capped at `preview_max_days`; a later date is refused on the link page.
6. The help sweep and the menu-tab test cover the new staff states (draft contract with a preview, preview link
   page).
7. With mail set up, the preview mail goes to the client's e-mail with its own text (outbox).

### 10.5 Files

All in lane L1's list: `lease_db.py`, `lease_portal.py`, `lease_workers.py`, `lease_admin.py`, `lease_help.py`,
`templates/lease_*.html` (contract, link, link created, client, clients list, settings, portal base, portal
workers, portal worker, new mail), `tests/test_lease_*.py`, `docs/leasing.md`. **Outside the list: none.** `_lease_nav.html` and the
main program's `portal.py` stay as they are: the button reuses a route the menu already knows, and `/naem/...`
already reaches the Staff Management instance.

### 10.6 Not checked

- **The law.** Whether the agency may show a worker's data to a company that has signed nothing is a legal question
  (GDPR: the legal basis, and whether the workers are told). Not checked; it is for the agency's lawyer. Even the
  short card is still personal data: a first name with an age and a profession can point to one person.
- Whether the e-mail code is enough proof for a company that is not yet a client: it proves the address the office
  typed, nothing more. This is the same as for clients today.

### 10.7 Questions for the operator (the default is built if the answer is „по подразбиране“)

| | Question | Default |
|---|---|---|
| P1 | What a prospect sees of each worker: (a) the short card above; (b) the client's card, with previous employers always generalised | (a) |
| P2 | Prices: (a) the draft contract's rates, marked „по оферта, без ДДС“ (no rates typed = no price); (b) never a price | (a) |
| P3 | How long a preview lasts: default and maximum | 14 days, at most 30 (settings) |
| P4 | How the prospect answers: (a) a contact line from the settings, shown on the preview pages; (b) also a button „Интересувам се“ on a worker, which sends a notice to the office (one more table, a notice on the leasing home page, a journal line) | (a) |
| P5 | The prospect is first added as an employer in the main program, as every leasing client is today. The other way, a prospect that exists only in leasing, needs `a3_link` and the portal sessions rebuilt to work without a contract; not recommended | added in the main program |

### 10.8 Built (2026-12-05)

`4286016`, with the defaults of §10.7. Tests: `tests/test_lease_preview.py` (9, all red before the change);
the help sweep (`tests/test_lease_help.py`) visits the preview staff pages and the preview portal. Found while
building, outside the design: the client list's „Активни линкове“ had its own copy of the link rule and would
show 0 for a prospect with a working preview; it now counts with `link_usable` and shows previews apart (an
expired full link is no longer counted). Existing test changed: `tests/test_lease_portal.py::settings_form` (the helper that posts every setting of the settings page) gained the four new settings; without them the page refuses the form, as it refuses any missing number setting. Four deliberate
breaks (the gate, the short card, the stop on signing, the button's help) were each caught by their test. Lease
files 156 passed, 0 failed (16 files; test_help.py 5 passed); full suite 537 passed, 0 failed, 3 skipped in 32:22 (before: 528; +9 = tests/test_lease_preview.py). Demo over the link: a new invented firm Хотел Гама ЕООД, a draft „Оферта 12/2026“ with rates 12.50 / 12.00 / 11.50; „Линк за преглед“ until 19.12.2026; after the code the menu is only „Работници“, the header says „Преглед до 19.12.2026“, 4 cards with short names and ages, 0 reserve buttons; the worker page shows the status and „Цена по оферта 12,50 евро/час без ДДС“, no photo, CV or video; reservations, invoices, the photo and a reserve POST answer 403; the client page says „преглед до 19.12.2026“; the client list says „0 + 1 за преглед“.

## 11. The link generator, redesigned (2026-12-11)

The operator: „staff mngmt leasing module link generator brought to perfection. clean smooth, modern, adapted to
the rest of the design … designed, executed, verified … in a single sweep … one [test run] after all design changes“.
Greenlit as one sweep: this section is the design, built right after it.

### 11.1 What is there now (read at `b30a6d5` + the live branch's LFX1 fixes, seen on the demo)

| Page | Today |
|---|---|
| contract → „Линкове към портала“ | a button and a bullet list „линк …tail — активен, създаден …“; „активен“ only means `active=1`: a link whose contract is no longer signed, or whose date has passed, still says „активен“ |
| new link (shown once) | a plain read-only field; the staff member selects and copies by hand; three loose notes about the mail |
| link settings | three radio lines wrapping into each other; both pick lists always open (professions and all workers), no search; the state as a small tag; facts (who sees, until, e-mail, devices) scattered |
| client → „Линкове към портала“ | a table with its own copy of the state wording |

The illness: the link's state is worded in three templates by three copies of the rule (`link_usable` exists, the
wording does not), and the generator gives no help with the one thing it is for: getting the link to the employer.

### 11.2 Design

1. **One state, one wording.** `lease_portal.link_state(row, today)` → `(tone, text)`, built on `link_usable`:
   „Работи“ / „Работи до dd.mm.yyyy“ (tone ok), „Изтекъл: важеше до dd.mm.yyyy“, „Не работи: договорът е „…““,
   „Не работи: няма дата „Валиден до““ (a preview without a date) (warn),
   „Спрян“ (off). Tone ok exactly when `link_usable` is true. Every link page and list uses it.
2. **One list of links** (`lease_links_list.html`, used by the contract and the client page): per link the kind
   („Пълен“ / „Преглед“), `…tail`, the state pill, who it sees now (all / the professions / hand-picked, with
   the count), the e-mail for the code (confirmed or not), the date made, and „Настройки“. Five columns: the
   contract (client page) and the date made sit under the link, so the table fits the page without scrolling.
3. **Before generating, say where it goes.** Under the button: „Ще го изпратим на x@y“, or that the client has no
   e-mail for the portal / the mail is not set up, so the link will be shown to copy.
4. **The new link, shown once, as a hand-over card:** the link in a wide field with „Копирай“ (copies, says
   „Копирано“; without a clipboard it selects the text); the delivery line (sent to x@y / not sent and why); when
   it was not sent and an e-mail is known, „Напиши имейл“ opens the staff member's mail program with the subject
   and a short text holding the link; „Какво следва“ in three steps; buttons „Настройки на линка“ and „Към
   договора“.
5. **Link settings:** the head carries the kind, the employer and contract, and the actions; under it four fact
   cards (state, sees now, valid until, confirmed devices); a waiting login code as its own card with the code
   large; „Кои работници вижда“ as three choice tiles — the profession chips open only under „Само избрани
   професии“, the worker list (with a search field and a „избрани: N“ count) only under „Само ръчно избрани“
   (CSS `:has()`; a browser without it shows both, as today); „Достъп“ (e-mail for the code, valid until) with
   the help line under each field; the devices as a table.
6. **Look:** the app's own tokens (`style.css` `:root`: canvas, surface, accent, ok/warn/err, radii, shadow,
   Golos Text); white panels, pill states with a dot, chips like the leasing tabs; no new colours. All new
   styles in `lease.css`, prefixed `lk-`. Phone width: one column; the four fact cards two per row.

Nothing changes in what a link may do, how it is stored or how the portal checks it; no new table or setting.

### 11.3 Tests (new file `tests/test_lease_links_ui.py`, red before the change)

- `link_state` agrees with `link_usable` for every kind × active × contract status × date, with its wording.
- The new-link page: the link once, „Копирай“, the delivery line for sent / no e-mail / no mail set up, „Напиши
  имейл“ carrying the subject and the link, the note on renewal.
- The settings page: the fact cards, the three tiles, the worker search and count, a waiting code shown large.
- The contract and the client page list the links with kind, state („Изтекъл: важеше до …“ for a full link past its date,
  where today it says „активен“), who it sees; the contract page says where the next link will go.
- The help sweep (`tests/test_lease_help.py`) already covers every new control.
- Changed existing test: `tests/test_lease_preview.py` checked the client page for the old words „преглед до
  dd.mm.yyyy“; it now checks the shared list's row (`>Преглед<` and „Работи до dd.mm.yyyy“). Same fact, new wording.

### 11.4 Files

`lease_portal.py` (`link_state`), `lease_admin.py` (the routes pass the states and the list rows),
`lease_help.py`, templates `lease_link.html`, `lease_link_created.html`, `lease_contract.html`,
`lease_client.html`, new `lease_links_list.html`, `static/lease.css`; tests as above. All in this lane's list.

### 11.5 Checked in a browser (local demo, invented data, 2026-12-11)

Desktop 1280 px and phone 375 px: the contract page's list and delivery line; „Генерирай линк“ → the hand-over
card („Копирай“ put exactly the field's text on a stubbed clipboard and turned to „Копирано“; „Напиши имейл“
carried the subject, the text and the link); link settings (tiles open only their own pick list, profession chips,
worker search with Enter not saving, „избрани: N“, a save that changed „Вижда сега“ to „2 работници · Готвач,
Камериерка“); a waiting login code shown large; a preview link on a draft contract; the client page's list. Found
and fixed on the way: the client list overflowed with seven columns (now five), the link's tail broke over two
lines, the fact cards took a whole phone screen. No page scrolls sideways at 375 px.

Then under the design the server runs (`sm/kompas`, the Компас stages: new tokens, shell and dark mode), on a local
copy of Компас with this branch's leasing files and a copy of the demo data: the pages take Компас's colours on their
own (only tokens). Found and fixed: the client list overflowed in Компас's narrower column, so the link and action
columns now take only the width they need (`width: 1%`), the contract and the date sit on their own lines under the
link, and a long state wraps inside its pill. In dark mode, staff-side leasing rules with fixed colours broke: white text on the
active tab (`--ink` turns light), light backgrounds on planned calendar cells and warning rows, white on the count
badge. Every one now uses a token (`--surface`, `--ok-bg`, `--warn-bg`, `--on-accent` with a white fallback). The
employer portal (`lp-…`) keeps its own fixed palette; it has no dark mode.

Not ours, reported: Компас's `style.css` gives every form field a fixed white background
(`input, select, textarea { background: #fff; color: var(--ink) }`), so in dark mode every field in the program shows
pale text on white. The fix belongs in `style.css` on `sm/kompas`, not in `lease.css`.
