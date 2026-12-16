// Съобщения, задачи, документи, известия, търсене и журнал на събитията.
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import multer from 'multer';
import { tx, nextCode, FILES_DIR } from './db.js';
import { need, needOrder, scopeRows, canSeeOrder, canSeeFirm, needFirm, stampFirm, firmContext, record, audit, maskFor, can, HttpError, bad, DEPARTMENTS, visibleUsers } from './core.js';
import { h, reqStr, isoDate } from './app.js';

const DEPT = new Set(DEPARTMENTS.map(d => d[0]));
export const DOC_CATEGORIES = { contract: 'Договор и анекси', offer: 'Оферта', invoice: 'Фактури и плащания', permit: 'Разрешения и решения',
  visa: 'Визи', tickets: 'Билети и настаняване', correspondence: 'Кореспонденция', other: 'Друго' };
const MESSAGE_PAGE = 300;

export default function mountComms(app, db) {
  // ---- messages: one thread per order and one general channel (order_id = null); @mentions notify people
  const users = user => visibleUsers(db, user).filter(u => u.active).map(u => ({ id: u.id, username: u.username, full_name: u.full_name }));
  const mentionsIn = (body, list) => {
    const ids = new Set();
    for (const m of String(body).matchAll(/@([\p{L}\p{N}_.-]+)/gu)) { const u = list.find(x => x.username.toLowerCase() === m[1].toLowerCase()); if (u) ids.add(u.id); }
    return [...ids];
  };
  const messages = (where, args, before) => db.prepare(`SELECT * FROM (SELECT m.*, u.full_name AS author_name, u.department AS author_department, o.code AS order_code,
      d.title AS document_title, (SELECT id FROM document_versions v WHERE v.document_id = d.id ORDER BY version DESC LIMIT 1) AS document_version_id
    FROM messages m LEFT JOIN users u ON u.id = m.author_id LEFT JOIN orders o ON o.id = m.order_id LEFT JOIN documents d ON d.id = m.document_id
    WHERE ${where} ${before ? 'AND m.id < ?' : ''} ORDER BY m.id DESC LIMIT ${MESSAGE_PAGE}) ORDER BY id`).all(...args, ...(before ? [before] : []))
    .map(m => ({ ...m, mentions: JSON.parse(m.mentions || '[]') }));
  app.get('/api/orders/:id/messages', h(req => { need(req.user, 'messages'); const id = Number(req.params.id); needOrder(db, req.user, id);
    return messages('m.order_id = ?', [id], Number(req.query.before) || null); }));
  app.get('/api/messages', h(req => {
    need(req.user, 'messages');
    if (req.query.channel === 'general') return req.user.role === 'agent' ? [] : scopeRows(db, req.user, messages('m.order_id IS NULL', [], Number(req.query.before) || null));
    // inbox: the latest message of every thread the user can see, newest first, and whether I was mentioned
    const rows = db.prepare(`SELECT m.order_id, MAX(m.id) AS last_id, COUNT(*) AS n FROM messages m GROUP BY m.order_id ORDER BY last_id DESC LIMIT 200`).all();
    return scopeRows(db, req.user, rows).filter(r => r.order_id != null || req.user.role !== 'agent').map(r => {
      const m = db.prepare('SELECT m.*, u.full_name AS author_name FROM messages m LEFT JOIN users u ON u.id = m.author_id WHERE m.id = ?').get(r.last_id);
      if (!canSeeFirm(req.user, m.firm_id)) return null;
      const o = r.order_id ? db.prepare('SELECT code, title FROM orders WHERE id = ?').get(r.order_id) : null;
      const mentioned = !!db.prepare("SELECT 1 FROM messages WHERE (order_id = ? OR (order_id IS NULL AND ? IS NULL)) AND EXISTS (SELECT 1 FROM json_each(mentions) WHERE value = ?) LIMIT 1").get(r.order_id, r.order_id, req.user.id);
      return { order_id: r.order_id, order_code: o?.code || null, title: o?.title || 'Общ канал', count: r.n, last_body: m.body, last_at: m.created_at, last_author: m.author_name, mentioned };
    }).filter(Boolean);
  }));
  app.get('/api/people', h(req => users(req.user)));
  app.post('/api/messages', h(req => tx(db, () => {
    need(req.user, 'messages', 'write');
    const b = req.body || {};
    const orderId = b.order_id ? Number(b.order_id) : null;
    if (orderId) needOrder(db, req.user, orderId);
    else if (req.user.role === 'agent') throw new HttpError(403, 'Партньорите пишат само по своите заявки');
    const body = reqStr(String(b.body || ''), 'Съобщение');
    if (body.length > 5000) throw bad('Съобщението е твърде дълго');
    const mentions = mentionsIn(body, users(req.user)).filter(u => {
      if (!orderId) return true;
      const mu = db.prepare('SELECT * FROM users WHERE id = ?').get(u);
      return mu && canSeeOrder(db, { ...mu, ...firmContext(db, mu) }, orderId);
    });
    if (b.document_id && !db.prepare('SELECT 1 FROM documents WHERE id = ? AND (order_id IS ? OR order_id = ?)').get(b.document_id, orderId, orderId)) throw bad('Документът не е към тази заявка');
    let f = { order_id: orderId, parent_id: b.parent_id || null, body, mentions: JSON.stringify(mentions), document_id: b.document_id || null, author_id: req.user.id };
    f = stampFirm(db, req.user, 'messages', f, { orderId });
    const keys = Object.keys(f);
    const id = Number(db.prepare(`INSERT INTO messages(${keys.join(',')}) VALUES (${keys.map(() => '?').join(',')})`).run(...keys.map(k => f[k])).lastInsertRowid);
    record(db, req.user, { type: 'message.posted', order_id: orderId, entity_type: 'message', entity_id: id, action: 'post', after: { body, mentions }, module: 'messages' });
    return db.prepare('SELECT * FROM messages WHERE id = ?').get(id);
  })));

  // ---- tasks
  const taskRows = (where, args) => db.prepare(`SELECT t.*, o.code AS order_code, a.full_name AS assignee_name, c.full_name AS created_by_name FROM tasks t
    LEFT JOIN orders o ON o.id = t.order_id LEFT JOIN users a ON a.id = t.assignee_id LEFT JOIN users c ON c.id = t.created_by WHERE ${where}
    ORDER BY t.status = 'done', t.due_date IS NULL, t.due_date, t.id DESC LIMIT 500`).all(...args);
  app.get('/api/tasks', h(req => {
    need(req.user, 'tasks');
    const scope = String(req.query.scope || 'mine');
    const rows = scope === 'all' && req.user.role !== 'agent' ? taskRows('1=1', [])
      : taskRows("(t.assignee_id = ? OR (t.assignee_id IS NULL AND t.assignee_dept = ?) OR t.created_by = ?)", [req.user.id, req.user.department, req.user.id]);
    return scopeRows(db, req.user, rows);
  }));
  app.get('/api/orders/:id/tasks', h(req => { need(req.user, 'tasks'); const id = Number(req.params.id); needOrder(db, req.user, id); return taskRows('t.order_id = ?', [id]); }));
  app.post('/api/tasks', h(req => tx(db, () => {
    need(req.user, 'tasks', 'write');
    const b = req.body || {};
    const orderId = b.order_id ? Number(b.order_id) : null;
    if (orderId) needOrder(db, req.user, orderId);
    const title = reqStr(String(b.title || ''), 'Задача');
    const assignee = b.assignee_id ? Number(b.assignee_id) : null;
    if (assignee && !db.prepare('SELECT 1 FROM users WHERE id = ? AND active = 1').get(assignee)) throw bad('Няма такъв потребител');
    const dept = b.assignee_dept || null;
    if (dept && !DEPT.has(dept)) throw bad('Непознат отдел');
    if (!assignee && !dept) throw bad('Изберете на кого е задачата');
    if (b.source_message_id && !db.prepare('SELECT 1 FROM messages WHERE id = ?').get(b.source_message_id)) throw bad('Няма такова съобщение');
    const code = nextCode(db, 'TSK');
    let f = { code, order_id: orderId, title, description: b.description || null, assignee_id: assignee, assignee_dept: dept,
      due_date: isoDate(b.due_date, 'Срок'), priority: b.priority === 'high' ? 'high' : 'normal', source_message_id: b.source_message_id || null, created_by: req.user.id };
    f = stampFirm(db, req.user, 'tasks', f, { orderId });
    const keys = Object.keys(f);
    const id = Number(db.prepare(`INSERT INTO tasks(${keys.join(',')}) VALUES (${keys.map(() => '?').join(',')})`).run(...keys.map(k => f[k])).lastInsertRowid);
    record(db, req.user, { type: 'task.created', order_id: orderId, entity_type: 'task', entity_id: id, action: 'create', after: { title, assignee_id: assignee, assignee_dept: dept, due_date: b.due_date || null }, module: 'tasks' });
    return db.prepare('SELECT * FROM tasks WHERE id = ?').get(id);
  })));
  app.post('/api/tasks/:id/:action(done|reopen)', h(req => tx(db, () => {
    need(req.user, 'tasks', 'write');
    const t = db.prepare('SELECT * FROM tasks WHERE id = ?').get(req.params.id);
    if (!t) throw new HttpError(404, 'Няма такава задача');
    if (t.order_id) needOrder(db, req.user, t.order_id); else needFirm(req.user, t.firm_id);
    const mine = t.assignee_id === req.user.id || t.created_by === req.user.id || (!t.assignee_id && t.assignee_dept === req.user.department) || req.user.department === 'management';
    if (!mine) throw new HttpError(403, 'Задачата не е ваша');
    const done = req.params.action === 'done';
    db.prepare(`UPDATE tasks SET status = ?, done_at = ${done ? "datetime('now')" : 'NULL'} WHERE id = ?`).run(done ? 'done' : 'open', t.id);
    record(db, req.user, { type: done ? 'task.done' : 'task.reopened', order_id: t.order_id, entity_type: 'task', entity_id: t.id, action: req.params.action, after: { title: t.title, note: req.body?.note || null }, module: 'tasks' });
    return { ok: true };
  })));

  // ---- documents: every file keeps its versions; files live in the data folder, never in the database
  fs.mkdirSync(FILES_DIR, { recursive: true });
  const upload = multer({ dest: FILES_DIR, limits: { fileSize: 25 * 1024 * 1024 } });
  const storeVersion = (docId, file, user) => {
    const sha = crypto.createHash('sha256').update(fs.readFileSync(file.path)).digest('hex');
    const v = (db.prepare('SELECT MAX(version) v FROM document_versions WHERE document_id = ?').get(docId).v || 0) + 1;
    const name = Buffer.from(file.originalname, 'latin1').toString('utf8');
    const doc = db.prepare('SELECT * FROM documents WHERE id = ?').get(docId);
    let f = { document_id: docId, version: v, filename: name, stored_name: path.basename(file.path), mime: file.mimetype || null, size: file.size, sha256: sha, uploaded_by: user.id };
    f = stampFirm(db, user, 'document_versions', f, { orderId: doc?.order_id ?? null, required: false });
    const keys = Object.keys(f);
    db.prepare(`INSERT INTO document_versions(${keys.join(',')}) VALUES (${keys.map(() => '?').join(',')})`).run(...keys.map(k => f[k]));
    db.prepare('UPDATE documents SET current_version = ? WHERE id = ?').run(v, docId);
    return v;
  };
  const docs = (where, args) => db.prepare(`SELECT d.*, u.full_name AS created_by_name, o.code AS order_code FROM documents d LEFT JOIN users u ON u.id = d.created_by
    LEFT JOIN orders o ON o.id = d.order_id WHERE ${where} ORDER BY d.id DESC`).all(...args)
    .map(d => ({ ...d, category_label: DOC_CATEGORIES[d.category] || d.category,
      versions: db.prepare('SELECT v.id, v.version, v.filename, v.size, v.created_at, u.full_name AS uploaded_by_name FROM document_versions v LEFT JOIN users u ON u.id = v.uploaded_by WHERE v.document_id = ? ORDER BY v.version').all(d.id) }));
  app.get('/api/document-categories', h(() => DOC_CATEGORIES));
  app.get('/api/orders/:id/documents', h(req => { need(req.user, 'documents'); const id = Number(req.params.id); needOrder(db, req.user, id); return docs('d.order_id = ?', [id]); }));
  const cleanup = req => { if (req.file) fs.rmSync(req.file.path, { force: true }); };
  app.post('/api/orders/:id/documents', upload.single('file'), (req, res, next) => {
    try {
      need(req.user, 'documents', 'write'); const id = Number(req.params.id); needOrder(db, req.user, id);
      if (!req.file) throw bad('Изберете файл');
      const category = DOC_CATEGORIES[req.body?.category] ? req.body.category : 'other';
      const title = String(req.body?.title || '').trim() || Buffer.from(req.file.originalname, 'latin1').toString('utf8');
      const out = tx(db, () => {
        let f = { order_id: id, category, title, created_by: req.user.id };
        f = stampFirm(db, req.user, 'documents', f, { orderId: id });
        const keys = Object.keys(f);
        const did = Number(db.prepare(`INSERT INTO documents(${keys.join(',')}) VALUES (${keys.map(() => '?').join(',')})`).run(...keys.map(k => f[k])).lastInsertRowid);
        storeVersion(did, req.file, req.user);
        record(db, req.user, { type: 'document.uploaded', order_id: id, entity_type: 'document', entity_id: did, action: 'upload', after: { title, version: 1 }, module: 'documents' });
        return docs('d.id = ?', [did])[0];
      });
      res.json(out);
    } catch (e) { cleanup(req); next(e); }
  });
  app.post('/api/documents/:id/versions', upload.single('file'), (req, res, next) => {
    try {
      need(req.user, 'documents', 'write');
      const d = db.prepare('SELECT * FROM documents WHERE id = ?').get(req.params.id);
      if (!d) throw new HttpError(404, 'Няма такъв документ');
      if (d.order_id) needOrder(db, req.user, d.order_id); else needFirm(req.user, d.firm_id);
      if (!req.file) throw bad('Изберете файл');
      const out = tx(db, () => {
        const v = storeVersion(d.id, req.file, req.user);
        record(db, req.user, { type: 'document.uploaded', order_id: d.order_id, entity_type: 'document', entity_id: d.id, action: 'version', after: { title: d.title, version: v }, module: 'documents' });
        return docs('d.id = ?', [d.id])[0];
      });
      res.json(out);
    } catch (e) { cleanup(req); next(e); }
  });
  app.get('/api/documents/:vid/file', h((req, res) => {
    need(req.user, 'documents');
    const v = db.prepare('SELECT v.*, d.order_id FROM document_versions v JOIN documents d ON d.id = v.document_id WHERE v.id = ?').get(req.params.vid);
    if (!v) throw new HttpError(404, 'Няма такъв файл');
    const doc = db.prepare('SELECT * FROM documents WHERE id = ?').get(v.document_id);
    if (v.order_id) needOrder(db, req.user, v.order_id); else needFirm(req.user, doc?.firm_id ?? v.firm_id);
    const file = path.join(FILES_DIR, path.basename(v.stored_name));
    if (!fs.existsSync(file)) throw new HttpError(404, 'Файлът липсва в папката с данни');
    // only harmless types open in the browser; an uploaded HTML/SVG page is downloaded so it cannot run script here
    const mime = String(v.mime || 'application/octet-stream').toLowerCase().split(';')[0].trim();
    const inline = ['application/pdf', 'text/plain', 'image/png', 'image/jpeg', 'image/gif', 'image/webp'].includes(mime);
    res.setHeader('Content-Type', inline ? mime : 'application/octet-stream');
    res.setHeader('Content-Disposition', `${inline ? 'inline' : 'attachment'}; filename*=UTF-8''${encodeURIComponent(v.filename)}`);
    fs.createReadStream(file).pipe(res);
  }));

  // ---- notifications, search, events
  app.get('/api/notifications', h(req => {
    const rows = db.prepare(`SELECT n.*, o.code AS order_code, au.full_name AS author_name, (r.user_id IS NOT NULL) AS is_read
      FROM notifications n LEFT JOIN orders o ON o.id = n.order_id LEFT JOIN users au ON au.id = n.author_id
      LEFT JOIN notification_reads r ON r.notification_id = n.id AND r.user_id = ?
      WHERE (n.user_id = ? OR n.department = ?) AND (n.author_id IS NULL OR n.author_id != ?) ${req.query.unread ? 'AND r.user_id IS NULL' : ''} ORDER BY n.id DESC LIMIT 300`)
      .all(req.user.id, req.user.id, req.user.department, req.user.id);
    return rows.filter(n => canSeeFirm(req.user, n.firm_id) && (n.user_id === req.user.id || n.order_id == null || canSeeOrder(db, req.user, n.order_id))).map(n => ({ ...n, is_read: !!n.is_read }));
  }));
  app.post('/api/notifications/read', h(req => {
    const ins = db.prepare('INSERT INTO notification_reads(notification_id, user_id) VALUES (?,?) ON CONFLICT DO NOTHING');
    for (const id of req.body?.ids || []) {
      const n = db.prepare('SELECT * FROM notifications WHERE id = ?').get(Number(id));
      if (!n) continue;
      if ((n.user_id !== req.user.id && n.department !== req.user.department) || !canSeeFirm(req.user, n.firm_id) || (n.order_id != null && n.user_id !== req.user.id && !canSeeOrder(db, req.user, n.order_id))) continue;
      ins.run(Number(id), req.user.id);
    }
    return { ok: true };
  }));
  app.get('/api/search', h(req => {
    const q = String(req.query.q || '').trim();
    if (q.length < 2) return [];
    const term = q.split(/\s+/).map(w => '"' + w.replace(/"/g, '') + '"*').join(' ');
    const allowed = { order: 'orders', employer: 'employers' };
    return db.prepare(`SELECT kind, ref_id, code, title, snippet(search_index, 4, '', '', '…', 8) AS body FROM search_index WHERE search_index MATCH ? LIMIT 30`).all(term)
      .filter(r => {
        if (!can(req.user, allowed[r.kind] || 'orders')) return false;
        if (r.kind === 'order') return canSeeOrder(db, req.user, Number(r.ref_id));
        if (r.kind === 'employer') return canSeeFirm(req.user, db.prepare('SELECT * FROM employers WHERE id = ?').get(r.ref_id)?.firm_id);
        return true;
      });
  }));
  app.get('/api/events', h(req => { need(req.user, 'events');
    return scopeRows(db, req.user, db.prepare(`SELECT e.*, o.code AS order_code, u.full_name AS user_name,
      (SELECT json_group_array(json_object('handler', handler, 'status', status, 'result', result)) FROM event_effects f WHERE f.event_id = e.id) AS effects
      FROM events e LEFT JOIN orders o ON o.id = e.order_id LEFT JOIN users u ON u.id = e.user_id ORDER BY e.id DESC LIMIT 300`).all()); }));
  app.post('/api/events/:id/retry', h(req => { need(req.user, 'events', 'write');
    const ev = db.prepare('SELECT * FROM events WHERE id = ?').get(req.params.id);
    if (ev) { if (ev.order_id) needOrder(db, req.user, ev.order_id); else needFirm(req.user, ev.firm_id); }
    const r = db.prepare("UPDATE events SET status = 'pending', attempts = 0, next_attempt_at = NULL WHERE id = ? AND status = 'failed'").run(req.params.id);
    if (!r.changes) throw bad('Само неуспешни събития могат да се повторят');
    audit(db, req.user, { entity_type: 'event', entity_id: Number(req.params.id), action: 'retry', module: 'events' });
    return { ok: true }; }));
}
