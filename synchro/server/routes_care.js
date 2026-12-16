// След пристигането: настаняване на работниците и сигнали (замяна по гаранция, напуснал работник, оплакване, документи).
import { tx, nextCode } from './db.js';
import { need, needOrder, scopeRows, record, updateRow, maskFor, HttpError, bad, DEPARTMENTS, needFirm, stampFirm, insertRow } from './core.js';
import { h, pick, reqStr, num, isoDate } from './app.js';
import { todayIso } from './domain.js';

export const ISSUE_KINDS = { replacement: 'Замяна на работник', left: 'Напуснал / изчезнал работник', complaint: 'Оплакване от работодателя',
  worker_complaint: 'Оплакване от работник', documents: 'Проблем с документи', housing: 'Проблем с настаняването', other: 'Друго' };
const DEFAULT_DEPT = { replacement: 'recruitment', left: 'documents', complaint: 'management', worker_complaint: 'coordination', documents: 'documents', housing: 'coordination', other: 'management' };
const DEPT = new Set(DEPARTMENTS.map(d => d[0]));
const addMonths = (iso, n) => { const d = new Date(iso + 'T00:00:00Z'); d.setUTCMonth(d.getUTCMonth() + n); return d.toISOString().slice(0, 10); };

/** Guarantee for replacing a worker: from the day the workers arrived (or the signing, if not yet arrived) for the contract's months;
 *  replacements counted against those included in the price. */
export function guaranteeOf(db, orderId) {
  const c = db.prepare("SELECT * FROM contracts WHERE order_id = ? AND status = 'signed'").get(orderId);
  if (!c || !c.guarantee_months) return { has: false };
  const arrived = db.prepare("SELECT substr(done_at, 1, 10) d FROM order_stages WHERE order_id = ? AND code = 'arrival' AND status = 'done'").get(orderId)?.d;
  const from = arrived || c.signed_on;
  const until = addMonths(from, c.guarantee_months);
  const used = db.prepare("SELECT COUNT(*) n FROM issues WHERE order_id = ? AND kind = 'replacement' AND in_guarantee = 1").get(orderId).n;
  return { has: true, months: c.guarantee_months, from, until, active: todayIso() <= until, included: c.replacements_included, used, left: Math.max(0, c.replacements_included - used) };
}

