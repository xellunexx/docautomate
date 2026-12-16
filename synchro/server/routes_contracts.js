// Договори с работодателите: one per order, versions on every signed change, анекси through the manager, the payment plan.
import { tx, nextCode } from './db.js';
import { need, needOrder, scopeRows, record, updateRow, maskFor, can, HttpError, bad, setting, insertRow } from './core.js';
import { h, pick, num, isoDate } from './app.js';
import { completeStage, todayIso, addDays } from './domain.js';
import { firmById } from './firms.js';

const r2 = x => Math.round(x * 100) / 100;
export const contractTotal = c => r2(c.fee_per_worker * c.workers);

export function contractFull(db, id) {
  const c = db.prepare(`SELECT c.*, o.code AS order_code, o.title AS order_title, e.name AS employer_name FROM contracts c
    JOIN orders o ON o.id = c.order_id JOIN employers e ON e.id = c.employer_id WHERE c.id = ?`).get(id);
  if (!c) return null;
  c.total = contractTotal(c);
  c.payments = db.prepare(`SELECT p.*, t.doc_no AS invoice_no FROM contract_payments p LEFT JOIN transactions t ON t.id = p.invoice_id WHERE p.contract_id = ? ORDER BY p.sort, p.id`).all(id);
  c.versions = db.prepare('SELECT v.id, v.version, v.reason, v.created_at, u.full_name AS created_by_name FROM contract_versions v LEFT JOIN users u ON u.id = v.created_by WHERE v.contract_id = ? ORDER BY v.version DESC').all(id);
  c.amendments = db.prepare('SELECT a.*, u.full_name AS requested_by_name, d.full_name AS decided_by_name FROM amendments a LEFT JOIN users u ON u.id = a.requested_by LEFT JOIN users d ON d.id = a.decided_by WHERE a.contract_id = ? ORDER BY a.id DESC').all(id);
  return c;
}
function snapshot(db, user, id, reason) {
  const c = contractFull(db, id);
  const v = (db.prepare('SELECT MAX(version) v FROM contract_versions WHERE contract_id = ?').get(id).v || 0) + 1;
  insertRow(db, user, 'contract_versions', {
    contract_id: id, version: v, reason, snapshot: JSON.stringify({ ...c, versions: undefined, amendments: undefined }), created_by: user?.id ?? null
  }, { orderId: c.order_id, required: false });
  db.prepare('UPDATE contracts SET current_version = ? WHERE id = ?').run(v, id);
  return v;
}
/** The usual plan: advance on signing, a part when the permits come, the rest when the workers arrive (percentages in Settings). */
export function defaultPlan(db, c) {
  const total = contractTotal(c), term = Number(setting(db, 'payment_term_days', 7));
  const parts = [['Аванс при подписване', 'contract', Number(setting(db, 'plan_advance_pct', 30))], ['При разрешения за работа', 'permits', Number(setting(db, 'plan_permits_pct', 40))],
    ['При пристигане на работниците', 'arrival', Number(setting(db, 'plan_arrival_pct', 30))]].filter(p => p[2] > 0);
  let left = total;
  return parts.map(([label, trigger, pct], i) => {
    const amount = i === parts.length - 1 ? r2(left) : r2(total * pct / 100);
    left -= amount;
    return { label, trigger_stage: trigger, pct, amount, due_date: trigger === 'contract' && c.signed_on ? addDays(c.signed_on, term) : null };
  });
}
function writePlan(db, contractId, rows, user = null) {
  const keep = db.prepare("SELECT * FROM contract_payments WHERE contract_id = ? AND status != 'planned'").all(contractId);
  const orderId = db.prepare('SELECT order_id FROM contracts WHERE id = ?').get(contractId)?.order_id ?? null;
  db.prepare("DELETE FROM contract_payments WHERE contract_id = ? AND status = 'planned'").run(contractId);
  rows.forEach((r, i) => insertRow(db, user, 'contract_payments', {
    contract_id: contractId, sort: keep.length + i + 1, label: r.label, trigger_stage: r.trigger_stage || null, pct: r.pct ?? null, amount: r.amount, due_date: r.due_date || null
  }, { orderId, required: false }));
}

