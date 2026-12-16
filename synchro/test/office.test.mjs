// Rights, анекси, money requests, messages, tasks, documents, reminders, settings and the Docautomate bridge.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { start, seedOrder } from './helpers.mjs';
import { runReminders } from '../server/reminders.js';

async function signed(t, legal, order, fee = 1000) {
  const c = (await legal.post(`/api/orders/${order.id}/contract`, { fee_per_worker: fee })).data;
  return (await t.admin.post(`/api/contracts/${c.id}/sign`, { signed_on: '2026-01-10' })).data;
}

test('a partner sees only assigned orders and never the money', async () => {
  const t = await start();
  try {
    const agent = await t.mkUser('agent1', 'agent');
    const rec = await t.mkUser('rec1', 'recruiter');
    const legal = await t.mkUser('legal1', 'contracts');
    const { order, emp } = await seedOrder(t);
    const other = (await t.admin.post('/api/orders', { employer_id: emp.id, title: 'Друга' })).data;
    assert.equal((await t.admin.patch(`/api/orders/${order.id}`, { agent_id: rec.id })).status, 400, 'only a partner can be the partner');
    await t.admin.patch(`/api/orders/${order.id}`, { agent_id: agent.id });
    await signed(t, legal, order);
    assert.deepEqual((await agent.get('/api/orders')).data.map(o => o.id), [order.id]);
    assert.equal((await agent.get(`/api/orders/${other.id}`)).status, 403);
    const o = (await agent.get(`/api/orders/${order.id}`)).data;
    assert.equal(o.money, null);
    assert.equal(o.contract.fee_per_worker, null, 'the fee is masked');
    assert.equal((await agent.get(`/api/orders/${order.id}/contract`)).status, 403);
    assert.equal((await agent.get('/api/finance/summary')).status, 403);
    const cal = (await agent.get(`/api/orders/${order.id}/calendar`)).data;
    assert.ok(!cal.lanes.some(l => l.key === 'payments'));
    assert.equal((await agent.post(`/api/orders/${order.id}/stages/recruiting/done`)).status, 403);
    assert.equal((await agent.post('/api/messages', { body: 'общо' })).status, 403);
    assert.equal((await agent.post('/api/messages', { order_id: order.id, body: 'имам 4 кандидата' })).status, 200);
    assert.equal((await agent.post('/api/messages', { order_id: other.id, body: 'x' })).status, 403);
    // the recruiter works the order but does not see the money either
    assert.equal((await rec.get(`/api/orders/${order.id}`)).data.money, null);
    // search hides other orders from the partner
    const s = (await agent.get('/api/search?q=Друга')).data;
    assert.equal(s.length, 0);
  } finally { await t.stop(); }
});

test('an анекс waits for the manager, then changes the contract, the plan and keeps a version', async () => {
  const t = await start();
  try {
    const legal = await t.mkUser('legal1', 'contracts');
    const { order } = await seedOrder(t);
    let c = await signed(t, legal, order);
    let r = await legal.post(`/api/contracts/${c.id}/amendments`, { title: 'Още 2 работници', new_workers: 12, reason: 'по искане на работодателя' });
    assert.equal(r.status, 200, JSON.stringify(r.data));
    assert.equal((await legal.post(`/api/contracts/${c.id}/amendments`, { new_workers: 13 })).status, 400, 'one pending анекс at a time');
    const ap = (await t.admin.get('/api/approvals')).data;
    assert.equal(ap.length, 1);
    assert.equal(ap[0].amount, 2000);
    assert.equal((await legal.post(`/api/approvals/${ap[0].id}/decide`, { decision: 'approve' })).status, 403);
    assert.equal((await t.admin.post(`/api/approvals/${ap[0].id}/decide`, { decision: 'reject' })).status, 400, 'a refusal needs a reason');
    assert.equal((await t.admin.post(`/api/approvals/${ap[0].id}/decide`, { decision: 'approve' })).status, 200);
    c = (await legal.get(`/api/orders/${order.id}/contract`)).data;
    assert.equal(c.workers, 12);
    assert.equal(c.total, 12000);
    assert.equal(c.payments.reduce((s, p) => s + p.amount, 0), 12000);
    assert.equal(c.payments.at(-1).amount, 5000, 'the difference goes onto the last unpaid payment');
    assert.equal(c.versions.length, 2);
    assert.equal(c.amendments[0].status, 'approved');
    // the plan can be re-cut by hand, but must add up to the contract
    assert.equal((await legal.put(`/api/contracts/${c.id}/payments`, { rows: [{ label: 'Всичко', amount: 100 }] })).status, 400);
    assert.equal((await legal.put(`/api/contracts/${c.id}/payments`, { rows: [{ label: 'Аванс', trigger_stage: 'contract', amount: 6000 }, { label: 'Остатък', trigger_stage: 'arrival', amount: 6000 }] })).status, 200);
  } finally { await t.stop(); }
});

