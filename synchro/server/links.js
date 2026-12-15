// Where a record is managed: notices and search results open there.
export function recordLink(entityType, id, orderId) {
  const o = orderId ? `/orders/${orderId}` : null;
  switch (entityType) {
    case 'order': return `/orders/${id}`;
    case 'stage': case 'schedule': return o ? `${o}?tab=plan` : null;
    case 'contract': case 'amendment': case 'contract_payment': return o ? `${o}?tab=contract` : '/contracts';
    case 'transaction': return o ? `${o}?tab=finance&focus=${id}` : `/accounting?focus=${id}`;
    case 'payment_request': return `/accounting?tab=requests&focus=${id}`;
    case 'approval': return '/management';
    case 'message': return o ? `${o}?tab=messages` : '/messages';
    case 'task': return o ? `${o}?tab=tasks&focus=${id}` : '/tasks';
    case 'document': return o ? `${o}?tab=documents` : null;
    case 'issue': return o ? `${o}?tab=issues&focus=${id}` : '/issues';
    case 'accommodation': return o ? `${o}?tab=housing&focus=${id}` : `/housing?focus=${id}`;
    case 'employer': return `/employers?focus=${id}`;
    default: return o;
  }
}
