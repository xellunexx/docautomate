// The order's method: stages from the templates, the linear plan, payment triggers, money summaries.
import { daysColumn, record, setting, HttpError, bad, scopeRows } from './core.js';

const DAY = 86400000;
export const todayIso = () => new Date().toISOString().slice(0, 10);
export const addDays = (iso, n) => new Date(Date.parse(iso + 'T00:00:00Z') + n * DAY).toISOString().slice(0, 10);
export const diffDays = (a, b) => Math.round((Date.parse(a + 'T00:00:00Z') - Date.parse(b + 'T00:00:00Z')) / DAY);

/** Copy the method into a new order. Steps that do not apply to the visa type (0 days) start as skipped. */
export function createStages(db, orderId, visaType) {
  const col = daysColumn(visaType);
  const ins = db.prepare('INSERT INTO order_stages(order_id, code, name, department, sort, status) VALUES (?,?,?,?,?,?) ON CONFLICT(order_id, code) DO NOTHING');
  for (const t of db.prepare('SELECT * FROM stage_templates WHERE active = 1 ORDER BY sort').all())
    ins.run(orderId, t.code, t.name, t.department, t.sort, t[col] > 0 ? 'pending' : 'skipped');
}

/** The current stage is the first one not done; an order whose closure is done is closed. */
export function syncOrder(db, orderId) {
  const cur = db.prepare("SELECT code FROM order_stages WHERE order_id = ? AND status NOT IN ('done','skipped') ORDER BY sort LIMIT 1").get(orderId);
  const o = db.prepare('SELECT status FROM orders WHERE id = ?').get(orderId);
  const status = !cur && o.status === 'active' ? 'closed' : cur && o.status === 'closed' ? 'active' : o.status;
  db.prepare('UPDATE orders SET current_stage = ?, status = ? WHERE id = ?').run(cur?.code ?? null, status, orderId);
  return { current_stage: cur?.code ?? null, status };
}

/** The linear plan: one bar per applicable stage, one after another from `start`. The first plan is also the baseline. */
export function generateSchedule(db, user, orderId, start) {
  const o = db.prepare('SELECT * FROM orders WHERE id = ?').get(orderId);
  const col = daysColumn(o.visa_type);
  const days = Object.fromEntries(db.prepare('SELECT code, ' + col + ' AS d FROM stage_templates').all().map(r => [r.code, r.d]));
  db.prepare('DELETE FROM schedule_items WHERE order_id = ?').run(orderId);
  const ins = db.prepare('INSERT INTO schedule_items(order_id, stage_code, name, department, start_date, end_date, baseline_start, baseline_end, sort) VALUES (?,?,?,?,?,?,?,?,?)');
  let d = start;
  for (const s of db.prepare("SELECT * FROM order_stages WHERE order_id = ? AND status != 'skipped' ORDER BY sort").all(orderId)) {
    const n = Math.max(1, days[s.code] || 1), end = addDays(d, n - 1);
    ins.run(orderId, s.code, s.name, s.department, d, end, d, end, s.sort);
    d = addDays(end, 1);
  }
  record(db, user, { type: 'schedule.generated', order_id: orderId, entity_type: 'schedule', entity_id: orderId, action: 'generate', after: { start }, module: 'calendar' });
  return db.prepare('SELECT * FROM schedule_items WHERE order_id = ? ORDER BY sort').all(orderId);
}

/** The plan follows reality: a stage finished on another day than planned moves every later bar by the difference;
 *  the baseline stays, so the slip is visible. */