export default function mountCare(app, db) {
  // ---- accommodations
  const ACC = ['place', 'address', 'landlord', 'phone', 'date_from', 'date_to', 'beds', 'occupied', 'monthly_cost', 'paid_by', 'note'];
  const clean = f => {
    if (f.place !== undefined) f.place = reqStr(String(f.place ?? ''), 'Място');
    for (const k of ['date_from', 'date_to']) if (f[k] !== undefined) f[k] = isoDate(f[k], k === 'date_from' ? 'От' : 'До');
    for (const k of ['beds', 'occupied']) if (f[k] !== undefined) f[k] = Math.round(num(f[k] ?? 0, k === 'beds' ? 'Легла' : 'Заети'));
    if (f.monthly_cost !== undefined) f.monthly_cost = num(f.monthly_cost ?? 0, 'Наем на месец');
    if (f.paid_by !== undefined && !['employer', 'agency', 'workers'].includes(f.paid_by)) throw bad('Кой плаща: работодател, агенция или работниците');
    if (f.occupied != null && f.beds != null && f.occupied > f.beds) throw bad('Заетите места са повече от леглата');
    if (f.date_from && f.date_to && f.date_from > f.date_to) throw bad('Краят е преди началото');
    return f;
  };
  const accRows = (where, args) => db.prepare(`SELECT a.*, o.code AS order_code, o.title AS order_title FROM accommodations a LEFT JOIN orders o ON o.id = a.order_id
    WHERE ${where} ORDER BY (a.date_to IS NOT NULL AND a.date_to < date('now')), a.date_from DESC, a.id DESC`).all(...args);
  app.get('/api/accommodations', h(req => { need(req.user, 'orders'); return maskFor(req.user, scopeRows(db, req.user, accRows('1=1', []))); }));
  app.get('/api/orders/:id/accommodations', h(req => { need(req.user, 'orders'); const id = Number(req.params.id); needOrder(db, req.user, id); return maskFor(req.user, accRows('a.order_id = ?', [id])); }));
  app.post('/api/accommodations', h(req => tx(db, () => {
    need(req.user, 'orders', 'write');
    const b = req.body || {};
    const orderId = b.order_id ? Number(b.order_id) : null;
    if (orderId) needOrder(db, req.user, orderId);
    let f = clean(pick(b, ACC));
    if (!f.place) throw bad('Полето „Място“ е задължително');
    f.order_id = orderId; f.created_by = req.user.id;
    f = stampFirm(db, req.user, 'accommodations', f, { orderId });
    const keys = Object.keys(f);
    const id = Number(db.prepare(`INSERT INTO accommodations(${keys.join(',')}) VALUES (${keys.map(() => '?').join(',')})`).run(...keys.map(k => f[k])).lastInsertRowid);
    record(db, req.user, { type: 'accommodation.created', order_id: orderId, entity_type: 'accommodation', entity_id: id, action: 'create', after: { name: f.place, workers: f.occupied }, module: 'orders' });
    return accRows('a.id = ?', [id])[0];
  })));
  app.patch('/api/accommodations/:id', h(req => tx(db, () => {
    need(req.user, 'orders', 'write');
    const a = db.prepare('SELECT * FROM accommodations WHERE id = ?').get(req.params.id);
    if (!a) throw new HttpError(404, 'Няма такова настаняване');
    if (a.order_id) needOrder(db, req.user, a.order_id); else needFirm(req.user, a.firm_id);
    const f = clean({ beds: a.beds, occupied: a.occupied, ...pick(req.body || {}, ACC) });
    if ((f.date_from ?? a.date_from) && (f.date_to ?? a.date_to) && (f.date_from ?? a.date_from) > (f.date_to ?? a.date_to)) throw bad('Краят е преди началото');
    updateRow(db, 'accommodations', a.id, f, req.body?.row_version);
    record(db, req.user, { type: 'accommodation.updated', order_id: a.order_id, entity_type: 'accommodation', entity_id: a.id, action: 'update', before: a, after: { name: a.place, ...f }, module: 'orders' });
    return accRows('a.id = ?', [a.id])[0];
  })));

  // ---- issues
  const issueRows = (where, args) => db.prepare(`SELECT i.*, o.code AS order_code, o.title AS order_title, u.full_name AS reported_by_name FROM issues i
    JOIN orders o ON o.id = i.order_id LEFT JOIN users u ON u.id = i.reported_by WHERE ${where} ORDER BY i.status = 'resolved', i.id DESC LIMIT 500`).all(...args)
    .map(i => ({ ...i, kind_label: ISSUE_KINDS[i.kind] || i.kind }));
  app.get('/api/issue-kinds', h(() => ISSUE_KINDS));
  app.get('/api/issues', h(req => { need(req.user, 'orders'); return scopeRows(db, req.user, issueRows(req.query.open ? "i.status != 'resolved'" : '1=1', [])); }));
  app.get('/api/orders/:id/issues', h(req => { need(req.user, 'orders'); const id = Number(req.params.id); needOrder(db, req.user, id);
    return { rows: issueRows('i.order_id = ?', [id]), guarantee: guaranteeOf(db, id) }; }));
  app.post('/api/orders/:id/issues', h(req => tx(db, () => {
    const id = Number(req.params.id); needOrder(db, req.user, id);
    // partners report problems with their workers too; they cannot change the order itself
    if (req.user.role !== 'agent') need(req.user, 'orders', 'write');
    const b = req.body || {};
    if (!ISSUE_KINDS[b.kind]) throw bad('Изберете вид сигнал');
    const dept = b.assigned_dept || DEFAULT_DEPT[b.kind];
    if (!DEPT.has(dept)) throw bad('Непознат отдел');
    const g = guaranteeOf(db, id);
    const inG = b.kind === 'replacement' ? (g.has && g.active && g.left > 0 ? 1 : 0) : null;
    const code = nextCode(db, 'SIG');
    const title = reqStr(String(b.title || ''), 'Заглавие');
    const iid = Number(insertRow(db, req.user, 'issues', {
      code, order_id: id, kind: b.kind, title, description: b.description || null, worker_ref: b.worker_ref || null,
      assigned_dept: dept, in_guarantee: inG, reported_by: req.user.id
    }, { orderId: id }).lastInsertRowid);
    record(db, req.user, { type: 'issue.created', order_id: id, entity_type: 'issue', entity_id: iid, action: 'create',
      after: { name: code, title, kind: b.kind, department: dept, note: inG === 1 ? 'по гаранция' : inG === 0 ? 'извън гаранцията — платена замяна' : null }, module: 'orders' });
    return issueRows('i.id = ?', [iid])[0];
  })));
  app.post('/api/issues/:id/:action(start|resolve|reopen)', h(req => tx(db, () => {
    need(req.user, 'orders', 'write');
    const i = db.prepare('SELECT * FROM issues WHERE id = ?').get(req.params.id);
    if (!i) throw new HttpError(404, 'Няма такъв сигнал');
    needOrder(db, req.user, i.order_id);
    const a = req.params.action;
    if (a === 'resolve') {
      const resolution = reqStr(String(req.body?.resolution || ''), 'Как е решено');
      db.prepare("UPDATE issues SET status = 'resolved', resolution = ?, resolved_at = datetime('now'), row_version = row_version + 1 WHERE id = ?").run(resolution, i.id);
      record(db, req.user, { type: 'issue.resolved', order_id: i.order_id, entity_type: 'issue', entity_id: i.id, action: 'resolve', after: { name: i.code, title: i.title, note: resolution }, module: 'orders' });
    } else {
      db.prepare('UPDATE issues SET status = ?, resolved_at = NULL, row_version = row_version + 1 WHERE id = ?').run(a === 'start' ? 'in_progress' : 'open', i.id);
      record(db, req.user, { type: 'issue.updated', order_id: i.order_id, entity_type: 'issue', entity_id: i.id, action: a, after: { name: i.code, title: i.title, status: a === 'start' ? 'in_progress' : 'open' }, module: 'orders' });
    }
    return issueRows('i.id = ?', [i.id])[0];
  })));
}
