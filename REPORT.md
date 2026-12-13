# Lane reports merged during integration

## A1 REPORT — Staff Management document pipeline

## What was built, per requirement

1. **Second case family.** `case_type.pipeline_family` now distinguishes `sc` from `sm`. The existing stage machinery was already parameterized by visa type; it is now also parameterized by case family (`pipeline.FAMILY_PATHS`) rather than forked. Staff Consulting keeps the original `PATHS` and candidate-centric machinery.
2. **SM case-centric workflow.** SM stage, timestamps and schedule dates live in the additive `a1_case_progress` table; history lives in `a1_case_status_history`. This keeps the worker profile and employment-chain lane of A2 untouched. The case page shows the SM stepper, checks, deadlines, editable case schedule and stage history.
3. **Apostille.** For the SM 3-year and 1-year chains, `Изпратен легализация` is replaced by `Подаден за апостил`. The rest of the permit/visa chain mirrors the import chain. SM seasonal and extension paths do not get apostille because their source paths did not contain legalization.
4. **Employer roles.** Additive tables `a1_employer_role` and `a1_case_employer` implement typed links. Starter roles are `Преходен работодател` and `Клиентска фирма`; real firms are entered by the operator and no firm is hardcoded. The case's main employer remains the legal/pass-through employer used in documents; client firms are additional links.
5. **Templates.** Three initial SM mirror case types are seeded. They receive the employer-neutral master-template links both for fresh databases and for existing databases through the one-time migration step `a1_sm_master_template_links`.
6. **Seed linkage mechanism.** `python -m docautomate.sm_seed` opens SM cases for candidates selected by repeated `--candidate-id` or `--all-caseless`. It requires an explicit employer and SM case type, supports `--position-id`, `--limit`, `--dry-run`, idempotent skipping of candidates who already have cases, and recovery of the initial apostille stage from preserved notes such as `Статус в Airtable: Подаден за апостил`. It deliberately does not update candidate profile fields.
7. **Regression protection for SC.** Existing SC types default to `pipeline_family='sc'`; pure pipeline tests assert the SC path remains exactly `schedule.STATUSES`; master-template regression tests now assert SC links and SM mirror links separately.

## Root design decision

SC remains **worker-centric** because that is the existing behavior. SM is **case-centric** because one leased worker may later have several employer-of-record assignments/cases, and because A1 must not occupy A2's worker-profile lane. `case_pipeline.case_state()` adapts case+progress into the row shape consumed by the existing pure pipeline/deadline functions; SM-specific persistence and history stay outside the candidate tables.

## Files touched

- `docautomate/pipeline.py` — family-aware stage paths, apostille stage, thresholds and deadline/stall plumbing.
- `docautomate/case_pipeline.py` — new SM case-state, validation, schedule, history, employer-link and template-copy helpers.
- `docautomate/db.py` — additive schema/migration/seeds for family, SM progress/history and employer roles.
- `docautomate/app.py` — SM case initialization, next-step/progress/employer-link routes, family selection on case types, SM master-link migration.
- `docautomate/context.py` — SM document context overlays the case schedule for the existing placeholders.
- `docautomate/sm_seed.py` — new CLI seeding mechanism.
- `docautomate/templates/case_types.html`, `docautomate/templates/case_view.html`, `docautomate/help.py` — UI and Bulgarian help for the new workflow.
- `tests/test_sm_pipeline.py` — 10 new tests.
- `tests/test_app.py` — master-template regression expectation split into SC links vs SM mirror links.
- `CHANGELOG.md`, `REPORT.md`.

## Test evidence

Baseline measured before implementation:

```text
278 passed, 3 skipped in 453.93s
```

Final full suite after implementation:

```text
288 passed, 3 skipped in 677.93s (0:11:17)
```

Targeted regression sweep after fixing the three integration regressions found by the full run:

```text
15 passed in 64.73s (0:01:04)
```

That sweep covered `tests/test_sm_pipeline.py`, master-template sibling tests and the two help/Bulgarian-interface tests. The LibreOffice `Windows fatal exception: code 0x800706be/0x800706ba` traces still appear during PDF conversion tests, but they are the pre-existing console noise noted in the baseline investigation; the final suite result is green.

## Copied-database demonstration

The live database was not modified. A copy was made under:

```text
C:\Users\ochak\AppData\Local\Temp\a1-sm-demo-m3r9chz8\data\docautomate.db
```

Read-only copy inspection before the demo:

```text
sm types 3
sm without templates 0
candidates 403
cases 10
caseless 393
```

A test-only employer (`employer_id 44`), position (`position_id 110`) and SM 3-year case type (`case_type_id 4`) were used. Dry-run output:

```text
Готово — проба (dry-run; нищо не остава записано): отворени: 2; пропуснати (вече имат случай): 0; липсващи кандидати: 0
Начални етапи: Нов: 1, Подаден за апостил: 1
  кандидат 392 → случай 11, етап „Подаден за апостил“ (запазен текст в бележките)
  кандидат 7 → случай 12, етап „Нов“ (по подразбиране)
```

Real seed output was the same without `dry-run`. Walking case 11 through the copied database produced:

```text
after documents step: status='Готови документи', generations=2, docx_rows=6,
history=['Готови документи']
after migration step: status='Подаден Миграция', generations=3, docx_rows=12,
history=['Готови документи', 'Подаден Миграция']
after employment-agency step: status='Подаден АЗ', generations=3, docx_rows=12,
history=['Готови документи', 'Подаден Миграция', 'Подаден АЗ']
```

The first demo generation attempt correctly refused to move the stage because only the database had been copied, not the DOCX template files. After copying the template files into the demo copy, the same input generated documents and moved the stage. This validates the failure gate rather than hiding it.

## Deferred / open questions

- Apostille currently uses the legalization threshold as a neutral default. The operator still needs to supply the real apostille service-level expectation if different.
- It is still an open business question whether future SM seasonal/extension flows ever need apostille. They currently mirror the existing source chains.
- The seed CLI creates the case skeleton and contract months, but detailed contract terms and position choice remain operator data-entry decisions.
- `.devin/INBOX.md` is local tooling noise and is intentionally not part of the change.

## Integration notes

- All schema additions use the `a1_` prefix requested for additive tables except the additive `case_type.pipeline_family` column, which is the configuration key for the new family.
- Shared files touched additively: `db.py`, `app.py`, `context.py`, `help.py`, the two templates and one existing regression test.
- No live database, live app tree, remote repository, deployment or running service was touched.

---

## A2 report — worker profiles and employment chain

Date: 2026-12-01
Worktree: `C:\lab\docautomate\wt-profiles`
Branch: `sm/profiles`

## What was built

1. **Worker profile page** at `/workers/<id>/profile`, linked from the existing worker page. It shows the personal/passport data held by the database, current worker status and base-system employer/position, attached files grouped in the existing document categories, notes, the Nepal/previous-work history, and the Bulgarian employment chain. Bare candidates render with explicit empty states.
2. **Nepal / previous employment history** CRUD. Entries are evidence-like CV rows: free-text employer, position, place, optional start/end dates, description and source. Unknown data may remain empty.
3. **Bulgarian assignment chain** CRUD. Each assignment links one worker to the employer of record, optionally a separate client/work-site firm, optionally a catalog position or free-text position, and a start/end interval. Empty end date means continuing/current.
4. **Assignment board** at `/assignments`, linked in the main navigation. By default it answers “who is currently assigned where”; it can be filtered by firm (either employer-of-record or client firm) and by worker, and can show all historical/future periods.
5. **Payroll-ready storage hooks only**: wage basis, currency, freeform wage period, expected hours and payroll notes are stored as reference text. No payroll calculation, invoice, advance, hour ledger or payment logic was built.
6. **Overlap handling per the binding default**: overlapping assignments are allowed and visually flagged both on the profile and the board. Overlap detection is computed from all assignments of displayed workers, so a firm filter cannot hide the other half of an overlap.
7. **Bulgarian help integration** for the new pages, forms, fields, filters and neutral business-rule defaults.