function shiftAfter(db, orderId, code, doneOn) {
  const it = db.prepare('SELECT * FROM schedule_items WHERE order_id = ? AND stage_code = ?').get(orderId, code);
  if (!it || !it.end_date) return 0;
  const delta = diffDays(doneOn, it.end_date);
  if (!delta) return 0;
  db.prepare('UPDATE schedule_items SET end_date = ?, start_date = MIN(start_date, ?), row_version = row_version + 1 WHERE id = ?').run(doneOn, doneOn, it.id);
  for (const s of db.prepare('SELECT * FROM schedule_items WHERE order_id = ? AND sort > ? AND start_date IS NOT NULL').all(orderId, it.sort))
    db.prepare('UPDATE schedule_items SET start_date = ?, end_date = ?, row_version = row_version + 1 WHERE id = ?').run(addDays(s.start_date, delta), addDays(s.end_date, delta), s.id);
  return delta;
}

/** Finish a stage: mark it, move the plan, start the payment that waits for it, tell the next department. */
export function completeStage(db, user, orderId, code, { note = null, auto = false } = {}) {
  const st = db.prepare('SELECT * FROM order_stages WHERE order_id = ? AND code = ?').get(orderId, code);
  if (!st) throw new HttpError(404, 'Няма такъв етап');
  if (st.status === 'done') return { already: true };
  if (st.status === 'skipped') throw bad('Етапът не се прилага за този вид заявка');
  const today = todayIso();
  db.prepare("UPDATE order_stages SET status = 'done', done_at = datetime('now'), done_by = ?, note = COALESCE(?, note) WHERE id = ?").run(user?.id ?? null, note, st.id);
  const slip = shiftAfter(db, orderId, code, today);
  // a payment tied to this stage becomes due: accounting is told to invoice it
  const c = db.prepare("SELECT id FROM contracts WHERE order_id = ? AND status = 'signed'").get(orderId);
  if (c) for (const p of db.prepare("SELECT * FROM contract_payments WHERE contract_id = ? AND trigger_stage = ? AND status = 'planned'").all(c.id, code)) {
    const due = p.due_date || addDays(today, Number(setting(db, 'payment_term_days', 7)));
    db.prepare('UPDATE contract_payments SET due_date = ? WHERE id = ?').run(due, p.id);
    record(db, user, { type: 'payment.due', order_id: orderId, entity_type: 'contract_payment', entity_id: p.id, action: 'due', after: { title: p.label, amount: p.amount, due_date: due }, module: 'finance' });
  }
  const s = syncOrder(db, orderId);
  const nxt = s.current_stage ? db.prepare('SELECT name, department FROM order_stages WHERE order_id = ? AND code = ?').get(orderId, s.current_stage) : null;
  record(db, user, { type: 'stage.done', order_id: orderId, entity_type: 'stage', entity_id: st.id, action: auto ? 'auto_done' : 'done',
    after: { name: st.name, note, slip_days: slip, next: nxt?.name || null, next_department: nxt?.department || null }, module: 'orders' });
  return { slip_days: slip, ...s };
}

export function reopenStage(db, user, orderId, code) {
  const st = db.prepare('SELECT * FROM order_stages WHERE order_id = ? AND code = ?').get(orderId, code);
  if (!st) throw new HttpError(404, 'Няма такъв етап');
  if (st.status !== 'done') throw bad('Етапът не е завършен');
  db.prepare("UPDATE order_stages SET status = 'pending', done_at = NULL, done_by = NULL WHERE id = ?").run(st.id);
  const s = syncOrder(db, orderId);
  record(db, user, { type: 'stage.reopened', order_id: orderId, entity_type: 'stage', entity_id: st.id, action: 'reopen', after: { name: st.name }, module: 'orders' });
  return s;
}

// ---------------------------------------------------------------- money
const r2 = x => Math.round((Number(x) || 0) * 100) / 100;
export const gross = t => r2(t.amount + (t.vat || 0));

