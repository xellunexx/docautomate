// Read-only view into Docautomate's own database: the workers (кандидати) of an employer, matched by ЕИК.
// The ERP never writes there; Docautomate stays the one place where a worker's documents are made.
import fs from 'node:fs';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';

export const DOCAUTOMATE_DB = () => process.env.DOCAUTOMATE_DB || path.resolve(import.meta.dirname, '..', '..', 'data', 'docautomate.db');
// the order of Docautomate's own statuses (schedule.STATUSES)
export const WORKER_STATUSES = ['Нов', 'Изпратен легализация', 'Готови документи', 'Подаден Миграция', 'Подаден АЗ', 'Получено разрешение',
  'Интервю за виза', 'Преминал интервю', 'Получена виза', 'Пристигане България', 'Работещ'];
export const OUT_STATUSES = ['Отказ', 'Уволнен', 'Избягал'];

function open() {
  const file = DOCAUTOMATE_DB();
  if (!fs.existsSync(file)) return null;
  return new DatabaseSync(file, { readOnly: true });
}
const cols = (db, t) => new Set(db.prepare(`PRAGMA table_info(${t})`).all().map(c => c.name));

/** Workers of the employer with this ЕИК (optionally only those for this position). `available: false` when Docautomate has no database here. */
export function workersFor(eik, position = null) {
  if (!eik) return { available: true, matched: false, workers: [], counts: {} };
  let db;
  try { db = open(); } catch (e) { return { available: false, error: e.message, workers: [], counts: {} }; }
  if (!db) return { available: false, workers: [], counts: {} };
  try {
    const emp = db.prepare('SELECT id, name FROM employer WHERE eik = ?').get(String(eik));
    if (!emp) return { available: true, matched: false, workers: [], counts: {} };
    const c = cols(db, 'candidate');
    const want = ['id', 'ref_no', 'name_lat', 'name_cyr', 'status', 'visa_type', 'status_changed_at', 'filed_date', 'permit_date', 'visa_date', 'arrival_date', 'residence_until', 'position_id'].filter(k => c.has(k));
    let rows = db.prepare(`SELECT ${want.map(k => 'c.' + k).join(', ')}, p.title AS position FROM candidate c LEFT JOIN position p ON p.id = c.position_id WHERE c.employer_id = ? ORDER BY c.id`).all(emp.id);
    if (position) { const q = position.trim().toLowerCase(); const same = rows.filter(r => (r.position || '').toLowerCase() === q); if (same.length) rows = same; }
    const counts = {};
    for (const r of rows) counts[r.status || 'Нов'] = (counts[r.status || 'Нов'] || 0) + 1;
    const reached = s => rows.filter(r => WORKER_STATUSES.indexOf(r.status) >= WORKER_STATUSES.indexOf(s)).length;
    return { available: true, matched: true, employer: emp.name, workers: rows, counts,
      progress: { total: rows.filter(r => !OUT_STATUSES.includes(r.status)).length, permits: reached('Получено разрешение'), visas: reached('Получена виза'), arrived: reached('Пристигане България'), working: reached('Работещ') } };
  } catch (e) {
    return { available: false, error: e.message, workers: [], counts: {} };
  } finally { db.close(); }
}

/** Docautomate's employers (name, ЕИК, address, representative, contacts) — to bring them into the ERP once instead of retyping. */
export function docautomateEmployers() {
  let db;
  try { db = open(); } catch { return null; }
  if (!db) return null;
  try { return db.prepare("SELECT name, eik, address, rep_name, phone, email FROM employer ORDER BY name").all(); }
  catch { return null; } finally { db.close(); }
}
