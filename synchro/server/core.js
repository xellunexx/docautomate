// Engine: departments, roles and rights, sessions, audit, optimistic updates, search, and the event outbox
// that turns every write into notices for the right people (routing.js decides who).
import crypto from 'node:crypto';
import { tx } from './db.js';
import { humanEvent } from './human.js';
import { recordLink } from './links.js';
import { recipientsOf } from './routing.js';

export const DEPARTMENTS = [
  ['management', 'Управител', '#7c3aed'], ['sales', 'Търговски', '#2563eb'], ['contracts', 'Договори', '#0891b2'],
  ['recruitment', 'Подбор', '#ea580c'], ['documents', 'Документи и миграция', '#ca8a04'], ['accounting', 'Счетоводство', '#16a34a'],
  ['coordination', 'Координация', '#db2777'], ['partners', 'Партньори', '#64748b'],
];
export const ROLES = { admin: 'management', manager: 'management', sales: 'sales', contracts: 'contracts', recruiter: 'recruitment',
  documents: 'documents', accounting: 'accounting', coordinator: 'coordination', agent: 'partners' };
export const RESOURCES = ['employers', 'orders', 'contracts', 'workers', 'finance', 'approvals', 'tasks', 'messages', 'documents',
  'calendar', 'reports', 'users', 'settings', 'events'];
const WORK = { tasks: 'rw', messages: 'rw', documents: 'rw', calendar: 'r', workers: 'r' };
// r = read, w = write, a = approve
const DEFAULT_PERMS = {
  admin: Object.fromEntries(RESOURCES.map(r => [r, 'rwa'])),
  manager: Object.fromEntries(RESOURCES.map(r => [r, r === 'users' || r === 'settings' ? 'r' : 'rwa'])),
  sales: { ...WORK, employers: 'rw', orders: 'rw', contracts: 'r', finance: 'r', reports: 'r' },
  contracts: { ...WORK, employers: 'rw', orders: 'rw', contracts: 'rw', finance: 'r', reports: 'r' },
  recruiter: { ...WORK, employers: 'r', orders: 'rw' },
  documents: { ...WORK, employers: 'r', orders: 'rw' },
  accounting: { ...WORK, employers: 'r', orders: 'r', contracts: 'r', finance: 'rw', reports: 'r' },
  coordinator: { ...WORK, employers: 'r', orders: 'rw' },
  agent: { orders: 'r', workers: 'r', tasks: 'rw', messages: 'rw', documents: 'rw', calendar: 'r' },
};
/** The company's method for one employer order, in order. Days per visa type: single permit / 3-year visa,
 *  3-month (seasonal) visa, extension (удължаване). 0 = the step does not apply to that type. */
export const DEFAULT_STAGES = [
  ['request', 'Получена заявка от работодател', 'sales', 1, 1, 1],
  ['offer', 'Оферта и условия', 'sales', 5, 3, 3],
  ['contract', 'Договор с работодателя', 'contracts', 7, 5, 5],
  ['advance', 'Аванс по договора', 'accounting', 7, 5, 5],
  ['recruiting', 'Подбор на кандидати', 'recruitment', 30, 21, 0],
  ['employer_interview', 'Интервю и одобрение от работодателя', 'recruitment', 10, 7, 0],
  ['documents', 'Документи и легализация', 'documents', 21, 14, 10],
  ['filing', 'Подаване в Миграция / АЗ', 'documents', 5, 5, 5],
  ['permits', 'Разрешения за работа', 'documents', 60, 20, 45],
  ['visas', 'Визи', 'documents', 30, 21, 0],
  ['arrival', 'Билети, пристигане и настаняване', 'coordination', 14, 10, 0],
  ['registration', 'Адресна регистрация и лична карта', 'documents', 14, 7, 14],
  ['final_payment', 'Окончателно плащане', 'accounting', 7, 7, 7],
  ['closure', 'Приключване на заявката', 'management', 1, 1, 1],
];
export const VISA_TYPES = { single_permit: 'Единно разрешение', visa_3y: 'Виза Д (3 години)', visa_3m: 'Сезонна виза (3 месеца)', extension: 'Удължаване' };
export const daysColumn = visa => visa === 'visa_3m' ? 'days_season' : visa === 'extension' ? 'days_extension' : 'days_single';

