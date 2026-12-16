# REPORT — integrated synchro A3+A4

## Mission result

This tree is the local integration of two sibling lanes:

- **A3 / synchro-books:** firm-tagged double accounting — `firms`, non-null firm tags on the accounting chain, per-firm legal invoice series, firm inheritance through order → contract → payment → invoice/transaction chains, by-firm summaries, labels, narrowing, and exports.
- **A4 / synchro-access:** explicit firm access — `user_firms`, master/primary/active firm state, master-only audited grant administration, active-firm switching, shared row gates, firm-stamping inserts, access administration UI, and systematic cross-firm probes.

The integrated shape keeps both contracts: accounting is separated per firm, and once explicit grants exist, firm rows and objects are visible or mutable only inside the user's grants.

## Key integration decisions

1. **One canonical schema.** The duplicate `firms` definition was removed. Firm tags are canonical not only on the A3 finance chain but also on the object graph A4 probes: employers, contract versions/payments, amendments, accommodations, issues, tasks, messages, documents/versions, events, and notifications. Additive migration backfills existing rows to firm id 1.
2. **Legacy transition is explicit.** Before the first row in `user_firms`, the system behaves as the pre-access single-tenant system and users see all firms. After the first grant exists, access is strict: no grant means no firm visibility. This avoids locking operators out before the documented bootstrap while preserving strict separation after bootstrap.
3. **Writes resolve firm once, then validate.** Order/parent objects inherit the parent firm. Explicit firm choices go through `resolveWriteFirmId`; `stampFirm` validates explicit and inherited values with `needFirm`. Employer-tagged orders cannot be forced into another firm.
4. **Accounting behavior comes from A3.** Manual and contract invoices use `FA-<firm.code>` series; summaries aggregate only after SQL-level firm filtering; combined rows and exports carry firm labels; `?firm=` narrowing works.
5. **Object authorization comes from A4.** Reads use `scopeRows`/order gates; mutations of transactions, payment requests, approvals, and child objects use `needFirm`, `needOrder`, or `needRowAccess`. Cross-firm IDs fail closed before business validation.

## Lane history preserved

### A3 measured lane result
- Baseline 15/15; final isolated lane 20/20.
- Added `server/firms.js`, per-firm invoice series, migration proof, finance scoping, labels/exports/by-firm summaries, accounting UI, and `test/firms.test.mjs`.
- Isolated lane typecheck/build were clean.

### A4 measured lane result
- Added access schema/session context, master-only grant APIs and `/access` UI, active-firm switcher, bootstrap script, object/read/write/notification probes, and `test/access.test.mjs`.
- Isolated lane measurement was 16/16, with typecheck/build clean.
- A4 intentionally relied on post-integration tagged rows; this integration now supplies those tags in the canonical schema
.

## Integrated verification in staging

Measured in `C:\lab\docautomate\synchro-integration-work` after conflict resolution:

```text
npm test
tests 21
pass 21
fail 0

npm run typecheck
exit 0

npm run build
43 modules transformed
exit 0
```

## Bootstrap boundary

The real access bootstrap was **not** executed against production-like data. Prepared operator command shape:

```bash
node server/bootstrap-access.js --master ochak --firm ochak=SC,SM --firm worker1=SC --firm worker2=SM
```

Open operator questions: whether VTP receives master granting power; whether the master should also receive explicit SC+SM visibility grants; whether `SC` and `SM` are final legal firm codes or placeholders.
