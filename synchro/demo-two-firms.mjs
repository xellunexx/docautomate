// Demo evidence capture: starts the real server on a free port with fixture data —
// two firms (SC + SM), invoices in both series, per-firm summaries — prints evidence, then stops.
// Usage: node demo-two-firms.mjs
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const PORT = 4819;
const DATA = path.resolve(import.meta.dirname, 'demo-data');
fs.rmSync(DATA, { recursive: true, force: true });
fs.mkdirSync(DATA, { recursive: true });

const srv = spawn(process.execPath, ['server/index.js'], { env: { ...process.env, ERP_PORT: String(PORT), ERP_DATA: DATA }, stdio: 'pipe' });
const out = [];
const say = s => { out.push(s); console.log(s); };

const base = `http://127.0.0.1:${PORT}`;
let cookie = '';
async function call(method, url, body) {
  const res = await fetch(base + url, { method, headers: { 'content-type': 'application/json', cookie }, body: body === undefined ? undefined : JSON.stringify(body) });
  const sc = res.headers.get('set-cookie'); if (sc) cookie = sc.split(';')[0];
  return { status: res.status, data: await res.json().catch(() => null) };
}
const get = u => call('GET', u), post = (u, b) => call('POST', u, b ?? {});
const money = n => Number(n || 0).toFixed(2);

try {
  for (let i = 0; i < 60; i++) { try { const r = await fetch(base + '/api/auth/me'); if (r.status) break; } catch { await new Promise(r => setTimeout(r, 250)); } }

  say('=== A3 demo: two strictly separated firms in one synchro instance ===');
  await post('/api/auth/setup', { username: 'admin', full_name: 'Демо Админ', password: 'password123' });
  await post('/api/auth/login', { username: 'admin', password: 'password123' });

  const sm = (await post('/api/firms', { code: 'SM', name: 'Staff Management' })).data;
  say('\n--- GET /api/firms ---');
  const firms = (await get('/api/firms')).data;
  for (const f of firms) say(`firm ${f.id}: ${f.code} — ${f.name}`);

  // one employer per firm, one order per firm, contract signed, first payment invoiced
  const empSC = (await post('/api/employers', { name: 'Строй Консулт ЕООД', eik: '111111111', mol: 'Иван Иванов', phone: '0888000001', address: 'София' })).data;
  const empSM = (await post('/api/employers', { name: 'Лизинг Персонал АД', eik: '222222222', mol: 'Петър Петров', phone: '0888000002', address: 'Пловдив' })).data;
  const oSC = (await post('/api/orders', { employer_id: empSC.id, title: '10 заварчици (SC)', position: 'Заварчик', workers_needed: 10, visa_type: 'single_permit', source_country: 'Индия', salary: 1200, received_on: '2026-01-05', needed_by: '2026-06-30' })).data;
  const oSM = (await post('/api/orders', { employer_id: empSM.id, title: '5 оператори (SM)', position: 'Оператор', workers_needed: 5, visa_type: 'single_permit', source_country: 'Индия', salary: 1100, received_on: '2026-01-06', needed_by: '2026-07-31', firm_id: sm.id })).data;
  say(`\norders: SC order id ${oSC.id} firm_id=${oSC.firm_id} | SM order id ${oSM.id} firm_id=${oSM.firm_id}`);

  for (const o of [oSC, oSM]) {
    const c = (await post(`/api/orders/${o.id}/contract`, { fee_per_worker: 1000, workers: o === oSC ? 10 : 5 })).data;
    await post(`/api/contracts/${c.id}/submit`);
    await post(`/api/contracts/${c.id}/sign`, { signed_on: '2026-01-10' });
  }
  const cSC = (await get(`/api/orders/${oSC.id}/contract`)).data;
  const cSM = (await get(`/api/orders/${oSM.id}/contract`)).data;
  await post(`/api/contract-payments/${cSC.payments[0].id}/invoice`, {});
  await post(`/api/contract-payments/${cSM.payments[0].id}/invoice`, {});

  // manual invoice + expense in each firm
  await post('/api/transactions', { kind: 'invoice', employer_id: empSC.id, amount: 1000, vat: 200, firm_id: 1, tx_date: '2026-02-01', description: 'консултация SC' });
  await post('/api/transactions', { kind: 'invoice', employer_id: empSM.id, amount: 500, vat: 100, firm_id: sm.id, tx_date: '2026-02-01', description: 'лизинг SM' });
  await post('/api/transactions', { kind: 'expense', counterparty: 'Офисна търговия', category: 'office', amount: 150, firm_id: 1, tx_date: '2026-02-02' });
  await post('/api/transactions', { kind: 'expense', counterparty: 'SM Транспорт', category: 'transport', amount: 80, firm_id: sm.id, tx_date: '2026-02-02' });

  say('\n--- GET /api/transactions?kind=invoice (combined, labeled) ---');
  for (const i of (await get('/api/transactions?kind=invoice')).data) say(`${i.code}  firm=${i.firm_code}  ${money(i.gross)} лв.  ${i.employer_name || ''} ${i.description || ''}`);

  say('\n--- GET /api/finance/summary (combined + byFirm) ---');
  const sum = (await get('/api/finance/summary')).data;
  say(`total: invoiced=${money(sum.total.invoiced)} expenses=${money(sum.total.expenses)} margin=${money(sum.total.margin)}`);
  for (const f of sum.byFirm) say(`byFirm ${f.firm_code}: invoiced=${money(f.invoiced)} received=${money(f.received)} expenses=${money(f.expenses)} margin=${money(f.margin)}`);

  say('\n--- narrowing: ?firm=1 (SC) vs ?firm=' + sm.id + ' (SM) ---');
  const sc = (await get('/api/finance/summary?firm=1')).data;
  const smS = (await get(`/api/finance/summary?firm=${sm.id}`)).data;
  say(`SC only: invoiced=${money(sc.total.invoiced)} expenses=${money(sc.total.expenses)}`);
  say(`SM only: invoiced=${money(smS.total.invoiced)} expenses=${money(smS.total.expenses)}`);

  const invSC = (await get('/api/transactions?kind=invoice&firm=1')).data;
  const invSM = (await get(`/api/transactions?kind=invoice&firm=${sm.id}`)).data;
  say(`SC invoices: ${invSC.map(i => i.code).join(', ')}`);
  say(`SM invoices: ${invSM.map(i => i.code).join(', ')}`);

  say('\n--- export /api/export/invoices.csv (first lines) ---');
  const csv = await (await fetch(base + '/api/export/invoices.csv', { headers: { cookie } })).text();
  say(csv.split('\n').slice(0, 5).join('\n'));
} catch (e) {
  say('DEMO ERROR: ' + (e?.message || e));
} finally {
  srv.kill();
  fs.writeFileSync(path.resolve(import.meta.dirname, 'demo-evidence.txt'), out.join('\n') + '\n');
  console.log('\nserver stopped; evidence in demo-evidence.txt');
}
