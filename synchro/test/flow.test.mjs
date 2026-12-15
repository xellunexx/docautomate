// The whole method on one order: request → contract → advance → permits → arrival → final payment → closed.
import test from 'node:test';
import assert from 'node:assert/strict';
import { start, seedOrder } from './helpers.mjs';

test('an order runs from request to closure with contract, invoices and receipts', async () => {
  const t = await start();
  try {
    const sales = await t.mkUser('sales1', 'sales');
    const legal = await t.mkUser('legal1', 'contracts');
    const acc = await t.mkUser('acc1', 'accounting');
    const docs = await t.mkUser('docs1', 'documents');
    const coord = await t.mkUser('coord1', 'coordinator');
    const { order } = await seedOrder(t);
    assert.match(order.code, /^ZAQ-\d{4}-001$/);
    let o = (await t.admin.get(`/api/orders/${order.id}`)).data;
    assert.equal(o.stages.find(s => s.code === 'request').status, 'done');
    assert.equal(o.current_stage, 'offer');
    assert.equal(o.stages.filter(s => s.status === 'skipped').length, 0, 'single permit uses every stage');

    // linear plan: one bar per stage, baseline = first plan, starting the day the request came in
    const plan = (await t.admin.get(`/api/orders/${order.id}/schedule`)).data;
    assert.equal(plan.length, 14);
    assert.equal(plan[0].start_date, '2026-01-05');
    assert.ok(plan.every(s => s.baseline_start === s.start_date && s.baseline_end === s.end_date));

    // contract: drafted by „Договори“, default plan 30/40/30, signed by the manager only
    let c = (await legal.post(`/api/orders/${order.id}/contract`, { fee_per_worker: 1000 })).data;
    assert.equal(c.total, 10000);
    assert.deepEqual(c.payments.map(p => [p.trigger_stage, p.amount]), [['contract', 3000], ['permits', 4000], ['arrival', 3000]]);
    assert.equal((await legal.post(`/api/contracts/${c.id}/submit`)).status, 200);
    assert.equal((await legal.post(`/api/contracts/${c.id}/sign`)).status, 403, 'only the manager signs');
    assert.equal((await sales.patch(`/api/contracts/${c.id}`, { fee_per_worker: 5 })).status, 403);
    c = (await t.admin.post(`/api/contracts/${c.id}/sign`, { signed_on: '2026-01-10' })).data;
    assert.equal(c.status, 'signed');
    assert.equal(c.versions.length, 1);
    assert.equal(c.payments[0].due_date, '2026-01-17', 'advance falls due a payment term after signing');
    o = (await t.admin.get(`/api/orders/${order.id}`)).data;
    assert.equal(o.stages.find(s => s.code === 'contract').status, 'done');
    assert.equal(o.current_stage, 'advance');
    assert.equal((await legal.patch(`/api/contracts/${c.id}`, { fee_per_worker: 900 })).status, 400, 'a signed contract changes only by анекс');

    // accounting: invoice the advance, receive it in two parts → advance stage closes by itself
    c = (await acc.post(`/api/contract-payments/${c.payments[0].id}/invoice`, { doc_no: '0000000001' })).data;
    const inv = (await acc.get('/api/transactions?kind=invoice')).data[0];
    assert.equal(inv.gross, 3600);
    assert.equal(inv.open, 3600);
    assert.equal((await acc.post('/api/transactions', { kind: 'receipt', invoice_id: inv.id, amount: 4000 })).status, 400, 'cannot receive more than owed');
    await acc.post('/api/transactions', { kind: 'receipt', invoice_id: inv.id, amount: 1600 });
    o = (await t.admin.get(`/api/orders/${order.id}`)).data;
    assert.equal(o.stages.find(s => s.code === 'advance').status, 'pending');
    await acc.post('/api/transactions', { kind: 'receipt', invoice_id: inv.id, amount: 2000 });
    o = (await t.admin.get(`/api/orders/${order.id}`)).data;
    assert.equal(o.stages.find(s => s.code === 'advance').status, 'done');
    assert.equal(o.money.received, 3600);
    assert.equal(o.money.receivable, 0);

    // a department finishes only its own stages
    assert.equal((await docs.post(`/api/orders/${order.id}/stages/recruiting/done`)).status, 403);
    const recruiter = await t.mkUser('rec1', 'recruiter');
    for (const code of ['recruiting', 'employer_interview']) assert.equal((await recruiter.post(`/api/orders/${order.id}/stages/${code}/done`)).status, 200);
    for (const code of ['documents', 'filing', 'permits']) assert.equal((await docs.post(`/api/orders/${order.id}/stages/${code}/done`)).status, 200);
    c = (await acc.get(`/api/orders/${order.id}/contract`)).data;
    assert.ok(c.payments[1].due_date, 'the permits payment falls due when the permits stage is done');

    // notices: the permits payment tells accounting; the next department hears its stage is up
    t.sync();
    const accNotes = (await acc.get('/api/notifications')).data;
    assert.ok(accNotes.some(n => n.title.startsWith('Падеж за фактуриране')), JSON.stringify(accNotes.map(n => n.title)));
    assert.ok((await docs.get('/api/notifications')).data.some(n => n.title.startsWith('Завършен етап')), 'documents hear that recruitment is done');

    await docs.post(`/api/orders/${order.id}/stages/visas/done`);
    await coord.post(`/api/orders/${order.id}/stages/arrival/done`);
    await docs.post(`/api/orders/${order.id}/stages/registration/done`);
    // the remaining two payments: invoice and receive → final payment stage closes itself
    c = (await acc.get(`/api/orders/${order.id}/contract`)).data;
    for (const p of c.payments.filter(p => p.status === 'planned')) {
      await acc.post(`/api/contract-payments/${p.id}/invoice`, {});
    }
    for (const i of (await acc.get('/api/transactions?kind=invoice')).data.filter(i => i.open > 0)) await acc.post('/api/transactions', { kind: 'receipt', invoice_id: i.id, amount: i.open });
    o = (await t.admin.get(`/api/orders/${order.id}`)).data;
    assert.equal(o.stages.find(s => s.code === 'final_payment').status, 'done');
    assert.equal(o.current_stage, 'closure');
    await t.admin.post(`/api/orders/${order.id}/stages/closure/done`);
    o = (await t.admin.get(`/api/orders/${order.id}`)).data;
    assert.equal(o.status, 'closed');
    assert.equal(o.money.received, 12000);
    assert.equal(o.money.contracted, 10000);

    const hist = (await t.admin.get(`/api/orders/${order.id}/history`)).data;
    assert.ok(hist.some(e => e.type === 'contract.signed'));
    assert.ok(hist.some(e => e.type === 'stage.done'));
  } finally { await t.stop(); }
});