## Root design decision

`a2_assignment` is the durable spine of the Bulgarian employment chain. It stores factual intervals and relationships, not payroll results. Payroll can later hang hours, advances and invoice inputs off `assignment_id` without redesigning the chain. Nepal/previous work is deliberately separate in `a2_employment_history`: those rows are unstructured CV evidence and must not create fake employers in the Bulgarian employer catalog.

Where the business rule was not decided, the implementation uses a neutral default instead of inventing a constraint:

- cross-employer catalog positions are allowed;
- wage period is freeform text, with no fixed vocabulary and no hidden translation;
- Nepal employer name is optional because workers may not remember or know it;
- overlapping assignments are allowed and flagged, per the operator decision.

## Files touched

Modified additively:

- `docautomate/app.py` — import/register the profile module only.
- `docautomate/db.py` — additive `A2_SCHEMA` with `a2_` comments/prefix.
- `docautomate/help.py` — help pages/control text for the new UI.
- `docautomate/static/style.css` — additive profile/board styling.
- `docautomate/templates/base.html` — additive navigation link.
- `docautomate/templates/candidate.html` — additive “Трудов профил” button.
- `tests/test_help.py` — include the new pages/fields in the help coverage sweep.
- `CHANGELOG.md` — same-session entry.

Added:

- `docautomate/profiles.py`
- `docautomate/templates/worker_profile.html`
- `docautomate/templates/employment_history_edit.html`
- `docautomate/templates/assignment_edit.html`
- `docautomate/templates/assignment_board.html`
- `tests/test_profiles.py`
- `REPORT.md`

Not touched: `docautomate/pipeline.py`, case/stage machinery, the employer-role model, the live tree `C:\lab\docautomate\app`, and the live database.

## Schema and integrity rules

New tables:

- `a2_employment_history`
  - `candidate_id INTEGER NOT NULL REFERENCES candidate(id) ON DELETE CASCADE`
  - date-order CHECK when both dates exist
  - candidate/start-date index
- `a2_assignment`
  - `candidate_id ... ON DELETE CASCADE`
  - `employer_id ... ON DELETE RESTRICT`
  - `client_employer_id ... ON DELETE RESTRICT`
  - `position_id ... ON DELETE SET NULL`
  - required `start_date`, optional `end_date`
  - date-order CHECK
  - worker/employer/client indexes

Measured integrity probe:

```text
before counts: 1 1
employer delete blocked: IntegrityError FOREIGN KEY constraint failed
after position delete, assignment position_id is null: 1
after candidate delete counts: 0 0
```

## Test evidence

Baseline before this work, measured earlier in the session:

```text
278 passed, 3 skipped in 444s
```

Focused suites after the final code edits:

```text
tests/test_profiles.py: 7 passed in 32.03s
tests/test_help.py: 5 passed in 29.87s
```

Full suite after the final code edits:

```text
285 passed, 3 skipped in 673.52s (0:11:13)
```

Additional measured behavior for the neutral-input design:

```text
BEFORE reconstruction: Nepal employer required
{'employer_name': 'Работодател в Непал: задължително поле'}
AFTER actual: Nepal employer optional, description-only input
{'employer_name': '', 'position_title': '', 'location': '', 'start_date': None, 'end_date': None, 'description': 'Работа в шивашки цех; името не се помни', 'source': ''}
BEFORE reconstruction: wage_period select hourly/daily/monthly
{'wage_period': 'Период на заплащане: невалиден избор'}
AFTER actual: wage_period freeform
{'start_date': '2026-01-01', 'end_date': None, 'position_title': '', 'wage_basis': '', 'wage_currency': '', 'wage_period': 'на седмица', 'hours_per_week': '', 'payroll_notes': '', 'notes': ''}
```

Before the hidden-vocabulary cleanup, the focused CRUD test measured that submitting `hourly` rendered as `на час` because the old display map translated it. After the cleanup the direct render probe measured:

```text
POST status: 302
contains raw hourly: True
contains translated на час: False
AFTER display excerpt: 15 лв · hourly
```

The seven durable tests cover:

- bare-candidate rendering with empty states;
- complete profile rendering with Nepal history and assignment data;
- history create/edit/delete and bad date rejection;
- assignment create/edit/delete and board filtering;
- missing/invalid relation rejection and neutral cross-employer position acceptance;
- FK cascade/restrict/set-null behavior;
- current-assignment filtering and overlap flags, including overlap visibility under a firm filter.

## Demonstration on a copy of the real database

A copy was made under `demo-data/a2-demo-20261201-000000` (the directory is gitignored and is not part of the commit). Two real bare candidates were used: candidate id 17 (ref 1017) and candidate id 29 (ref 1029). Example-only Nepal history rows and one current Bulgarian assignment for each worker were added to the copy.

Read-only verification output:

```text
candidates
{'id': 17, 'ref_no': 1017, 'name_cyr': 'Есеналиева Малика Акбарбековна', 'name_lat': 'Esenalieva Malika Akbarbekovna', 'status': 'Работещ'}
{'id': 29, 'ref_no': 1029, 'name_cyr': 'Чаудхари Бипана', 'name_lat': 'Chaudhary Bipana', 'status': 'Отказ'}
history
{'candidate_id': 17, 'employer_name': 'Himalaya Hospitality Pvt. Ltd.', 'position_title': 'помощник готвач', 'location': 'Катманду, Непал', 'start_date': '2021-03-01', 'end_date': '2024-09-30', 'description': 'ДЕМО: работа в ресторантска кухня; записът е примерен и е само в копието.'}
{'candidate_id': 29, 'employer_name': 'Kathmandu Cleaning Services', 'position_title': 'хигиенистка', 'location': 'Катманду, Непал', 'start_date': '2022-06-15', 'end_date': '2025-05-31', 'description': 'ДЕМО: почистване на офиси и общи части; записът е примерен и е само в копието.'}
assignments
{'candidate_id': 17, ..., 'start_date': '2026-11-01', 'end_date': None, 'wage_basis': '1300', 'wage_currency': 'лв', 'wage_period': 'monthly', 'hours_per_week': '40'}
{'candidate_id': 29, ..., 'start_date': '2026-11-15', 'end_date': None, 'wage_basis': '8.50', 'wage_currency': 'лв', 'wage_period': 'hourly', 'hours_per_week': '40'}
```

The rendered artifacts were regenerated with the final code:

```text
profile 17: 200 41245
profile 29: 200 40550
board: 200 64727
profile-17.html monthly translated? False raw monthly? True raw hourly? False nepal? True
profile-29.html monthly translated? False raw monthly? False raw hourly? True nepal? True
```

Artifacts in that gitignored demo folder: `profile-17.html`, `profile-29.html`, `assignment-board.html`.

## Deliberately deferred

- Payroll calculation, hour entry, advances, invoices, wage payment state and any financial totals.
- Automatic closure of a previous assignment when a new one starts — no such rule was decided.
- Validation that a catalog position belongs to the employer of record or client firm — rule undecided.
- Employer-role-aware display/filtering — the role model belongs to A1 and does not exist in this branch yet.
- Audit-log taxonomy for the two new entity types — see open questions/integration notes.

## Open questions for the operator

1. **Position scope:** may an assignment use a catalog position owned by a different employer, or must the position belong to the employer of record/client firm? Current neutral default: allowed.
2. **Wage vocabulary:** should wage period later become a controlled list (hour/day/week/month/project/other), remain freeform, or be normalized only at payroll time? Current neutral default: freeform text.
3. **Currency default:** should blank currency mean Bulgarian lev/euro, or remain explicitly blank? Current neutral default: blank stays blank.
4. **Minimum content of a Nepal history row:** is a completely empty row useful as a placeholder, or should at least one of employer/position/place/description/source be required? Current neutral default: all are optional.
5. **Client-firm semantics:** does empty client firm mean “same as employer of record”, “unknown”, or either depending on context? Current display says “Без отделна фирма”.
6. **Inclusive dates:** are assignment end dates inclusive calendar days? Current neutral interpretation treats them as inclusive, so a new assignment starting on the previous assignment’s end date counts as overlapping.
7. **Audit history:** should `a2_employment_history` and `a2_assignment` become audited entity types in the existing change-history UI? They are not audited now because `auth.AUDITED` is a whitelist outside A2’s lane.
8. **Employer roles:** once A1’s employer-role model exists, should the two employer dropdowns be filtered or labeled by role (employer of record/client/both)? Current implementation lists all employer records generically.

