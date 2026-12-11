# HANDOFF — lane L1 (leasing), branch `sm/leasing`

Current state for whoever picks this up. Kept current at the end of each slice.

## BLOCKED

Nothing blocked so far.

## Where things are

- Design and acceptance checklist: `docs/leasing.md` (§7 status per line, §8 status per stage).
- One line per slice with how it was measured: `PROGRESS.md`.
- Code: `docautomate/lease_*.py`, `docautomate/templates/lease_*.html`, `docautomate/static/lease.css`; tests `tests/test_lease_*.py`.
- Demo (gitignored, never committed): `demo-data/` — `stafconsult-copy.db` (copy of the PC's `app/data-stafconsult/docautomate.db`, made read-only), `demo_stage.py <n>` renders the pages into `demo-data/stage<n>/` beside the mockup names, `page_text.py` prints their words.
- Own venv: `.venv` (Python 3.12.10). Full suite: `.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider` (~23 min).

## Stage status

- Stage 1 (portal): built, full suite 359 passed / 3 skipped, committed (5 commits, see `git log`).
- Stage 2 (assignments and hours): built, full suite 378 passed / 3 skipped, committed (3 commits, see `git log`).
- Stage 3 (pay and invoices, incl. the L2 files `lease_calc.py`, `tests/test_lease_calc.py`, `docs/lease-calc.md`): built, tested, committed (see `git log`); full suite in PROGRESS.md.
- Review fixes (independent review `leasing-L1-review.md`, outside the repo): fix groups 1–7 and a help follow-up, 8 commits `1bdb8c7`..`d422ccf`; full suite 427 passed, 3 skipped (21:50). Review items outside the fix list are open (REPORT.md, „Review fixes“).
- Re-review (verdict MERGE): item 1 hours under the write lock `6e082e4`, item 2 annex wording `370a4a9`, item 3
  merge of `claude/project-thread-b8f5sx` (b1f5e43) into `sm/leasing` `f9aec25` (conflicts: `app.py`, `CHANGELOG.md`).
  Full suite after the merge: 489 passed, 0 failed, 3 skipped in 23:08 (skipped: LibreOffice not installed, no monospace font, DOCAUTOMATE_PII_FILE not set).
- For the office: once an invoice is approved, its month's hours cannot be corrected in the program until question Q13 (cancelling an invoice) is answered; until then the correction is made in the accounting program.
- Not measured: two real processes writing at once; the trigger and the indexes on a copy of the live database; the
  visual layout of the PDFs.
- Turn 4 (the operator's answers, 2026-12-04): part A `63b3fe4`; B1 `645817b` statutory defaults (sources in
  `docs/lease-calc.md` §4); B2 `bbbefbd` „плаща осигуровките“; B3 `92e98d5` sex and citizenship traced (gap is
  upstream); B4 `6ce302c` personal data per portal page (REPORT.md); part C `d16752c` `docs/leasing-turn4-design.md`
  (C1–C8, design only, waiting for his answers). Lease files 113 passed; full suite 494 passed, 0 failed, 3 skipped in 31:15 (before turn 4: 489 passed, 3 skipped; +5 = test_lease_turn4.py; ran beside the demo seed, hence slower).
- Next, only after the operator answers Part C: build the approved items (C1, C2, C4, C7, C8 and the leasing half
  of C3/C6 are in this lane's files; the main-program half of C3 and C6 (б) is not).
- 2026-12-05: the worker card in the portal is interactive (video, CV in the card, large photo, history newest first); `tests/test_lease_card.py`; full suite 502 passed, 0 failed, 3 skipped in 21:20 (before: 494 passed; +8 = tests/test_lease_card.py).
- 2026-12-05: the operator's five fixes („Yes, build 1–5“): 1 `7b7cda1`, 4 `bc746f3`, 2 `7e819e7`, 3 `b259d36`, 5 `3c69e85` — radio buttons, PDFs in a new tab, the signed
  contract as a file (new table `a3_contract_file`), changing deductions/costs (past months keep their amounts),
  payments on the approved pro forma with „Издай фактура“. Lease files 141 passed, 0 failed (14 files; test_help.py 5 passed); full suite 522 passed, 0 failed, 3 skipped in 26:41 (before: 502 passed; +20 = the four new test files). Open for the
  accountant: whether a legal deadline applies to issuing the invoice after the pro forma is paid (not shown, not
  checked). Shared `style.css` still sizes a radio button like a text field for any future non-leasing page.
- 2026-12-05: a refused pro forma says why and „Чакат проформа“ lists the months to invoice (`df5c4c9`); lease files
  146 passed, 0 failed (15 files; test_help.py 5 passed); full suite 527 passed, 0 failed, 3 skipped in 26:49 (before: 522; +5 = tests/test_lease_invoice_months.py). The operator approved editing `_lease_nav.html` (outside the lane's file list):
  `2793e44` lights „Фактури“ on the refused pro forma and „Заплати“ on the deduction edit page; lease files 147 passed, 0 failed (15 files; test_help.py 5 passed);
  full suite 528 passed, 0 failed, 3 skipped in 27:21 (before: 527; +1 = the menu test).
- 2026-12-05: a preview link for prospects, built with the defaults (operator: „Build with defaults“), `4286016`:
  `docs/leasing.md` §10. Lease files 156 passed, 0 failed (16 files; test_help.py 5 passed); full suite 537 passed, 0 failed, 3 skipped in 32:22 (before: 528; +9 = tests/test_lease_preview.py).
  The legal question (showing workers' data to a company that signed nothing) is for the agency's lawyer (not checked).
- 2026-12-11: the link generator redesigned (operator: „brought to perfection … in a single sweep“), `docs/leasing.md` §11:
  one state wording (`lease_portal.link_state`), one list (`lease_links_list.html`), a hand-over card with „Копирай“ and
  „Напиши имейл“, new link settings. The live branch's LFX1 fixes merged in first (merge commit `c41a834`, redesign `d6f1af6`).
  Checked in a browser on this branch and on a local copy of `sm/kompas` (what the server runs), light and dark.
  Full suite 558 passed, 0 failed, 3 skipped in 25:23 (before: 537; +17 = tests/test_lease_lfx1.py from the merge, +4 = tests/test_lease_links_ui.py). Open, not ours: Компас's `style.css` paints every form field white in dark mode.
- Final: the branch is ready for the operator's review. The merge into `claude/project-thread-b8f5sx` and anything in
  the live tree are the operator's step; this lane does neither. The lane STOPS here.

- 2026-12-11 SHIPPED on the operator's order („Yes, ship it“; an exception to the rules below, for this release only):
  the server now runs branch `sm/kompas-leasing` (`52ca28a` = `sm/kompas` 525f1cf + this branch at `de997b4`; record
  `50916da`, worktree `C:/lab/docautomate/wt-ship-links`). Backups `data/code-backups/*-before-links-20261211-165406.*`.
  New leasing work should start from `sm/kompas-leasing`, not from `sm/leasing` alone (the server has Компас).

## Rules this lane keeps

No push, no deploy, no tenderops/staffconsult connection, no real mail, nothing written to `app\` or its databases, no personal data or database committed. Corpus tables are not part of this app.
