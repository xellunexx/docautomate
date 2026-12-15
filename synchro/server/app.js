// HTTP application: session auth, users and rights, settings, employers. Business routes live in routes_*.js.
import express from 'express';
import path from 'node:path';
import fs from 'node:fs';
import { tx, nextCode } from './db.js';
import { bootstrap, HttpError, bad, hashPassword, verifyPassword, createSession, userFromToken, need, needAdmin, needMaster, needFirm, scopeRows, stampFirm, audit, record, updateRow, reindex, visibleUsers, ROLES, RESOURCES, VISA_TYPES } from './core.js';

const parseCookie = header => Object.fromEntries(String(header).split(';').map(p => p.trim().split('=')).filter(p => p[0] && p.length > 1).map(([k, ...v]) => [k, decodeURIComponent(v.join('='))]));
export const COOKIE = 'erp_sid';
export const pick = (o, keys) => Object.fromEntries(keys.filter(k => o[k] !== undefined).map(k => [k, o[k] === '' ? null : o[k]]));
export const reqStr = (v, label) => { if (typeof v !== 'string' || !v.trim()) throw bad(`Полето „${label}“ е задължително`); return v.trim(); };
export const num = (v, label, { min = 0 } = {}) => { const n = Number(v); if (v === null || v === undefined || v === '' || !Number.isFinite(n) || n < min) throw bad(`Невалидна стойност за „${label}“`); return n; };
export const isoDate = (v, label, { required = false } = {}) => {
  if (v == null || v === '') { if (required) throw bad(`Полето „${label}“ е задължително`); return null; }
  if (!/^\d{4}-\d{2}-\d{2}$/.test(String(v)) || isNaN(Date.parse(v))) throw bad(`Невалидна дата за „${label}“`);
  return String(v);
};
/** Wrap a synchronous handler: returned value becomes JSON, thrown errors go to the error middleware. */
export const h = fn => (req, res, next) => { try { const r = fn(req, res); if (r !== undefined && !res.headersSent) res.json(r); } catch (e) { next(e); } };
/** The proxy header is believed only when the connection comes from this machine (the tunnel). */
export const resolveClientIp = (headers, remote) => (/^(::1|(::ffff:)?127\.)/.test(remote || '') && headers['cf-connecting-ip']) ? String(headers['cf-connecting-ip']) : String(remote || 'unknown');