## Integration notes for shared files not touched or only additively touched

- `auth.py` was not edited. Integrating these tables into `audit_log` requires adding entity types to `ENTITY_LABELS`/`AUDITED` and deciding whether `log`/`log_changes` semantics fit rows whose labels are interval-based rather than named records.
- `app.py` was only additively edited for registration. The pre-existing employer-delete flow counts workers/cases but does not pre-count `a2_assignment`; the database FK still blocks deletion and the existing integrity handler shows the generic Bulgarian message. A friendlier integration-time precheck can be added after merge.
- `pipeline.py` and the case/stage machinery were not touched. If the SM pipeline later needs current-assignment state, it should read `a2_assignment` through a small query helper rather than duplicate date logic.
- No multi-firm data separation was implemented here; that remains in the synchro/access lanes and the orchestrator’s integration plan.

## Process and artifact notes

- No live database was modified; the demonstration used the copied database only.
- `demo-data/` is gitignored and was not committed.
- `pytest-a2-final.log` is a local verification artifact and is not to be committed.
- No server was left running by the demonstration; HTML was rendered through Flask’s test client.


## L1 report — Staff Management worker leasing (employer portal + operations)

Lane L1, branch `sm/leasing`, worktree `C:\lab\docautomate\wt-leasing`, base `15780d1`. Built in three stages,
portal first; each stage committed apart. Not pushed, not deployed. Design and the acceptance checklist with a
status per line: `docs/leasing.md`. The arithmetic contract: `docs/lease-calc.md`. One line per slice with how it
was measured: `PROGRESS.md`. Current state for whoever continues: `HANDOFF.md`. The fixes asked for by the
independent review are in the last subsection, „Review fixes“.

### Blockers

None. Nothing was written under `BLOCKED` in `HANDOFF.md`. Lane L2 was not running (operator note); this lane
built the three L2 files itself at the start of Stage 3 (`lease_calc.py`, `tests/test_lease_calc.py`,
`docs/lease-calc.md`), on this branch, as its own commit.

### Commits per stage

| Stage | Commit | One line |
|---|---|---|
| design | `4ad1615` | Leasing design: decisions, tables, derived statuses, security rules, acceptance checklist |
| 1 | `423a66d` | Leasing base: a3 tables and settings, the worker-data adapter, derived statuses, reservations |
| 1 | `3362cbc` | Leasing for staff (/leasing): clients, contracts with rates, links, portal profiles, approval |
| 1 | `dfbf0df` | Employer portal (/naem): link + e-mail code, catalogue cards/table, reservations |
| 1 | `8788ef8` | Leasing Stage 1 record: CHANGELOG, progress log, handoff |
| 2 | `e2f9869` | Leasing Stage 2 logic: assignments, hours, confirmations, ratings, extensions, daily notices |
| 2 | `0113603` | Leasing Stage 2 pages: board, hours, ratings for staff; „Работници при нас“ and hours in the portal |
| 2 | `b3c7dec` | Leasing Stage 2 record: CHANGELOG, design status, progress log, handoff |
| 3 | `87163a3` | lease_calc: payroll, invoice and margin arithmetic in Decimal (lane L2 job, done by L1) |
| 3 | `b465156` | Leasing Stage 3 logic: payroll, deductions and costs, invoices, payments, PDFs, reports |
| 3 | `f3ba03f` | Leasing Stage 3 pages: payroll, deductions, invoices, reports for staff; „Фактури“ in the portal |
| 3 | `ff90db4` | Leasing Stage 3 record and the L1 report: CHANGELOG, design status, progress log, handoff, REPORT.md |
| review | `1bdb8c7` … `d422ccf` | seven fix groups and a help follow-up (see „Review fixes“) |
| review | `08340f3` | Leasing review record: CHANGELOG, design status, progress log, handoff, REPORT.md |
| re-review | `6e082e4` | hours are checked and written under the write lock on every route |
| re-review | `370a4a9` | the annex of an issued invoice says „Данни за фактура № …“ |
| re-review | `f9aec25` | merge of `claude/project-thread-b8f5sx` (b1f5e43) into `sm/leasing` |
| re-review | (last commit) | re-review record: CHANGELOG, progress log, handoff, REPORT.md |

### Tests before and after

| When | Full suite (`.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider`) |
|---|---|
| Baseline at `15780d1` | 321 passed, 3 skipped (14:53) |
| After Stage 1 | 359 passed, 3 skipped (18:43) |
| After Stage 2 | 378 passed, 3 skipped (15:41) |
| After Stage 3 | 410 passed, 3 skipped (16:01) |
| After the review fixes | 427 passed, 3 skipped (21:50) |
| After the re-review items and the merge with the main line | 489 passed, 0 failed, 3 skipped in 23:08 (skipped: LibreOffice not installed, no monospace font, DOCAUTOMATE_PII_FILE not set) |

New test files: `tests/test_lease_status.py`, `test_lease_source.py`, `test_lease_portal.py`, `test_lease_help.py`
(Stage 1), `test_lease_ops.py` (Stage 2, 19), `test_lease_calc.py` (23) and `test_lease_pay.py` (9) (Stage 3),
plus one new test in `tests/test_portal.py`. Mutation checks (each gate broken on purpose, one at a time, with the
test that guards it run against the break): Stage 1 8/8 caught, Stage 2 7/7, Stage 3 12/12; the tree was restored
after each run. The console of every full run, the baseline included, shows a few „Windows fatal exception
0x800706be/0x800706ba“ lines from the existing Word/LibreOffice PDF tests; they do not fail any test.

### Acceptance checklist (docs/leasing.md §7, 61 lines from the spec)

56 done, 1 done in code, 2 partly, 2 not needed; none not done. The lines that are not plainly „done“:

| Line | Status | Why |
|---|---|---|
| A14 (pulled: names, birth date, citizenship, gender…) | done in code | the PC copy of the base has no citizenship and no gender filled, so the demo cards say „Свободен/а“ and show no country |
| A15 (documents status and validity) | partly | documents stage and the residence date („валидни до“) are shown; the base keeps no separate expiry for visa D and the work permit |
| A41 (notice before a visa or permit expires) | partly | notices watch the assignment end and the residence date only, for the same reason |
| A18, A19 (sync hourly, by API/Excel/link) | not needed | D1: one database read live through `lease_source.py`, no sync job — question Q1 |

### Shared files touched and why (additive)