export function bootstrap(db) {
  tx(db, () => {
    // a3: the first firm is the existing business; the migration backfills every existing row to it (id 1)
    if (!db.prepare('SELECT 1 FROM firms LIMIT 1').get())
      db.prepare('INSERT INTO firms(id, code, name) VALUES (1, ?, ?)').run('SC', 'Staff Consulting');
    const dep = db.prepare('INSERT INTO departments(code, name, color) VALUES (?,?,?) ON CONFLICT(code) DO NOTHING');
    for (const d of DEPARTMENTS) dep.run(...d);
    const firm = db.prepare('INSERT INTO firms(code, name) VALUES (?,?) ON CONFLICT(code) DO NOTHING');
    firm.run('SC', 'Staff Consulting');
    firm.run('SM', 'Staff Management');
    const has = db.prepare('SELECT 1 FROM role_permissions WHERE role = ? LIMIT 1');
    const ins = db.prepare('INSERT INTO role_permissions(role, resource, can_read, can_write, can_approve) VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING');
    for (const role of Object.keys(ROLES)) {
      if (has.get(role)) continue; // a role's rights are seeded once; the admin edits them afterwards
      for (const res of RESOURCES) { const p = DEFAULT_PERMS[role][res] || ''; ins.run(role, res, +p.includes('r'), +p.includes('w'), +p.includes('a')); }
    }
    if (!db.prepare('SELECT 1 FROM stage_templates LIMIT 1').get()) {
      const st = db.prepare('INSERT INTO stage_templates(code, name, department, sort, days_single, days_season, days_extension) VALUES (?,?,?,?,?,?,?)');
      DEFAULT_STAGES.forEach((s, i) => st.run(s[0], s[1], s[2], (i + 1) * 10, s[3], s[4], s[5]));
    }
    const set = db.prepare('INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO NOTHING');
    for (const [k, v] of [['company_name', ''], ['currency', 'EUR'], ['vat_pct', '20'], ['payment_approval_limit', '500'],
      ['payment_term_days', '7'], ['plan_advance_pct', '30'], ['plan_permits_pct', '40'], ['plan_arrival_pct', '30'],
      ['needed_by_warn_days', '14'], ['docautomate_url', 'http://127.0.0.1:5000']]) set.run(k, v);
  });
}

export const setting = (db, key, dflt = null) => db.prepare('SELECT value FROM settings WHERE key = ?').get(key)?.value ?? dflt;

export class HttpError extends Error { constructor(status, message, extra) { super(message); this.status = status; this.extra = extra; } }
export const bad = (msg, extra) => new HttpError(400, msg, extra);

export function hashPassword(pw) {
  const salt = crypto.randomBytes(16);
  return `scrypt$${salt.toString('hex')}$${crypto.scryptSync(pw, salt, 64).toString('hex')}`;
}
export function verifyPassword(pw, stored) {
  const [, salt, hash] = String(stored).split('$');
  if (!salt || !hash) return false;
  const h = crypto.scryptSync(pw, Buffer.from(salt, 'hex'), 64);
  return crypto.timingSafeEqual(h, Buffer.from(hash, 'hex'));
}
export function createSession(db, userId) {
  const token = crypto.randomBytes(32).toString('hex');
  db.prepare("INSERT INTO sessions(token, user_id, expires_at) VALUES (?,?, datetime('now', '+14 days'))").run(token, userId);
  return token;
}
export function firmContext(db, u) {
  if (!u?.id) return { firmIds: [], activeFirmId: null };
  const partitioned = accessPartitionActive(db);
  const firmIds = partitioned
    ? db.prepare('SELECT firm_id FROM user_firms WHERE user_id = ? ORDER BY firm_id').all(u.id).map(r => Number(r.firm_id))
    : db.prepare('SELECT id FROM firms ORDER BY id').all().map(r => Number(r.id));
  let active = Number(u.session_active_firm_id) || null;
  if (!firmIds.includes(active)) active = null;
  const primary = Number(u.primary_firm_id) || null;
  if (!active && primary && firmIds.includes(primary)) active = primary;
  if (!active) active = firmIds[0] ?? null;
  return { firmIds, activeFirmId: active };
}
export function userFromToken(db, token) {
  if (!token) return null;
  const u = db.prepare(`SELECT u.id, u.username, u.full_name, u.department, u.role, u.phone, u.email, u.is_master, u.primary_firm_id,
      s.active_firm_id AS session_active_firm_id
    FROM sessions s JOIN users u ON u.id = s.user_id
    WHERE s.token = ? AND s.expires_at > datetime('now') AND u.active = 1`).get(token);
  if (!u) return null;
  u.perms = permsFor(db, u);
  Object.assign(u, firmContext(db, u));
  return u;
}
/** A user's effective rights: the role's, then the per-user limits an admin set (admins are never restricted). */
export function permsFor(db, u) {
  const perms = {};
  for (const p of db.prepare('SELECT resource, can_read, can_write, can_approve FROM role_permissions WHERE role = ?').all(u.role))
    perms[p.resource] = { read: !!p.can_read, write: !!p.can_write, approve: !!p.can_approve };
  if (u.role !== 'admin') for (const o of db.prepare('SELECT resource, can_read, can_write, can_approve FROM user_overrides WHERE user_id = ?').all(u.id)) {
    const cur = perms[o.resource] || { read: false, write: false, approve: false };
    perms[o.resource] = { read: o.can_read == null ? cur.read : !!o.can_read, write: o.can_write == null ? cur.write : !!o.can_write,
      approve: o.can_approve == null ? cur.approve : !!o.can_approve };
  }
  return perms;
}
export function can(user, resource, action = 'read') { return !!user?.perms?.[resource]?.[action]; }
export function need(user, resource, action = 'read') {
  if (!can(user, resource, action)) throw new HttpError(403, `Нямате право: ${resource}/${action}`);
}
export function needAdmin(user) {
  if (user?.role !== 'admin') throw new HttpError(403, 'Действието е само за администратор');
}
export function needMaster(user) {
  if (!user?.is_master) throw new HttpError(403, 'Действието е само за главния администратор');
}