test('extension orders skip recruiting, visas and arrival; 3-month orders get shorter plans', async () => {
  const t = await start();
  try {
    const { emp } = await seedOrder(t);
    const ext = (await t.admin.post('/api/orders', { employer_id: emp.id, title: 'Удължаване', workers_needed: 2, visa_type: 'extension', received_on: '2026-02-01' })).data;
    const o = (await t.admin.get(`/api/orders/${ext.id}`)).data;
    assert.deepEqual(o.stages.filter(s => s.status === 'skipped').map(s => s.code), ['recruiting', 'employer_interview', 'visas', 'arrival']);
    assert.equal((await t.admin.get(`/api/orders/${ext.id}/schedule`)).data.length, 10);
    assert.equal((await t.admin.post(`/api/orders/${ext.id}/stages/visas/done`)).status, 400);
    const season = (await t.admin.post('/api/orders', { employer_id: emp.id, title: 'Сезон', visa_type: 'visa_3m', received_on: '2026-02-01' })).data;
    const single = (await t.admin.post('/api/orders', { employer_id: emp.id, title: 'Единно', visa_type: 'single_permit', received_on: '2026-02-01' })).data;
    const end = async id => (await t.admin.get(`/api/orders/${id}/schedule`)).data.at(-1).end_date;
    assert.ok(await end(season.id) < await end(single.id));
    // the visa type can change before the paperwork starts; the plan follows
    const p = await t.admin.patch(`/api/orders/${single.id}`, { visa_type: 'extension' });
    assert.equal(p.status, 200, JSON.stringify(p.data));
    assert.equal((await t.admin.get(`/api/orders/${single.id}/schedule`)).data.length, 10);
    assert.equal((await t.admin.post('/api/orders', { employer_id: emp.id, title: 'x', visa_type: 'nope' })).status, 400);
  } finally { await t.stop(); }
});

test('a stage finished late moves the rest of the plan; the baseline stays', async () => {
  const t = await start();
  try {
    const { order } = await seedOrder(t, { received_on: '2025-01-01' });
    const plan = (await t.admin.get(`/api/orders/${order.id}/schedule`)).data;
    const offer = plan.find(s => s.stage_code === 'offer');
    assert.ok(offer.late_days > 0, 'a 2025 plan is late today');
    await t.admin.post(`/api/orders/${order.id}/stages/offer/done`);
    const after = (await t.admin.get(`/api/orders/${order.id}/schedule`)).data;
    const today = new Date().toISOString().slice(0, 10);
    assert.equal(after.find(s => s.stage_code === 'offer').end_date, today);
    const contract = after.find(s => s.stage_code === 'contract');
    assert.ok(contract.start_date > today);
    assert.equal(contract.baseline_start, plan.find(s => s.stage_code === 'contract').baseline_start);
    assert.ok(contract.slip_days > 0);
    // a bar can be edited by hand; end before start is refused
    const r = await t.admin.patch(`/api/schedule-items/${contract.id}`, { start_date: '2030-01-10', end_date: '2030-01-01' });
    assert.equal(r.status, 400);
    assert.equal((await t.admin.patch(`/api/schedule-items/${contract.id}`, { start_date: '2030-01-01', end_date: '2030-01-10' })).status, 200);
    const cal = (await t.admin.get(`/api/orders/${order.id}/calendar`)).data;
    assert.deepEqual(cal.lanes.map(l => l.key), ['key', 'plan', 'payments', 'workers', 'tasks']);
    const all = (await t.admin.get('/api/calendar?from=2025-01-01&to=2031-01-01')).data;
    assert.equal(all.rows.length, 1);
    assert.ok(all.rows[0].items.length > 5);
  } finally { await t.stop(); }
});