| File | Stage | What and why |
|---|---|---|
| `docautomate/app.py` | 1 | register the two leasing blueprints and create the a3 tables, only where leasing is on (`lease_db.enabled()`, the Staff Management instance) |
| `docautomate/auth.py` | 1 | the portal's endpoints (`lease_portal.*`) pass the staff login check (the portal has its own link + code + cookie); a3 entity labels join „История на промените“ |
| `docautomate/help.py` | 1 | load the leasing help pages; list a page only where its endpoints are served (leasing pages not in Стаф Консултинг) |
| `docautomate/portal.py` | 1 | the main instance passes `/naem` (and only the portal's own cookie) to the Staff Management instance, whatever the chooser cookie says |
| `docautomate/templates/base.html` | 1 | the „Преотдаване“ menu item with its notice count and `lease.css`, only where leasing is on |
| `docautomate/mailer.py` | 1, 2 | `send` split into `deliver` + `sender_ready` (leasing mails employers, not only super users; same mail_log); `JOBS` so the daily leasing notices run in the existing once-a-minute loop |
| `docautomate/profiles.py` | 2 | the A2 assignment form refuses an overlapping assignment where leasing is on (spec 5.1); in Стаф Консултинг A2's rule „allowed and flagged“ stays |
| `requirements.txt` | 2 | `openpyxl` to read the filled Excel hours template (`xlsxwriter` only writes) — the only new dependency |
| `tests/test_portal.py` | 1 | one new test: `/naem` through the main instance with only the portal cookie passing (no existing test changed) |
| `CHANGELOG.md` | 1–3 | one entry per stage |
| `REPORT.md` | 3 | this section |

Not touched: `db.py`, `static/style.css`, any other shared file. Stage 3 touched no shared file besides
`CHANGELOG.md` and `REPORT.md`. The review fixes added lines to three more shared files (inserted only; `git diff --numstat ff90db4..HEAD`: 7/0, 13/0, 13/0):

| File | Review fix | What and why |
|---|---|---|
| `docautomate/profiles.py` | 1 | where leasing is on, the A2 assignment delete refuses an assignment with leasing hours or invoice lines, with the reason |
| `docautomate/app.py` | 1 | the same for the worker delete, checked before any of the worker's files are removed |
| `docautomate/help.py` | 6 | `LAYOUT_ENDPOINTS`: a menu entry that belongs to one feature is explained only where that feature's page is served (Стаф Консултинг no longer mentions „Преотдаване“) |

### Existing tests changed

None of the program's existing tests was changed. Within this lane's own files, the Stage 1 settings test takes
its form from a helper (`settings_form` in `tests/test_lease_portal.py`) because Stages 2 and 3 add settings the
form must post; its assertions are unchanged.

### Where the pages differ from the mockups

Rendered on a copy of the PC's `data-stafconsult` database: `demo-data/stage1/`, `stage2/`, `stage3/`
(gitignored), each page saved beside its mockup name (`mockup-1-…` to `mockup-7-…`).

- All portal pages: amounts and rates say „евро“ where the mockups say „EUR“ (the word the program already uses:
  the default currency in `app.py` `CASE_DEFAULTS`);
  a „?“ help button and a notice banner after an action (reserved, confirmed) that the mockups do not show.
- Mockups 1–2 (catalogue): cards and table are one page with a „Карти / Таблица“ switch; the status filter is a
  select plus a free-from date and „Покажи“; profession chips come from the professions actually set in the
  leasing profiles (singular, as typed); the table view has checkboxes to reserve several workers at once; the
  birth line says „роден/а“ with the date (setting: age instead).
- Mockup 3 (worker and reservation): the hold is 2 working days (spec 4.4; the mockups say 5 — Q2); previous
  employers generalised (setting — Q3).
- Mockup 5 (workers at our site): „Удължи“ opens a small form (new end date, note) inside the row; the request
  waits for staff approval.
- Mockup 6 (worked hours): the sentence „…часовете се смятат за приети“ appears only when the setting is on
  (default off — Q7); a table of the weeks with their own confirmation is added; a day grid per worker.
- Mockup 7 (invoices): the VAT column says „ДДС, евро“ (rows may carry different rates), not „ДДС 20%, EUR“;
  „Ставка по договора“ lists each position's rate instead of one price; the pro forma counter names the month
  with its year; the „Сумите са примерни…“ footnote is not shown; the PDFs carry no logo or colours (Q12).

### Not measured

- Live data: the demos ran on the PC's copy of `data-stafconsult` (48 workers); the live VM database (54 workers
  on 2026-12-03) was not opened. How the pages look with the live data is not measured.
- Browsers: pages were rendered through Flask's test client only (no browser on the operator's desktop); look on
  phones and in Safari not measured.
- Real mail: every mail path ran against a fake SMTP in the tests; no real mail was sent.
- PDF look and the Cyrillic font on the Linux VM (the code falls back to DejaVu Sans there): not measured; on
  Windows both PDFs render (200, `%PDF`), visual layout not reviewed by a person.
- An Excel hours file filled by a real employer: only this program's own template was round-tripped.
- Statutory amounts: none entered; every payroll figure in the tests and the demo comes from invented rates.
- Two staff users approving or numbering the same invoice at the same moment: since review fix 5 each step takes
  the write lock first and changes a status only from the one it read; a test checks the lock is taken and a
  stale status is refused. Two real processes at once: not measured.
- The daily notice job inside the real scheduler thread: the job function is tested; its timing in the loop is
  not.
- Speed with many workers, assignments and months: not measured.

### Open questions for the operator (each with the default built)

The operator answered on 2026-12-04 (turn 4); each item carries its status in italics, and „Turn 4“ at the end of this report has his words.

1. **Q1 — one database (D1).** *Turn 4: answered — see „Turn 4“ below.* The Staff Management instance is the spec's „current system“, so worker data is
   read live, never copied, and there is no sync job (A18, A19). Default built: read live through
   `lease_source.py` only; the leasing code never writes worker tables.
2. **Q2 — reservation hold.** *Turn 4: answered — see „Turn 4“ below (one point goes back to the operator, design C2).* Spec 4.4 says 2 working days, the mockups 5. Default: 2 (setting).
3. **Q3 — previous employers in the portal.** *Turn 4: answered — default confirmed (stays a setting, generalised).* By name (spec 4.5) or generalised (mockups). Default: generalised
   (setting).
4. **Q4 — which documents stages mean „ready“** (free / reservable). *Turn 4: answered — default kept (see „Turn 4“: his words describe „ready“, they do not name stages).* Default: „Пристигане България“, „Работещ“
   (setting).
5. **Q5 — employer of record on a leasing assignment.** *Turn 4: answered — see „Turn 4“ below.* Default: the setting is empty, so the worker's own employer
   in the base; staff can change it on the confirmation form.
6. **Q6 — visa D and work-permit expiry.** *Turn 4: answered — see „Turn 4“ below (design C3).* The base keeps only their issue dates. Default: notices watch the
   residence date („Срок на пребиваване“) only.
7. **Q7 — unconfirmed hours after the deadline.** *Turn 4: answer expected 2026-12-05; default unchanged.* Mockup 6 says they count as accepted; spec 5.4 says invoices
   come from confirmed hours. Default: off (setting); when on, only if the month is not disputed.
8. **Q8 — statutory values.** *Turn 4: answered — see „Turn 4“ below.* Contributions (employee, employer), income tax, minimum and maximum insurable
   income, VAT, and the pay/billing coefficients for overtime, night and holiday hours. Default: empty, and the
   payroll is not computed until they are typed in „Настройки“ (list in `docs/lease-calc.md`).
9. **Q9 — deductions that do not fit in the month's net.** *Turn 4: answer expected 2026-12-05; default unchanged.* Default: shown as „Неудържано“, not carried to the
   next month.
10. **Q10 — revenue in the margin report.** *Turn 4: still open; default unchanged.* Default: every invoice that is not cancelled, pro formas included, so a
    month shows before it is invoiced.
11. **Q11 — tax invoice numbers.** *Turn 4: still open; default unchanged.* Default: typed in from the accounting program; the setting „Номера на
    фактурите от програмата“ (off) lets the program number them (10 digits).