export default function mountContracts(app, db) {
  const load = (req, id) => {
    const c = db.prepare('SELECT * FROM contracts WHERE id = ?').get(id);
    if (!c) throw new HttpError(404, 'Няма такъв договор');
    needOrder(db, req.user, c.order_id);
    return c;
  };
  app.get('/api/contracts', h(req => {
    need(req.user, 'contracts');
    return scopeRows(db, req.user, db.prepare(`SELECT c.*, o.code AS order_code, o.title AS order_title, e.name AS employer_name,
        (SELECT COALESCE(SUM(amount), 0) FROM contract_payments p WHERE p.contract_id = c.id AND p.status = 'paid') AS paid_amount
      FROM contracts c JOIN orders o ON o.id = c.order_id JOIN employers e ON e.id = c.employer_id ORDER BY c.id DESC`).all())
      .map(c => ({ ...c, total: contractTotal(c) }));
  }));
  app.get('/api/orders/:id/contract', h(req => {
    need(req.user, 'contracts'); const id = Number(req.params.id); needOrder(db, req.user, id);
    const c = db.prepare('SELECT id FROM contracts WHERE order_id = ?').get(id);
    return c ? contractFull(db, c.id) : null;
  }));
  app.get('/api/contract-versions/:id', h(req => { need(req.user, 'contracts');
    const v = db.prepare('SELECT * FROM contract_versions WHERE id = ?').get(req.params.id);
    if (!v) throw new HttpError(404, 'Няма такава версия');
    load(req, v.contract_id);
    return { ...v, snapshot: JSON.parse(v.snapshot) }; }));
  app.post('/api/orders/:id/contract', h(req => tx(db, () => {
    need(req.user, 'contracts', 'write'); const id = Number(req.params.id); needOrder(db, req.user, id);
    if (db.prepare('SELECT 1 FROM contracts WHERE order_id = ?').get(id)) throw bad('Заявката вече има договор');
    const o = db.prepare('SELECT * FROM orders WHERE id = ?').get(id);
    const b = req.body || {};
    const f = { code: nextCode(db, 'DOG'), order_id: id, employer_id: o.employer_id, fee_per_worker: num(b.fee_per_worker ?? 0, 'Такса за работник'),
      workers: Math.round(num(b.workers ?? o.workers_needed, 'Брой работници', { min: 1 })), vat_pct: num(b.vat_pct ?? setting(db, 'vat_pct', 20), 'ДДС %'),
      valid_until: isoDate(b.valid_until, 'Валиден до'), terms: b.terms || null, created_by: req.user.id,
      guarantee_months: Math.round(num(b.guarantee_months ?? 0, 'Гаранция (месеци)')), replacements_included: Math.round(num(b.replacements_included ?? 0, 'Включени замени')) };
    const cid = Number(insertRow(db, req.user, 'contracts', f, { orderId: id }).lastInsertRowid);
    writePlan(db, cid, defaultPlan(db, f), req.user);
    record(db, req.user, { type: 'contract.created', order_id: id, entity_type: 'contract', entity_id: cid, action: 'create', after: { name: f.code, workers: f.workers, fee_per_worker: f.fee_per_worker }, module: 'contracts' });
    return contractFull(db, cid);
  })));
  app.patch('/api/contracts/:id', h(req => tx(db, () => {
    need(req.user, 'contracts', 'write');
    const c = load(req, Number(req.params.id));
    if (!['draft', 'review'].includes(c.status)) throw bad('Подписан договор се променя само с анекс');
    const f = pick(req.body || {}, ['fee_per_worker', 'workers', 'vat_pct', 'valid_until', 'terms', 'guarantee_months', 'replacements_included']);
    for (const k of ['guarantee_months', 'replacements_included']) if (f[k] !== undefined) f[k] = Math.round(num(f[k] ?? 0, k === 'guarantee_months' ? 'Гаранция (месеци)' : 'Включени замени'));
    if (f.fee_per_worker !== undefined) f.fee_per_worker = num(f.fee_per_worker, 'Такса за работник');
    if (f.workers !== undefined) f.workers = Math.round(num(f.workers, 'Брой работници', { min: 1 }));
    if (f.vat_pct !== undefined) f.vat_pct = num(f.vat_pct, 'ДДС %');
    if (f.valid_until !== undefined) f.valid_until = isoDate(f.valid_until, 'Валиден до');
    updateRow(db, 'contracts', c.id, { ...f, status: 'draft' }, req.body?.row_version);
    const after = db.prepare('SELECT * FROM contracts WHERE id = ?').get(c.id);
    // a changed price or headcount re-cuts a plan that nobody has edited by hand yet
    if (contractTotal(after) !== contractTotal(c)) writePlan(db, c.id, defaultPlan(db, after), req.user);
    record(db, req.user, { type: 'contract.updated', order_id: c.order_id, entity_type: 'contract', entity_id: c.id, action: 'update', before: c, after: f, module: 'contracts' });
    return contractFull(db, c.id);
  })));
  app.post('/api/contracts/:id/:action(submit|sign|terminate)', h(req => tx(db, () => {
    const c = load(req, Number(req.params.id)), a = req.params.action;
    if (a === 'submit') {
      need(req.user, 'contracts', 'write');
      if (c.status !== 'draft') throw bad('Само проект се изпраща за одобрение');
      if (!(c.fee_per_worker > 0)) throw bad('Въведете такса за работник');
      db.prepare("UPDATE contracts SET status = 'review', row_version = row_version + 1 WHERE id = ?").run(c.id);
      record(db, req.user, { type: 'contract.submitted', order_id: c.order_id, entity_type: 'contract', entity_id: c.id, action: 'submit', after: { name: c.code, status: 'review' }, module: 'contracts', approval_status: 'pending' });
    } else if (a === 'sign') {
      need(req.user, 'approvals', 'approve');
      if (!['draft', 'review'].includes(c.status)) throw bad('Договорът вече е подписан или прекратен');
      if (!(c.fee_per_worker > 0)) throw bad('Въведете такса за работник');
      const signed = isoDate(req.body?.signed_on, 'Подписан на') || todayIso();
      db.prepare("UPDATE contracts SET status = 'signed', signed_on = ?, row_version = row_version + 1 WHERE id = ?").run(signed, c.id);
      const term = Number(setting(db, 'payment_term_days', 7));
      db.prepare("UPDATE contract_payments SET due_date = ? WHERE contract_id = ? AND trigger_stage = 'contract' AND status = 'planned' AND due_date IS NULL").run(addDays(signed, term), c.id);
      snapshot(db, req.user, c.id, 'Подписване');
      record(db, req.user, { type: 'contract.signed', order_id: c.order_id, entity_type: 'contract', entity_id: c.id, action: 'sign', after: { name: c.code, status: 'signed', signed_on: signed }, module: 'contracts' });
      for (const code of ['offer', 'contract']) {
        const st = db.prepare('SELECT status FROM order_stages WHERE order_id = ? AND code = ?').get(c.order_id, code);
        if (st?.status === 'pending') completeStage(db, req.user, c.order_id, code, { auto: true, note: `договор ${c.code} подписан` });
      }
    } else {
      need(req.user, 'approvals', 'approve');
      if (c.status !== 'signed') throw bad('Само подписан договор може да се прекрати');
      db.prepare("UPDATE contracts SET status = 'terminated', row_version = row_version + 1 WHERE id = ?").run(c.id);
      snapshot(db, req.user, c.id, 'Прекратяване: ' + (req.body?.reason || ''));
      record(db, req.user, { type: 'contract.terminated', order_id: c.order_id, entity_type: 'contract', entity_id: c.id, action: 'terminate', after: { name: c.code, status: 'terminated', note: req.body?.reason || null }, module: 'contracts' });
    }
    return contractFull(db, c.id);
  })));
  app.put('/api/contracts/:id/payments', h(req => tx(db, () => {
    need(req.user, 'contracts', 'write');
    const c = load(req, Number(req.params.id));
    if (c.status === 'terminated') throw bad('Договорът е прекратен');
    const rows = (req.body?.rows || []).map(r => ({ label: String(r.label || '').trim() || 'Плащане', trigger_stage: r.trigger_stage || null, pct: r.pct ?? null,
      amount: num(r.amount, 'Сума', { min: 0.01 }), due_date: isoDate(r.due_date, 'Падеж') }));
    const fixed = db.prepare("SELECT COALESCE(SUM(amount), 0) s FROM contract_payments WHERE contract_id = ? AND status != 'planned'").get(c.id).s;
    const sum = r2(fixed + rows.reduce((s, r) => s + r.amount, 0));
    if (Math.abs(sum - contractTotal(c)) > 0.01) throw bad(`Плащанията са общо ${sum}, а договорът е за ${contractTotal(c)} (без ДДС)`);
    writePlan(db, c.id, rows, req.user);
    record(db, req.user, { type: 'payment_plan.changed', order_id: c.order_id, entity_type: 'contract', entity_id: c.id, action: 'plan', after: { name: c.code, rows: rows.length }, module: 'contracts' });
    return contractFull(db, c.id);
  })));
  app.post('/api/contract-payments/:id/invoice', h(req => tx(db, () => {
    need(req.user, 'finance', 'write');
    const p = db.prepare('SELECT * FROM contract_payments WHERE id = ?').get(req.params.id);
    if (!p) throw new HttpError(404, 'Няма такова плащане');
    const c = load(req, p.contract_id);
    if (c.status !== 'signed') throw bad('Фактура се издава по подписан договор');
    if (p.status !== 'planned') throw bad('За това плащане вече има фактура');
    const today = todayIso();
    const vat = r2(p.amount * c.vat_pct / 100);
    const due = isoDate(req.body?.due_date, 'Падеж') || p.due_date || addDays(today, Number(setting(db, 'payment_term_days', 7)));
    const firm = firmById(db, c.firm_id);
    const code = nextCode(db, `FA-${firm.code}`);
    const id = Number(insertRow(db, req.user, 'transactions', {
      code, kind: 'invoice', order_id: c.order_id, employer_id: c.employer_id, category: 'contract', doc_no: String(req.body?.doc_no || code),
      tx_date: isoDate(req.body?.tx_date, 'Дата') || today, due_date: due, amount: p.amount, vat, description: `${c.code} · ${p.label}`, created_by: req.user.id,
      firm_id: c.firm_id
    }, { orderId: c.order_id }).lastInsertRowid);
    db.prepare("UPDATE contract_payments SET status = 'invoiced', invoice_id = ?, due_date = COALESCE(due_date, ?) WHERE id = ?").run(id, due, p.id);
    record(db, req.user, { type: 'invoice.created', order_id: c.order_id, entity_type: 'transaction', entity_id: id, action: 'create', after: { doc_no: req.body?.doc_no || code, amount: p.amount, due_date: due, title: p.label }, module: 'finance' });
    return contractFull(db, c.id);
  })));

  // ---- анекси: a signed contract changes only through the manager
  app.post('/api/contracts/:id/amendments', h(req => tx(db, () => {
    need(req.user, 'contracts', 'write');
    const c = load(req, Number(req.params.id));
    if (c.status !== 'signed') throw bad('Анекс се прави към подписан договор; проектът се редактира направо');
    const b = req.body || {};
    const f = { new_workers: b.new_workers == null || b.new_workers === '' ? null : Math.round(num(b.new_workers, 'Нов брой работници', { min: 1 })),
      new_fee_per_worker: b.new_fee_per_worker == null || b.new_fee_per_worker === '' ? null : num(b.new_fee_per_worker, 'Нова такса'), new_valid_until: isoDate(b.new_valid_until, 'Нов срок') };
    if (f.new_workers == null && f.new_fee_per_worker == null && !f.new_valid_until) throw bad('Анексът трябва да променя брой, такса или срок');
    if (db.prepare("SELECT 1 FROM amendments WHERE contract_id = ? AND status = 'pending'").get(c.id)) throw bad('Има анекс, който още чака решение');
    const code = nextCode(db, 'ANX');
    const title = String(b.title || '').trim() || `Анекс към ${c.code}`;
    const id = Number(insertRow(db, req.user, 'amendments', {
      code, contract_id: c.id, title, reason: b.reason || null, new_workers: f.new_workers, new_fee_per_worker: f.new_fee_per_worker,
      new_valid_until: f.new_valid_until, requested_by: req.user.id
    }, { orderId: c.order_id }).lastInsertRowid);
    const newTotal = r2((f.new_fee_per_worker ?? c.fee_per_worker) * (f.new_workers ?? c.workers));
    insertRow(db, req.user, 'approvals', {
      code: nextCode(db, 'APR'), order_id: c.order_id, kind: 'amendment', entity_type: 'amendment', entity_id: id,
      title: `${code} · ${title}`, amount: r2(newTotal - contractTotal(c)), requested_by: req.user.id
    }, { orderId: c.order_id });
    record(db, req.user, { type: 'amendment.requested', order_id: c.order_id, entity_type: 'amendment', entity_id: id, action: 'request', after: { name: code, title, ...f }, module: 'contracts', approval_status: 'pending' });
    return contractFull(db, c.id);
  })));
}

