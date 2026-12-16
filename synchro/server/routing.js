// Who hears about what. One map: event type -> recipients. Anything not listed goes to the order's timeline only.
const owner = (db, ev) => ev.order_id ? db.prepare('SELECT owner_id FROM orders WHERE id = ?').get(ev.order_id)?.owner_id : null;
const author = (db, table, id) => id ? db.prepare(`SELECT ${table === 'tasks' ? 'created_by' : 'requested_by'} AS u FROM ${table} WHERE id = ?`).get(id)?.u : null;

export const ROUTING = {
  'order.created': (db, ev) => ({ departments: ['management', 'contracts'], users: [owner(db, ev)] }),
  'order.status_changed': (db, ev) => ({ departments: ['management'], users: [owner(db, ev)] }),
  'stage.done': (db, ev) => ({ departments: ev.next?.next_department ? [ev.next.next_department] : [], users: [owner(db, ev)] }),
  'stage.reopened': (db, ev) => ({ departments: ['management'], users: [owner(db, ev)] }),
  'contract.submitted': () => ({ departments: ['management'], users: [], severity: 'warn' }),
  'contract.signed': (db, ev) => ({ departments: ['accounting', 'recruitment'], users: [owner(db, ev)] }),
  'contract.terminated': (db, ev) => ({ departments: ['management', 'accounting'], users: [owner(db, ev)], severity: 'warn' }),
  'amendment.requested': () => ({ departments: ['management'], users: [], severity: 'warn' }),
  'amendment.approved': (db, ev) => ({ departments: ['accounting'], users: [db.prepare('SELECT requested_by FROM amendments WHERE id = ?').get(ev.entity_id)?.requested_by, owner(db, ev)] }),
  'amendment.rejected': (db, ev) => ({ departments: [], users: [db.prepare('SELECT requested_by FROM amendments WHERE id = ?').get(ev.entity_id)?.requested_by] }),
  'payment.due': (db, ev) => ({ departments: ['accounting'], users: [owner(db, ev)] }),
  'receipt.created': (db, ev) => ({ departments: ['management'], users: [owner(db, ev)] }),
  'payment_request.created': (db, ev) => ev.next?.status === 'pending' ? { departments: ['management'], users: [], severity: 'warn' } : { departments: ['accounting'], users: [] },
  'payment_request.approved': (db, ev) => ({ departments: ['accounting'], users: [author(db, 'payment_requests', ev.entity_id)] }),
  'payment_request.rejected': (db, ev) => ({ departments: [], users: [author(db, 'payment_requests', ev.entity_id)] }),
  'payment_request.paid': (db, ev) => ({ departments: [], users: [author(db, 'payment_requests', ev.entity_id)] }),
  'message.posted': (db, ev) => ({ departments: [], users: [...(ev.next?.mentions || []), ev.order_id ? owner(db, ev) : null] }),
  'task.created': (db, ev) => ({ departments: ev.next?.assignee_dept && !ev.next?.assignee_id ? [ev.next.assignee_dept] : [], users: [ev.next?.assignee_id] }),
  'task.done': (db, ev) => ({ departments: [], users: [author(db, 'tasks', ev.entity_id)] }),
  'issue.created': (db, ev) => ({ departments: [ev.next?.department, ...(['left', 'complaint'].includes(ev.next?.kind) ? ['management'] : [])].filter(Boolean), users: [owner(db, ev)], severity: 'warn' }),
  'issue.resolved': (db, ev) => ({ departments: [], users: [db.prepare('SELECT reported_by FROM issues WHERE id = ?').get(ev.entity_id)?.reported_by, owner(db, ev)] }),
  'reminder.payment_overdue': (db, ev) => ({ departments: ['accounting'], users: [owner(db, ev)], severity: 'warn' }),
  'reminder.stage_late': (db, ev) => ({ departments: ev.next?.department ? [ev.next.department] : [], users: [owner(db, ev)], severity: 'warn' }),
  'reminder.needed_by': (db, ev) => ({ departments: ['management'], users: [owner(db, ev)], severity: 'warn' }),
};

export function recipientsOf(db, ev) {
  const f = ROUTING[ev.type];
  if (!f) return { feed: true };
  const r = f(db, ev);
  return { ...r, departments: r.departments || [], users: [...new Set((r.users || []).filter(Boolean))] };
}
