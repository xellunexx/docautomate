import React, { useState } from 'react';
import { api, fmtDateTime, fmtMoney } from '../api';
import { Card, Empty, Field, Loader, Modal, Status, Table, Tabs, navigate, useAction, useCurrency, useLoad } from '../ui';

export function Management() {
  const [tab, setTab] = useState('pending');
  const list = useLoad<any[]>(`/approvals?status=${tab === 'pending' ? 'pending' : 'all'}`, [tab]);
  const contracts = useLoad<any[]>('/contracts');
  const cur = useCurrency();
  const { run, busy } = useAction();
  const [decide, setDecide] = useState<any | null>(null);
  const [note, setNote] = useState('');
  const review = (contracts.data || []).filter(c => c.status === 'review');
  const go = (decision: string) => run(async () => { await api.post(`/approvals/${decide.id}/decide`, { decision, note: note || null }); setDecide(null); setNote(''); list.reload(); }, decision === 'approve' ? 'Одобрено' : 'Отказано');
  return <>
    <div className="page-head"><h1>Управител</h1></div>
    {review.length > 0 && <Card title="Договори за подпис" pad={false}><Table rows={review} onRow={r => navigate(`/orders/${r.order_id}?tab=contract`)} cols={[
      { key: 'code', title: 'Договор' }, { key: 'employer_name', title: 'Работодател' }, { key: 'order_code', title: 'Заявка' }, { key: 'workers', title: 'Работници', num: true },
      { key: 'total', title: 'Стойност', num: true, render: r => fmtMoney(r.total, cur) }]} /></Card>}
    <Tabs tabs={[['pending', 'Чакат решение'], ['all', 'Всички']]} value={tab} onChange={setTab} />
    <Card pad={false} title="Одобрения: анекси и плащания над лимита"><Loader state={list}><Table rows={list.data || []} onRow={r => r.status === 'pending' ? setDecide(r) : r.order_id && navigate(`/orders/${r.order_id}`)} empty={<Empty title="Няма чакащи решения" />} cols={[
      { key: 'created_at', title: 'Кога', render: r => fmtDateTime(r.created_at) }, { key: 'kind', title: 'Вид', render: r => r.kind === 'amendment' ? 'Анекс' : 'Плащане' },
      { key: 'title', title: 'Какво', render: r => <div>{r.title}<div className="small muted">{r.order_code}</div></div> },
      { key: 'amount', title: 'Сума', num: true, render: r => r.amount != null ? fmtMoney(r.amount, cur) : '—' }, { key: 'requested_by_name', title: 'Поискал' },
      { key: 'status', title: 'Решение', render: r => <span><Status value={r.status} /> <span className="small muted">{r.decided_by_name} {r.decision_note}</span></span> }]} /></Loader></Card>
    {decide && <Modal title={decide.title} onClose={() => setDecide(null)} footer={<><button onClick={() => setDecide(null)}>Затвори</button>
      <button disabled={busy} onClick={() => go('reject')}>Откажи</button><button className="primary" disabled={busy} onClick={() => go('approve')}>Одобри</button></>}>
      <dl className="dl"><dt>Вид</dt><dd>{decide.kind === 'amendment' ? 'Анекс към договор' : 'Плащане над лимита'}</dd><dt>Сума</dt><dd>{decide.amount != null ? fmtMoney(decide.amount, cur) : '—'}{decide.kind === 'amendment' ? ' (промяна в стойността)' : ''}</dd>
        <dt>Поискал</dt><dd>{decide.requested_by_name}</dd><dt>Заявка</dt><dd>{decide.order_code || '—'}</dd></dl>
      <Field label="Бележка (задължителна при отказ)" full><textarea rows={3} value={note} onChange={e => setNote(e.target.value)} /></Field>
    </Modal>}
  </>;
}
