// Счетоводство: one ledger (фактури, постъпления, разходи), money requests with the manager's approval, summaries.
import { tx, nextCode } from './db.js';
import { need, needOrder, needAdmin, needRowAccess, scopeRows, record, can, HttpError, bad, setting } from './core.js';
import { allFirms, visibleFirmIds, readFirmIds, resolveWriteFirmId, firmById, firmIn, firmLabelMap } from './firms.js';
import { firmScope } from './domain.js';
import { h, reqStr, num, isoDate } from './app.js';
import { invoices, moneySummary, settleInvoice, todayIso, addDays } from './domain.js';
import { applyAmendment } from './routes_contracts.js';

export const EXPENSE_CATEGORIES = { state_fee: 'Държавни такси', translation: 'Преводи и легализация', tickets: 'Самолетни билети', insurance: 'Застраховки',
  accommodation: 'Настаняване', medical: 'Медицински прегледи', commission: 'Комисионна на партньор', transport: 'Транспорт', office: 'Офис и администрация',
  salaries: 'Заплати и осигуровки', other: 'Друго' };
const r2 = x => Math.round(x * 100) / 100;

export default function mountFinance(app, db) {
  app.get('/api/finance/categories', h(() => EXPENSE_CATEGORIES));

  // a3: the firms registry — every signed-in user sees the firms their request may see; only the admin adds firms
  app.get('/api/firms', h(req => {
    const vis = visibleFirmIds(req, db);
    return allFirms(db).filter(f => vis.includes(f.id)).map(f => ({ ...f, active: req.activeFirmId === f.id }));
  }));
  app.post('/api/firms', h(req => tx(db, () => {
    needAdmin(req.user);
    const code = String(req.body?.code || '').trim().toUpperCase(), name = String(req.body?.name || '').trim();
    if (!/^[A-Z0-9]{2,8}$/.test(code)) throw bad('Кодът на фирмата е 2-8 латински букви или цифри');
    if (!name) throw bad('Въведете име на фирмата');
    if (db.prepare('SELECT 1 FROM firms WHERE code = ?').get(code)) throw bad('Фирма с този код вече съществува');
    const id = Number(db.prepare('INSERT INTO firms(code, name) VALUES (?,?)').run(code, name).lastInsertRowid);
    record(db, req.user, { type: 'firm.created', entity_type: 'firm', entity_id: id, action: 'create', after: { code, name }, module: 'finance' });
    return db.prepare('SELECT * FROM firms WHERE id = ?').get(id);
  })));

  app.get('/api/finance/summary', h(req => {
    need(req.user, 'finance');
    const firmIds = readFirmIds(req, db);
    const labels = firmLabelMap(db);
    const tag = r => ({ ...r, firm_code: labels[r.firm_id]?.code || null, firm_name: labels[r.firm_id]?.name || null });
    const fsT = firmScope('firm_id', firmIds), fsC = firmScope('c.firm_id', firmIds), fsO = firmScope('o.firm_id', firmIds);
    const byEmployer = db.prepare('SELECT id, code, name FROM employers ORDER BY name').all().map(e => ({ ...e, ...moneySummary(db, { employerId: e.id, firmIds }) }))
      .filter(e => e.contracted || e.invoiced || e.expenses);
    const byOrder = db.prepare(`SELECT o.id, o.code, o.title, e.name AS employer_name, o.status, o.firm_id FROM orders o JOIN employers e ON e.id = o.employer_id WHERE 1=1${fsO.sql} ORDER BY o.id DESC`).all(...fsO.args)
      .map(o => tag({ ...o, ...moneySummary(db, { orderId: o.id }) })).filter(o => o.contracted || o.invoiced || o.expenses);
    const byCategory = db.prepare(`SELECT category, ROUND(SUM(amount + vat), 2) AS amount, COUNT(*) AS n FROM transactions WHERE kind = 'expense' AND status != 'void'${fsT.sql} GROUP BY category ORDER BY 2 DESC`).all(...fsT.args)
      .map(r => ({ ...r, label: EXPENSE_CATEGORIES[r.category] || r.category }));
    const due = db.prepare(`SELECT p.*, c.code AS contract_code, c.order_id, c.firm_id, o.code AS order_code, e.name AS employer_name FROM contract_payments p
      JOIN contracts c ON c.id = p.contract_id JOIN orders o ON o.id = c.order_id JOIN employers e ON e.id = c.employer_id
      WHERE p.status = 'planned' AND p.due_date IS NOT NULL AND c.status = 'signed'${fsC.sql} ORDER BY p.due_date`).all(...fsC.args).map(tag);
    // a3: byFirm rows carry the same firm_code/firm_name labeling contract as every transaction row in a combined view
    const byFirm = allFirms(db).filter(f => firmIds.includes(f.id)).map(f => ({ ...f, firm_code: f.code, firm_name: f.name, ...moneySummary(db, { firmIds: [f.id] }) }));
    return { total: moneySummary(db, { firmIds }), byFirm, byEmployer, byOrder, byCategory, to_invoice: due };
  }));
  app.get('/api/transactions', h(req => {
    need(req.user, 'finance');
    const firmIds = readFirmIds(req, db);
    const kind = String(req.query.kind || 'invoice');
    if (kind === 'invoice') return invoices(db, '1=1', [], firmIds);
    if (!['receipt', 'expense'].includes(kind)) throw bad('Непознат вид');
    const fsT = firmScope('t.firm_id', firmIds);
    return db.prepare(`SELECT t.*, o.code AS order_code, e.name AS employer_name, i.doc_no AS invoice_no, u.full_name AS created_by_name, ff.code AS firm_code, ff.name AS firm_name FROM transactions t
      LEFT JOIN orders o ON o.id = t.order_id LEFT JOIN employers e ON e.id = t.employer_id LEFT JOIN transactions i ON i.id = t.invoice_id
      LEFT JOIN users u ON u.id = t.created_by LEFT JOIN firms ff ON ff.id = t.firm_id WHERE t.kind = ?${fsT.sql} ORDER BY t.tx_date DESC, t.id DESC LIMIT 1000`).all(kind, ...fsT.args)
      .map(t => ({ ...t, category_label: EXPENSE_CATEGORIES[t.category] || null }));
  }));
  app.get('/api/orders/:id/finance', h(req => {
    need(req.user, 'finance'); const id = Number(req.params.id); needOrder(db, req.user, id);
    const of = db.prepare('SELECT firm_id FROM orders WHERE id = ?').get(id);
    if (of && !visibleFirmIds(req, db).includes(of.firm_id)) throw new HttpError(404, 'Няма такава заявка');
    return { summary: moneySummary(db, { orderId: id }), invoices: invoices(db, 't.order_id = ?', [id]),
      receipts: db.prepare("SELECT t.*, i.doc_no AS invoice_no FROM transactions t LEFT JOIN transactions i ON i.id = t.invoice_id WHERE t.kind = 'receipt' AND t.order_id = ? ORDER BY t.tx_date DESC").all(id),
      expenses: db.prepare("SELECT * FROM transactions WHERE kind = 'expense' AND order_id = ? ORDER BY tx_date DESC").all(id).map(t => ({ ...t, category_label: EXPENSE_CATEGORIES[t.category] || t.category })),
      requests: db.prepare('SELECT r.*, u.full_name AS requested_by_name FROM payment_requests r LEFT JOIN users u ON u.id = r.requested_by WHERE r.order_id = ? ORDER BY r.id DESC').all(id) };
  }));
  app.post('/api/transactions', h(req => tx(db, () => {
    need(req.user, 'finance', 'write');
    const b = req.body || {}, kind = String(b.kind || '');
    const today = todayIso();
    const orderId = b.order_id ? Number(b.order_id) : null;
    if (orderId) needOrder(db, req.user, orderId);
    const order = orderId ? db.prepare('SELECT * FROM orders WHERE id = ?').get(orderId) : null;
    const f = { kind, order_id: orderId, employer_id: b.employer_id ? Number(b.employer_id) : order?.employer_id ?? null, tx_date: isoDate(b.tx_date, 'Дата') || today,
      amount: num(b.amount, 'Сума', { min: 0.01 }), vat: b.vat == null || b.vat === '' ? 0 : num(b.vat, 'ДДС'), doc_no: b.doc_no ? String(b.doc_no) : null,
      description: b.description || null, counterparty: b.counterparty || null, worker_ref: b.worker_ref || null, due_date: null, category: null, invoice_id: null,
      method: b.method === 'cash' ? 'cash' : 'bank' };
    if (kind === 'invoice') {
      if (!f.employer_id) throw bad('Изберете работодател или заявка');
      if (b.vat == null || b.vat === '') f.vat = r2(f.amount * Number(setting(db, 'vat_pct', 20)) / 100);
      f.due_date = isoDate(b.due_date, 'Падеж') || addDays(f.tx_date, Number(setting(db, 'payment_term_days', 7)));
      f.category = 'manual';
    } else if (kind === 'receipt') {
      const [inv] = invoices(db, 't.id = ?', [Number(b.invoice_id)], visibleFirmIds(req, db));
      if (!inv) throw bad('Изберете фактура');
      if (f.amount > inv.open + 0.005) throw bad(`Остават ${inv.open} по тази фактура`);
      Object.assign(f, { invoice_id: inv.id, order_id: inv.order_id, employer_id: inv.employer_id, vat: 0 });
    } else if (kind === 'expense') {
      if (!EXPENSE_CATEGORIES[b.category]) throw bad('Изберете вид разход');
      f.category = b.category;
      reqStr(String(f.counterparty || ''), 'Получател');
    } else throw bad('Непознат вид запис');
    // a3: the firm is inherited from the order or the invoice paid; only a firm-free manual entry asks the context
    f.firm_id = kind === 'receipt' ? invoices(db, 't.id = ?', [f.invoice_id])[0].firm_id
      : order ? order.firm_id : resolveWriteFirmId(req, db, b.firm_id);
    const firm = firmById(db, f.firm_id);
    f.code = kind === 'invoice' ? nextCode(db, `FA-${firm.code}`) : nextCode(db, kind === 'receipt' ? 'PR' : 'RZ');
    if (kind === 'invoice' && !f.doc_no) f.doc_no = f.code;
    f.created_by = req.user.id;
    const keys = Object.keys(f);
    const id = Number(db.prepare(`INSERT INTO transactions(${keys.join(',')}) VALUES (${keys.map(() => '?').join(',')})`).run(...keys.map(k => f[k])).lastInsertRowid);
    record(db, req.user, { type: `${kind}.created`, order_id: f.order_id, entity_type: 'transaction', entity_id: id, action: 'create',
      after: { doc_no: f.doc_no, amount: f.amount, title: f.description || EXPENSE_CATEGORIES[f.category] || null }, module: 'finance' });
    if (kind === 'receipt') settleInvoice(db, req.user, f.invoice_id);
    return db.prepare('SELECT * FROM transactions WHERE id = ?').get(id);
  })));
  app.post('/api/transactions/:id/void', h(req => tx(db, () => {
    need(req.user, 'finance', 'write');
    const t = db.prepare('SELECT * FROM transactions WHERE id = ?').get(req.params.id);
    if (!t) throw new HttpError(404, 'Няма такъв запис');
    needRowAccess(db, req.user, t);
    if (t.status === 'void') throw bad('Записът вече е анулиран');
    const reason = reqStr(String(req.body?.reason || ''), 'Причина');
    if (t.kind === 'invoice') {
      if (db.prepare("SELECT 1 FROM transactions WHERE invoice_id = ? AND kind = 'receipt' AND status = 'active'").get(t.id)) throw bad('Първо анулирайте плащанията по фактурата');
      db.prepare("UPDATE contract_payments SET status = 'planned', invoice_id = NULL WHERE invoice_id = ?").run(t.id);
    }
    db.prepare("UPDATE transactions SET status = 'void', description = COALESCE(description, '') || ? WHERE id = ?").run(` [анулирано: ${reason}]`, t.id);
    if (t.kind === 'receipt' && t.invoice_id) {
      db.prepare("UPDATE transactions SET status = 'active' WHERE id = ? AND status = 'paid'").run(t.invoice_id);
      db.prepare("UPDATE contract_payments SET status = 'invoiced' WHERE invoice_id = ? AND status = 'paid'").run(t.invoice_id);
    }
    record(db, req.user, { type: 'transaction.voided', order_id: t.order_id, entity_type: 'transaction', entity_id: t.id, action: 'void', before: t, after: { doc_no: t.doc_no, note: reason }, module: 'finance' });
    return { ok: true };
  })));

  // ---- money requests: anyone working an order asks; above the limit the manager decides; accounting pays
  app.get('/api/payment-requests', h(req => {
    if (!can(req.user, 'finance') && !can(req.user, 'approvals')) need(req.user, 'orders');
    const all = can(req.user, 'finance') || can(req.user, 'approvals');
    const fsR = firmIn(req, db, 'r.firm_id');
    return scopeRows(db, req.user, db.prepare(`SELECT r.*, o.code AS order_code, u.full_name AS requested_by_name, ff.code AS firm_code, ff.name AS firm_name FROM payment_requests r LEFT JOIN orders o ON o.id = r.order_id
      LEFT JOIN users u ON u.id = r.requested_by LEFT JOIN firms ff ON ff.id = r.firm_id WHERE 1=1${fsR.sql}${all ? '' : ' AND r.requested_by = ?'} ORDER BY r.id DESC LIMIT 500`).all(...fsR.args, ...(all ? [] : [req.user.id])))
      .map(r => ({ ...r, category_label: EXPENSE_CATEGORIES[r.category] || r.category }));
  }));
  app.post('/api/payment-requests', h(req => tx(db, () => {
    if (!can(req.user, 'finance', 'write')) need(req.user, 'orders', 'write');
    const b = req.body || {};
    const orderId = b.order_id ? Number(b.order_id) : null;
    if (orderId) needOrder(db, req.user, orderId);
    if (!EXPENSE_CATEGORIES[b.category]) throw bad('Изберете вид разход');
    const amount = num(b.amount, 'Сума', { min: 0.01 });
    const limit = Number(setting(db, 'payment_approval_limit', 500));
    const status = amount > limit ? 'pending' : 'approved';
    const code = nextCode(db, 'ZP');
    const reqOrder = orderId ? db.prepare('SELECT firm_id FROM orders WHERE id = ?').get(orderId) : null;
    const firmId = reqOrder ? reqOrder.firm_id : resolveWriteFirmId(req, db, b.firm_id);
    const id = Number(db.prepare('INSERT INTO payment_requests(code, order_id, category, amount, payee, reason, due_date, status, requested_by, firm_id) VALUES (?,?,?,?,?,?,?,?,?,?)')
      .run(code, orderId, b.category, amount, reqStr(String(b.payee || ''), 'Получател'), b.reason || null, isoDate(b.due_date, 'Срок'), status, req.user.id, firmId).lastInsertRowid);
    if (status === 'pending') db.prepare("INSERT INTO approvals(code, order_id, kind, entity_type, entity_id, title, amount, requested_by, firm_id) VALUES (?,?, 'payment', 'payment_request', ?, ?, ?, ?, ?)")
      .run(nextCode(db, 'APR'), orderId, id, `${code} · ${EXPENSE_CATEGORIES[b.category]} · ${b.payee}`, amount, req.user.id, firmId);
    record(db, req.user, { type: 'payment_request.created', order_id: orderId, entity_type: 'payment_request', entity_id: id, action: 'create',
      after: { name: code, amount, payee: b.payee, status }, module: 'finance', approval_status: status === 'pending' ? 'pending' : null });
    return db.prepare('SELECT * FROM payment_requests WHERE id = ?').get(id);
  })));
  app.post('/api/payment-requests/:id/pay', h(req => tx(db, () => {
    need(req.user, 'finance', 'write');
    const r = db.prepare('SELECT * FROM payment_requests WHERE id = ?').get(req.params.id);
    if (!r) throw new HttpError(404, 'Няма такава заявка');
    needRowAccess(db, req.user, r);
    if (r.status !== 'approved') throw bad(r.status === 'pending' ? 'Заявката чака одобрение от управител' : 'Заявката не е за плащане');
    const order = r.order_id ? db.prepare('SELECT employer_id FROM orders WHERE id = ?').get(r.order_id) : null;
    const code = nextCode(db, 'RZ');
    const tid = Number(db.prepare(`INSERT INTO transactions(code, kind, order_id, employer_id, category, doc_no, tx_date, amount, counterparty, description, created_by, firm_id)
      VALUES (?, 'expense', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`).run(code, r.order_id, order?.employer_id ?? null, r.category, req.body?.doc_no || null, isoDate(req.body?.tx_date, 'Дата') || todayIso(), r.amount, r.payee, `${r.code}${r.reason ? ' · ' + r.reason : ''}`, req.user.id, r.firm_id).lastInsertRowid);
    if (req.body?.method === 'cash') db.prepare("UPDATE transactions SET method = 'cash' WHERE id = ?").run(tid);
    db.prepare("UPDATE payment_requests SET status = 'paid', transaction_id = ? WHERE id = ?").run(tid, r.id);
    record(db, req.user, { type: 'payment_request.paid', order_id: r.order_id, entity_type: 'payment_request', entity_id: r.id, action: 'pay', after: { name: r.code, amount: r.amount, payee: r.payee, status: 'paid' }, module: 'finance' });
    return { ok: true, transaction_id: tid };
  })));

  // ---- approvals (Управител)
  app.get('/api/approvals', h(req => {
    need(req.user, 'approvals');
    const status = String(req.query.status || 'pending');
    const fsA = firmIn(req, db, 'a.firm_id');
    return db.prepare(`SELECT a.*, o.code AS order_code, u.full_name AS requested_by_name, d.full_name AS decided_by_name, ff.code AS firm_code FROM approvals a
      LEFT JOIN orders o ON o.id = a.order_id LEFT JOIN users u ON u.id = a.requested_by LEFT JOIN users d ON d.id = a.decided_by LEFT JOIN firms ff ON ff.id = a.firm_id
      WHERE ${status === 'all' ? '1=1' : 'a.status = ?'}${fsA.sql} ORDER BY a.id DESC LIMIT 300`).all(...(status === 'all' ? [] : [status]), ...fsA.args);
  }));
  app.post('/api/approvals/:id/decide', h(req => tx(db, () => {
    need(req.user, 'approvals', 'approve');
    const a = db.prepare('SELECT * FROM approvals WHERE id = ?').get(req.params.id);
    if (!a) throw new HttpError(404, 'Няма такова одобрение');
    needRowAccess(db, req.user, a);
    if (a.status !== 'pending') throw bad('Вече е решено');
    const approve = req.body?.decision === 'approve';
    if (!approve && req.body?.decision !== 'reject') throw bad('Изберете одобри или откажи');
    const note = req.body?.note || null;
    if (!approve && !note) throw bad('При отказ напишете причина');
    db.prepare("UPDATE approvals SET status = ?, decided_by = ?, decided_at = datetime('now'), decision_note = ? WHERE id = ?").run(approve ? 'approved' : 'rejected', req.user.id, note, a.id);
    if (a.entity_type === 'amendment') applyAmendment(db, req.user, a.entity_id, approve, note);
    else if (a.entity_type === 'payment_request') {
      db.prepare("UPDATE payment_requests SET status = ? WHERE id = ? AND status = 'pending'").run(approve ? 'approved' : 'rejected', a.entity_id);
      const r = db.prepare('SELECT * FROM payment_requests WHERE id = ?').get(a.entity_id);
      record(db, req.user, { type: approve ? 'payment_request.approved' : 'payment_request.rejected', order_id: r.order_id, entity_type: 'payment_request', entity_id: r.id,
        action: approve ? 'approve' : 'reject', after: { name: r.code, amount: r.amount, payee: r.payee, note }, module: 'approvals' });
    }
    db.prepare("UPDATE events SET approval_status = ? WHERE entity_type = ? AND entity_id = ? AND approval_status = 'pending'").run(approve ? 'approved' : 'rejected', a.entity_type, a.entity_id);
    return { ok: true };
  })));
}

