// Заявки от работодатели: the order card, its method (stages), the linear plan, calendars, the dashboard and history.
import { tx, nextCode } from './db.js';
import { need, needOrder, scopeRows, record, updateRow, reindex, maskFor, can, HttpError, bad, VISA_TYPES, setting, needFirm, stampFirm, insertRow } from './core.js';
import { h, pick, reqStr, num, isoDate } from './app.js';
import { createStages, syncOrder, generateSchedule, completeStage, reopenStage, moneySummary, invoices, todayIso, addDays } from './domain.js';
import { resolveWriteFirmId } from './firms.js';
import { workersFor, docautomateEmployers } from './bridge.js';
import { humanEvent } from './human.js';

const ORDER_COLS = ['title', 'position', 'workers_needed', 'visa_type', 'source_country', 'salary', 'work_address', 'needed_by', 'received_on', 'owner_id', 'agent_id', 'notes'];
const orderRow = (db, id) => db.prepare(`SELECT o.*, e.name AS employer_name, e.eik AS employer_eik, u.full_name AS owner_name, a.full_name AS agent_name,
    (SELECT name FROM order_stages s WHERE s.order_id = o.id AND s.code = o.current_stage) AS current_stage_name,
    (SELECT department FROM order_stages s WHERE s.order_id = o.id AND s.code = o.current_stage) AS current_department
  FROM orders o JOIN employers e ON e.id = o.employer_id LEFT JOIN users u ON u.id = o.owner_id LEFT JOIN users a ON a.id = o.agent_id WHERE o.id = ?`).get(id);

function validate(db, f) {
  if (f.title !== undefined) f.title = reqStr(String(f.title ?? ''), 'Заглавие');
  if (f.visa_type !== undefined && !VISA_TYPES[f.visa_type]) throw bad('Невалиден вид виза / разрешение');
  if (f.workers_needed !== undefined) f.workers_needed = Math.round(num(f.workers_needed, 'Брой работници', { min: 1 }));
  if (f.salary != null) f.salary = num(f.salary, 'Заплата');
  for (const k of ['needed_by', 'received_on']) if (f[k] !== undefined) f[k] = isoDate(f[k], k === 'needed_by' ? 'Нужни до' : 'Получена на');
  for (const k of ['owner_id', 'agent_id']) if (f[k] != null) {
    const u = db.prepare('SELECT role FROM users WHERE id = ? AND active = 1').get(f[k]);
    if (!u) throw bad('Няма такъв активен потребител');
    if (k === 'agent_id' && u.role !== 'agent') throw bad('Партньор може да е само потребител с роля „Партньор“');
  }
  return f;
}