/** People are shared-instance rows, not firm-owned rows. Once firm grants exist,
 * ordinary user directories expose only users whose visible firms overlap. */
export function accessPartitionActive(db) {
  return !!db.prepare('SELECT 1 FROM user_firms LIMIT 1').get();
}
export function visibleUsers(db, user) {
  const rows = db.prepare('SELECT id, username, full_name, department, role, phone, email, active, row_version FROM users ORDER BY full_name').all();
  if (!accessPartitionActive(db)) return rows;
  const mine = user?.firmIds || [];
  if (!mine.length) return rows.filter(u => u.id === user?.id);
  const marks = mine.map(() => '?').join(',');
  const ids = new Set(db.prepare(`SELECT DISTINCT user_id FROM user_firms WHERE firm_id IN (${marks})`).all(...mine).map(r => r.user_id));
  ids.add(user?.id);
  return rows.filter(u => ids.has(u.id));
}

// ---- firm visibility: dynamic on purpose. A3 adds firm_id to firm-scoped tables; untagged tables/rows keep today's behavior.
export function tableHasFirm(db, table) {
  if (!/^[a-z_][a-z0-9_]*$/i.test(table)) throw new Error(`bad table name: ${table}`);
  return db.prepare(`PRAGMA table_info(${table})`).all().some(c => c.name === 'firm_id');
}
export const canSeeFirm = (user, firmId) => firmId == null || (user?.firmIds || []).map(Number).includes(Number(firmId));
export function needFirm(user, firmId) {
  if (!canSeeFirm(user, firmId)) throw new HttpError(403, 'Нямате достъп до тази фирма');
}
/** Stamp new rows when the table carries firm_id. Order children inherit the order's firm; otherwise the active firm is used. */
export function stampFirm(db, user, table, fields, { orderId = null, required = true } = {}) {
  if (!tableHasFirm(db, table)) {
    const { firm_id, ...withoutFirm } = fields;
    return withoutFirm;
  }
  const systemWrite = !user?.id;
  if (fields.firm_id !== undefined) {
    const explicit = fields.firm_id;
    if (explicit == null) {
      if (required) throw new HttpError(403, 'Нямате активна фирма за нов запис');
      return fields;
    }
    if (!systemWrite) needFirm(user, explicit);
    return fields;
  }
  let firmId = null;
  if (orderId && tableHasFirm(db, 'orders')) firmId = db.prepare('SELECT firm_id FROM orders WHERE id = ?').get(orderId)?.firm_id ?? null;
  if (firmId == null) firmId = user?.activeFirmId ?? null;
  if (firmId == null) {
    if (required) throw new HttpError(403, 'Нямате активна фирма за нов запис');
    return fields;
  }
  if (!systemWrite) needFirm(user, firmId);
  return { ...fields, firm_id: firmId };
}
export function insertRow(db, user, table, fields, opts = {}) {
  const f = stampFirm(db, user, table, fields, opts);
  const keys = Object.keys(f);
  return db.prepare(`INSERT INTO ${table}(${keys.join(',')}) VALUES (${keys.map(() => '?').join(',')})`).run(...keys.map(k => f[k]));
}
/** External partners (agents) reach only assigned orders; firm-tagged orders also require an explicit firm grant. */
export function canSeeOrder(db, user, orderId) {
  const firmCol = tableHasFirm(db, 'orders');
  const o = db.prepare(`SELECT agent_id${firmCol ? ', firm_id' : ''} FROM orders WHERE id = ?`).get(orderId);
  if (!o) return false;
  if (firmCol && o.firm_id != null && !canSeeFirm(user, o.firm_id)) return false;
  if (user.role !== 'agent') return true;
  return Number(o.agent_id) === Number(user.id);
}
export function needOrder(db, user, orderId) {
  if (!db.prepare('SELECT 1 FROM orders WHERE id = ?').get(orderId)) throw new HttpError(404, 'Няма такава заявка');
  if (!canSeeOrder(db, user, orderId)) throw new HttpError(403, 'Нямате достъп до тази заявка');
}
/** Object-level gate used by writes that do not otherwise pass through an order. */
export function needRowAccess(db, user, row, missing = 'Записът не е намерен') {
  if (!row) throw new HttpError(404, missing);
  if (row.firm_id != null) needFirm(user, row.firm_id);
  if (row.order_id != null) needOrder(db, user, row.order_id);
}
/** Rows the user may not see are dropped. Direct firm_id is honored first; rows without firm or order tagging stay unchanged. */
export function scopeRows(db, user, rows, orderOf = r => r.order_id) {
  return rows.filter(r => {
    if (r?.firm_id != null && !canSeeFirm(user, r.firm_id)) return false;
    const id = orderOf(r);
    return id == null || canSeeOrder(db, user, id);
  });
}

