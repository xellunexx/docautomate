# PROGRESS — lane L1 (leasing), branch `sm/leasing`

One line per slice: what works now and how it was measured.

- 2026-12-04 Step 0: worktree clean at 15780d1, no HANDOFF.md, `sm/lease-calc` has no commits beyond 15780d1 (L2 not running — L1 builds the L2 files at Stage 3 per operator note). `.venv` made with Python 3.12.10 from `requirements-dev.txt` + `requirements-ocr.txt`. Baseline full suite: **321 passed, 3 skipped in 893.32s (0:14:53)**; 12 LibreOffice "Windows fatal exception" console lines (known noise). Log: `demo-data/baseline.log` (gitignored).
- 2026-12-04 Design: `docs/leasing.md` (decisions, spec objects → tables, derived status table, URL map, settings, security rules, acceptance checklist A1–A61).
- 2026-12-04 Stage 1 slice "base + statuses": `lease_db` (a3 tables, settings), `lease_source` (only reader of worker data), `lease_status` (derived statuses, working days, periods). `test_lease_status.py`, `test_lease_source.py` green.
- 2026-12-04 Stage 1 slice "staff side": clients, contracts + rates, links (make / suspend / resume / renew), portal profiles (photo re-encoded, CV must be PDF), reservations approval → `a2_assignment` + `a3_assignment`, overlap refused, settings (super only), help. Help sweep `test_lease_help.py` green.
- 2026-12-04 Stage 1 slice "portal": link + mail code + own cookie, catalogue A/B, worker page, reserve one/many, preliminary, „Моите резервации“, cancel. `test_lease_portal.py` 22 green; `/naem` through the main instance (`test_portal.py` new test) green.
- 2026-12-04 Stage 1 mutation check: 8 security gates broken one at a time, 8 caught (scratchpad `mutate.py`).
- 2026-12-04 Stage 1 demo on a copy of the PC's `data-stafconsult` DB (`demo-data/stage1/`): all 6 pages 200. Found: reserved worker lost its expected arrival on „Моите резервации“ („Пристига скоро“) → fixed in the class (`states(with_holds=False)` for pages about reservations, portal and staff); after: „Пристига ~18.01.2027“. Data fact: the PC copy has 48 workers with no gender, citizenship or position filled, so cards say „Свободен/а“, no country, profession only where the leasing profile sets it.
- 2026-12-04 Stage 1 full suite: **359 passed, 3 skipped in 1123.99s (0:18:43)** (baseline 321 passed, 3 skipped); 11 LibreOffice console lines (noise). Log: `demo-data/stage1-suite.log`.