export default function mountOrders(app, db) {
  app.get('/api/orders', h(req => {
    need(req.user, 'orders');
    const rows = db.prepare(`SELECT o.*, e.name AS employer_name, u.full_name AS owner_name,
        (SELECT name FROM order_stages s WHERE s.order_id = o.id AND s.code = o.current_stage) AS current_stage_name,
        (SELECT department FROM order_stages s WHERE s.order_id = o.id AND s.code = o.current_stage) AS current_department,
        (SELECT COUNT(*) FROM order_stages s WHERE s.order_id = o.id AND s.status = 'done') AS stages_done,
        (SELECT COUNT(*) FROM order_stages s WHERE s.order_id = o.id AND s.status != 'skipped') AS stages_total,
        (SELECT MAX(end_date) FROM schedule_items i WHERE i.order_id = o.id) AS plan_end
      FROM orders o JOIN employers e ON e.id = o.employer_id LEFT JOIN users u ON u.id = o.owner_id ORDER BY o.id DESC`).all();
    return scopeRows(db, req.user, rows, r => r.id).map(r => ({ ...r, late: !!(r.needed_by && r.plan_end && r.plan_end > r.needed_by) }));
  }));
  app.post('/api/orders', h(req => tx(db, () => {
    need(req.user, 'orders', 'write');
    const b = req.body || {};
    const emp = db.prepare('SELECT * FROM employers WHERE id = ?').get(b.employer_id);
    if (!emp) throw bad('Изберете работодател');
    needFirm(req.user, emp.firm_id);
    let f = validate(db, pick(b, ORDER_COLS));
    if (!f.title) throw bad('Полето „Заглавие“ е задължително');
    f.visa_type ??= 'single_permit';
    f.received_on ??= todayIso();
    f.owner_id ??= req.user.id;
    f.employer_id = emp.id; f.code = nextCode(db, 'ZAQ');
    const requestedFirm = b.firm_id == null || b.firm_id === '' ? null : resolveWriteFirmId(req, db, b.firm_id);
    if (emp.firm_id != null) {
      if (requestedFirm != null && requestedFirm !== emp.firm_id) throw bad('Работодателят е в друга фирма');
      f.firm_id = emp.firm_id;
    } else f.firm_id = requestedFirm ?? resolveWriteFirmId(req, db);
    f = stampFirm(db, req.user, 'orders', f);
    const keys = Object.keys(f);
    const id = Number(db.prepare(`INSERT INTO orders(${keys.join(',')}) VALUES (${keys.map(() => '?').join(',')})`).run(...keys.map(k => f[k])).lastInsertRowid);
    createStages(db, id, f.visa_type);
    // the request itself is the first step; the plan starts the day it came in
    db.prepare("UPDATE order_stages SET status = 'done', done_at = datetime('now'), done_by = ? WHERE order_id = ? AND code = 'request'").run(req.user.id, id);
    syncOrder(db, id);
    generateSchedule(db, req.user, id, f.received_on);
    reindex(db, 'order', id, f.code, f.title, [emp.name, f.position, f.source_country].filter(Boolean).join(' '));
    record(db, req.user, { type: 'order.created', order_id: id, entity_type: 'order', entity_id: id, action: 'create', after: { title: f.title, workers: f.workers_needed, employer: emp.name }, module: 'orders' });
    return orderRow(db, id);
  })));
  app.get('/api/orders/:id', h(req => {
    need(req.user, 'orders'); const id = Number(req.params.id); needOrder(db, req.user, id);
    const o = orderRow(db, id);
    o.stages = db.prepare('SELECT s.*, u.full_name AS done_by_name FROM order_stages s LEFT JOIN users u ON u.id = s.done_by WHERE s.order_id = ? ORDER BY s.sort').all(id);
    o.contract = db.prepare('SELECT id, code, status, workers, fee_per_worker FROM contracts WHERE order_id = ?').get(id) || null;
    o.money = can(req.user, 'finance') || can(req.user, 'contracts') ? moneySummary(db, { orderId: id }) : null;
    o.open_tasks = db.prepare("SELECT COUNT(*) n FROM tasks WHERE order_id = ? AND status = 'open'").get(id).n;
    return maskFor(req.user, o);
  }));
  app.patch('/api/orders/:id', h(req => tx(db, () => {
    need(req.user, 'orders', 'write'); const id = Number(req.params.id); needOrder(db, req.user, id);
    const before = db.prepare('SELECT * FROM orders WHERE id = ?').get(id);
    const f = validate(db, pick(req.body || {}, ORDER_COLS));
    if (f.visa_type && f.visa_type !== before.visa_type) {
      if (db.prepare("SELECT 1 FROM order_stages WHERE order_id = ? AND status = 'done' AND code NOT IN ('request','offer','contract','advance')").get(id))
        throw bad('Видът виза не може да се смени, след като работата по документите е започнала');
      db.prepare('DELETE FROM order_stages WHERE order_id = ? AND status != ?').run(id, 'done');
      createStages(db, id, f.visa_type); // finished stages stay as they are
    }
    updateRow(db, 'orders', id, f, req.body?.row_version);
    if (f.visa_type && f.visa_type !== before.visa_type) { syncOrder(db, id); generateSchedule(db, req.user, id, before.received_on || todayIso()); }
    const after = orderRow(db, id);
    reindex(db, 'order', id, after.code, after.title, [after.employer_name, after.position, after.source_country].filter(Boolean).join(' '));
    record(db, req.user, { type: 'order.updated', order_id: id, entity_type: 'order', entity_id: id, action: 'update', before, after: f, module: 'orders' });
    return after;
  })));
  app.post('/api/orders/:id/status', h(req => tx(db, () => {
    need(req.user, 'orders', 'write'); const id = Number(req.params.id); needOrder(db, req.user, id);
    const status = String(req.body?.status || '');
    if (!['active', 'on_hold', 'cancelled'].includes(status)) throw bad('Невалиден статус');
    if (status === 'cancelled' && !can(req.user, 'approvals', 'approve')) throw new HttpError(403, 'Само управител може да откаже заявка');
    const before = db.prepare('SELECT status FROM orders WHERE id = ?').get(id);
    db.prepare('UPDATE orders SET status = ?, row_version = row_version + 1 WHERE id = ?').run(status, id);
    if (status === 'active') syncOrder(db, id);
    record(db, req.user, { type: 'order.status_changed', order_id: id, entity_type: 'order', entity_id: id, action: 'status', before, after: { status, note: req.body?.note || null }, module: 'orders' });
    return orderRow(db, id);
  })));

  // ---- the method: one department finishes its step, the next one is told
  app.post('/api/orders/:id/stages/:code/:action', h(req => tx(db, () => {
    need(req.user, 'orders', 'write'); const id = Number(req.params.id); needOrder(db, req.user, id);
    const st = db.prepare('SELECT * FROM order_stages WHERE order_id = ? AND code = ?').get(id, req.params.code);
    if (!st) throw new HttpError(404, 'Няма такъв етап');
    const boss = req.user.department === 'management';
    if (!boss && st.department !== req.user.department) throw new HttpError(403, `Етапът „${st.name}“ се отбелязва от своя отдел или от управител`);
    const o = db.prepare('SELECT status FROM orders WHERE id = ?').get(id);
    if (o.status !== 'active' && req.params.action === 'done') throw bad('Заявката не е активна');
    if (req.params.action === 'done') return completeStage(db, req.user, id, st.code, { note: req.body?.note || null });
    if (req.params.action === 'reopen') { if (!boss) throw new HttpError(403, 'Само управител връща завършен етап'); return reopenStage(db, req.user, id, st.code); }
    throw bad('Непознато действие');
  })));

  // ---- linear plan (линеен график): baseline vs current, edited per bar
  const scheduleOf = id => {
    const done = Object.fromEntries(db.prepare('SELECT code, status, done_at FROM order_stages WHERE order_id = ?').all(id).map(s => [s.code, s]));
    const today = todayIso();
    return db.prepare('SELECT * FROM schedule_items WHERE order_id = ? ORDER BY sort').all(id).map(s => {
      const st = done[s.stage_code];
      const isDone = st?.status === 'done';
      const late_days = !isDone && s.end_date && s.end_date < today ? Math.round((Date.parse(today) - Date.parse(s.end_date)) / 86400000) : 0;
      const slip_days = s.baseline_end && s.end_date ? Math.round((Date.parse(s.end_date) - Date.parse(s.baseline_end)) / 86400000) : 0;
      return { ...s, done: isDone, pct: isDone ? 100 : s.start_date && s.start_date <= today ? Math.min(99, Math.round(100 * (Date.parse(today) - Date.parse(s.start_date)) / Math.max(86400000, Date.parse(s.end_date) - Date.parse(s.start_date) + 86400000))) : 0,
        late_days, slip_days, duration_days: s.start_date && s.end_date ? Math.round((Date.parse(s.end_date) - Date.parse(s.start_date)) / 86400000) + 1 : null };
    });
  };
  app.get('/api/orders/:id/schedule', h(req => { need(req.user, 'calendar'); const id = Number(req.params.id); needOrder(db, req.user, id); return scheduleOf(id); }));
  app.post('/api/orders/:id/schedule/generate', h(req => tx(db, () => {
    need(req.user, 'orders', 'write'); const id = Number(req.params.id); needOrder(db, req.user, id);
    if (req.user.department !== 'management' && !can(req.user, 'contracts', 'write')) throw new HttpError(403, 'Нов график се прави от управител или „Договори“');
    generateSchedule(db, req.user, id, isoDate(req.body?.start, 'Начало', { required: true }));
    return scheduleOf(id);
  })));
  app.patch('/api/schedule-items/:id', h(req => tx(db, () => {
    need(req.user, 'orders', 'write');
    const it = db.prepare('SELECT * FROM schedule_items WHERE id = ?').get(req.params.id);
    if (!it) throw new HttpError(404, 'Няма такъв ред');
    needOrder(db, req.user, it.order_id);
    const f = pick(req.body || {}, ['start_date', 'end_date', 'note']);
    for (const k of ['start_date', 'end_date']) if (f[k] !== undefined) f[k] = isoDate(f[k], k === 'start_date' ? 'Начало' : 'Край', { required: true });
    if ((f.start_date ?? it.start_date) > (f.end_date ?? it.end_date)) throw bad('Краят е преди началото');
    updateRow(db, 'schedule_items', it.id, f, req.body?.row_version);
    record(db, req.user, { type: 'schedule.changed', order_id: it.order_id, entity_type: 'schedule', entity_id: it.id, action: 'update', before: { start_date: it.start_date, end_date: it.end_date }, after: { name: it.name, ...f }, module: 'calendar' });
    return scheduleOf(it.order_id);
  })));

  // ---- calendars: one order, or every order at once
  const paymentItems = (where, args) => db.prepare(`SELECT p.*, c.order_id, o.code AS order_code FROM contract_payments p JOIN contracts c ON c.id = p.contract_id JOIN orders o ON o.id = c.order_id WHERE ${where}`).all(...args)
    .map(p => ({ id: 'p' + p.id, kind: p.due_date ? 'point' : 'undated', date: p.due_date, label: p.label, sub: p.order_code, amount: p.amount,
      state: p.status === 'paid' ? 'done' : p.due_date && p.due_date < todayIso() ? 'late' : 'pending', link: `/orders/${p.order_id}?tab=contract` }));
  const workerItems = (o) => {
    const w = workersFor(o.employer_eik, o.position);
    const out = [];
    for (const r of w.workers || []) for (const [k, label] of [['permit_date', 'разрешение'], ['visa_date', 'виза'], ['arrival_date', 'пристигане']])
      if (r[k]) out.push({ id: `w${r.id}${k}`, kind: 'point', date: String(r[k]).slice(0, 10), label: `${r.name_lat || r.name_cyr || '№' + r.id}`, sub: label, state: 'done' });
    return out;
  };
  app.get('/api/orders/:id/calendar', h(req => {
    need(req.user, 'calendar'); const id = Number(req.params.id); needOrder(db, req.user, id);
    const o = orderRow(db, id), today = todayIso();
    const plan = scheduleOf(id).map(s => ({ id: 's' + s.id, kind: 'range', start: s.start_date, end: s.end_date, label: s.name, sub: null,
      state: s.done ? 'done' : s.late_days ? 'late' : s.start_date <= today ? 'active' : 'pending', link: `/orders/${id}?tab=plan` }));
    const c = db.prepare('SELECT * FROM contracts WHERE order_id = ?').get(id);
    const key = [{ id: 'recv', kind: 'point', date: o.received_on, label: 'Заявката е получена', state: 'done' }];
    if (o.needed_by) key.push({ id: 'need', kind: 'point', date: o.needed_by, label: 'Работниците са нужни до', state: o.status === 'closed' ? 'done' : o.needed_by < today ? 'late' : 'pending' });
    if (c?.signed_on) key.push({ id: 'sign', kind: 'point', date: c.signed_on, label: `Договор ${c.code}`, state: 'done', link: `/orders/${id}?tab=contract` });
    if (c?.valid_until) key.push({ id: 'valid', kind: 'point', date: c.valid_until, label: 'Договорът изтича', state: c.valid_until < today ? 'late' : 'pending', link: `/orders/${id}?tab=contract` });
    const lanes = [{ key: 'key', title: 'Срокове', items: key.filter(i => i.date) }, { key: 'plan', title: 'Етапи', items: plan }];
    if (can(req.user, 'finance') || can(req.user, 'contracts')) lanes.push({ key: 'payments', title: 'Плащания', items: paymentItems('c.order_id = ?', [id]) });
    lanes.push({ key: 'workers', title: 'Работници', items: workerItems(o) });
    lanes.push({ key: 'tasks', title: 'Задачи', items: db.prepare("SELECT * FROM tasks WHERE order_id = ? AND due_date IS NOT NULL").all(id)
      .map(t => ({ id: 't' + t.id, kind: 'point', date: t.due_date, label: t.title, state: t.status === 'done' ? 'done' : t.due_date < today ? 'late' : 'pending', link: `/orders/${id}?tab=tasks&focus=${t.id}` })) });
    return { today, lanes };
  }));
  app.get('/api/calendar', h(req => {
    need(req.user, 'calendar');
    const today = todayIso();
    const from = isoDate(req.query.from, 'От') || addDays(today, -30), to = isoDate(req.query.to, 'До') || addDays(today, 150);
    const orders = scopeRows(db, req.user, db.prepare(`SELECT o.*, e.name AS employer_name FROM orders o JOIN employers e ON e.id = o.employer_id WHERE o.status IN ('active','on_hold') ORDER BY o.needed_by IS NULL, o.needed_by`).all(), r => r.id);
    const ids = new Set(orders.map(o => o.id));
    const rows = orders.map(o => ({ order: { id: o.id, code: o.code, title: o.title, employer_name: o.employer_name, needed_by: o.needed_by, current_stage: o.current_stage, workers_needed: o.workers_needed },
      items: scheduleOf(o.id).filter(s => s.end_date >= from && s.start_date <= to) }));
    const lanes = [
      { key: 'need', title: 'Нужни до', items: orders.filter(o => o.needed_by).map(o => ({ id: 'n' + o.id, kind: 'point', date: o.needed_by, label: o.code, sub: `${o.workers_needed} р.`, state: o.needed_by < today ? 'late' : 'pending', link: `/orders/${o.id}` })) },
    ];
    if (can(req.user, 'finance') || can(req.user, 'contracts')) lanes.push({ key: 'payments', title: 'Плащания', items: paymentItems("p.status != 'paid' AND p.due_date IS NOT NULL", []).filter(p => ids.has(Number(p.link.split('/')[2].split('?')[0]))) });
    lanes.push({ key: 'tasks', title: 'Задачи', items: scopeRows(db, req.user, db.prepare("SELECT * FROM tasks WHERE status = 'open' AND due_date IS NOT NULL").all())
      .map(t => ({ id: 't' + t.id, kind: 'point', date: t.due_date, label: t.title, state: t.due_date < today ? 'late' : 'pending', link: t.order_id ? `/orders/${t.order_id}?tab=tasks&focus=${t.id}` : '/tasks' })) });
    return { today, from, to, rows, lanes: lanes.map(l => ({ ...l, items: l.items.filter(i => !i.date || (i.date >= from && i.date <= to)) })) };
  }));

  // ---- workers in Docautomate for this order
  app.get('/api/orders/:id/workers', h(req => {
    need(req.user, 'workers'); const id = Number(req.params.id); needOrder(db, req.user, id);
    const o = orderRow(db, id);
    return { ...workersFor(o.employer_eik, o.position), needed: o.workers_needed, docautomate_url: setting(db, 'docautomate_url', '') };
  }));
  app.get('/api/docautomate/employers', h(req => {
    need(req.user, 'employers', 'write');
    const list = docautomateEmployers();
    if (!list) return { available: false, rows: [] };
    const have = new Set(db.prepare('SELECT eik FROM employers WHERE eik IS NOT NULL').all().map(r => r.eik));
    return { available: true, rows: list.map(e => ({ ...e, in_erp: !!(e.eik && have.has(e.eik)) })) };
  }));
  app.post('/api/docautomate/employers/import', h(req => tx(db, () => {
    need(req.user, 'employers', 'write');
    const list = docautomateEmployers();
    if (!list) throw bad('Базата на Docautomate не е намерена');
    const want = new Set((req.body?.eiks || []).map(String));
    let n = 0;
    for (const e of list) {
      if (!e.eik || !want.has(e.eik) || db.prepare('SELECT 1 FROM employers WHERE eik = ?').get(e.eik)) continue;
      const code = nextCode(db, 'EMP');
      const id = Number(insertRow(db, req.user, 'employers', { code, name: e.name, eik: e.eik, address: e.address || null, mol: e.rep_name || null, phone: e.phone || null, email: e.email || null, created_by: req.user.id }).lastInsertRowid);
      reindex(db, 'employer', id, code, e.name, e.eik);
      record(db, req.user, { type: 'employer.created', entity_type: 'employer', entity_id: id, action: 'import', after: { name: e.name, source: 'docautomate' }, module: 'employers' });
      n++;
    }
    return { imported: n };
  })));

  // ---- history, dashboard
  app.get('/api/orders/:id/history', h(req => {
    need(req.user, 'orders'); const id = Number(req.params.id); needOrder(db, req.user, id);
    return maskFor(req.user, db.prepare('SELECT e.id, e.ts, e.type, e.new_value, u.full_name AS user_name FROM events e LEFT JOIN users u ON u.id = e.user_id WHERE e.order_id = ? ORDER BY e.id DESC LIMIT 300').all(id))
      .map(e => { const x = humanEvent(db, e); return { ...e, label: x.label, text: x.changes.join(' · ') }; });
  }));
  app.get('/api/dashboard', h(req => {
    const today = todayIso(), warn = Number(setting(db, 'needed_by_warn_days', 14));
    const orders = can(req.user, 'orders') ? scopeRows(db, req.user, db.prepare(`SELECT o.*, e.name AS employer_name,
        (SELECT name FROM order_stages s WHERE s.order_id = o.id AND s.code = o.current_stage) AS current_stage_name,
        (SELECT department FROM order_stages s WHERE s.order_id = o.id AND s.code = o.current_stage) AS current_department,
        (SELECT MAX(end_date) FROM schedule_items i WHERE i.order_id = o.id) AS plan_end
      FROM orders o JOIN employers e ON e.id = o.employer_id WHERE o.status = 'active'`).all(), r => r.id) : [];
    const late = can(req.user, 'calendar') ? scopeRows(db, req.user, db.prepare(`SELECT i.*, o.code AS order_code FROM schedule_items i JOIN orders o ON o.id = i.order_id
        JOIN order_stages s ON s.order_id = i.order_id AND s.code = i.stage_code WHERE o.status = 'active' AND s.status = 'pending' AND i.end_date < ? ORDER BY i.end_date`).all(today)) : [];
    const mine = scopeRows(db, req.user, db.prepare(`SELECT t.*, o.code AS order_code FROM tasks t LEFT JOIN orders o ON o.id = t.order_id WHERE t.status = 'open' AND (t.assignee_id = ? OR (t.assignee_id IS NULL AND t.assignee_dept = ?)) ORDER BY t.due_date IS NULL, t.due_date LIMIT 50`).all(req.user.id, req.user.department));
    const pendingApprovals = can(req.user, 'approvals', 'approve') ? scopeRows(db, req.user, db.prepare("SELECT * FROM approvals WHERE status = 'pending'").all()).length : null;
    const out = { orders: orders.length, workers_needed: orders.reduce((s, o) => s + o.workers_needed, 0),
      my_department: orders.filter(o => o.current_department === req.user.department).map(o => ({ id: o.id, code: o.code, title: o.title, employer_name: o.employer_name, stage: o.current_stage_name, needed_by: o.needed_by })),
      soon: orders.filter(o => o.needed_by && o.needed_by <= addDays(today, warn)).map(o => ({ id: o.id, code: o.code, title: o.title, needed_by: o.needed_by, stage: o.current_stage_name, late: o.plan_end > o.needed_by })),
      late: late.map(i => ({ order_id: i.order_id, order_code: i.order_code, name: i.name, department: i.department, end_date: i.end_date })), tasks: mine,
      approvals: pendingApprovals };
    if (can(req.user, 'finance')) { out.money = moneySummary(db, { user: req.user }); out.overdue = invoices(db, '1=1', [], req.user).filter(i => i.overdue).slice(0, 20); }
    return out;
  }));
}
