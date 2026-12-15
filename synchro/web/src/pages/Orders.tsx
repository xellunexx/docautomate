import React, { useState } from 'react';
import { api, fmtDate, fmtMoney } from '../api';
import { Card, DeptBadge, Empty, Field, Loader, Modal, Progress, Status, Table, navigate, useAction, useAuth, useCan, useFilter, useForm, useLoad, usePath } from '../ui';

export function OrderForm({ initial, onClose, onSaved }: { initial?: any; onClose: () => void; onSaved: (o: any) => void }) {
  const { state } = useAuth();
  const emps = useLoad<any[]>('/employers');
  const users = useLoad<any[]>('/people');
  const all = useLoad<any[]>(state.user?.role === 'admin' ? '/users' : null);
  const f = useForm({ employer_id: '', title: '', position: '', workers_needed: '1', visa_type: 'single_permit', source_country: '', salary: '', work_address: '', needed_by: '', received_on: new Date().toISOString().slice(0, 10), owner_id: '', agent_id: '', notes: '', ...(initial || {}) });
  const { run, busy } = useAction();
  const agents = (all.data || []).filter(u => u.role === 'agent' && u.active);
  const save = () => run(async () => {
    const body: any = { ...f.v, workers_needed: Number(f.v.workers_needed), salary: f.v.salary === '' || f.v.salary == null ? null : Number(f.v.salary),
      owner_id: f.v.owner_id ? Number(f.v.owner_id) : null, agent_id: f.v.agent_id ? Number(f.v.agent_id) : null, employer_id: Number(f.v.employer_id) };
    const o = initial?.id ? await api.patch(`/orders/${initial.id}`, { ...body, row_version: initial.row_version }) : await api.post('/orders', body);
    onSaved(o); onClose();
  }, 'Заявката е записана');
  return <Modal wide title={initial?.id ? `Заявка ${initial.code}` : 'Нова заявка от работодател'} onClose={onClose} footer={<><button onClick={onClose}>Отказ</button><button className="primary" disabled={busy} onClick={save}>Запис</button></>}>
    <div className="form c3">
      <Field label="Работодател" full><select {...f.bind('employer_id')} disabled={!!initial?.id}><option value="">— изберете —</option>{(emps.data || []).map(e => <option key={e.id} value={e.id}>{e.name}{e.eik ? ` · ЕИК ${e.eik}` : ''}</option>)}</select></Field>
      <Field label="Заглавие (напр. „10 заварчици за Пловдив“)" full><input {...f.bind('title')} autoFocus /></Field>
      <Field label="Длъжност"><input {...f.bind('position')} /></Field>
      <Field label="Брой работници"><input type="number" min="1" {...f.bind('workers_needed')} /></Field>
      <Field label="Вид"><select {...f.bind('visa_type')}>{Object.entries(state.visa_types).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
      <Field label="Държава на работниците"><input {...f.bind('source_country')} /></Field>
      <Field label="Заплата (бруто, месечно)"><input type="number" min="0" step="0.01" {...f.bind('salary')} /></Field>
      <Field label="Място на работа"><input {...f.bind('work_address')} /></Field>
      <Field label="Получена на"><input type="date" {...f.bind('received_on')} disabled={!!initial?.id} /></Field>
      <Field label="Работниците са нужни до"><input type="date" {...f.bind('needed_by')} /></Field>
      <Field label="Отговорник"><select {...f.bind('owner_id')}><option value="">— аз —</option>{(users.data || []).map(u => <option key={u.id} value={u.id}>{u.full_name}</option>)}</select></Field>
      {agents.length > 0 && <Field label="Партньор (външен)"><select {...f.bind('agent_id')}><option value="">— няма —</option>{agents.map(u => <option key={u.id} value={u.id}>{u.full_name}</option>)}</select></Field>}
      <Field label="Бележки" full><textarea rows={3} {...f.bind('notes')} /></Field>
    </div>
    {!initial?.id && <div className="small muted" style={{ marginTop: 8 }}>Етапите и линейният график се правят сами според вида. Сроковете на етапите са в „Настройки → Методика“.</div>}
  </Modal>;
}

export function Orders() {
  const path = usePath();
  const list = useLoad<any[]>('/orders');
  const can = useCan(), { state } = useAuth();
  const [adding, setAdding] = useState(path.includes('new=1'));
  const [status, setStatus] = useState('active');
  const [q, setQ] = useState('');
  const rows = useFilter((list.data || []).filter(o => status === 'all' || o.status === status), q, r => [r.code, r.title, r.employer_name, r.position, r.source_country].join(' '));
  return <>
    <div className="page-head"><h1>Заявки</h1><span className="spacer" />
      <select style={{ width: 160 }} value={status} onChange={e => setStatus(e.target.value)} aria-label="Статус"><option value="active">Активни</option><option value="on_hold">Спрени</option><option value="closed">Приключени</option><option value="cancelled">Отказани</option><option value="all">Всички</option></select>
      <input style={{ width: 240 }} placeholder="Търси" value={q} onChange={e => setQ(e.target.value)} aria-label="Търси заявка" />
      <a className="btn" href="/api/export/orders.csv" download>Excel</a>
      {can('orders', 'write') && <button className="primary" onClick={() => setAdding(true)}>Нова заявка</button>}</div>
    <Card pad={false}><Loader state={list}><Table rows={rows} onRow={r => navigate(`/orders/${r.id}`)} empty={<Empty title="Няма заявки">Новата заявка от работодател започва оттук.</Empty>} cols={[
      { key: 'code', title: 'Заявка', width: 120 }, { key: 'title', title: 'Какво', render: r => <div>{r.title}<div className="small muted">{r.employer_name}</div></div> },
      { key: 'visa_type', title: 'Вид', render: r => <span className="small">{state.visa_types[r.visa_type]}</span> }, { key: 'workers_needed', title: 'Работници', num: true },
      { key: 'stage', title: 'Етап сега', render: r => r.status === 'active' ? <div>{r.current_stage_name} <DeptBadge code={r.current_department} /><Progress pct={Math.round(100 * r.stages_done / Math.max(1, r.stages_total))} /></div> : <Status value={r.status} /> },
      { key: 'needed_by', title: 'Нужни до', render: r => <span>{fmtDate(r.needed_by)} {r.late && r.status === 'active' && <span className="badge bad" title={`планът свършва ${fmtDate(r.plan_end)}`}>не стига</span>}</span> },
      { key: 'owner_name', title: 'Отговорник' }]} /></Loader></Card>
    {adding && <OrderForm onClose={() => setAdding(false)} onSaved={o => navigate(`/orders/${o.id}`)} />}
  </>;
}
