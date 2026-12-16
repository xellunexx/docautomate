# Changelog

## 2026-12-15 — Synchro's own calendar on every date field; „ПКО“ dropped from the payment label; „Марж“ cards hidden

- **Why:** Xel, 15.12.2026 (screenshots of the payment window and Счетоводство): „fix me a better looking calendar“; „remove ПКО (just remove the text)“; „remove the margin card (make it invisible for now)“.
- **Calendar:** new `DateInput` in `ui.tsx` replaces the browser's `<input type="date">` in all 14 date fields (Счетоводство, Грижа, Договори, Заявка, Заявки, Задачи). Bulgarian months and days, week starts Monday, today ringed, weekends muted, „Днес“ and „Изчисти“. The field shows dd.mm.yyyy and also accepts typing („15.12.2026“, „3/1/27“, „2026-12-15“); an impossible day (31.02) is refused and the previous value kept. The value sent to the server is still ISO yyyy-mm-dd, so no server change. Escape closes only the calendar, not the window around it.
- **Payment window:** label „Документ (извлечение / ПКО)“ → „Документ (извлечение)“. Only the text; the field and what it stores are unchanged.
- **Марж:** the „Марж“ KPI cards on Счетоводство (totals and the per-employer view) are hidden behind `SHOW_MARGIN = false` in `pages/Accounting.tsx`; set it to true to bring them back. The margin columns in the tables and the order card's „Марж“ are untouched.
- **Checks:** typecheck clean, build OK, Synchro tests 27/27. In a browser on a throwaway copy of the data: Марж card gone; calendar opens in the payment window; picking 26.11.2026 stored the payment as `2026-11-26`; typed „3/1/27“ → 03.01.2027; „31.02.2027“ refused; Escape with the calendar open left the window open.

## 2026-12-15 — invoice PDFs from Airtable „Фактури“; one void path

- **Why:** Xel, 15.12.2026: attach the Airtable invoices as files in Synchro (choices: on the invoice row; void the 2 invoices that are „Cancel“ in Airtable; COMMISSION files too; Synchro code under git first — done in its own commit).
- **Schema (additive):** `documents` gains `transaction_id` (the invoice a file belongs to), `employer_id`, `source`, `source_ref`; index `ix_doc_tx`. Existing databases get the columns through `migrateColumns`.
- **Invoices:** `invoices()` returns each invoice's current files (`files: [{vid, filename}]`); the Фактури table shows a „PDF“ link next to the number (opens `/api/documents/:vid/file`, same access rule as every document). New `GET /api/finance/incoming-files` (finance read, firm-scoped) lists invoice files with no invoice row or order; shown under Разходи as „Входящи фактури (файлове)“.
- **One void path:** `voidTransaction()` in `domain.js` is now the only place a record is voided; the „Анулирай“ route and the import tool both use it (same checks, same history event).
- **Import tool:** `server/airtable_invoices.js` + `scripts/airtable-invoices.mjs` (`node --env-file=<.env> scripts/airtable-invoices.mjs [--apply]`, token `AIRTABLE_INVOICES_TOKEN`). Airtable is only read (GET; the token is never sent with a file link). Report only without `--apply`. Each „Invoice Photo“ PDF is attached to the invoice with the same number (amount in EUR decides when a number is there twice; BGN at 1,95583 per invoice); „Cancel“ in Airtable voids an unpaid open invoice (reason „Cancel в Airtable“), a paid one is only reported; other status differences only reported. COMMISSION „Advance UBC invoice“: one file per content (the same PDF sits on many rows), linked to the employer when the rows name one client. A file already on the invoice (same sha256) is never copied twice.
- **Tests:** `test/airtable_invoices.test.mjs` (6: report-only writes nothing; twins by amount, BGN, copied once; Cancel voids / paid only reported; COMMISSION once per content + client link; list carries the PDF and the file opens, incoming list; reader sends only GET, no token on file links). Full suite 27/27.
- **Rehearsal on a copy of the live erp.db (real Airtable, GET only; copy deleted):** 121/121 invoices matched, 113 PDFs attached, 2 COMMISSION files (from 37 attachments), 2 voided (0000000004 НАКОВ ТУРИСТ СЪРВИЗ, 0000000008 СТОР ИНВЕСТ), 0 status differences, 0 errors; Вземания 6636,76 → 2393,04 EUR, Получено 125 089,71 unchanged; second `--apply`: 0 new files, 0 voids. 13,7 MB of files.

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