export function createApp(db, routeModules = []) {
  bootstrap(db);
  const app = express();
  app.disable('x-powered-by');
  const viaPublicTunnel = req => !!(req.headers['cf-connecting-ip'] || req.headers['cdn-loop'] || req.headers['cf-ray']);
  const clientIp = req => resolveClientIp(req.headers, req.socket.remoteAddress);
  app.use((req, res, next) => { res.setHeader('X-Content-Type-Options', 'nosniff'); res.setHeader('Referrer-Policy', 'same-origin');
    if (viaPublicTunnel(req)) { res.setHeader('Strict-Transport-Security', 'max-age=31536000'); res.setHeader('X-Robots-Tag', 'noindex, nofollow'); } next(); });
  // password guessing: 5 wrong per user+address, 20 per address, 20 per user within 15 minutes lock that key for 15 minutes
  const WINDOW = 15 * 60 * 1000, fails = new Map();
  const failKeys = (req, username) => [[`u:${String(username).toLowerCase()}|${clientIp(req)}`, 5], [`ip:${clientIp(req)}`, 20], [`any:${String(username).toLowerCase()}`, 20]];
  const lockedFor = (req, username) => { const now = Date.now(); let wait = 0;
    for (const [k, max] of failKeys(req, username)) { const f = fails.get(k); if (f && now - f.first > WINDOW) fails.delete(k); else if (f && f.count >= max) wait = Math.max(wait, f.first + WINDOW - now); }
    return wait; };
  const noteFail = (req, username) => { const now = Date.now(); for (const [k] of failKeys(req, username)) { const f = fails.get(k); if (!f || now - f.first > WINDOW) fails.set(k, { first: now, count: 1 }); else f.count++; } };
  app.use(express.json({ limit: '2mb' }));
  app.locals.db = db;

  app.use('/api', (req, _res, next) => {
    req.user = userFromToken(db, parseCookie(req.headers.cookie || '')[COOKIE]);
    req.firmIds = req.user?.firmIds || [];
    req.activeFirmId = req.user?.activeFirmId ?? null;
    next();
  });
  const setCookie = (res, token) => res.setHeader('Set-Cookie', `${COOKIE}=${token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=${token ? 14 * 86400 : 0}${res.req.headers['x-forwarded-proto'] === 'https' ? '; Secure' : ''}`);

  app.get('/api/auth/state', h(req => ({ needs_setup: !db.prepare('SELECT 1 FROM users LIMIT 1').get(), user: req.user,
    firms: req.user ? db.prepare('SELECT f.id, f.code, f.name FROM firms f JOIN user_firms uf ON uf.firm_id = f.id WHERE uf.user_id = ? ORDER BY f.id').all(req.user.id) : [],
    active_firm_id: req.user?.activeFirmId ?? null,
    departments: db.prepare('SELECT * FROM departments').all(), visa_types: VISA_TYPES,
    stages: req.user ? db.prepare('SELECT code, name, department, sort FROM stage_templates WHERE active = 1 ORDER BY sort').all() : [],
    settings: req.user ? Object.fromEntries(db.prepare('SELECT key, value FROM settings').all().map(s => [s.key, s.value]))
      : { company_name: db.prepare("SELECT value FROM settings WHERE key = 'company_name'").get()?.value ?? '' } })));
  app.post('/api/auth/setup', h((req, res) => tx(db, () => {
    if (db.prepare('SELECT 1 FROM users LIMIT 1').get()) throw new HttpError(403, 'Системата вече е настроена');
    // first setup works through the link too, but only while there are no users at all (checked above)
    const b = req.body || {};
    if (String(b.password || '').length < 8) throw bad('Паролата трябва да е поне 8 символа');
    const id = Number(db.prepare("INSERT INTO users(username, full_name, department, role, pass_hash, is_master) VALUES (?,?, 'management', 'admin', ?, 1)")
      .run(reqStr(b.username, 'Потребителско име'), reqStr(b.full_name, 'Име'), hashPassword(b.password)).lastInsertRowid);
    if (b.company_name) db.prepare("UPDATE settings SET value = ? WHERE key = 'company_name'").run(String(b.company_name));
    audit(db, { id }, { entity_type: 'user', entity_id: id, action: 'setup_admin', module: 'settings' });
    setCookie(res, createSession(db, id));
    return { ok: true };
  })));
  app.post('/api/auth/login', h((req, res) => {
    const username = String(req.body?.username || '');
    const wait = lockedFor(req, username);
    if (wait > 0) throw new HttpError(429, `Твърде много неуспешни опити. Опитайте отново след ${Math.ceil(wait / 60000)} мин.`);
    const u = db.prepare('SELECT * FROM users WHERE username = ? AND active = 1').get(username);
    if (!u || !verifyPassword(String(req.body?.password || ''), u.pass_hash)) {
      noteFail(req, username);
      audit(db, null, { entity_type: 'login', action: 'failed', after: { username, ip: clientIp(req) }, module: 'auth' });
      throw new HttpError(401, 'Грешно потребителско име или парола');
    }
    fails.delete(`u:${username.toLowerCase()}|${clientIp(req)}`); fails.delete(`any:${username.toLowerCase()}`);
    setCookie(res, createSession(db, u.id));
    return { ok: true };
  }));
  app.post('/api/auth/logout', h((req, res) => { db.prepare('DELETE FROM sessions WHERE token = ?').run(parseCookie(req.headers.cookie || '')[COOKIE] || ''); setCookie(res, ''); return { ok: true }; }));
  app.use('/api', (req, _res, next) => req.user ? next() : next(new HttpError(401, 'Необходим е вход')));

  app.post('/api/auth/active-firm', h((req) => {
    const firmId = Number(req.body?.firm_id);
    if (!Number.isInteger(firmId) || !req.firmIds.includes(firmId)) throw new HttpError(403, 'Нямате достъп до тази фирма');
    const token = parseCookie(req.headers.cookie || '')[COOKIE] || '';
    db.prepare('UPDATE sessions SET active_firm_id = ? WHERE token = ?').run(firmId, token);
    return { ok: true, active_firm_id: firmId };
  }));

  // ---- firm access: the master account alone grants or revokes firm membership; every change is audited
  app.get('/api/access/firms', h(req => { needMaster(req.user); return db.prepare('SELECT * FROM firms ORDER BY id').all(); }));
  app.post('/api/access/firms', h(req => tx(db, () => {
    needMaster(req.user);
    const b = req.body || {};
    const info = db.prepare('INSERT INTO firms(code, name) VALUES (?,?)').run(reqStr(b.code, 'Код'), reqStr(b.name, 'Име'));
    audit(db, req.user, { entity_type: 'firm', entity_id: Number(info.lastInsertRowid), action: 'create', module: 'settings' });
    return { id: Number(info.lastInsertRowid) };
  })));
  app.get('/api/access/grants', h(req => {
    needMaster(req.user);
    const users = db.prepare('SELECT id, username, full_name, department, role, active, is_master, primary_firm_id FROM users ORDER BY full_name').all();
    const rows = db.prepare(`SELECT uf.user_id, uf.firm_id, uf.granted_by, uf.granted_at, f.code, f.name, g.full_name AS granted_by_name
      FROM user_firms uf JOIN firms f ON f.id = uf.firm_id LEFT JOIN users g ON g.id = uf.granted_by ORDER BY uf.user_id, uf.firm_id`).all();
    return users.map(u => ({ ...u, firms: rows.filter(r => r.user_id === u.id).map(({ user_id, ...r }) => r) }));
  }));
  app.put('/api/access/grants/:userId', h(req => tx(db, () => {
    needMaster(req.user);
    const userId = Number(req.params.userId);
    if (!db.prepare('SELECT 1 FROM users WHERE id = ?').get(userId)) throw new HttpError(404, 'Няма такъв потребител');
    const firmIds = [...new Set((Array.isArray(req.body?.firm_ids) ? req.body.firm_ids : []).map(Number))];
    if (!firmIds.every(Number.isInteger)) throw bad('Невалиден списък с фирми');
    if (firmIds.length !== (db.prepare(`SELECT COUNT(*) n FROM firms WHERE id IN (${firmIds.map(() => '?').join(',') || 'NULL'})`).get(...firmIds)?.n ?? 0)) throw bad('Няма такава фирма');
    let primary = req.body?.primary_firm_id == null ? null : Number(req.body.primary_firm_id);
    if (primary != null && (!Number.isInteger(primary) || !firmIds.includes(primary))) throw bad('Основната фирма трябва да е сред достъпните');
    const before = db.prepare('SELECT firm_id FROM user_firms WHERE user_id = ?').all(userId).map(r => Number(r.firm_id));
    const ins = db.prepare("INSERT INTO user_firms(user_id, firm_id, granted_by, granted_at) VALUES (?,?,?,datetime('now')) ON CONFLICT(user_id, firm_id) DO NOTHING");
    for (const firmId of firmIds.filter(f => !before.includes(f))) {
      ins.run(userId, firmId, req.user.id);
      audit(db, req.user, { entity_type: 'user_firm', entity_id: userId, action: 'grant', after: { firm_id: firmId }, module: 'settings' });
    }
    const del = db.prepare('DELETE FROM user_firms WHERE user_id = ? AND firm_id = ?');
    for (const firmId of before.filter(f => !firmIds.includes(f))) {
      del.run(userId, firmId);
      audit(db, req.user, { entity_type: 'user_firm', entity_id: userId, action: 'revoke', before: { firm_id: firmId }, module: 'settings' });
    }
    if (!primary) primary = before.find(f => firmIds.includes(f)) ?? firmIds[0] ?? null;
    db.prepare('UPDATE users SET primary_firm_id = ? WHERE id = ?').run(primary, userId);
    db.prepare('UPDATE sessions SET active_firm_id = NULL WHERE user_id = ? AND active_firm_id IS NOT NULL AND active_firm_id NOT IN (SELECT firm_id FROM user_firms WHERE user_id = ?)').run(userId, userId);
    return { ok: true, user_id: userId, firm_ids: firmIds, primary_firm_id: primary };
  })));

  // ---- users, permissions, settings
  app.get('/api/users', h(req => visibleUsers(db, req.user)));
  app.post('/api/users', h(req => tx(db, () => {
    needAdmin(req.user);
    const b = req.body || {};
    if (!ROLES[b.role]) throw bad('Невалидна роля');
    if (String(b.password || '').length < 8) throw bad('Паролата трябва да е поне 8 символа');
    if (db.prepare('SELECT 1 FROM users WHERE username = ?').get(reqStr(b.username, 'Потребителско име'))) throw bad('Потребителското име е заето');
    const id = Number(db.prepare('INSERT INTO users(username, full_name, department, role, phone, email, pass_hash) VALUES (?,?,?,?,?,?,?)')
      .run(b.username.trim(), reqStr(b.full_name, 'Име'), ROLES[b.role], b.role, b.phone || null, b.email || null, hashPassword(b.password)).lastInsertRowid);
    record(db, req.user, { type: 'user.created', entity_type: 'user', entity_id: id, action: 'create', after: { username: b.username, role: b.role }, module: 'settings' });
    return { id };
  })));
  app.patch('/api/users/:id', h(req => tx(db, () => {
    needAdmin(req.user);
    const b = req.body || {}, id = Number(req.params.id);
    const before = db.prepare('SELECT username, full_name, role, department, active, phone, email FROM users WHERE id = ?').get(id);
    if (!before) throw new HttpError(404, 'Няма такъв потребител');
    const f = pick(b, ['full_name', 'phone', 'email']);
    if (b.role !== undefined) { if (!ROLES[b.role]) throw bad('Невалидна роля'); f.role = b.role; f.department = ROLES[b.role]; }
    const lastAdmin = before.role === 'admin' && before.active && db.prepare("SELECT COUNT(*) n FROM users WHERE role = 'admin' AND active = 1").get().n <= 1;
    if (lastAdmin && ((b.role !== undefined && b.role !== 'admin') || b.active === false || b.active === 0)) throw bad('Не може да премахнете последния администратор');
    if (b.active !== undefined) { f.active = b.active ? 1 : 0; if (!f.active) db.prepare('DELETE FROM sessions WHERE user_id = ?').run(id); }
    if (b.password) { if (String(b.password).length < 8) throw bad('Паролата трябва да е поне 8 символа'); f.pass_hash = hashPassword(b.password);
      db.prepare('DELETE FROM sessions WHERE user_id = ? AND token != ?').run(id, parseCookie(req.headers.cookie || '')[COOKIE] || ''); }
    updateRow(db, 'users', id, f, b.row_version);
    record(db, req.user, { type: 'user.updated', entity_type: 'user', entity_id: id, action: 'update', before, after: { ...f, pass_hash: f.pass_hash ? '(changed)' : undefined }, module: 'settings' });
    return { ok: true };
  })));
  app.get('/api/users/:id/overrides', h(req => { needAdmin(req.user); return db.prepare('SELECT * FROM user_overrides WHERE user_id = ?').all(Number(req.params.id)); }));
  app.put('/api/users/:id/overrides', h(req => tx(db, () => {
    needAdmin(req.user);
    const id = Number(req.params.id);
    const target = db.prepare('SELECT role FROM users WHERE id = ?').get(id);
    if (!target) throw new HttpError(404, 'Няма такъв потребител');
    if (target.role === 'admin') throw bad('Ограничения не могат да се задават на администратор');
    db.prepare('DELETE FROM user_overrides WHERE user_id = ?').run(id);
    const ins = db.prepare('INSERT INTO user_overrides(user_id, resource, can_read, can_write, can_approve) VALUES (?,?,?,?,?)');
    for (const r of req.body?.rows || []) {
      if (!RESOURCES.includes(String(r.resource))) throw bad(`Невалиден модул: ${r.resource}`);
      ins.run(id, String(r.resource), r.can_read == null ? null : +!!r.can_read, r.can_write == null ? null : +!!r.can_write, r.can_approve == null ? null : +!!r.can_approve);
    }
    record(db, req.user, { type: 'user.overrides_changed', entity_type: 'user', entity_id: id, action: 'overrides', after: req.body?.rows, module: 'settings' });
    return { ok: true };
  })));
  app.get('/api/permissions', h(req => { needAdmin(req.user); return { roles: Object.keys(ROLES), resources: RESOURCES, rows: db.prepare('SELECT * FROM role_permissions').all() }; }));
  app.put('/api/permissions', h(req => tx(db, () => {
    needAdmin(req.user);
    const up = db.prepare('UPDATE role_permissions SET can_read = ?, can_write = ?, can_approve = ? WHERE role = ? AND resource = ?');
    for (const r of req.body?.rows || []) { if (r.role === 'admin') continue; up.run(+!!r.can_read, +!!r.can_write, +!!r.can_approve, String(r.role), String(r.resource)); }
    record(db, req.user, { type: 'permissions.changed', entity_type: 'permissions', action: 'update', after: req.body?.rows, module: 'settings' });
    return { ok: true };
  })));
  const NUMERIC = ['vat_pct', 'payment_approval_limit', 'payment_term_days', 'plan_advance_pct', 'plan_permits_pct', 'plan_arrival_pct', 'needed_by_warn_days'];
  app.put('/api/settings', h(req => tx(db, () => {
    needAdmin(req.user);
    const body = { ...(req.body || {}) };
    for (const k of NUMERIC) if (body[k] !== undefined) num(body[k], k);
    const plan = ['plan_advance_pct', 'plan_permits_pct', 'plan_arrival_pct'].map(k => Number(body[k] ?? db.prepare('SELECT value FROM settings WHERE key = ?').get(k)?.value));
    if (Math.abs(plan.reduce((a, b) => a + b, 0) - 100) > 0.01) throw bad('Процентите на плащанията (аванс + разрешения + пристигане) трябва да са общо 100');
    const up = db.prepare('INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value = excluded.value');
    for (const [k, v] of Object.entries(body)) up.run(k, String(v));
    record(db, req.user, { type: 'settings.changed', entity_type: 'settings', action: 'update', after: body, module: 'settings' });
    return { ok: true };
  })));
  app.put('/api/stage-templates', h(req => tx(db, () => {
    needAdmin(req.user);
    const up = db.prepare('UPDATE stage_templates SET name = ?, days_single = ?, days_season = ?, days_extension = ? WHERE code = ?');
    for (const s of req.body?.rows || []) up.run(reqStr(s.name, 'Етап'), num(s.days_single, 'Дни'), num(s.days_season, 'Дни'), num(s.days_extension, 'Дни'), String(s.code));
    record(db, req.user, { type: 'settings.changed', entity_type: 'stage_templates', action: 'update', after: req.body?.rows, module: 'settings' });
    return db.prepare('SELECT * FROM stage_templates ORDER BY sort').all();
  })));
  app.get('/api/stage-templates', h(() => db.prepare('SELECT * FROM stage_templates ORDER BY sort').all()));

  // ---- employers (работодатели = клиентите на агенцията)
  const EMP_COLS = ['name', 'eik', 'vat_no', 'mol', 'contact_person', 'phone', 'email', 'address', 'notes'];
  const empText = r => [r.eik, r.mol, r.contact_person, r.address, r.email, r.phone].filter(Boolean).join(' ');
  const checkEik = (eik, id = 0) => {
    if (!eik) return;
    if (!/^\d{9}(\d{4})?$/.test(String(eik))) throw bad('ЕИК е 9 или 13 цифри');
    if (db.prepare('SELECT 1 FROM employers WHERE eik = ? AND id != ?').get(String(eik), id)) throw bad(`Работодател с ЕИК ${eik} вече съществува`);
  };
  app.get('/api/employers', h(req => { need(req.user, 'employers');
    const rows = db.prepare(`SELECT e.*, (SELECT COUNT(*) FROM orders o WHERE o.employer_id = e.id AND o.status = 'active') AS active_orders
      FROM employers e ORDER BY e.name`).all();
    return scopeRows(db, req.user, rows, () => null); }));
  app.post('/api/employers', h(req => tx(db, () => {
    need(req.user, 'employers', 'write');
    let f = pick(req.body || {}, EMP_COLS);
    f.name = reqStr(String(f.name ?? ''), 'Име');
    checkEik(f.eik);
    f.code = nextCode(db, 'EMP');
    f.created_by = req.user.id;
    f = stampFirm(db, req.user, 'employers', f);
    const keys = Object.keys(f);
    const id = Number(db.prepare(`INSERT INTO employers(${keys.join(',')}) VALUES (${keys.map(() => '?').join(',')})`).run(...keys.map(k => f[k])).lastInsertRowid);
    reindex(db, 'employer', id, f.code, f.name, empText(f));
    record(db, req.user, { type: 'employer.created', entity_type: 'employer', entity_id: id, action: 'create', after: f, module: 'employers' });
    return db.prepare('SELECT * FROM employers WHERE id = ?').get(id);
  })));
  app.patch('/api/employers/:id', h(req => tx(db, () => {
    need(req.user, 'employers', 'write');
    const id = Number(req.params.id), before = db.prepare('SELECT * FROM employers WHERE id = ?').get(id);
    if (!before) throw new HttpError(404, 'Записът не е намерен');
    needFirm(req.user, before.firm_id);
    const f = pick(req.body || {}, EMP_COLS);
    if (f.name !== undefined) f.name = reqStr(String(f.name ?? ''), 'Име');
    if (f.eik !== undefined) checkEik(f.eik, id);
    updateRow(db, 'employers', id, f, req.body?.row_version);
    const after = db.prepare('SELECT * FROM employers WHERE id = ?').get(id);
    reindex(db, 'employer', id, after.code, after.name, empText(after));
    record(db, req.user, { type: 'employer.updated', entity_type: 'employer', entity_id: id, action: 'update', before, after, module: 'employers' });
    return after;
  })));

  for (const mount of routeModules) mount(app, db);

  const dist = path.resolve(import.meta.dirname, '..', 'web', 'dist');
  app.use('/api', (_req, _res, next) => next(new HttpError(404, 'Няма такъв адрес')));
  if (fs.existsSync(dist)) {
    app.use(express.static(dist, { index: false, maxAge: '1h' }));
    app.get('*', (_req, res) => res.sendFile(path.join(dist, 'index.html')));
  }
  app.use((err, _req, res, _next) => {
    if (err.code === 'LIMIT_FILE_SIZE') err = new HttpError(413, 'Файлът е твърде голям — максимумът е 25 MB');
    const status = err.status || (err.type === 'entity.parse.failed' ? 400 : 500);
    if (status === 500) console.error(err);
    res.status(status).json({ error: status === 500 ? 'Вътрешна грешка. Опитайте отново.' : err.message, ...(err.extra || {}) });
  });
  return app;
}