12. **Q12 — the invoice PDF.** *Turn 4: still open; default unchanged.* Default: a data document (pro forma or the tax invoice's data) and the hours annex,
    without logo; it is not the legal tax invoice. Mockup 7 asks for the logo and colours: the logo file and
    whether the PDF should become the tax invoice are needed.
13. **Q13 — cancelling an invoice.** *Turn 4: answered — see „Turn 4“ below (design C1).* The status „Анулирана“ exists in the table, but no page sets it (corrections
    belong to the accounting program). Default: no cancel button. For the office: once an invoice is approved, its month's hours cannot be corrected in the program until question Q13 (cancelling an invoice) is answered; until then the correction is made in the accounting program.
14. **Q14 — birth line in the portal.** *Turn 4: answered — default confirmed (the date).* Default: the date (setting: age).
15. **Q15 — hours confirmation deadline.** *Turn 4: answered — default confirmed (5 days).* Default: 5 days after the month (mockup 6: 05.12 for November).
16. **Q16 — the PC copy versus the live data.** *Turn 4: answered — see „Turn 4“ below.* The PC copy has no gender, citizenship or position filled; the
    live VM data was not looked at (see „Not measured“).

### Review fixes (independent review, 2026-12-04)

The review `leasing-L1-review.md` (outside the repo; verdict „merge after fixes“; 17 defects: 1 high, 4 medium,
12 low) came with a follow-up list of seven fix groups. All seven are built, one commit each, with the same rules
as the stages: additive changes to shared files, no existing test changed, Decimal only, Bulgarian text with help
entries, nothing pushed or deployed. The tests in the new `tests/test_lease_review.py` (17) were written first:
15 were run red for the reason the review gives, then the fix; the other two guard the side that must keep working
(a month with only a pro forma stays open to a change; the leasing instance still explains its menu item) and
passed before and after.

| Fix | Review | Commit | What changed | Before → after (measured) |
|---|---|---|---|---|
| 1 | #1 | `1bdb8c7` | the A2 assignment delete and the worker delete refuse a leasing assignment with hours or invoice lines (Bulgarian reason); trigger `a3_keep_worked_assignment` refuses every other path, cascades included; annex and margin report handle a line without its assignment | delete wiped the hours, annex and reports gave 500 → delete refused, hours kept; a line with no assignment gives the annex and the report (200, „(без назначение)“) |
| 2 | #2 | `f51ee57` | `lease_ops.check_hours` (the one gate for the staff grid, the Excel import and the employer) refuses days of a month whose invoice is approved or issued; the hours are frozen in `a3_invoice_hours` at approval and the annex is built from them | an issued month changed from 84 to 74 hours → change refused, 84 kept, the annex sums to the invoice's 84 |
| 3 | #3 | `897c465` | a non-regular hour type with neither an agreed rate nor a billing coefficient is a problem that stops the pro forma | overtime billed at the regular rate without a word → the pro forma stops and names the worker and the type; with a contract rate the line uses it |
| 4 | #4 | `b16d522` | the issued invoice's PDF is titled „Данни за фактура № …“ with the line „Данъчната фактура се издава от счетоводната програма.“ | „Фактура № …“ → the data title and line |
| 5 | #5 | `b2b384a` | `make_proforma`, `approve`, `record_tax_invoice` run under one decorator: `lease_reserve.begin` (BEGIN IMMEDIATE), rollback on a refusal or an error; status changes are conditional (`WHERE status=…`, rowcount checked) | read-then-write without a lock → the lock is taken first; a stale status is refused and nothing is written |
| 6 | #6, #7 | `06ca588` | the „Преотдаване“ menu help only where leasing runs (`help.LAYOUT_ENDPOINTS`); the portal's help holds only the portal's entries | Стаф Консултинг `/help` mentioned „Преотдаване“, the portal carried the staff menu („Synchro“) → neither |
| 7 | #8, #9, #10, #12, #15 (indexes) | `8245a01` | `fmt_eur` half-up and the portal price through it; bounds on the four portal security settings (page refuses, reads clamp); a new contact e-mail ends the link's sessions; one position key (trim, collapsed spaces, casefold) for every contract-rate lookup and the contract form's duplicate check; four indexes | 2,665 shown 2,66 → 2,67; attempts 0 or 1000 saved → refused; old sessions stayed → 403 after the change; contract rates typed „ готвач “ and „ГОТВАЧ“ missed for a „Готвач“ (no invoice lines) → used |
| help | — | `d422ccf` | the help says what fixes 2, 3, 4 and 7 changed; „Празно = 1“ at the billing coefficient had become false with fix 3 | false help text → corrected, with a test |

Tests after each fix (lease test files = `tests/test_lease_*.py`):

| After | Run | Result |
|---|---|---|
| fix 1 | lease files + `test_profiles.py` | 99 passed |
| fix 2 | lease files | 92 passed |
| fix 3, fix 4 | at the time `test_lease_review.py` + `test_lease_pay.py`; later the lease files on a clean export of each commit | 16 passed; 93 passed / 94 passed |
| fix 5 | lease files | 95 passed |
| fix 6 | at the time `test_lease_help.py` + `test_help.py`; later the lease files on a clean export of the commit | 7 passed; 98 passed |
| fix 7 | lease files | 104 passed |
| help follow-up | lease files + `test_help.py` | 110 passed |
| end | full suite | 427 passed, 3 skipped (21:50) |

Schema added (all `IF NOT EXISTS`, created at start where leasing is on): the trigger `a3_keep_worked_assignment`,
the table `a3_invoice_hours`, the indexes `ix_a3_invoice_hours_invoice`, `ix_a3_invoice_line_invoice`,
`ix_a3_invoice_line_assignment`, `ix_a3_payment_invoice`, `ix_a3_deduction_candidate`. An invoice approved before
the table existed has no frozen hours; its annex reads the live hours, which the month lock now keeps unchanged.

Existing tests changed: none.

Not done — outside the follow-up list, left for the operator:

- #8, second half: limit rates to at most 4 decimals on input.
- #11: a forwarded link can use up the link's codes for an hour; the limit stays per link.
- #13: the overlap rule covers every A2 assignment in Staff Management, not only leasing ones; existing overlapping
  rows on the live base would need their dates fixed before they can be saved. Not measured on live data.
- #14: the portal cookie is set `Secure` when the main instance forwards a request from the local network over
  plain http. Not measured in a browser.
- #15, first half: the staff menu badge computes the notices on every Staff Management page. Speed not measured.
- #16: the daily job runs just after midnight and marks the day before sending.
- Not new: the staff side of the whole program has no CSRF tokens (the portal has them).

Not measured for the fixes: two real processes writing at once; the trigger and the indexes on the live Staff
Management base (the branch is not deployed); the speed gain of the indexes.

### Re-review items and the merge (2026-12-04)

An independent re-review of `ff90db4..08340f3` gave the verdict MERGE (it measured 119 lease tests passed at
`08340f3`, and 15 of the 17 review tests failing on the old code) and asked for three more things, one commit each.

| Item | Commit | What changed | Before → after (measured) |
|---|---|---|---|
| 1 hours under the write lock | `6e082e4` | `lease_ops.save_hours`: BEGIN IMMEDIATE (`lease_reserve.begin`) before `check_hours`, the write in the same transaction, rollback on a refusal; the staff grid, the Excel import and the employer's grid save only through it, so no route can write hours outside the lock | an approval landing between the route's check and its write: approved, then "6" written into the approved month on 3 of 3 routes → the approval meets „database is locked“ and waits; the save goes through into the still-open month, 3 of 3 |
| 2 annex wording | `370a4a9` | `lease_pay.doc_name` names the document once; the invoice PDF's title and the annex's intro use it; the annex's words moved into `annex_doc` | „Хотел … · фактура № 0000000777“ → „Хотел … · Данни за фактура № 0000000777“ |
| 3 merge | `f9aec25` | `git merge claude/project-thread-b8f5sx` (b1f5e43) into `sm/leasing`, inside wt-leasing only | see below |

The test for item 1 (`test_r1_an_approval_landing_between_the_check_and_the_write_never_gets_hours_into_its_month`)
runs once per route; it lets the route's own check run, then approves the invoice on a second connection with a 200
ms busy timeout, then lets the route write. For the employer route the month counts as accepted through the Q7
setting (deadline passed), because a confirmed month is already closed to the employer. Lease test files after
item 1 and after item 2: 108 passed each.

Merge of the main line (15780d1 → b1f5e43, 17 commits: the light grid in Справки, the visa D form in Russian,
Застраховки, the apostille status, the status cards). Files changed on both sides: `CHANGELOG.md`,
`docautomate/app.py`, `docautomate/help.py`, `docautomate/templates/base.html`.

| File | Conflict | Resolution |
|---|---|---|
| `docautomate/app.py` | yes | both sides added a registration after `profiles.register`: kept the leasing blueprints (only where LEASING is on) and the main line's unconditional `insurance.register(app)`, both unchanged, one after the other |
| `CHANGELOG.md` | yes | both sides added dated sections at the top: kept every entry of both — the leasing entries first (unreleased work of this branch), then the main line's, then the shared history; checked that no line of either side is missing |
| `docautomate/help.py` | no (merged on its own) | checked: the main line plus exactly this branch's added lines (`LAYOUT_ENDPOINTS`, `_layout_served`, `_served`, the `lease_help` import) |
| `docautomate/templates/base.html` | no (merged on its own) | checked: the main line plus exactly this branch's added lines (the `lease.css` link and the „Преотдаване“ menu item, both only where leasing is on) |

The main line changed no requirements file; its new modules (`apostille`, `insurance`, `pdf_overlay`) import in this
lane's venv. Nothing was pushed; `claude/project-thread-b8f5sx` and the live tree were not touched (the merge into the
main line is the operator's step after review).

Full suite after the merge (HEAD `f9aec25`, `.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider -rs tests`):
489 passed, 0 failed, 3 skipped in 23:08 (skipped: LibreOffice not installed, no monospace font, DOCAUTOMATE_PII_FILE not set). Log: `demo-data/merge-full-suite.log`.

For the office: once an invoice is approved, its month's hours cannot be corrected in the program until question Q13 (cancelling an invoice) is answered; until then the correction is made in the accounting program.

Still not measured:
- two real processes writing at once (the item 1 test uses two connections in one process; SQLite's lock is the same
  file lock, but no second process was run);
- the trigger `a3_keep_worked_assignment` and the new indexes on a copy of the live database;
- the visual layout of the PDFs (rendered, 200 and `%PDF`, never looked at by a person).

### Turn 4 — the operator's answers (2026-12-04)

The 16 open questions above went to the operator (Xel) in Bulgarian. His words, as they reached this lane, and
where each is handled. His words win over any reading of them; where they can be read two ways the question goes
back to him in `docs/leasing-turn4-design.md`.

| Q | His words | Handled |
|---|---|---|
| Q1 | `GDPR.` `потвърждавам`; aloud: „yes I confirm exactly, no synchronization, it's an entirely separate database“ | confirmed; personal data per portal page in „Personal data in the portal (Q1, GDPR)“ below |
| Q2 | `2 дни е лош ПРИМЕР. резервацията е плаваща според нуждите на работодателя, но в 99%% е изпитатален срок = например 3 месеца + безсрочен след това` | two readings; design C2, question back to him |
| Q3 | `настройка` | stays a setting; default (generalised) unchanged |
| Q4 | `свободен/може да се резервира` | default stages kept; his words say what „ready“ means, not which stages — asked again in the design |
| Q5 | `този който плаща осигуровките` | B2 |
| Q6 | `базата да показва и пази всички срокове` | design C3 (worker tables belong to the main program) |
| Q7 | `утре ще знам` | answer expected 2026-12-05; default unchanged |
| Q8 | `full fetch from the web. these are all standard` | B1 |
| Q9 | `утре ще знам` | answer expected 2026-12-05; default unchanged |
| Q10, Q11, Q12 | (no answer) | still open; defaults unchanged |
| Q13 | `нужен е. да се интегрира премислено със всички последствия и отразяване по всички бази данни` | design C1 |
| Q14 | `дата` | default confirmed |
| Q15 | `5` | default confirmed |
| Q16 | `????? на паспорта пише ПОЛ` | B3 |

### Personal data in the portal (Q1, GDPR)

Read from the code at `92e98d5`; no code changed for this section. The portal shows only the workers its link
names (by profession or one by one, `lease_portal._visible`), and every reservation, assignment, hours and invoice
route filters by the signed-in employer: another employer's id answers 404.

**What the employer sees or takes away, per page**

| Page or export | Worker data in it |
|---|---|
| `/naem/` „Работници“ (the list) | name in Latin letters (`—` if empty), initials, birth (default setting `birth_display` = date: „роден/родена 12.03.1994“; or the age), profession, citizenship (country name), status and free-from date, photo, average rating, previous leasing employers (a generalised label by default; the real name if `previous_employer_display` = name) |
| `/naem/rabotnik/<id>` (one worker) | all of the above, plus arrival date, „documents valid to“ (month and year of the residence permit), in Bulgaria since (month and year), experience, languages, video link, work before Bulgaria (employer, position, place, years — the free-text description and its source are left out), per previous leasing assignment: position, period, hours worked, stars and the employer's comment (unless staff hid it) |
| `/naem/rabotnik/<id>/snimka`, `/cv` | the photo and the CV file uploaded in leasing (`a3_worker`, files in `DATA_DIR/lease/`) |
| `/naem/rezervacii` | name (Latin), initials, profession, free-from, arrival, the reservation's dates, length and status |
| `/naem/pri-nas` | name, position, site, start and end, hours this month, total hours, the rating and comment this employer gave |
| `/naem/chasove`, `/naem/chasove/<id>` | name, position, site, start and end, hours per day and hour type |
| `/naem/fakturi` | no worker data (rates per position, invoice sums and due dates) |
| `faktura-<month>.pdf` | per line: worker name, position, hour type, hours, rate, amount |
| `chasove-<month>.pdf` | worker name, hours per day and hour type |
| mails to the employer (`lease_mail_notice`, `lease_mail_rate`) | worker name and position (assignment ending; please rate) |

Never shown: passport number, phone, address, ЛНЧ, the Cyrillic name, the pay rate. Guards: the `Worker` record
has no field for passport, phone, address, ЛНЧ, residence address or notes (`tests/test_lease_source.py`); the
values in `SECRETS` are checked absent on the list, the worker pages and the reservations
(`tests/test_lease_portal.py::test_portal_pages_never_show_a_forbidden_field`) and on `/pri-nas`, `/chasove`,
`/chasove/<id>` (`tests/test_lease_ops.py`). `/naem/fakturi` and the two PDFs are tested only for answering their
own employer alone (`tests/test_lease_pay.py`); their worker fields above are read from `lease_pay.invoice_doc` and
`annex_doc`, not checked by a test.

One gap found: the list, the worker page and the reservations use the Latin name only; `/pri-nas`, `/chasove`, the
two PDFs and the two mails use the Latin name, else the Cyrillic one (`lease_ops.assignments`: `name_lat or
name_cyr`). A worker with no Latin name would show the Cyrillic name there. On the PC copy
(`demo-data/stafconsult-copy.db`, 48 workers) every worker has a Latin name, so it does not happen there (measured
2026-12-04); the live base: not measured. Not changed (B4 is record-only): question C7 in the design.

**Does leasing copy or write the worker's personal data?**

- The worker register — `candidate`, `country`, `attachment`, `a1_case_progress`, `a2_employment_history`,
  `status_history`, `sync_state` — is never written by any `lease_*.py`, and only `lease_source.py` reads it. Guard:
  `tests/test_lease_source.py::test_only_lease_source_reads_the_worker_tables_and_no_leasing_module_writes_them`
  (scans the SQL of every `lease_*.py`).
- It is not true that leasing copies nothing. On purpose:
  1. `a3_invoice_line.worker` and `a3_invoice_hours.worker` keep the worker's name (Latin, else Cyrillic) and the
     position as they were when the pro forma was made / the invoice approved — an issued invoice must not change
     when the register changes.
  2. `audit_log` (the main program's „История на промените“) gets labels like „№ 12 Ramesh Kumar — client, dates“
     for reservation, assignment and hours changes (`lease_reserve._label`, `lease_ops.label`), as the main
     program's own changes do.
  3. `a2_assignment` (the main program's table of who works where, from–to, position): leasing inserts a row when a
     reservation is confirmed (`lease_reserve.confirm`) and moves its end date when an extension is approved
     (`lease_ops.extend`). Assignment data, not identity data.
- Leasing also creates its own data about each worker, which is personal data because it is about a named person:
  `a3_worker` (profession, experience, languages, video link, photo, CV, hidden/inactive and the reason), the photo
  and CV files, `a3_reservation`, `a3_assignment` (termination), `a3_hours`, `a3_hours_period` (a dispute note may
  name a worker), `a3_rating` (stars, the employer's comment), `a3_extension`, `a3_deduction` and `a3_cost` (with
  notes). Payslips are worked out when the page opens and are not stored.

**„An entirely separate database“ against what is built.** The leasing tables (`a3_*`) are in the Staff Management
instance's own database file (`data-stafconsult`), beside that instance's worker tables, and read them live: no
synchronisation and no copy of the register. That file is separate from the other instance's (`app\data`). They
are not a database separate from the worker tables. Nothing restructured; said in the final message of turn 4.

### Turn 4 — results (2026-12-04)

| Item | Commit | What | Measured |
|---|---|---|---|
| A | `63b3fe4` | his answers recorded per question | — |
| B1 (Q8) | `645817b` | the statutory values in force on 2026-12-04 are the defaults behind „Настройки“; a typed value is never replaced | red 2 failed (empty settings; „не може да се смята“) → green; `t4-b1-*.log` |
| B2 (Q5) | `bbbefbd` | employer of record named „Работодател по трудов договор (плаща осигуровките)“; behaviour kept | red 1 failed on the old wording → green; `t4-b2-*.log` |
| B3 (Q16) | `92e98d5` | sex and citizenship: leasing reads the fields the passport reader fills; the gap is the SM batch import and no passport read | guard passes before and after; a wrong read makes it fail; `t4-b3.log` |
| B4 (Q1) | `6ce302c` | „Personal data in the portal (Q1, GDPR)“ above | `test_lease_source.py` 4 passed; PC copy 0/48 without a Latin name |
| C | `d16752c` | `docs/leasing-turn4-design.md`, C1–C8, design only | — |

**B1 sources** (each value with act, article, URL and dates in `docs/lease-calc.md` §4.2): Държавен вестник бр.
68/2026 (Закон за бюджета на ДОО за 2026 г., Закон за бюджета на НЗОК за 2026 г.) on dv.parliament.bg; КСО as
published by НОИ (nssi.bg, consolidated to ДВ бр. 79/2024); НАП's 2026 handbook sheet and pages on insurable income,
income tax, VAT and the minimum wage (nra.bg); НОИ's page on the income limit from 1.08.2026 (noi.bg); ЗЗО and the
2026 budget motives by НЗОК (nhif.bg); the Labour Code by МТСП (mlsp.government.bg, consolidated to ДВ бр. 62/2022);
НСОРЗ by ГИТ (gli.government.bg). Assumptions listed there: work accident 0,5 % for activity 78; billing
coefficients equal to the pay coefficients. minfin.bg refuses automated fetching and was not used.

**Tests.** New: `tests/test_lease_turn4.py` (5). Lane test changed: `tests/test_lease_pay.py`, the test that the
payroll waits for the rates now empties one rate first (rates have defaults now). The nine lease files one at a time:
113 passed (calc 23, help 2, ops 19, pay 9, portal 22, review 20, source 4, status 9, turn4 5), logs
`demo-data/t4-final-lease/`. Full suite once: 494 passed, 0 failed, 3 skipped in 31:15 (before turn 4: 489 passed, 3 skipped; +5 = test_lease_turn4.py; ran beside the demo seed, hence slower), log `demo-data/t4-final-full.log`.

**Not measured in turn 4.** The live base (54 workers on the VM) — every count here is the PC copy (48); the values
against a payroll made by an accountant; minimum insurable income per profession and per day, night work, rest-day
and holiday overtime (not modelled); the amendments of КСО and the Labour Code after the consolidated texts, article
by article; the 2027 minimum wage in the State Gazette; the portal invoice page and the two PDFs against the
forbidden fields (no test); two real processes writing at once; the trigger and indexes on a copy of the live base;
the PDFs' look.

### After turn 4 — the worker's card made interactive (2026-12-05)

The operator asked in the chat for the card to be „real interactive module, video, data, cv, history“, confirmed
the design („Yes, build it“) and placed it on the portal, not the office („on the webpage not in the administrative
tool“): the planned office preview was dropped. Design in `docs/leasing.md` („The worker's card in the portal“).

| What | Where |
|---|---|
| the video plays inside the card: YouTube privacy player, or the browser's player for a video file; other links stay a button | `lease_portal.video_link`, `video_embed`, `lease_portal_worker.html` |
| the page's security policy opens for that one source only (`frame-src` or `media-src`); every other portal response unchanged | `lease_portal._headers` |
| the CV opens inside the card (`/naem/rabotnik/<id>/cv/view`, framable only by the portal itself); download unchanged | `lease_portal.cv_view` |
| the photo opens large; work before Bulgaria newest first | template, `lease.css`, `lease_source.cv` |
| a stored address that is not https, carries a user or password, or has a bad host name is not shown at all | `video_link` (before: a `javascript:` row became a link) |

Consequences said plainly: a YouTube video on a card tells YouTube the portal's address (origin only, never the
token or the page path) — YouTube asks embedding pages to send it (from its embed rules; not measured here); a video file on another server is fetched by the
employer's browser from that server. Measured: `tests/test_lease_card.py` red 6 failed / 2 passed → 8 passed;
mutation check 7 of 7 caught; lease files 121 passed; `test_help.py` 5 passed; full suite 502 passed, 0 failed, 3 skipped in 21:20 (before: 494 passed; +8 = tests/test_lease_card.py). Not
measured: playback and the PDF on a real screen (the server's answers were checked, not the browser's display);
phones (an iPhone shows only the first page of a PDF inside a page — the download stays).

### After turn 4 — five fixes from the operator's look at the demo (2026-12-05)

The operator looked at the demo over the public link and asked (screenshot of giant radio buttons on
`/leasing/links/<id>`): an upload or way to open the actual contract, editable deductions, PDFs in a new tab, and
„once proforma paid – click to issue the invoice“. Designs were proposed in the chat and approved („Yes, build 1–5“).
Design notes in `docs/leasing.md` („The operator's five fixes of 2026-12-05“).

| # | What | Where | Commit |
|---|---|---|---|
| 1 | radio buttons sized like checkboxes (shared `style.css` resets only checkboxes); measured 186×38 / 33×38 → 16×16 | `lease.css` | `7b7cda1` |
| 4 | invoice and hours PDFs open in a new tab, office and portal | `lease_invoice.html`, `lease_portal_invoices.html` | `bc746f3` |
| 2 | signed contract as a PDF; newest opens in a new tab, older kept; each upload journaled; office only | `a3_contract_file`, `lease_admin.contract_file*` | `7e819e7` |
| 3 | change a deduction or cost; a monthly deduction with passed months splits at a chosen month (≥ this month), so passed payroll months keep their amounts; delete only while no month has passed | `lease_admin.deduction_edit`, `deduction_delete` | `b259d36` |
| 5 | payments on an approved pro forma; „Издай фактура“ at the top once paid; portal „Платена“; home reminder; „За плащане“ and the unpaid report still count issued invoices only | `lease_pay.add_payment`, `paid_proformas`, `lease_notify.staff_notices` | `3c69e85` |

Consequences said plainly: a contract file stays on disk when a newer one replaces it (by design — older versions
are kept); nothing deletes contract files. „A month has passed“ means it is before the current calendar month: the
program does not freeze payroll months, so this date rule is the guard. A payment recorded on a pro forma is not
in the portal's „За плащане“ until the invoice is issued. The shared `style.css` gap (radio buttons) is left to the
main program's owner.

Measured: each new test file failed before its change and passes after; help sweep mutations caught 2 of 2. Lease
files one by one: 141 passed, 0 failed (14 files; test_help.py 5 passed). Full suite: 522 passed, 0 failed, 3 skipped in 26:41 (before: 502 passed; +20 = the four new test files). Demo over the public link (invented data): сървърът е пуснат наново на новия код; през линка: правилото за радио бутоните идва от lease.css, PDF връзките (офис и портал) са с нов раздел, качен измислен договор се отваря в браузъра (application/pdf, inline), удръжка от 2026-10 предлага „Промяната важи от“ = 2026-12 без „Изтрий“, записано измислено плащане 1 032,00 по проформата → горе „Издай фактура“, напомняне на началната страница, в портала „Платена 05.12“; фактурата не е издадена – оставена за Xel. Not measured:
phones; the browser's display of the PDFs; a legal deadline for the invoice after an advance payment (for the
accountant).

### After turn 4 — a refused pro forma says why (2026-12-05)

The operator tried „Нова проформа“ for Ресторант Бета, November 2026 and December 2028, and got „Няма часове за този
месец“ every time. Investigated before any change: the message came from `lease_pay.make_proforma` when no line is
billable; in the demo Бета's only leasing assignment ran 19.01–30.04.2026 with hours January–April (a copy of the demo
database: 2026-03 and 2026-04 gave 176 h each, 2026-11 and 2028-12 nothing). The data was right; the message gave no
reason and no way to find a month that works. Design approved („Yes, build it“):

| What | Where |
|---|---|
| the refusal names the cause (no leasing worker that month / workers without hours, with a link to the hours) and the employer's other months with hours and no invoice | `lease_pay.no_hours_reason`, `months_to_invoice` |
| the refused form stays on the page with the employer and month chosen | `lease_admin._invoices_page`, `invoice_new` |
| „Чакат проформа“: finished months with hours and no pro forma or invoice (a cancelled one does not count), one button each | `lease_invoices.html` |
| the help page of the invoices list also answers for the refused form (rendered by the POST route) | `lease_help.staff(also=…)` |

Consequence said plainly: the list is checked month by month with the same assignments and hours a pro forma reads,
so it never offers a month the pro forma would refuse as empty; a month whose rates are missing is still offered and
the pro forma then names the missing rate. In the demo the list also shows the invented history months (Бета
January–April, Хотел Алфа May–October 2026): they have hours and were never invoiced. The leasing sub-menu now lights its tab on the refused page („Фактури“) and on the deduction edit page
(„Заплати“): `_lease_nav.html`, outside this lane's file list, edited with the operator's approval („Yes, edit it“),
`2793e44`; a test checks that every leasing office page of the help sweep lights exactly one tab (5 pages failed
before, none after); lease files 147 passed, 0 failed (15 files; test_help.py 5 passed); full suite 528 passed, 0 failed, 3 skipped in 27:21 (before: 527; +1 = the menu test). Measured: `df5c4c9`; new tests 5 red → 5 green; lease files 146 passed, 0 failed (15 files; test_help.py 5 passed); full suite 527 passed, 0 failed, 3 skipped in 26:49 (before: 522; +5 = tests/test_lease_invoice_months.py). Demo: Sunita Rai е при Ресторант Бета от 01.11.2026 с 168 ч за ноември. През линка: „Направи проформа“ за Бета, декември 2028 → „Ресторант Бета ООД няма работник по преотдаване през Декември 2028. Месеци с часове без фактура: Януари 2026, Февруари 2026, Март 2026, Април 2026, Ноември 2026.“; декември 2026 → „има работници … (Sunita Rai), но за месеца няма въведени часове“ с връзка към часовете; изборът остава; „Чакат проформа“ показва 11 месеца (измислената история на Бета и Хотел Алфа плюс ноември на Бета); отказите не записват нищо. Проформата за Бета, ноември 2026 не е направена – оставена за Xel.

### After turn 4 — a preview link for prospects (2026-12-05)

The operator asked how a potential employer gets a link to the worker cards. Today none can: a link is made only
for a signed contract and works only while it is signed. Design `docs/leasing.md` §10 („Yes, write it up“), built
with its defaults („Build with defaults“), `4286016`:

| What | Where |
|---|---|
| „Линк за преглед“ on a draft contract; 14 days by default, at most 30 (two settings) | `lease_admin.link_new`, `lease_db.preview_until` |
| one rule for both kinds: full → signed, preview → draft and up to its end date; the flag is read by name | `lease_portal.link_usable` |
| a preview reaches only the worker list, the worker page, the code pages and „изход“; every other portal page answers 403 | `lease_portal._gate`, `PREVIEW_OK` |
| the short card: first name and initial, age, no photo, CV, video, work before Bulgaria, comments, hours; firm names never | `lease_workers.portal_cards(preview=…)` |
| the offered price from the draft's rates; a contact line from the settings | `lease_portal_worker.html`, `portal_contact` |
| signing or terminating stops the previews and ends their sessions, with a journal line | `lease_admin._stop_previews` |
| a mail of its own | `lease_mail_preview.html` |
| the client list counts the links that work today by the same rule; a working preview is shown apart (before, an expired full link was counted) | `lease_admin.clients`, `lease_clients.html` |

Existing test changed: `tests/test_lease_portal.py::settings_form` (the helper that posts every setting of the settings page) gained the four new settings; without them the page refuses the form, as it refuses any missing number setting.
Measured: tests/test_lease_preview.py 9 red → 9 green; four deliberate breaks each caught; lease files 156 passed, 0 failed (16 files; test_help.py 5 passed);
full suite 537 passed, 0 failed, 3 skipped in 32:22 (before: 528; +9 = tests/test_lease_preview.py). Demo: over the link: a new invented firm Хотел Гама ЕООД, a draft „Оферта 12/2026“ with rates 12.50 / 12.00 / 11.50; „Линк за преглед“ until 19.12.2026; after the code the menu is only „Работници“, the header says „Преглед до 19.12.2026“, 4 cards with short names and ages, 0 reserve buttons; the worker page shows the status and „Цена по оферта 12,50 евро/час без ДДС“, no photo, CV or video; reservations, invoices, the photo and a reserve POST answer 403; the client page says „преглед до 19.12.2026“; the client list says „0 + 1 за преглед“. Found on the demo and fixed
before the measured runs: the preview page printed „свободен от“ with the earliest reservation day for a worker
still preparing documents; it now shows the status line only. Not checked: the legal question (for the lawyer).

### After turn 4 — the link generator redesigned (2026-12-11)

The operator: „staff mngmt leasing module link generator brought to perfection … designed, executed, verified …
in a single sweep“. Design `docs/leasing.md` §11. The illness: a link's state was worded in three templates by three
copies of the rule, and the contract page said „активен“ for a link that no longer worked.

| What | Where |
|---|---|
| one state wording on top of `link_usable`; green exactly when the link works | `lease_portal.link_state` |
| one list of links for the contract and the client page (kind, state, who it sees, e-mail, settings) | `lease_links_list.html`, `lease_admin._link_rows` |
| where the next link goes, said before „Генерирай линк“ | `lease_admin._delivery` |
| the hand-over card: „Копирай“, the delivery line, „Напиши имейл“ (subject, text, link), „Какво следва“ | `lease_link_created.html`, `lease_admin._link_mail` |
| link settings: fact cards, a waiting code shown large, three tiles, profession chips, worker search and count | `lease_link.html` |
| styles only from the theme tokens, prefixed `lk-`; staff-side leasing rules with fixed colours moved to tokens | `static/lease.css` |

Merged first: the live branch's LFX1 fixes (`60680fc`, `7e9b091`), conflicts kept from both sides (`lease_portal.py`
`_portal_globals`, `lease_portal_base.html`, `lease_portal_workers.html`); merge commit `c41a834`, redesign `d6f1af6`.
Existing test changed: `tests/test_lease_preview.py` looked for the client page's old words „преглед до …“; it now
checks the shared list's row (`>Преглед<`, „Работи до …“).
Measured: tests/test_lease_links_ui.py 4 red → 4 green; full suite 558 passed, 0 failed, 3 skipped in 25:23 (before: 537; +17 = tests/test_lease_lfx1.py from the merge, +4 = tests/test_lease_links_ui.py). Browser: the demo at 1280 and 375 px, and a
local copy of `sm/kompas` (the server's design) in light and dark mode; what was found and fixed is in §11.5.
Not ours, reported: in Компас's dark mode every form field of the program is white with pale text (`style.css`
`input, select, textarea { background: #fff }` on `sm/kompas`).
Not done here: merging into the line the server runs and deploying — the operator's step under this lane's rules.
