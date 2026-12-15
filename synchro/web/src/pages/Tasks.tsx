import React, { useState } from 'react';
import { api, fmtDate } from '../api';
import { Card, DateInput, DeptBadge, Empty, Field, Loader, Modal, Status, Table, Tabs, navigate, useAction, useAuth, useCan, useFocus, useLoad, useUser } from '../ui';

export function TaskForm({ initial, onClose, onSaved }: { initial?: any; onClose: () => void; onSaved: () => void }) {
  const { state } = useAuth();
  const people = useLoad<any[]>('/people');
  const [v, setV] = useState<any>({ title: '', description: '', assignee_id: '', assignee_dept: '', due_date: '', priority: 'normal', ...(initial || {}) });
  const { run, busy } = useAction();
  return <Modal title="Нова задача" onClose={onClose} footer={<><button onClick={onClose}>Отказ</button>
    <button className="primary" disabled={busy} onClick={() => run(async () => { await api.post('/tasks', { ...v, assignee_id: v.assignee_id ? Number(v.assignee_id) : null }); onSaved(); onClose(); }, 'Задачата е създадена')}>Създай</button></>}>
    <div className="form c2">
      <Field label="Задача" full><input value={v.title} onChange={e => setV({ ...v, title: e.target.value })} autoFocus /></Field>
      <Field label="На човек"><select value={v.assignee_id} onChange={e => setV({ ...v, assignee_id: e.target.value })}><option value="">—</option>{(people.data || []).map(p => <option key={p.id} value={p.id}>{p.full_name}</option>)}</select></Field>
      <Field label="или на отдел"><select value={v.assignee_dept} onChange={e => setV({ ...v, assignee_dept: e.target.value })}><option value="">—</option>{state.departments.map(d => <option key={d.code} value={d.code}>{d.name}</option>)}</select></Field>
      <Field label="Срок"><DateInput value={v.due_date} onChange={e => setV({ ...v, due_date: e.target.value })} /></Field>
      <Field label="Важност"><select value={v.priority} onChange={e => setV({ ...v, priority: e.target.value })}><option value="normal">Нормална</option><option value="high">Спешна</option></select></Field>
      <Field label="Описание" full><textarea rows={3} value={v.description} onChange={e => setV({ ...v, description: e.target.value })} /></Field>
    </div></Modal>;
}

export function TaskList({ url, orderId, title = 'Задачи' }: { url: string; orderId?: number; title?: string }) {
  const list = useLoad<any[]>(url, [url]);
  const can = useCan(), user = useUser(), focus = useFocus();
  const { run, busy } = useAction();
  const [add, setAdd] = useState(false);
  const today = new Date().toISOString().slice(0, 10);
  const mine = (t: any) => t.assignee_id === user.id || t.created_by === user.id || (!t.assignee_id && t.assignee_dept === user.department) || user.department === 'management';
  return <Card title={title} pad={false} actions={can('tasks', 'write') && <button className="primary sm" onClick={() => setAdd(true)}>Нова задача</button>}>
    <Loader state={list}><Table rows={list.data || []} focus={focus} onRow={orderId ? undefined : r => r.order_id && navigate(`/orders/${r.order_id}?tab=tasks&focus=${r.id}`)} empty={<Empty title="Няма задачи" />} cols={[
      { key: 'title', title: 'Задача', render: r => <div style={{ textDecoration: r.status === 'done' ? 'line-through' : undefined }}>{r.title}{r.priority === 'high' && <span className="badge bad" style={{ marginLeft: 6 }}>спешно</span>}<div className="small muted">{r.description}</div></div> },
      ...(orderId ? [] : [{ key: 'order_code', title: 'Заявка', render: (r: any) => r.order_code || '—' }]),
      { key: 'who', title: 'На кого', render: r => r.assignee_name || <DeptBadge code={r.assignee_dept} /> }, { key: 'created_by_name', title: 'От' },
      { key: 'due_date', title: 'Срок', render: r => <span className={r.status === 'open' && r.due_date && r.due_date < today ? 'badge bad' : ''}>{fmtDate(r.due_date)}</span> },
      { key: 'status', title: 'Статус', render: r => <Status value={r.status} /> },
      { key: 'act', title: '', render: r => can('tasks', 'write') && mine(r) ? <button className="sm" disabled={busy} onClick={e => { e.stopPropagation(); run(async () => { await api.post(`/tasks/${r.id}/${r.status === 'open' ? 'done' : 'reopen'}`); list.reload(); }); }}>{r.status === 'open' ? 'Готово' : 'Отвори'}</button> : null }]} /></Loader>
    {add && <TaskForm initial={{ order_id: orderId }} onClose={() => setAdd(false)} onSaved={list.reload} />}
  </Card>;
}

export function Tasks() {
  const [scope, setScope] = useState('mine');
  const user = useUser();
  return <>
    <div className="page-head"><h1>Задачи</h1></div>
    {user.role !== 'agent' && <Tabs tabs={[['mine', 'Моите и на моя отдел'], ['all', 'Всички']]} value={scope} onChange={setScope} />}
    <TaskList url={`/tasks?scope=${scope}`} title={scope === 'mine' ? 'Моите задачи' : 'Всички задачи'} />
  </>;
}
