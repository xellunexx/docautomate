# HANDOFF — lane L1 (leasing), branch `sm/leasing`

Current state for whoever picks this up. Kept current at the end of each slice.

## BLOCKED

Nothing blocked so far.

## Where things are

- Design and acceptance checklist: `docs/leasing.md` (§7 status per line, §8 status per stage).
- One line per slice with how it was measured: `PROGRESS.md`.
- Code: `docautomate/lease_*.py`, `docautomate/templates/lease_*.html`, `docautomate/static/lease.css`; tests `tests/test_lease_*.py`.
- Demo (gitignored, never committed): `demo-data/` — `stafconsult-copy.db` (copy of the PC's `app/data-stafconsult/docautomate.db`, made read-only), `demo_stage.py <n>` renders the pages into `demo-data/stage<n>/` beside the mockup names, `page_text.py` prints their words.
- Own venv: `.venv` (Python 3.12.10). Full suite: `.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider` (~17 min).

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
- Final: the branch is ready for the operator's review. The merge into `claude/project-thread-b8f5sx` and anything in
  the live tree are the operator's step; this lane does neither. The lane STOPS here.

## Rules this lane keeps

No push, no deploy, no tenderops/staffconsult connection, no real mail, nothing written to `app\` or its databases, no personal data or database committed. Corpus tables are not part of this app.
