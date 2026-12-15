// Daily reminders: overdue invoices, stages past their planned end, orders whose workers are needed soon.
// Each reminder fires once per thing per week (reminders_log), so nobody is flooded.
import { tx } from './db.js';
import { emit, setting } from './core.js';
import { invoices, todayIso, addDays } from './domain.js';

const week = iso => { const d = new Date(iso + 'T00:00:00Z'); const t = new Date(Date.UTC(d.getUTCFullYear(), 0, 1)); return `${d.getUTCFullYear()}-w${Math.ceil(((d - t) / 86400000 + t.getUTCDay() + 1) / 7)}`; };

export function runReminders(db, today = todayIso()) {
  const bucket = week(today);
  const once = (type, id, kind) => db.prepare('INSERT INTO reminders_log(entity_type, entity_id, kind, bucket) VALUES (?,?,?,?) ON CONFLICT DO NOTHING').run(type, id, kind, bucket).changes > 0;
  let n = 0;
  tx(db, () => {
    for (const i of invoices(db, "t.due_date < ?", [today]).filter(i => i.open > 0.005))
      if (once('transaction', i.id, 'overdue')) { emit(db, null, { type: 'reminder.payment_overdue', origin: 'finance', order_id: i.order_id, entity_type: 'transaction', entity_id: i.id,
        next: { doc_no: i.doc_no, amount: i.open, due_date: i.due_date, title: i.employer_name }, dedupe_key: `rem-inv-${i.id}-${bucket}` }); n++; }
    for (const s of db.prepare(`SELECT i.*, st.id AS stage_id FROM schedule_items i JOIN orders o ON o.id = i.order_id JOIN order_stages st ON st.order_id = i.order_id AND st.code = i.stage_code
        WHERE o.status = 'active' AND st.status = 'pending' AND i.end_date < ?`).all(today))
      if (once('stage', s.stage_id, 'late')) { emit(db, null, { type: 'reminder.stage_late', origin: 'calendar', order_id: s.order_id, entity_type: 'stage', entity_id: s.stage_id,
        next: { name: s.name, department: s.department, due_date: s.end_date }, dedupe_key: `rem-stage-${s.stage_id}-${bucket}` }); n++; }
    const warn = Number(setting(db, 'needed_by_warn_days', 14));
    for (const o of db.prepare(`SELECT o.* FROM orders o WHERE o.status = 'active' AND o.needed_by IS NOT NULL AND o.needed_by <= ?
        AND EXISTS (SELECT 1 FROM order_stages s WHERE s.order_id = o.id AND s.code = 'arrival' AND s.status = 'pending')`).all(addDays(today, warn)))
      if (once('order', o.id, 'needed_by')) { emit(db, null, { type: 'reminder.needed_by', origin: 'orders', order_id: o.id, entity_type: 'order', entity_id: o.id,
        next: { title: o.title, due_date: o.needed_by, workers: o.workers_needed }, dedupe_key: `rem-need-${o.id}-${bucket}` }); n++; }
  });
  return n;
}

export function startReminderWorker(db, intervalMs = 3600_000) {
  const run = () => { try { runReminders(db); } catch (e) { console.error('reminders', e); } };
  const t = setInterval(run, intervalMs);
  t.unref?.();
  run();
  return () => clearInterval(t);
}