/** SQL fragment + args limiting rows to a set of firms; null means a system context with no firm restriction. */
export function firmScope(col, firmIds) {
  if (firmIds == null) return { sql: '', args: [] };
  if (!firmIds.length) return { sql: ' AND 1=0', args: [] };
  return { sql: ` AND ${col} IN (${firmIds.map(() => '?').join(',')})`, args: firmIds };
}
function firmReadScope(scope) {
  if (Array.isArray(scope)) return { firmIds: scope.map(Number), user: null };
  if (scope && typeof scope === 'object') return { firmIds: Array.isArray(scope.firmIds) ? scope.firmIds.map(Number) : null, user: scope };
  return { firmIds: null, user: null };
}

/** Each invoice with what was paid on it and what is still owed. Scope may be firm ids or the firm-aware user. */
export function invoices(db, where = '1=1', args = [], scope = null) {
  const { firmIds, user } = firmReadScope(scope);
  const fs = firmScope('t.firm_id', firmIds);
  const rows = db.prepare(`SELECT t.*, e.name AS employer_name, o.code AS order_code, ff.code AS firm_code, ff.name AS firm_name,
      COALESCE((SELECT SUM(r.amount) FROM transactions r WHERE r.invoice_id = t.id AND r.kind = 'receipt' AND r.status = 'active'), 0) AS paid
    FROM transactions t LEFT JOIN employers e ON e.id = t.employer_id LEFT JOIN orders o ON o.id = t.order_id LEFT JOIN firms ff ON ff.id = t.firm_id
    WHERE t.kind = 'invoice' AND t.status != 'void' AND ${where}${fs.sql} ORDER BY t.tx_date DESC, t.id DESC`).all(...args, ...fs.args)
    .map(i => { const g = gross(i); const open = r2(g - i.paid); return { ...i, gross: g, open, overdue: open > 0.005 && i.due_date && i.due_date < todayIso() }; });
  const files = invoiceFiles(db, rows.map(r => r.id));
  for (const r of rows) r.files = files.get(r.id) || [];
  return user ? scopeRows(db, user, rows) : rows;
}

/** The files attached to invoices (documents.transaction_id), current version only: invoice id -> [{ vid, filename }]. */
export function invoiceFiles(db, ids) {
  const out = new Map();
  for (let i = 0; i < ids.length; i += 500) {
    const part = ids.slice(i, i + 500);
    if (!part.length) continue;
    const rows = db.prepare(`SELECT d.transaction_id AS tid, v.id AS vid, v.filename FROM documents d
      JOIN document_versions v ON v.document_id = d.id AND v.version = d.current_version
      WHERE d.transaction_id IN (${part.map(() => '?').join(',')}) ORDER BY d.id`).all(...part);
    for (const r of rows) { if (!out.has(r.tid)) out.set(r.tid, []); out.get(r.tid).push({ vid: r.vid, filename: r.filename }); }
  }
  return out;
}

/** Void a transaction — the one path for the „Анулирай“ button and for tools (user null = a system write).
 *  An invoice with an active payment cannot be voided; its contract payment goes back to planned. A voided receipt
 *  reopens the invoice it paid. */
