// Shared test harness: a fresh database and HTTP server per test file. All names and numbers are made up.
import os from 'node:os';
import path from 'node:path';
import fs from 'node:fs';
import { openDb } from '../server/db.js';
import { drain } from '../server/core.js';
import { createApp } from '../server/app.js';
import { ROUTES } from '../server/index.js';

export async function start() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'erp-test-'));
  const db = openDb(path.join(dir, 't.db'));
  const app = createApp(db, ROUTES);
  const server = await new Promise(r => { const s = app.listen(0, '127.0.0.1', () => r(s)); });
  const base = `http://127.0.0.1:${server.address().port}`;
  const client = () => {
    let cookie = '';
    const call = async (method, url, body, headers = {}) => {
      const isForm = body instanceof FormData;
      const res = await fetch(base + url, { method, headers: { ...(isForm ? {} : { 'content-type': 'application/json' }), cookie, ...headers },
        body: body === undefined ? undefined : isForm ? body : JSON.stringify(body) });
      const sc = res.headers.get('set-cookie');
      if (sc) cookie = sc.split(';')[0];
      const text = await res.text();
      let data = null; try { data = JSON.parse(text); } catch { data = text; }
      return { status: res.status, data };
    };
    return { get: u => call('GET', u), post: (u, b) => call('POST', u, b ?? {}), put: (u, b) => call('PUT', u, b), patch: (u, b) => call('PATCH', u, b),
      login: (username, password = 'password123') => call('POST', '/api/auth/login', { username, password }) };
  };
  const admin = client();
  await admin.post('/api/auth/setup', { username: 'admin', full_name: 'Тест Админ', password: 'password123' });
  const ids = { admin: 1 };
  const mkUser = async (username, role) => { const r = await admin.post('/api/users', { username, full_name: 'Тест ' + username, role, password: 'password123' }); ids[username] = r.data.id; const c = client(); await c.login(username); c.id = r.data.id; return c; };
  const stop = async () => { await new Promise(r => server.close(r)); db.close(); fs.rmSync(dir, { recursive: true, force: true }); };
  return { db, dir, base, client, admin, mkUser, ids, stop, sync: () => drain(db, { ignoreBackoff: true }) };
}

/** Employer + order with 10 workers, single permit. empExtra overrides the employer fields (a second order in one test needs its own ЕИК). */
export async function seedOrder(t, extra = {}, empExtra = {}) {
  const state = (await t.admin.get('/api/auth/state')).data;
  const targetFirm = extra.firm_id == null ? null : Number(extra.firm_id);
  const switched = targetFirm != null && state.active_firm_id !== targetFirm;
  if (switched) await t.admin.post('/api/auth/active-firm', { firm_id: targetFirm });
  try {
    const emp = (await t.admin.post('/api/employers', { name: 'Тест Строй ЕООД', eik: '123456789', mol: 'Иван Тестов', phone: '0888000000', address: 'София, ул. Тестова 1', ...empExtra })).data;
    const order = (await t.admin.post('/api/orders', { employer_id: emp.id, title: '10 заварчици', position: 'Заварчик', workers_needed: 10, visa_type: 'single_permit',
      source_country: 'Индия', salary: 1200, received_on: '2026-01-05', needed_by: '2026-06-30', ...extra })).data;
    return { emp, order };
  } finally {
    if (switched && state.active_firm_id) await t.admin.post('/api/auth/active-firm', { firm_id: state.active_firm_id });
  }
}
