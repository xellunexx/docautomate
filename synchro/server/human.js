// Events in words, for notices and the order history.
export const LABELS = {
  'employer.created': 'Нов работодател', 'employer.updated': 'Променен работодател',
  'order.created': 'Нова заявка', 'order.updated': 'Променена заявка', 'order.status_changed': 'Сменен статус на заявката',
  'stage.done': 'Завършен етап', 'stage.reopened': 'Върнат етап', 'schedule.generated': 'Изготвен линеен график', 'schedule.changed': 'Променен линеен график',
  'contract.created': 'Нов договор', 'contract.updated': 'Променен договор', 'contract.submitted': 'Договор за одобрение',
  'contract.signed': 'Подписан договор', 'contract.terminated': 'Прекратен договор', 'payment_plan.changed': 'Променен план за плащания',
  'amendment.requested': 'Анекс за одобрение', 'amendment.approved': 'Одобрен анекс', 'amendment.rejected': 'Отказан анекс',
  'payment.due': 'Падеж за фактуриране', 'invoice.created': 'Издадена фактура', 'receipt.created': 'Получено плащане', 'expense.created': 'Записан разход',
  'transaction.voided': 'Анулиран запис', 'payment_request.created': 'Заявка за плащане', 'payment_request.approved': 'Одобрено плащане',
  'payment_request.rejected': 'Отказано плащане', 'payment_request.paid': 'Изплатено', 'message.posted': 'Ново съобщение',
  'task.created': 'Нова задача', 'task.done': 'Изпълнена задача', 'document.uploaded': 'Качен документ',
  'issue.created': 'Нов сигнал', 'issue.updated': 'Сигнал в работа', 'issue.resolved': 'Решен сигнал', 'accommodation.created': 'Ново настаняване', 'accommodation.updated': 'Променено настаняване',
  'reminder.payment_overdue': 'Просрочено плащане', 'reminder.stage_late': 'Закъсняващ етап', 'reminder.needed_by': 'Наближава срокът за работниците',
  'user.created': 'Нов потребител', 'user.updated': 'Променен потребител', 'user.overrides_changed': 'Променен достъп', 'permissions.changed': 'Променени права', 'settings.changed': 'Променени настройки',
};
const FIELDS = [['name', ''], ['title', ''], ['stage', 'етап'], ['status', 'статус'], ['amount', 'сума'], ['doc_no', '№'], ['due_date', 'падеж'],
  ['payee', 'получател'], ['body', ''], ['note', 'бележка'], ['workers', 'работници'], ['fee_per_worker', 'такса/работник']];
const STATUS = { active: 'активна', on_hold: 'спряна', closed: 'приключена', cancelled: 'отказана', draft: 'проект', review: 'за одобрение', signed: 'подписан',
  terminated: 'прекратен', pending: 'чака', approved: 'одобрено', rejected: 'отказано', paid: 'платено', done: 'готово', open: 'отворено' };
const parse = v => { if (v == null) return null; if (typeof v === 'object') return v; try { return JSON.parse(v); } catch { return null; } };

export function humanEvent(db, ev) {
  const next = parse(ev.new_value ?? ev.next) || {};
  const changes = [];
  for (const [k, label] of FIELDS) {
    if (next[k] == null || next[k] === '' || typeof next[k] === 'object') continue;
    let v = k === 'status' ? STATUS[next[k]] || next[k] : String(next[k]);
    if (k === 'body' && v.length > 140) v = v.slice(0, 138) + '…';
    changes.push(label ? `${label}: ${v}` : v);
  }
  return { label: LABELS[ev.type] || ev.type, user_name: ev.user_name || null, changes: changes.slice(0, 4) };
}