export function voidTransaction(db, user, t, reason) {
  if (t.status === 'void') throw bad('Записът вече е анулиран');
  if (t.kind === 'invoice') {
    if (db.prepare("SELECT 1 FROM transactions WHERE invoice_id = ? AND kind = 'receipt' AND status = 'active'").get(t.id)) throw bad('Първо анулирайте плащанията по фактурата');
    db.prepare("UPDATE contract_payments SET status = 'planned', invoice_id = NULL WHERE invoice_id = ?").run(t.id);
  }
  db.prepare("UPDATE transactions SET status = 'void', description = COALESCE(description, '') || ? WHERE id = ?").run(` [анулирано: ${reason}]`, t.id);
  if (t.kind === 'receipt' && t.invoice_id) {
    db.prepare("UPDATE transactions SET status = 'active' WHERE id = ? AND status = 'paid'").run(t.invoice_id);
    db.prepare("UPDATE contract_payments SET status = 'invoiced' WHERE invoice_id = ? AND status = 'paid'").run(t.invoice_id);
  }
  record(db, user, { type: 'transaction.voided', order_id: t.order_id, entity_type: 'transaction', entity_id: t.id, action: 'void', before: t, after: { doc_no: t.doc_no, note: reason }, module: 'finance' });
}
/** Contracted, invoiced, received, owed, spent and margin — for one order, one employer, selected firms or the whole company. */
export function moneySummary(db, { orderId = null, employerId = null, firmIds = undefined, user = null } = {}) {
  const effectiveFirmIds = firmIds !== undefined ? firmIds : Array.isArray(user?.firmIds) ? user.firmIds : null;
  const w = orderId ? 'order_id = ?' : employerId ? 'employer_id = ?' : '1=1', a = orderId ? [orderId] : employerId ? [employerId] : [];
  const cw = orderId ? 'c.order_id = ?' : employerId ? 'c.employer_id = ?' : '1=1';
  const fts = firmScope('firm_id', effectiveFirmIds), cfts = firmScope('c.firm_id', effectiveFirmIds);
  const contractRows = db.prepare(`SELECT c.order_id, c.firm_id, c.fee_per_worker * c.workers AS total FROM contracts c WHERE c.status = 'signed' AND ${cw}${cfts.sql}`).all(...a, ...cfts.args);
  const contracted = (user ? scopeRows(db, user, contractRows) : contractRows).reduce((s, r) => s + r.total, 0);
  const inv = invoices(db, w === '1=1' ? w : 't.' + w, a, user ? { ...user, firmIds: effectiveFirmIds ?? user.firmIds } : effectiveFirmIds);
  const expenseRows = db.prepare(`SELECT *, amount + vat AS total FROM transactions WHERE kind = 'expense' AND status != 'void' AND ${w}${fts.sql}`).all(...a, ...fts.args);
  const expenses = (user ? scopeRows(db, user, expenseRows) : expenseRows).reduce((s, r) => s + r.total, 0);
  const invoiced_net = inv.reduce((s, i) => s + i.amount, 0);
  return { contracted: r2(contracted), invoiced: r2(inv.reduce((s, i) => s + i.gross, 0)), invoiced_net: r2(invoiced_net),
    received: r2(inv.reduce((s, i) => s + i.paid, 0)), receivable: r2(inv.reduce((s, i) => s + Math.max(0, i.open), 0)),
    overdue_amount: r2(inv.filter(i => i.overdue).reduce((s, i) => s + i.open, 0)), expenses: r2(expenses),
    to_invoice: r2(Math.max(0, contracted - invoiced_net)), margin: r2(invoiced_net - expenses) };
}

/** A receipt that settles an invoice settles the contract payment behind it; the advance and the last payment close their stages. */
export function settleInvoice(db, user, invoiceId) {
  const [inv] = invoices(db, 't.id = ?', [invoiceId]);
  if (!inv || inv.open > 0.005) return false;
  db.prepare("UPDATE transactions SET status = 'paid' WHERE id = ?").run(invoiceId);
  const p = db.prepare('SELECT p.*, c.order_id FROM contract_payments p JOIN contracts c ON c.id = p.contract_id WHERE p.invoice_id = ?').get(invoiceId);
  if (!p) return true;
  db.prepare("UPDATE contract_payments SET status = 'paid' WHERE id = ?").run(p.id);
  const stage = code => db.prepare('SELECT status FROM order_stages WHERE order_id = ? AND code = ?').get(p.order_id, code)?.status;
  if (p.trigger_stage === 'contract' && stage('advance') === 'pending') completeStage(db, user, p.order_id, 'advance', { auto: true, note: `платен ${p.label}` });
  const left = db.prepare("SELECT COUNT(*) n FROM contract_payments WHERE contract_id = ? AND status != 'paid'").get(p.contract_id).n;
  if (!left && stage('final_payment') === 'pending') completeStage(db, user, p.order_id, 'final_payment', { auto: true, note: 'всички плащания по договора са получени' });
  return true;
}
