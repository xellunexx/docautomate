// Настаняване, сигнали и замени по гаранция, банка/каса, експорт за Excel.
import test from 'node:test';
import assert from 'node:assert/strict';
import { start, seedOrder } from './helpers.mjs';
import { toCsv } from '../server/routes_finance.js';

test('housing for the workers: beds, dates, who pays; the money stays hidden from those who do not see money', async () => {
  const t = await start();
  try {
    const coord = await t.mkUser('coord1', 'coordinator');
    const { order } = await seedOrder(t);
    assert.equal((await coord.post('/api/accommodations', { order_id: order.id, place: 'Квартира', beds: 4, occupied: 6 })).status, 400);
    assert.equal((await coord.post('/api/accommodations', { order_id: order.id, place: 'Квартира', date_from: '2026-05-01', date_to: '2026-04-01' })).status, 400);
    const a = (await coord.post('/api/accommodations', { order_id: order.id, place: 'Общежитие Тест', address: 'Пловдив, ул. Тестова 5', beds: 12, occupied: 10, monthly_cost: 2400, paid_by: 'employer', date_from: '2026-05-01' })).data;
    assert.equal(a.order_code, order.code);
    const mine = (await coord.get(`/api/orders/${order.id}/accommodations`)).data;
    assert.equal(mine.length, 1);
    assert.equal(mine[0].monthly_cost, null, 'a coordinator sees the place, not the rent');
    assert.equal(mine[0].paid_by, 'employer', 'who pays is not a sum, so it stays visible');
    assert.equal((await t.admin.get('/api/accommodations')).data[0].monthly_cost, 2400);
    assert.equal((await coord.patch(`/api/accommodations/${a.id}`, { occupied: 13 })).status, 400);
    assert.equal((await coord.patch(`/api/accommodations/${a.id}`, { occupied: 12 })).data.occupied, 12);
  } finally { await t.stop(); }
});

test('issues: a replacement within the guarantee is free until the included ones run out', async () => {
  const t = await start();
  try {
    const legal = await t.mkUser('legal1', 'contracts');
    const rec = await t.mkUser('rec1', 'recruiter');
    const agent = await t.mkUser('agent1', 'agent');
    const { order } = await seedOrder(t);
    await t.admin.patch(`/api/orders/${order.id}`, { agent_id: agent.id });
    const c = (await legal.post(`/api/orders/${order.id}/contract`, { fee_per_worker: 1000, guarantee_months: 6, replacements_included: 1 })).data;
    assert.equal(c.guarantee_months, 6);
    await t.admin.post(`/api/contracts/${c.id}/sign`, { signed_on: new Date().toISOString().slice(0, 10) });
    let r = (await t.admin.get(`/api/orders/${order.id}/issues`)).data;
    assert.equal(r.guarantee.active, true);
    assert.equal(r.guarantee.left, 1);
    const i1 = (await agent.post(`/api/orders/${order.id}/issues`, { kind: 'replacement', title: 'Работник TEST A се върна', worker_ref: '12' })).data;
    assert.equal(i1.in_guarantee, 1);
    assert.equal(i1.assigned_dept, 'recruitment');
    const i2 = (await t.admin.post(`/api/orders/${order.id}/issues`, { kind: 'replacement', title: 'Втора замяна' })).data;
    assert.equal(i2.in_guarantee, 0, 'the included replacement is used up');
    t.sync();
    assert.ok((await rec.get('/api/notifications')).data.some(n => n.title.startsWith('Нов сигнал')));
    assert.equal((await rec.post(`/api/issues/${i1.id}/resolve`, {})).status, 400, 'say how it was solved');
    assert.equal((await rec.post(`/api/issues/${i1.id}/resolve`, { resolution: 'изпратен нов кандидат' })).data.status, 'resolved');
    t.sync();
    assert.ok((await agent.get('/api/notifications')).data.some(n => n.title.startsWith('Решен сигнал')));
    assert.equal((await t.admin.get('/api/issues?open=1')).data.length, 1);
    assert.equal((await t.admin.post(`/api/orders/${order.id}/issues`, { kind: 'nope', title: 'x' })).status, 400);
    assert.equal((await t.admin.post(`/api/orders/${order.id}/issues`, { kind: 'left', title: 'Изчезнал' })).data.in_guarantee, null);
  } finally { await t.stop(); }
});

test('cash or bank, and the Excel exports', async () => {
  const t = await start();
  try {
    const acc = await t.mkUser('acc1', 'accounting');
    const rec = await t.mkUser('rec1', 'recruiter');
    const { order } = await seedOrder(t);
    await acc.post('/api/transactions', { kind: 'expense', category: 'state_fee', amount: 120.5, counterparty: 'Агенция по заетостта', order_id: order.id, method: 'cash', description: 'такса; разрешение' });
    const x = await acc.get('/api/export/expenses.csv');
    assert.equal(x.status, 200);
    assert.ok(x.data.startsWith('Фирма;Код;Дата;Вид'), x.data.slice(0, 40)); // a3: every export row is labeled with its firm; fetch drops the BOM
    assert.ok(x.data.includes('120,5;каса'));
    assert.ok(x.data.includes('"такса; разрешение"'));
    assert.equal((await acc.get('/api/export/invoices.csv')).status, 200);
    assert.equal((await acc.get('/api/export/employers.csv')).status, 200);
    assert.ok((await rec.get('/api/export/orders.csv')).data.includes(order.code));
    assert.equal((await rec.get('/api/export/expenses.csv')).status, 403);
    assert.equal((await acc.get('/api/export/nothing.csv')).status, 404);
  } finally { await t.stop(); }
});
