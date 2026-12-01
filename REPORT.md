# A2 report — worker profiles and employment chain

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