test('money requests: small ones go straight to accounting, large ones wait for the manager', async () => {
  const t = await start();
  try {
    const coord = await t.mkUser('coord1', 'coordinator');
    const acc = await t.mkUser('acc1', 'accounting');
    const { order } = await seedOrder(t);
    const small = (await coord.post('/api/payment-requests', { order_id: order.id, category: 'state_fee', amount: 120, payee: 'Агенция по заетостта' })).data;
    assert.equal(small.status, 'approved');
    const big = (await coord.post('/api/payment-requests', { order_id: order.id, category: 'tickets', amount: 4200, payee: 'Тест Травел ООД', reason: '10 билета' })).data;
    assert.equal(big.status, 'pending');
    assert.equal((await acc.post(`/api/payment-requests/${big.id}/pay`)).status, 400);
    assert.equal((await coord.post(`/api/payment-requests/${small.id}/pay`)).status, 403);
    assert.equal((await acc.post(`/api/payment-requests/${small.id}/pay`, { doc_no: 'БД-1' })).status, 200);
    t.sync();
    assert.ok((await t.admin.get('/api/notifications')).data.some(n => n.title.startsWith('Заявка за плащане')), 'the manager hears about the big one');
    const ap = (await t.admin.get('/api/approvals')).data.find(a => a.entity_type === 'payment_request');
    await t.admin.post(`/api/approvals/${ap.id}/decide`, { decision: 'approve', note: 'ок' });
    assert.equal((await acc.post(`/api/payment-requests/${big.id}/pay`)).status, 200);
    t.sync();
    assert.ok((await coord.get('/api/notifications')).data.some(n => n.title.startsWith('Одобрено плащане')));
    const fin = (await acc.get(`/api/orders/${order.id}/finance`)).data;
    assert.equal(fin.expenses.length, 2);
    assert.equal(fin.summary.expenses, 4320);
    assert.equal((await coord.get('/api/payment-requests')).data.length, 2, 'the requester sees their own requests');
    // a direct expense and voiding it
    const e = (await acc.post('/api/transactions', { kind: 'expense', category: 'translation', amount: 80, counterparty: 'Тест Преводи', order_id: order.id })).data;
    assert.equal((await acc.post(`/api/transactions/${e.id}/void`, {})).status, 400, 'voiding needs a reason');
    assert.equal((await acc.post(`/api/transactions/${e.id}/void`, { reason: 'грешка' })).status, 200);
    assert.equal((await acc.get(`/api/orders/${order.id}/finance`)).data.summary.expenses, 4320);
    const sum = (await acc.get('/api/finance/summary')).data;
    assert.equal(sum.byCategory.find(c => c.category === 'tickets').amount, 4200);
  } finally { await t.stop(); }
});

test('messages mention people, become tasks, and tasks report back', async () => {
  const t = await start();
  try {
    const docs = await t.mkUser('docs1', 'documents');
    const sales = await t.mkUser('sales1', 'sales');
    const { order } = await seedOrder(t);
    const m = (await sales.post('/api/messages', { order_id: order.id, body: '@docs1 провери дипломите, моля' })).data;
    assert.deepEqual(JSON.parse(m.mentions), [docs.id]);
    await sales.post('/api/messages', { body: 'Общо: утре е събрание' });
    t.sync();
    const n = (await docs.get('/api/notifications')).data;
    assert.ok(n.some(x => x.title.startsWith('Ново съобщение') && x.link === `/orders/${order.id}?tab=messages`));
    const inbox = (await docs.get('/api/messages')).data;
    assert.equal(inbox.length, 2);
    assert.ok(inbox.find(i => i.order_id === order.id).mentioned);
    assert.equal((await docs.get('/api/messages?channel=general')).data.length, 1);
    const task = (await sales.post('/api/tasks', { order_id: order.id, title: 'Дипломи', assignee_id: docs.id, due_date: '2026-03-01', source_message_id: m.id })).data;
    t.sync();
    assert.ok((await docs.get('/api/notifications')).data.some(x => x.title.startsWith('Нова задача')));
    assert.equal((await docs.get('/api/tasks')).data.length, 1);
    const stranger = await t.mkUser('acc1', 'accounting');
    assert.equal((await stranger.post(`/api/tasks/${task.id}/done`)).status, 403);
    assert.equal((await docs.post(`/api/tasks/${task.id}/done`)).status, 200);
    t.sync();
    assert.ok((await sales.get('/api/notifications')).data.some(x => x.title.startsWith('Изпълнена задача')));
    const deptTask = await sales.post('/api/tasks', { title: 'Обща', assignee_dept: 'documents' });
    assert.equal(deptTask.status, 200);
    assert.equal((await sales.post('/api/tasks', { title: 'никой' })).status, 400);
  } finally { await t.stop(); }
});

