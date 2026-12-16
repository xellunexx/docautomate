// Firm separation acceptance probes. The endpoint lists are deliberately exhaustive by feature:
// every firm-bearing list, object route, child route, export, search/notice/event surface, and write action is probed.
import test from 'node:test';
import assert from 'node:assert/strict';
import { start } from './helpers.mjs';

const FIRM_TABLES = ['employers', 'orders', 'contracts', 'contract_versions', 'contract_payments', 'amendments', 'transactions', 'payment_requests', 'approvals',
  'accommodations', 'issues', 'tasks', 'messages', 'documents', 'document_versions', 'events', 'notifications'];
const MARK = 'SMSECRET-CROSSFIRM';

function addIntegratedFirmColumns(db) {
  // A3 owns the production tagging migration. This test database intentionally has the post-integration shape,
  // so A4's enforcement is measured against real firm tags instead of the legacy all-visible fallback.
  for (const table of FIRM_TABLES) {
    if (!db.prepare(`PRAGMA table_info(${table})`).all().some(c => c.name === 'firm_id')) db.exec(`ALTER TABLE ${table} ADD COLUMN firm_id INTEGER REFERENCES firms(id)`);
  }
}
async function ok(res, label) {
  assert.equal(res.status, 200, `${label}: ${res.status} ${JSON.stringify(res.data)}`);
  return res.data;
}
async function hidden(client, method, url, body) {
  const res = await client[method](url, body);
  assert.ok([403, 404].includes(res.status), `${method.toUpperCase()} ${url} leaked or reached business validation: ${res.status} ${JSON.stringify(res.data)}`);
}
function assertNoSecret(payload, label) {
  const text = typeof payload === 'string' ? payload : JSON.stringify(payload);
  assert.ok(!text.includes(MARK), `${label} leaked firm-B data: ${text.slice(0, 500)}`);
}