// ---- export for Excel: CSV with BOM and ';' (Bulgarian Excel opens it directly with Cyrillic intact)
const csvCell = v => { if (v == null) return ''; const s = typeof v === 'number' ? String(v).replace('.', ',') : String(v); return /[;"\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
export const toCsv = (cols, rows) => '﻿' + [cols.map(c => csvCell(c[1])).join(';'), ...rows.map(r => cols.map(c => csvCell(r[c[0]])).join(';'))].join('\r\n') + '\r\n';
export function mountExport(app, db) {
  const send = (res, name, cols, rows) => { res.setHeader('Content-Type', 'text/csv; charset=utf-8'); res.setHeader('Content-Disposition', `attachment; filename="${name}-${todayIso()}.csv"`); res.send(toCsv(cols, rows)); };
  const METHOD = { bank: 'банка', cash: 'каса' };
  app.get('/api/export/:what.csv', h((req, res) => {
    const what = req.params.what;
    if (what === 'orders') {
      need(req.user, 'orders');
      const rows = scopeRows(db, req.user, db.prepare(`SELECT o.*, e.name AS employer_name, e.eik, u.full_name AS owner_name,
        (SELECT name FROM order_stages s WHERE s.order_id = o.id AND s.code = o.current_stage) AS stage FROM orders o JOIN employers e ON e.id = o.employer_id LEFT JOIN users u ON u.id = o.owner_id ORDER BY o.id`).all(), r => r.id);
      return send(res, 'zayavki', [['code', 'Заявка'], ['title', 'Заглавие'], ['employer_name', 'Работодател'], ['eik', 'ЕИК'], ['position', 'Длъжност'], ['workers_needed', 'Работници'], ['visa_type', 'Вид'],
        ['source_country', 'Държава'], ['received_on', 'Получена'], ['needed_by', 'Нужни до'], ['stage', 'Етап'], ['status', 'Статус'], ['owner_name', 'Отговорник']], rows);
    }
    need(req.user, 'finance');
    const firmIds = readFirmIds(req, db);
    if (what === 'invoices') return send(res, 'fakturi', [['firm_code', 'Фирма'], ['doc_no', '№'], ['tx_date', 'Дата'], ['employer_name', 'Работодател'], ['order_code', 'Заявка'], ['description', 'Основание'],
      ['amount', 'Без ДДС'], ['vat', 'ДДС'], ['gross', 'Общо'], ['paid', 'Платено'], ['open', 'Дължи'], ['due_date', 'Падеж']], invoices(db, '1=1', [], firmIds));
    if (what === 'receipts' || what === 'expenses') {
      const fsT = firmScope('t.firm_id', firmIds);
      const rows = db.prepare(`SELECT t.*, o.code AS order_code, e.name AS employer_name, i.doc_no AS invoice_no, ff.code AS firm_code FROM transactions t LEFT JOIN orders o ON o.id = t.order_id
        LEFT JOIN employers e ON e.id = t.employer_id LEFT JOIN transactions i ON i.id = t.invoice_id LEFT JOIN firms ff ON ff.id = t.firm_id WHERE t.kind = ? AND t.status != 'void'${fsT.sql} ORDER BY t.tx_date, t.id`).all(what === 'receipts' ? 'receipt' : 'expense', ...fsT.args)
        .map(t => ({ ...t, total: Math.round((t.amount + t.vat) * 100) / 100, category_label: EXPENSE_CATEGORIES[t.category] || '', method_label: METHOD[t.method] || t.method }));
      return what === 'receipts'
        ? send(res, 'postapleniya', [['firm_code', 'Фирма'], ['code', 'Код'], ['tx_date', 'Дата'], ['employer_name', 'Работодател'], ['invoice_no', 'По фактура'], ['order_code', 'Заявка'], ['total', 'Сума'], ['method_label', 'Начин'], ['doc_no', 'Документ']], rows)
        : send(res, 'razhodi', [['firm_code', 'Фирма'], ['code', 'Код'], ['tx_date', 'Дата'], ['category_label', 'Вид'], ['counterparty', 'Получател'], ['order_code', 'Заявка'], ['description', 'Описание'], ['total', 'Сума'], ['method_label', 'Начин'], ['doc_no', 'Документ']], rows);
    }
    if (what === 'employers') {
      const rows = scopeRows(db, req.user, db.prepare('SELECT * FROM employers ORDER BY name').all(), () => null)
        .map(e => ({ id: e.id, name: e.name, eik: e.eik, ...moneySummary(db, { employerId: e.id, firmIds, user: req.user }) }));
      return send(res, 'po-rabotodateli', [['name', 'Работодател'], ['eik', 'ЕИК'], ['contracted', 'Договорено'], ['invoiced', 'Фактурирано'], ['received', 'Получено'], ['receivable', 'Дължи'], ['overdue_amount', 'Просрочено'], ['expenses', 'Разходи'], ['margin', 'Марж']], rows);
    }
    throw new HttpError(404, 'Няма такава справка');
  }));
}