test('documents keep every version', async () => {
  const t = await start();
  try {
    const { order } = await seedOrder(t);
    const fd = new FormData();
    fd.append('file', new Blob(['първа версия'], { type: 'text/plain' }), 'договор.txt');
    fd.append('category', 'contract');
    const d = (await t.admin.post(`/api/orders/${order.id}/documents`, fd)).data;
    assert.equal(d.versions.length, 1);
    const fd2 = new FormData();
    fd2.append('file', new Blob(['втора версия'], { type: 'text/plain' }), 'договор-v2.txt');
    const d2 = (await t.admin.post(`/api/documents/${d.id}/versions`, fd2)).data;
    assert.equal(d2.current_version, 2);
    const f = await t.admin.get(`/api/documents/${d2.versions[0].id}/file`);
    assert.equal(f.data, 'първа версия');
    assert.equal(d2.versions[0].filename, 'договор.txt');
    assert.equal((await t.admin.post(`/api/orders/${order.id}/documents`, new FormData())).status, 400);
  } finally { await t.stop(); }
});

test('reminders: overdue invoices, late stages and near deadlines, once per week', async () => {
  const t = await start();
  try {
    const legal = await t.mkUser('legal1', 'contracts');
    const acc = await t.mkUser('acc1', 'accounting');
    const { order } = await seedOrder(t, { received_on: '2025-01-01', needed_by: '2025-03-01' });
    const c = await signed(t, legal, order);
    await acc.post(`/api/contract-payments/${c.payments[0].id}/invoice`, { due_date: '2026-01-20' });
    const n = runReminders(t.db, '2030-01-01');
    assert.ok(n >= 3, `got ${n}`);
    assert.equal(runReminders(t.db, '2030-01-02'), 0, 'the same week stays quiet');
    t.sync();
    const notes = (await acc.get('/api/notifications')).data.map(x => x.title);
    assert.ok(notes.some(x => x.startsWith('Просрочено плащане')), JSON.stringify(notes));
    const dash = (await acc.get('/api/dashboard')).data;
    
    assert.ok((await t.admin.get('/api/notifications')).data.some(x => x.title.startsWith('Наближава срокът')));
  } finally { await t.stop(); }
});

test('settings: the payment plan must add up to 100%, and only the admin changes settings', async () => {
  const t = await start();
  try {
    const mgr = await t.mkUser('boss', 'manager');
    assert.equal((await t.admin.put('/api/settings', { plan_advance_pct: 50 })).status, 400);
    assert.equal((await t.admin.put('/api/settings', { plan_advance_pct: 50, plan_permits_pct: 20, plan_arrival_pct: 30 })).status, 200);
    assert.equal((await mgr.put('/api/settings', { company_name: 'x' })).status, 403);
    const st = (await t.admin.get('/api/stage-templates')).data;
    assert.equal(st.length, 14);
    assert.equal((await t.admin.put('/api/employers', {})).status, 404);
    assert.equal((await t.admin.post('/api/employers', { name: 'Б', eik: '12' })).status, 400, 'ЕИК is 9 or 13 digits');
    await t.admin.post('/api/employers', { name: 'Б', eik: '111111111' });
    assert.equal((await t.admin.post('/api/employers', { name: 'В', eik: '111111111' })).status, 400, 'one employer per ЕИК');
  } finally { await t.stop(); }
});

