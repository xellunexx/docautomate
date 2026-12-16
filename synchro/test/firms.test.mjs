// a3: two firms, two ledgers — migration lands everything in the first firm, series and summaries never mix.
import test from 'node:test';
import assert from 'node:assert/strict';
import os from 'node:os';
import path from 'node:path';
import fs from 'node:fs';
import { start, seedOrder } from './helpers.mjs';
import { openDb } from '../server/db.js';
import { bootstrap } from '../server/core.js';
import { invoices, moneySummary } from '../server/domain.js';
import { visibleFirmIds, resolveWriteFirmId } from '../server/firms.js';

test('migration: rows from before the firms table land in the first firm (SC)', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'erp-mig-'));
  const file = path.join(dir, 'm.db');
  try {
    // craft a pre-migration database: real rows, then drop what the migration must restore
    const before = openDb(file);
    before.exec('PRAGMA foreign_keys = OFF');
    before.exec("INSERT INTO transactions(code, kind, tx_date, amount, vat, doc_no) VALUES ('FA-0001', 'invoice', '2026-01-10', 1000, 200, '0000000001')");
    before.exec("INSERT INTO payment_requests(code, category, amount, payee) VALUES ('ZP-0001', 'office', 50, 'Канцелария ООД')");
    for (const t of ['orders', 'contracts', 'transactions', 'payment_requests', 'approvals']) before.exec(`ALTER TABLE ${t} DROP COLUMN firm_id`);
    before.exec('DROP TABLE firms');
    before.close();

    // the migration path: openDb re-adds the columns, bootstrap seeds the first firm
    const db = openDb(file);
    bootstrap(db);
    const sc = db.prepare('SELECT * FROM firms ORDER BY id LIMIT 1').get();
    assert.equal(sc.id, 1);
    assert.equal(sc.code, 'SC');
    assert.equal(db.prepare('SELECT firm_id FROM transactions WHERE code = ?').get('FA-0001').firm_id, sc.id);
    assert.equal(db.prepare('SELECT firm_id FROM payment_requests WHERE code = ?').get('ZP-0001').firm_id, sc.id);
    db.close();
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('two firms: order, contract and invoice inherit the firm; series are separate per firm', async () => {
  const t = await start();
  try {
    const acc = await t.mkUser('acc1', 'accounting');
    const sm = (await t.admin.get('/api/firms')).data.find(f => f.code === 'SM');
    assert.ok(sm.id > 1);

    // an order per firm; the contract and the invoice behind it must carry the same firm
    const scOrder = (await seedOrder(t)).order;
    const smOrder = (await seedOrder(t, { title: 'SM поръчка', firm_id: sm.id }, { eik: '223456789' })).order;
    assert.equal(scOrder.firm_id, 1);
    assert.equal(smOrder.firm_id, sm.id);

    for (const o of [scOrder, smOrder]) {
      const c = (await t.admin.post(`/api/orders/${o.id}/contract`, { fee_per_worker: 1000, workers: 10 })).data;
      assert.equal(c.firm_id, o.firm_id);
      await t.admin.post(`/api/contracts/${c.id}/submit`);
      await t.admin.post(`/api/contracts/${c.id}/sign`, { signed_on: '2026-01-10' });
    }
    const scContract = (await t.admin.get(`/api/orders/${scOrder.id}/contract`)).data;
    const smContract = (await t.admin.get(`/api/orders/${smOrder.id}/contract`)).data;
    const scInv = (await acc.post(`/api/contract-payments/${scContract.payments[0].id}/invoice`, {})).data.payments[0];
    const smInv = (await acc.post(`/api/contract-payments/${smContract.payments[0].id}/invoice`, {})).data.payments[0];

    const all = (await acc.get('/api/transactions?kind=invoice')).data;
    const scRow = all.find(i => i.id === scInv.invoice_id), smRow = all.find(i => i.id === smInv.invoice_id);
    assert.match(scRow.code, /^FA-SC-\d{4}$/);
    assert.match(smRow.code, /^FA-SM-\d{4}$/);
    assert.equal(scRow.firm_id, 1);
    assert.equal(smRow.firm_id, sm.id);
    assert.equal(scRow.firm_code, 'SC');
    assert.equal(smRow.firm_code, 'SM');

    // manual invoices in each firm join the right series and never collide
    const emp = scRow.employer_id;
    const m1 = (await acc.post('/api/transactions', { kind: 'invoice', employer_id: emp, amount: 100, firm_id: 1, tx_date: '2026-02-01' })).data;
    const m2 = (await acc.post('/api/transactions', { kind: 'invoice', employer_id: emp, amount: 100, firm_id: sm.id, tx_date: '2026-02-01' })).data;
    assert.match(m1.code, /^FA-SC-/);
    assert.match(m2.code, /^FA-SM-/);
    // the old unprefixed series is never reused or renumbered
    assert.ok(!all.some(i => i.code.startsWith('FA-0')));
  } finally { await t.stop(); }
});

test('per-firm summaries: totals separate, combined rows labeled, ?firm narrows', async () => {
  const t = await start();
  try {
    const acc = await t.mkUser('acc1', 'accounting');
    const sm = (await t.admin.get('/api/firms')).data.find(f => f.code === 'SM');
    const emp = (await t.admin.post('/api/employers', { name: 'Клиент ООД', eik: '999999999' })).data;

    // SC: invoice 1000+200 vat, receipt 600, expense 150 — SM: invoice 500+100, expense 80
    await acc.post('/api/transactions', { kind: 'invoice', employer_id: emp.id, amount: 1000, vat: 200, firm_id: 1, tx_date: '2026-01-15' });
    const smInv = (await acc.post('/api/transactions', { kind: 'invoice', employer_id: emp.id, amount: 500, vat: 100, firm_id: sm.id, tx_date: '2026-01-16' })).data;
    const scInvRow = (await acc.get('/api/transactions?kind=invoice')).data.find(i => i.firm_id === 1);
    await acc.post('/api/transactions', { kind: 'receipt', invoice_id: scInvRow.id, amount: 600, tx_date: '2026-01-20' });
    await acc.post('/api/transactions', { kind: 'expense', category: 'office', amount: 150, counterparty: 'Офис ЕООД', firm_id: 1, tx_date: '2026-01-18' });
    await acc.post('/api/transactions', { kind: 'expense', category: 'office', amount: 80, counterparty: 'СМ Офис ЕООД', firm_id: sm.id, tx_date: '2026-01-18' });

    const sum = (await acc.get('/api/finance/summary')).data;
    const scSum = sum.byFirm.find(f => f.code === 'SC'), smSum = sum.byFirm.find(f => f.code === 'SM');
    assert.equal(scSum.invoiced, 1200);
    assert.equal(scSum.received, 600);
    assert.equal(scSum.expenses, 150);
    assert.equal(smSum.invoiced, 600);
    assert.equal(smSum.received, 0);
    assert.equal(smSum.expenses, 80);
    assert.equal(sum.total.invoiced, 1800);
    assert.equal(sum.total.expenses, 230);

    // narrowed to one firm, the total is that firm's alone
    const smOnly = (await acc.get(`/api/finance/summary?firm=${sm.id}`)).data;
    assert.equal(smOnly.total.invoiced, 600);
    assert.equal(smOnly.total.expenses, 80);

    // combined transaction list labels every row; narrowing drops the other firm entirely
    const invAll = (await acc.get('/api/transactions?kind=invoice')).data;
    assert.ok(invAll.every(i => i.firm_code));
    const smInvs = (await acc.get(`/api/transactions?kind=invoice&firm=${sm.id}`)).data;
    assert.equal(smInvs.length, 1);
    assert.equal(smInvs[0].id, smInv.id);
    assert.ok(smInvs.every(i => i.firm_id === sm.id));
    const expSm = (await acc.get(`/api/transactions?kind=expense&firm=${sm.id}`)).data;
    assert.equal(expSm.length, 1);
    assert.equal(expSm[0].counterparty, 'СМ Офис ЕООД');
  } finally { await t.stop(); }
});

test('no cross-firm leakage when the request context restricts visibility (simulated req.firmIds)', async () => {
  const t = await start();
  try {
    const acc = await t.mkUser('acc1', 'accounting');
    const sm = (await t.admin.get('/api/firms')).data.find(f => f.code === 'SM');
    const emp = (await t.admin.post('/api/employers', { name: 'Клиент ООД', eik: '999999999' })).data;
    await acc.post('/api/transactions', { kind: 'invoice', employer_id: emp.id, amount: 1000, vat: 200, firm_id: 1, tx_date: '2026-01-15' });
    await acc.post('/api/transactions', { kind: 'invoice', employer_id: emp.id, amount: 500, vat: 100, firm_id: sm.id, tx_date: '2026-01-16' });
    await acc.post('/api/transactions', { kind: 'expense', category: 'office', amount: 150, counterparty: 'Офис ЕООД', firm_id: 1, tx_date: '2026-01-18' });

    const db = t.db;
    // a4s middleware will set req.firmIds; here the same shape is simulated against the shared helpers
    const restricted = { firmIds: [sm.id] };
    assert.deepEqual(visibleFirmIds(restricted, db), [sm.id]);
    assert.deepEqual(visibleFirmIds({}, db).sort(), [1, sm.id]); // no middleware: everything visible, no crash

    const invRows = invoices(db, '1=1', [], visibleFirmIds(restricted, db));
    assert.equal(invRows.length, 1);
    assert.equal(invRows[0].firm_id, sm.id);
    const sumSm = moneySummary(db, { firmIds: [sm.id] });
    assert.equal(sumSm.invoiced, 600);
    assert.equal(sumSm.expenses, 0); // the SC expense must not leak into the SM summary
    const sumSc = moneySummary(db, { firmIds: [1] });
    assert.equal(sumSc.invoiced, 1200);
    assert.equal(sumSc.expenses, 150);

    // write resolution: explicit firm inside visibility wins; one outside is refused; active firm is honored
    assert.equal(resolveWriteFirmId({ firmIds: [sm.id] }, db, sm.id), sm.id);
    assert.equal(resolveWriteFirmId({ firmIds: [1, sm.id], activeFirmId: sm.id }, db), sm.id);
    assert.throws(() => resolveWriteFirmId({ firmIds: [sm.id] }, db, 1), /Нямате достъп/);
    // an empty visibility list shows nothing anywhere
    assert.equal(invoices(db, '1=1', [], []).length, 0);
    assert.equal(moneySummary(db, { firmIds: [] }).invoiced, 0);
  } finally { await t.stop(); }
});

test('payment requests and their expenses stay inside their firm', async () => {
  const t = await start();
  try {
    const acc = await t.mkUser('acc1', 'accounting');
    const sm = (await t.admin.get('/api/firms')).data.find(f => f.code === 'SM');
    const r = (await acc.post('/api/payment-requests', { category: 'office', amount: 120, payee: 'Канцелария ЕООД', firm_id: sm.id })).data;
    assert.equal(r.firm_id, sm.id);
    await acc.post(`/api/payment-requests/${r.id}/pay`, {});
    const exps = (await acc.get(`/api/transactions?kind=expense&firm=${sm.id}`)).data;
    assert.equal(exps.length, 1);
    assert.equal(exps[0].amount, 120);
    // the request list is firm-filtered too
    const reqSm = (await acc.get('/api/payment-requests')).data.filter(x => x.firm_id === sm.id);
    assert.equal(reqSm.length, 1);
    assert.equal(reqSm[0].firm_code, 'SM');
  } finally { await t.stop(); }
});