// ---- one money mask: amounts are hidden by field name at any depth, also inside JSON text columns (events, audit)
const MONEY_KEY = /(^|_)(price|cost|amount|total|totals|margin|gross|net|vat|value|fee|paid|invoiced|received|receivable|expenses|contracted|overdue_amount)(_|$)/;
const NOT_MONEY = /^(prev_value|new_value|paid_by|.*_pct|.*_at|.*_id|vat_pct)$/;
/** Roles holding finance or contract rights work with the figures; the rest see the work, not the money. */
export const canSeeMoney = user => can(user, 'finance') || can(user, 'contracts');
export function redactMoney(v) {
  if (typeof v === 'string') {
    if (!/^\s*[[{]/.test(v)) return v;
    try { return JSON.stringify(redactMoney(JSON.parse(v))); } catch { return v; }
  }
  if (Array.isArray(v)) return v.map(redactMoney);
  if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, MONEY_KEY.test(k) && !NOT_MONEY.test(k) ? null : redactMoney(x)]));
  return v;
}
export const maskFor = (user, v) => canSeeMoney(user) ? v : redactMoney(v);

export function audit(db, user, { order_id = null, entity_type, entity_id = null, action, before = null, after = null, module = null }) {
  db.prepare('INSERT INTO audit_log(user_id, order_id, entity_type, entity_id, action, before, after, module) VALUES (?,?,?,?,?,?,?,?)')
    .run(user?.id ?? null, order_id, entity_type, entity_id, action, before == null ? null : JSON.stringify(before), after == null ? null : JSON.stringify(after), module);
}

/** Optimistic concurrency: update only when the caller saw the latest row_version. */
export function updateRow(db, table, id, fields, expectedVersion) {
  const keys = Object.keys(fields);
  if (!keys.length) return;
  const sql = `UPDATE ${table} SET ${keys.map(k => `${k} = ?`).join(', ')}, row_version = row_version + 1 WHERE id = ?` + (expectedVersion != null ? ' AND row_version = ?' : '');
  const args = [...keys.map(k => fields[k]), id];
  if (expectedVersion != null) args.push(expectedVersion);
  const r = db.prepare(sql).run(...args);
  if (r.changes === 0) {
    const cur = db.prepare(`SELECT row_version FROM ${table} WHERE id = ?`).get(id);
    if (!cur) throw new HttpError(404, 'Записът не е намерен');
    throw new HttpError(409, 'Записът е променен от друг потребител. Презаредете и опитайте отново.', { current_version: cur.row_version });
  }
}