test('workers come from Docautomate by ЕИК, read-only, and employers can be brought over once', async () => {
  const t = await start();
  const file = path.join(t.dir, 'docautomate.db');
  const d = new DatabaseSync(file);
  d.exec(`CREATE TABLE employer (id INTEGER PRIMARY KEY, name TEXT, eik TEXT, address TEXT DEFAULT '', rep_name TEXT DEFAULT '', phone TEXT DEFAULT '', email TEXT DEFAULT '');
    CREATE TABLE position (id INTEGER PRIMARY KEY, employer_id INTEGER, title TEXT);
    CREATE TABLE candidate (id INTEGER PRIMARY KEY, ref_no INTEGER, name_cyr TEXT, name_lat TEXT, status TEXT, employer_id INTEGER, position_id INTEGER,
      visa_type TEXT, status_changed_at TEXT, permit_date TEXT, visa_date TEXT, arrival_date TEXT);
    INSERT INTO employer VALUES (1, 'Тест Строй ЕООД', '123456789', 'София', 'Иван Тестов', '', ''), (2, 'Друг Тест ООД', '987654321', '', '', '', '');
    INSERT INTO position VALUES (1, 1, 'Заварчик'), (2, 1, 'Шофьор');
    INSERT INTO candidate VALUES (1, 1, 'Тест А', 'TEST A', 'Получено разрешение', 1, 1, '', '', '2026-03-01', NULL, NULL),
      (2, 2, 'Тест Б', 'TEST B', 'Пристигане България', 1, 1, '', '', '2026-03-01', '2026-04-01', '2026-04-20'),
      (3, 3, 'Тест В', 'TEST C', 'Нов', 1, 2, '', '', NULL, NULL, NULL);`);
  d.close();
  process.env.DOCAUTOMATE_DB = file;
  try {
    const { order } = await seedOrder(t);
    const w = (await t.admin.get(`/api/orders/${order.id}/workers`)).data;
    assert.equal(w.available, true);
    assert.equal(w.matched, true);
    assert.equal(w.workers.length, 2, 'only the welders of this order');
    assert.deepEqual(w.progress, { total: 2, permits: 2, visas: 1, arrived: 1, working: 0 });
    assert.equal(w.needed, 10);
    const cal = (await t.admin.get(`/api/orders/${order.id}/calendar`)).data;
    assert.equal(cal.lanes.find(l => l.key === 'workers').items.length, 4);
    const list = (await t.admin.get('/api/docautomate/employers')).data;
    assert.deepEqual(list.rows.map(r => r.in_erp), [false, true]);
    assert.equal((await t.admin.post('/api/docautomate/employers/import', { eiks: ['987654321', '123456789'] })).data.imported, 1);
    assert.equal((await t.admin.get('/api/employers')).data.length, 2);
    process.env.DOCAUTOMATE_DB = path.join(t.dir, 'missing.db');
    assert.equal((await t.admin.get(`/api/orders/${order.id}/workers`)).data.available, false);
  } finally { delete process.env.DOCAUTOMATE_DB; await t.stop(); }
});

test('an uploaded web page is downloaded, a PDF opens in the browser', async () => {
  const t = await start();
  try {
    const { order } = await seedOrder(t);
    const up = async (name, type, body) => { const f = new FormData(); f.append('file', new Blob([body], { type }), name); return (await t.admin.post(`/api/orders/${order.id}/documents`, f)).data; };
    await up('x.html', 'text/html', '<script>alert(1)</script>');
    await up('a.pdf', 'application/pdf', '%PDF-1.4');
    const login = await fetch(t.base + '/api/auth/login', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ username: 'admin', password: 'password123' }) });
    const cookie = login.headers.get('set-cookie').split(';')[0];
    const vers = t.db.prepare('SELECT id, filename FROM document_versions ORDER BY id').all();
    const html = await fetch(`${t.base}/api/documents/${vers[0].id}/file`, { headers: { cookie } });
    assert.ok(html.headers.get('content-disposition').startsWith('attachment;'));
    assert.equal(html.headers.get('content-type'), 'application/octet-stream');
    const pdf = await fetch(`${t.base}/api/documents/${vers[1].id}/file`, { headers: { cookie } });
    assert.ok(pdf.headers.get('content-disposition').startsWith('inline;'));
    assert.equal(pdf.headers.get('content-type'), 'application/pdf');
  } finally { await t.stop(); }
});