/** The manager's yes on an анекс: the contract takes the new terms, the difference goes onto the last unpaid payment, a version is kept. */
export function applyAmendment(db, user, amendmentId, approve, note) {
  const a = db.prepare('SELECT * FROM amendments WHERE id = ?').get(amendmentId);
  if (a.status !== 'pending') throw bad('Анексът вече е решен');
  const c = db.prepare('SELECT * FROM contracts WHERE id = ?').get(a.contract_id);
  db.prepare("UPDATE amendments SET status = ?, decided_by = ?, decided_at = datetime('now'), decision_note = ? WHERE id = ?").run(approve ? 'approved' : 'rejected', user.id, note || null, a.id);
  if (approve) {
    const f = { workers: a.new_workers ?? c.workers, fee_per_worker: a.new_fee_per_worker ?? c.fee_per_worker, valid_until: a.new_valid_until ?? c.valid_until };
    db.prepare('UPDATE contracts SET workers = ?, fee_per_worker = ?, valid_until = ?, row_version = row_version + 1 WHERE id = ?').run(f.workers, f.fee_per_worker, f.valid_until, c.id);
    const delta = r2(contractTotal(f) - contractTotal(c));
    if (delta) {
      const last = db.prepare("SELECT * FROM contract_payments WHERE contract_id = ? AND status = 'planned' ORDER BY sort DESC, id DESC LIMIT 1").get(c.id);
      if (last && last.amount + delta > 0.005) db.prepare('UPDATE contract_payments SET amount = ?, pct = NULL WHERE id = ?').run(r2(last.amount + delta), last.id);
      else insertRow(db, user, 'contract_payments', { contract_id: c.id, sort: 99, label: `${delta > 0 ? 'Доплащане' : 'Корекция'} по ${a.code}`, trigger_stage: 'arrival', amount: delta }, { orderId: c.order_id, required: false });
    }
    snapshot(db, user, c.id, `${a.code}: ${a.title}`);
  }
  record(db, user, { type: approve ? 'amendment.approved' : 'amendment.rejected', order_id: c.order_id, entity_type: 'amendment', entity_id: a.id, action: approve ? 'approve' : 'reject', after: { name: a.code, title: a.title, note: note || null }, module: 'contracts' });
}
