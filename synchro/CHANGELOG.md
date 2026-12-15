# Changelog

## 2026-12-01 — integrated A3+A4: firm-tagged accounting with explicit firm access

### Integration resolution
- Combined A3's firm-tagged accounting lane with A4's explicit firm-grant authorization lane in one schema and route surface.
- Canonical additive schema now carries `firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id)` on the finance chain (`orders`, `contracts`, `transactions`, `payment_requests`, `approvals`) and on the firm-owned object graph (`employers`, `contract_versions`, `contract_payments`, `amendments`, `accommodations`, `issues`, `tasks`, `messages`, `documents`, `document_versions`, `events`, `notifications`). Existing databases receive the columns through `migrateColumns`; existing rows backfill to the first firm.
- Kept one canonical `firms` table. Bootstrap still ensures the legacy first firm `SC` is id 1 and retains A4's seeded second firm `SM` for the two-firm access contract.
- Resolved the pre-bootstrap legacy transition in `firmContext`: while no firm grants exist at all, users keep the legacy all-firms context; once the first explicit grant exists, firm access becomes strict and users need grants.
- `stampFirm` now validates explicit `firm_id` values through `needFirm` instead of trusting caller-supplied tags; system/internal writes remain trusted.
- Order creation resolves the requested firm through `resolveWriteFirmId`, inherits a tagged employer's firm, and rejects an explicit cross-firm employer/order combination.
- Contract-payment invoices use the per-firm legal series `FA-<firm.code>` while insertion still inherits and validates the parent order/contract firm through `insertRow`.
- Finance uses the A3 accounting implementation: per-firm invoice series, SQL-level firm filtering before aggregation, firm labels, `?firm=` narrowing, per-firm summaries, and firm-labeled exports. Object mutation endpoints additionally pass through A4's `needRowAccess` gate so cross-firm IDs fail closed instead of reaching business validation.
- Employer CSV export now passes through the same row-scope gate as the other finance exports.
- Test harness fixture creation follows the integrated employer ownership rule: seeding an order for another firm first switches the fixture active firm, then restores it.

### Measured verification in staging
- `npm test`: 21 passed, 0 failed (including A4's systematic cross-firm access probes and A3's five accounting-firm tests).
- `npm run typecheck`: passed.
- `npm run build`: passed, 43 modules transformed.

## [A3] Double accounting — two strictly separated firms

### Schema / migrations
- Added `firms` and firm tagging on the accounting chain through additive migrations; existing rows backfill to the first firm (`SC`).
- `openDb` temporarily disables foreign-key enforcement only around additive `migrateColumns` work because SQLite cannot otherwise ALTER-ADD a REFERENCES column with a non-null default.
- Added `server/firms.js` helpers for visible firms, SQL fragments, write-firm resolution, and firm labels.
- Added per-firm invoice series `FA-<firm.code>`, firm inheritance through order/contract/invoice/transaction chains, by-firm summaries, `?firm=` narrowing, firm-labeled rows and exports, and the accounting-page firm filter/badges.
- Added `GET /api/firms` and `POST /api/firms`.
- Added five accounting-firm regression tests.

## 2026-05-17 — firm access foundation

- Added `user_firms`, user master/primary-firm fields, and per-session active firm storage.
- Added firm context resolution on authenticated requests (`req.firmIds`, `req.activeFirmId`) plus shared visibility helpers (`canSeeFirm`, `needFirm`, `stampFirm`, `insertRow`) and extended `canSeeOrder`/`scopeRows`.
- Added master-only grant/revoke APIs with `granted_by`/`granted_at`, audit rows, primary-firm maintenance, and an active-firm switch endpoint.
- Scoped employer, order, finance, calendar/export, task/message/document/notification/search/event paths through the shared object gates and stamped new rows when firm columns exist.
- Added `server/bootstrap-access.js`, an explicit operator-run bootstrap for designating the master and replacing users' firm grants. It never runs automatically.

## 2026-05-17 — systematic separation probes and leak closure

- Added `test/access.test.mjs`: post-integration firm tags, master-grant audit proof, exhaustive collection probes, object-read probes, write probes, notification side-effect probes, dual-grant switch/revoke proof.
- Closed aggregate, shared-identity, blind notification mutation, and null-tag insertion leaks through the shared gates and insert lane.

## 2026-12-01 — master grant UI, firm switcher, and local demo evidence

- Added the master-only `/access` page with per-firm grant checkboxes, primary-firm selection, and grant audit evidence.
- Added the firm switcher for users with multiple explicit firm grants.
- Added A4 fixture evidence under `artifacts/`; integrated fresh evidence is recorded in the external integration report.