export function reindex(db, kind, refId, code, title, body = '') {
  db.prepare('DELETE FROM search_index WHERE kind = ? AND ref_id = ?').run(kind, refId);
  db.prepare('INSERT INTO search_index(kind, ref_id, code, title, body) VALUES (?,?,?,?,?)').run(kind, refId, code || '', title || '', body || '');
}

// ---------------------------------------------------------------- event engine
const handlers = new Map(); // type -> [{ name, fn }]
export function on(type, name, fn) { if (!handlers.has(type)) handlers.set(type, []); handlers.get(type).push({ name, fn }); }
export const MAX_ATTEMPTS = 5;

/** A write and its notice are one step: the audit row and the event, in the caller's transaction. */
export function record(db, user, { type, order_id = null, entity_type, entity_id = null, action, before = null, after = null, module = null, next, dedupe_key, approval_status }) {
  if (!type) throw new Error('record(): type is required');
  audit(db, user, { order_id, entity_type, entity_id, action, before, after, module });
  return emit(db, user, { type, origin: module || 'system', order_id, entity_type, entity_id, prev: before, next: next ?? after, dedupe_key, approval_status });
}

/** Record a structured event in the same transaction as the business change. Returns null if the dedupe key already exists. */
export function emit(db, user, e) {
  const uid = crypto.randomUUID();
  let f = { uid, dedupe_key: e.dedupe_key || uid, order_id: e.order_id ?? null, type: e.type, origin_module: e.origin || 'system', user_id: user?.id ?? null,
    entity_type: e.entity_type ?? null, entity_id: e.entity_id ?? null, prev_value: e.prev == null ? null : JSON.stringify(e.prev),
    new_value: e.next == null ? null : JSON.stringify(e.next), approval_status: e.approval_status ?? null, affected_modules: JSON.stringify(e.affected || []) };
  f = stampFirm(db, user, 'events', f, { orderId: f.order_id, required: false });
  const keys = Object.keys(f);
  const r = db.prepare(`INSERT INTO events(${keys.join(',')}) VALUES (${keys.map(() => '?').join(',')}) ON CONFLICT(dedupe_key) DO NOTHING`).run(...keys.map(k => f[k]));
  return r.changes ? Number(r.lastInsertRowid) : null;
}

const DEPT_CODES = new Set(DEPARTMENTS.map(d => d[0]));
const SEES_MONEY = p => !!(p.finance?.read || p.contracts?.read);
const deptSeesMoney = (db, d) => Object.entries(ROLES).filter(([, dept]) => dept === d).some(([role]) => SEES_MONEY(permsFor(db, { role, id: 0 })));
const userSeesMoney = (db, id) => { const u = db.prepare('SELECT id, role FROM users WHERE id = ?').get(id); return !!u && SEES_MONEY(permsFor(db, u)); };
/** One notice per person/department per event. The author is never told about their own action;
 *  `blindBody` (no money) goes to whoever may not see money. */
export function notify(db, ev, { departments = [], users = [], title, body = '', blindBody = null, link = null, severity = 'info' }) {
  for (const d of departments) if (!DEPT_CODES.has(d)) throw new Error(`Непознат отдел за известие: ${d}`);
  const depts = new Set(departments), people = new Set(users.filter(Boolean));
  if (ev?.user_id) people.delete(ev.user_id);
  if (ev?.id) for (const n of db.prepare('SELECT department, user_id FROM notifications WHERE event_id = ?').all(ev.id)) { depts.delete(n.department); people.delete(n.user_id); }
  const text = sees => blindBody != null && !sees ? blindBody : body;
  const firmPart = ev?.firm_id != null ? { firm_id: ev.firm_id } : {};
  const add = (userId, department, sees) => insertRow(db, null, 'notifications', {
    event_id: ev?.id ?? null, user_id: userId, department, order_id: ev?.order_id ?? null, title, body: text(sees), link, severity, author_id: ev?.user_id ?? null, ...firmPart
  }, { orderId: ev?.order_id ?? null, required: false });
  for (const d of depts) add(null, d, deptSeesMoney(db, d));
  for (const u of people) add(u, null, userSeesMoney(db, u));
  return { departments: [...depts], users: [...people] };
}