test('firm separation: systematic leak probes, explicit dual grant, and master-only audited grants', async () => {
  const t = await start();
  try {
    addIntegratedFirmColumns(t.db);
    const firms = await ok(await t.admin.get('/api/access/firms'), 'firms');
    const scFirm = firms.find(f => f.code === 'SC'), smFirm = firms.find(f => f.code === 'SM');
    assert.ok(scFirm && smFirm, 'seed firms SC and SM exist');

    const sc = await t.mkUser('sc_user', 'manager');
    const sm = await t.mkUser('sm_user', 'manager');
    const dual = await t.mkUser('dual_user', 'manager');

    // Grant gate before any grant: even a broad manager role cannot use the master-only grant function.
    const denied = await sc.put(`/api/access/grants/${sc.id}`, { firm_ids: [scFirm.id], primary_firm_id: scFirm.id });
    assert.equal(denied.status, 403, 'non-master grant attempt must be rejected');

    for (const [client, ids] of [[sc, [scFirm.id]], [sm, [smFirm.id]], [dual, [scFirm.id]]]) {
      await ok(await t.admin.put(`/api/access/grants/${client.id}`, { firm_ids: ids, primary_firm_id: ids[0] }), 'master grant');
    }
    const grantRows = await ok(await t.admin.get('/api/access/grants'), 'grant audit view');
    const scRow = grantRows.find(u => u.id === sc.id)?.firms.find(f => f.firm_id === scFirm.id);
    assert.equal(scRow?.granted_by, t.ids.admin ?? 1, 'grant audit carries granted_by');
    assert.ok(scRow?.granted_at, 'grant audit carries granted_at');

    // Positive control: firm-SC data exists and remains visible to its own user.
    const scEmp = await ok(await sc.post('/api/employers', { name: 'SCVISIBLE employer', eik: '100000001', mol: 'SC MOL' }), 'create SC employer');
    const scOrder = await ok(await sc.post('/api/orders', { employer_id: scEmp.id, title: 'SCVISIBLE order', position: 'Welder', workers_needed: 2, visa_type: 'single_permit', received_on: '2026-01-05' }), 'create SC order');
    assert.ok((await sc.get(`/api/orders/${scOrder.id}`)).data.title.includes('SCVISIBLE'));

    // A complete firm-SM object graph built through the real API wherever the app has a write lane.
    const smEmp = await ok(await sm.post('/api/employers', { name: `${MARK} employer`, eik: '200000002', mol: 'SM MOL' }), 'create SM employer');
    const smOrder = await ok(await sm.post('/api/orders', { employer_id: smEmp.id, title: `${MARK} order`, position: 'Welder', workers_needed: 3, visa_type: 'single_permit', received_on: '2026-01-05', notes: MARK }), 'create SM order');
    let smContract = await ok(await sm.post(`/api/orders/${smOrder.id}/contract`, { fee_per_worker: 1000, workers: 3, terms: MARK }), 'create SM contract');
    smContract = await ok(await sm.post(`/api/contracts/${smContract.id}/sign`, { signed_on: '2026-01-10' }), 'sign SM contract');
    await ok(await sm.post(`/api/contracts/${smContract.id}/amendments`, { title: `${MARK} amendment`, new_fee_per_worker: 1100, reason: MARK }), 'create SM amendment');
    const smTx = await ok(await sm.post('/api/transactions', { kind: 'expense', order_id: smOrder.id, category: 'other', amount: 25, counterparty: `${MARK} payee`, description: MARK, tx_date: '2026-01-11' }), 'create SM transaction');
    const smInvoice = await ok(await sm.post('/api/transactions', { kind: 'invoice', order_id: smOrder.id, amount: 100, description: MARK, counterparty: `${MARK} client`, tx_date: '2026-01-11' }), 'create SM invoice');
    const smSmallRequest = await ok(await sm.post('/api/payment-requests', { order_id: smOrder.id, category: 'other', amount: 10, payee: `${MARK} small payee`, reason: MARK }), 'create small SM payment request');
    const smLargeRequest = await ok(await sm.post('/api/payment-requests', { order_id: smOrder.id, category: 'other', amount: 999, payee: `${MARK} large payee`, reason: MARK }), 'create large SM payment request');
    const smMessage = await ok(await sm.post('/api/messages', { order_id: smOrder.id, body: `${MARK} order message` }), 'create SM order message');
    const smGeneralMessage = await ok(await sm.post('/api/messages', { body: `${MARK} general message` }), 'create SM general message');
    const smTask = await ok(await sm.post('/api/tasks', { order_id: smOrder.id, title: `${MARK} task`, assignee_id: sm.id, due_date: '2026-02-01' }), 'create SM task');
    const fd = new FormData();
    fd.append('category', 'other'); fd.append('title', `${MARK} document`); fd.append('file', new Blob([MARK], { type: 'text/plain' }), 'sm-secret.txt');
    const smDoc = await ok(await sm.post(`/api/orders/${smOrder.id}/documents`, fd), 'upload SM document');
    const smAcc = await ok(await sm.post('/api/accommodations', { order_id: smOrder.id, place: `${MARK} housing`, beds: 4, occupied: 1, date_from: '2026-01-15' }), 'create SM accommodation');
    const smIssue = await ok(await sm.post(`/api/orders/${smOrder.id}/issues`, { kind: 'other', title: `${MARK} issue`, description: MARK }), 'create SM issue');
    t.db.prepare("INSERT INTO notifications(user_id, order_id, title, body, severity, firm_id) VALUES (?,?,?,?, 'info', ?)")
      .run(sm.id, smOrder.id, `${MARK} notification`, MARK, smFirm.id);
    await t.sync();

    const scheduleItem = t.db.prepare('SELECT id FROM schedule_items WHERE order_id = ? ORDER BY id LIMIT 1').get(smOrder.id);
    const approval = t.db.prepare("SELECT id FROM approvals WHERE order_id = ? ORDER BY id LIMIT 1").get(smOrder.id);
    const amendment = t.db.prepare('SELECT id FROM amendments WHERE contract_id = ? ORDER BY id LIMIT 1').get(smContract.id);
    const contractPayment = t.db.prepare('SELECT id FROM contract_payments WHERE contract_id = ? ORDER BY id LIMIT 1').get(smContract.id);
    const contractVersion = t.db.prepare('SELECT id FROM contract_versions WHERE contract_id = ? ORDER BY id LIMIT 1').get(smContract.id);
    const event = t.db.prepare('SELECT id FROM events WHERE order_id = ? ORDER BY id LIMIT 1').get(smOrder.id);
    const notification = t.db.prepare('SELECT id FROM notifications WHERE title LIKE ? ORDER BY id LIMIT 1').get(`${MARK}%`);
    const docVersion = smDoc.versions[smDoc.versions.length - 1];
    assert.ok(scheduleItem && approval && amendment && contractPayment && contractVersion && event && notification && docVersion, 'fixture graph complete');

    // Contract shape proof: objects created after tagging really carry the firm, not just a leaky null tag hidden by parent-order checks.
    const firmTaggedRows = [
      ['employers', smEmp.id], ['orders', smOrder.id], ['contracts', smContract.id], ['contract_versions', contractVersion.id], ['contract_payments', contractPayment.id], ['amendments', amendment.id],
      ['transactions', smTx.id], ['transactions', smInvoice.id], ['payment_requests', smSmallRequest.id], ['payment_requests', smLargeRequest.id],
      ['approvals', approval.id], ['accommodations', smAcc.id], ['issues', smIssue.id], ['tasks', smTask.id], ['messages', smMessage.id],
      ['messages', smGeneralMessage.id], ['documents', smDoc.id], ['document_versions', docVersion.id], ['notifications', notification.id]
    ];
    for (const [table, id] of firmTaggedRows) {
      assert.equal(t.db.prepare(`SELECT firm_id FROM ${table} WHERE id = ?`).get(id)?.firm_id, smFirm.id, `${table}#${id} must carry firm SM`);
    }
    for (const row of t.db.prepare('SELECT id, firm_id FROM events WHERE order_id = ?').all(smOrder.id))
      assert.equal(row.firm_id, smFirm.id, `event#${row.id} must inherit firm SM`);
    const amendmentApproval = t.db.prepare("SELECT id FROM approvals WHERE entity_type = 'amendment' AND entity_id = ?").get(amendment.id);
    assert.equal(t.db.prepare('SELECT firm_id FROM approvals WHERE id = ?').get(amendmentApproval.id)?.firm_id, smFirm.id, 'amendment approval must carry firm SM');

    // Read/list probe matrix: every collection, aggregate, search, calendar, dashboard, identity list, notice list, event list and CSV export.
    const collectionProbes = [
      '/api/orders', '/api/employers', '/api/contracts', '/api/finance/summary', '/api/transactions', '/api/transactions?kind=invoice',
      '/api/transactions?kind=receipt', '/api/transactions?kind=expense', '/api/payment-requests', '/api/approvals?status=all',
      '/api/accommodations', '/api/issues', '/api/tasks?scope=all', '/api/messages', '/api/messages?channel=general',
      '/api/notifications', `/api/search?q=${encodeURIComponent(MARK)}`, '/api/events', '/api/calendar', '/api/dashboard', '/api/people', '/api/users',
      '/api/export/orders.csv', '/api/export/invoices.csv', '/api/export/receipts.csv', '/api/export/expenses.csv', '/api/export/employers.csv'
    ];
    for (const url of collectionProbes) {
      const res = await sc.get(url);
      assert.equal(res.status, 200, `collection probe ${url}: ${res.status} ${JSON.stringify(res.data).slice(0, 200)}`);
      assertNoSecret(res.data, `collection probe ${url}`);
    }
    const people = await ok(await sc.get('/api/people'), 'people');
    assert.ok(!people.some(u => u.id === sm.id), 'people leaks the other firm user');
    const visibleUsers = await ok(await sc.get('/api/users'), 'users');
    assert.ok(!visibleUsers.some(u => u.id === sm.id), 'users leaks the other firm user');

    // Order-scoped read routes: each parameterised object route is tried with the real firm-B id.
    for (const path of ['', '/schedule', '/calendar', '/workers', '/history', '/contract', '/finance', '/messages', '/tasks', '/documents', '/issues', '/accommodations'])
      await hidden(sc, 'get', `/api/orders/${smOrder.id}${path}`);
    await hidden(sc, 'get', `/api/contract-versions/${contractVersion.id}`);
    await hidden(sc, 'get', `/api/documents/${docVersion.id}/file`);

    // Write probe matrix: order lifecycle, schedule, contract lifecycle/payments/amendment, finance, approvals,
    // tasks, documents, messages, care objects, employer editing, event retry, and cross-employer order creation.
    const writeProbes = [
      ['patch', `/api/orders/${smOrder.id}`, { title: 'tampered' }], ['post', `/api/orders/${smOrder.id}/status`, { status: 'on_hold' }],
      ['post', `/api/orders/${smOrder.id}/stages/offer/done`, {}], ['post', `/api/orders/${smOrder.id}/schedule/generate`, { start: '2026-01-01' }],
      ['patch', `/api/schedule-items/${scheduleItem.id}`, { note: 'tampered' }], ['post', `/api/orders`, { employer_id: smEmp.id, title: 'cross write', position: 'x', workers_needed: 1 }],
      ['post', `/api/orders/${smOrder.id}/contract`, { fee_per_worker: 1 }], ['patch', `/api/contracts/${smContract.id}`, { terms: 'tampered' }],
      ['post', `/api/contracts/${smContract.id}/submit`, {}], ['post', `/api/contracts/${smContract.id}/sign`, {}], ['post', `/api/contracts/${smContract.id}/terminate`, {}],
      ['put', `/api/contracts/${smContract.id}/payments`, { rows: [{ label: 'x', amount: 1 }] }], ['post', `/api/contract-payments/${contractPayment.id}/invoice`, {}],
      ['post', `/api/contracts/${smContract.id}/amendments`, { new_fee_per_worker: 1 }], ['post', `/api/transactions/${smTx.id}/void`, { reason: 'tampered' }],
      ['post', '/api/transactions', { kind: 'expense', order_id: smOrder.id, category: 'other', amount: 1, counterparty: 'x' }],
      ['post', '/api/payment-requests', { order_id: smOrder.id, category: 'other', amount: 1, payee: 'x' }],
      ['post', `/api/payment-requests/${smSmallRequest.id}/pay`, {}], ['post', `/api/payment-requests/${smLargeRequest.id}/pay`, {}],
      ['post', `/api/approvals/${approval.id}/decide`, { decision: 'approve' }], ['post', `/api/orders/${smOrder.id}/messages`, { body: 'tampered' }],
      ['post', '/api/tasks', { order_id: smOrder.id, title: 'tampered', assignee_id: sc.id }], ['post', `/api/tasks/${smTask.id}/done`, {}],
      ['post', `/api/orders/${smOrder.id}/documents`, {}], ['post', `/api/documents/${smDoc.id}/versions`, {}],
      ['post', '/api/accommodations', { order_id: smOrder.id, place: 'tampered' }], ['patch', `/api/accommodations/${smAcc.id}`, { note: 'tampered' }],
      ['post', `/api/orders/${smOrder.id}/issues`, { kind: 'other', title: 'tampered' }], ['post', `/api/issues/${smIssue.id}/resolve`, { resolution: 'tampered' }],
      ['post', `/api/events/${event.id}/retry`, {}], ['patch', `/api/employers/${smEmp.id}`, { notes: 'tampered' }]
    ];
    for (const [method, url, body] of writeProbes) await hidden(sc, method, url, body);

    // Blind ID acceptance is not enough: the read marker write must not reach the other firm's notification row.
    await ok(await sc.post('/api/notifications/read', { ids: [notification.id] }), 'notification read probe response');
    assert.equal(t.db.prepare('SELECT COUNT(*) n FROM notification_reads WHERE notification_id = ? AND user_id = ?').get(notification.id, sc.id).n, 0,
      'cross-firm notification was marked read');

    // Dual access is not implicit: before the second grant the dual user is still blind to SM.
    await hidden(dual, 'get', `/api/orders/${smOrder.id}`);
    let state = await ok(await dual.get('/api/auth/state'), 'dual state before second grant');
    assert.deepEqual(state.firms.map(f => f.id), [scFirm.id]);

    // Explicit master grant opens both firms, and the switcher validates membership.
    await ok(await t.admin.put(`/api/access/grants/${dual.id}`, { firm_ids: [scFirm.id, smFirm.id], primary_firm_id: scFirm.id }), 'grant dual SM');
    const invalidSwitch = await dual.post('/api/auth/active-firm', { firm_id: 999999 });
    assert.equal(invalidSwitch.status, 403);
    await ok(await dual.post('/api/auth/active-firm', { firm_id: smFirm.id }), 'switch dual to SM');
    state = await ok(await dual.get('/api/auth/state'), 'dual state after grant');
    assert.deepEqual(state.firms.map(f => f.id).sort(), [scFirm.id, smFirm.id].sort());
    assert.equal(state.active_firm_id, smFirm.id);
    const dualRead = await dual.get(`/api/orders/${smOrder.id}`);
    assert.equal(dualRead.status, 200, 'dual user reads SM only after explicit grant');

    // Revocation closes the door again and clears a stale active-firm session value.
    await ok(await t.admin.put(`/api/access/grants/${dual.id}`, { firm_ids: [scFirm.id], primary_firm_id: scFirm.id }), 'revoke dual SM');
    await hidden(dual, 'get', `/api/orders/${smOrder.id}`);
    state = await ok(await dual.get('/api/auth/state'), 'dual state after revoke');
    assert.equal(state.active_firm_id, scFirm.id);
  } finally {
    await t.stop();
  }
});
