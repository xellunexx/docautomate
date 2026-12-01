# A1 REPORT — Staff Management document pipeline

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