/** After the type's own handlers, tell whoever routing.js names. FEED = order timeline only. */
function fanOut(db, ev) {
  const r = recipientsOf(db, ev);
  if (!r || r.feed) return { feed: true };
  if (!r.departments.length && !r.users.length) return { skipped: 'nobody to tell' };
  const o = ev.order_id ? db.prepare('SELECT code FROM orders WHERE id = ?').get(ev.order_id) : null;
  const who = ev.user_id ? db.prepare('SELECT full_name FROM users WHERE id = ?').get(ev.user_id)?.full_name : null;
  const line = e => { const x = humanEvent(db, { ...e, user_name: who }); return [x.user_name ? `от ${x.user_name}` : '', ...x.changes].filter(Boolean).join(' · '); };
  const h = humanEvent(db, ev);
  return notify(db, ev, { ...r, title: `${h.label}${o ? ' — ' + o.code : ''}`, body: line(ev),
    blindBody: line({ ...ev, prev_value: redactMoney(ev.prev_value), new_value: redactMoney(ev.new_value) }),
    link: recordLink(ev.entity_type, ev.entity_id, ev.order_id), severity: r.severity || (ev.approval_status === 'pending' ? 'warn' : 'info') });
}

/** Process one event: every handler runs in its own transaction and is recorded once (idempotent on retry). */
export function processEvent(db, id) {
  const ev = db.prepare('SELECT * FROM events WHERE id = ?').get(id);
  if (!ev || ev.status === 'processed') return ev?.status;
  db.prepare("UPDATE events SET status = 'processing', attempts = attempts + 1 WHERE id = ?").run(id);
  ev.prev = ev.prev_value ? JSON.parse(ev.prev_value) : null;
  ev.next = ev.new_value ? JSON.parse(ev.new_value) : null;
  let error = null;
  for (const h of [...(handlers.get(ev.type) || []), { name: 'fan_out', fn: fanOut }]) {
    if (db.prepare("SELECT 1 FROM event_effects WHERE event_id = ? AND handler = ? AND status = 'ok'").get(id, h.name)) continue;
    try {
      tx(db, () => {
        const result = h.fn(db, ev);
        db.prepare(`INSERT INTO event_effects(event_id, handler, status, result) VALUES (?,?, 'ok', ?)
          ON CONFLICT(event_id, handler) DO UPDATE SET status = 'ok', result = excluded.result, created_at = datetime('now')`).run(id, h.name, JSON.stringify(result ?? null));
      });
    } catch (e) {
      error = `${h.name}: ${e.message}`;
      db.prepare(`INSERT INTO event_effects(event_id, handler, status, result) VALUES (?,?, 'error', ?)
        ON CONFLICT(event_id, handler) DO UPDATE SET status = 'error', result = excluded.result, created_at = datetime('now')`).run(id, h.name, JSON.stringify(e.message));
      break;
    }
  }
  if (!error) { db.prepare("UPDATE events SET status = 'processed', last_error = NULL, processed_at = datetime('now') WHERE id = ?").run(id); return 'processed'; }
  const attempts = db.prepare('SELECT attempts FROM events WHERE id = ?').get(id).attempts;
  const status = attempts >= MAX_ATTEMPTS ? 'failed' : 'pending';
  db.prepare(`UPDATE events SET status = ?, last_error = ?, next_attempt_at = datetime('now', ?) WHERE id = ?`).run(status, error, `+${Math.min(300, 2 ** attempts * 5)} seconds`, id);
  return status;
}

export function drain(db, { ignoreBackoff = false } = {}) {
  let n = 0;
  for (let guard = 0; guard < 500; guard++) {
    const ev = db.prepare(`SELECT id FROM events WHERE status = 'pending' ${ignoreBackoff ? '' : "AND (next_attempt_at IS NULL OR next_attempt_at <= datetime('now'))"} ORDER BY id LIMIT 1`).get();
    if (!ev) break;
    const st = processEvent(db, ev.id);
    n++;
    if (st === 'pending' && ignoreBackoff) break;
  }
  return n;
}
export function recoverStuck(db) { return db.prepare("UPDATE events SET status = 'pending' WHERE status = 'processing'").run().changes; }
export function startWorker(db, intervalMs = 700) {
  recoverStuck(db);
  let busy = false;
  const t = setInterval(() => { if (busy) return; busy = true; try { drain(db); } catch (e) { console.error('worker', e); } finally { busy = false; } }, intervalMs);
  t.unref?.();
  return () => clearInterval(t);
}
