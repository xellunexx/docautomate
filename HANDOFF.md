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
- Final: REPORT.md „L1 report“ updated with the review fixes; the lane STOPS here for review again.

## Rules this lane keeps

No push, no deploy, no tenderops/staffconsult connection, no real mail, nothing written to `app\` or its databases, no personal data or database committed. Corpus tables are not part of this app.
