// След пристигането: настаняване и сигнали (замени по гаранция, напуснали работници, оплаквания).
import React, { useState } from 'react';
import { api, fmtDate, fmtDateTime, fmtMoney } from '../api';
import { Card, DeptBadge, Empty, Field, Kpi, Loader, Modal, Status, Table, Tabs, navigate, useAction, useAuth, useCan, useCurrency, useFocus, useLoad, useUser } from '../ui';

const PAID_BY: Record<string, string> = { employer: 'работодателят', agency: 'агенцията', workers: 'работниците' };

function HousingForm({ initial, orderId, onClose, onSaved }: { initial?: any; orderId?: number; onClose: () => void; onSaved: () => void }) {
  const orders = useLoad<any[]>(orderId ? null : '/orders');
  const [v, setV] = useState<any>({ order_id: orderId ? String(orderId) : '', place: '', address: '', landlord: '', phone: '', date_from: '', date_to: '', beds: '0', occupied: '0', monthly_cost: '0', paid_by: 'employer', note: '', ...(initial || {}) });
  const { run, busy } = useAction();
  const set = (k: string) => (e: React.ChangeEvent<any>) => setV({ ...v, [k]: e.target.value });
  const save = () => run(async () => {
    const body = { ...v, order_id: v.order_id ? Number(v.order_id) : null, beds: Number(v.beds), occupied: Number(v.occupied), monthly_cost: v.monthly_cost == null ? undefined : Number(v.monthly_cost) };
    if (initial?.id) await api.patch(`/accommodations/${initial.id}`, body); else await api.post('/accommodations', body);
    onSaved(); onClose();
  }, 'Настаняването е записано');
  return <Modal wide title={initial?.id ? initial.place : 'Ново настаняване'} onClose={onClose} footer={<><button onClick={onClose}>Отказ</button><button className="primary" disabled={busy} onClick={save}>Запис</button></>}>
    <div className="form c3">
      {!orderId && !initial?.id && <Field label="Заявка" full><select value={v.order_id} onChange={set('order_id')}><option value="">— без заявка —</option>{(orders.data || []).filter(o => o.status === 'active').map(o => <option key={o.id} value={o.id}>{o.code} · {o.title}</option>)}</select></Field>}
      <Field label="Място (общежитие, квартира)"><input value={v.place} onChange={set('place')} autoFocus /></Field>
      <Field label="Адрес" full><input value={v.address || ''} onChange={set('address')} /></Field>
      <Field label="Хазяин"><input value={v.landlord || ''} onChange={set('landlord')} /></Field><Field label="Телефон"><input value={v.phone || ''} onChange={set('phone')} /></Field>
      <Field label="Кой плаща"><select value={v.paid_by} onChange={set('paid_by')}>{Object.entries(PAID_BY).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
      <Field label="От"><input type="date" value={v.date_from || ''} onChange={set('date_from')} /></Field><Field label="До"><input type="date" value={v.date_to || ''} onChange={set('date_to')} /></Field>
      <Field label="Наем на месец"><input type="number" min="0" step="0.01" value={v.monthly_cost ?? ''} onChange={set('monthly_cost')} disabled={v.monthly_cost == null && !!initial?.id} /></Field>
      <Field label="Легла"><input type="number" min="0" value={v.beds} onChange={set('beds')} /></Field><Field label="Заети"><input type="number" min="0" value={v.occupied} onChange={set('occupied')} /></Field>
      <Field label="Бележка" full><textarea rows={2} value={v.note || ''} onChange={set('note')} /></Field>
    </div>
    <div className="small muted" style={{ marginTop: 8 }}>Адресът се ползва за декларацията за жилище в Docautomate (сезонна виза: чл. 28 за много работници).</div>
  </Modal>;
}

export function Housing({ orderId }: { orderId?: number }) {
  const list = useLoad<any[]>(orderId ? `/orders/${orderId}/accommodations` : '/accommodations', [orderId]);
  const can = useCan(), cur = useCurrency(), focus = useFocus();
  const [edit, setEdit] = useState<any | null>(null);
  const today = new Date().toISOString().slice(0, 10);
  const rows = list.data || [];
  const live = rows.filter(r => !r.date_to || r.date_to >= today);
  const body = <Card title="Настаняване" pad={false} actions={can('orders', 'write') && <button className="primary sm" onClick={() => setEdit({})}>Ново настаняване</button>}>
    <Loader state={list}><Table rows={rows} focus={focus} onRow={can('orders', 'write') ? setEdit : undefined} empty={<Empty title="Няма записано настаняване">Къде живеят работниците: адрес, легла, срок, наем.</Empty>} cols={[
      ...(orderId ? [] : [{ key: 'order_code', title: 'Заявка', render: (r: any) => r.order_code ? <a onClick={e => { e.stopPropagation(); navigate(`/orders/${r.order_id}?tab=housing`); }}>{r.order_code}</a> : '—' }]),
      { key: 'place', title: 'Място', render: r => <div>{r.place}<div className="small muted">{r.address}</div></div> }, { key: 'landlord', title: 'Хазяин', render: r => <div>{r.landlord || '—'}<div className="small muted">{r.phone}</div></div> },
      { key: 'period', title: 'Период', render: r => <span>{fmtDate(r.date_from)} – {fmtDate(r.date_to)} {r.date_to && r.date_to < today && <span className="badge">изтекло</span>}</span> },
      { key: 'beds', title: 'Заети / легла', num: true, render: r => <span className={r.occupied >= r.beds && r.beds ? 'badge warn' : ''}>{r.occupied} / {r.beds}</span> },
      { key: 'monthly_cost', title: 'Наем', num: true, render: r => r.monthly_cost == null ? '—' : fmtMoney(r.monthly_cost, cur) }, { key: 'paid_by', title: 'Плаща', render: r => PAID_BY[r.paid_by] || r.paid_by }]} /></Loader>
    {edit && <HousingForm initial={edit.id ? edit : undefined} orderId={orderId} onClose={() => setEdit(null)} onSaved={list.reload} />}
  </Card>;
  if (orderId) return body;
  return <>
    <div className="page-head"><h1>Настаняване</h1></div>
    <div className="kpis"><Kpi label="Активни места" value={live.length} /><Kpi label="Настанени" value={live.reduce((s, r) => s + r.occupied, 0)} sub={`от ${live.reduce((s, r) => s + r.beds, 0)} легла`} />
      {live.some(r => r.monthly_cost != null) && <Kpi label="Наем на месец (плаща агенцията)" value={fmtMoney(live.filter(r => r.paid_by === 'agency').reduce((s, r) => s + (r.monthly_cost || 0), 0), cur)} />}</div>
    {body}
  </>;
}

function IssueForm({ orderId, onClose, onSaved }: { orderId: number; onClose: () => void; onSaved: () => void }) {
  const kinds = useLoad<Record<string, string>>('/issue-kinds');
  const workers = useLoad<any>(`/orders/${orderId}/workers`);
  const { state } = useAuth();
  const [v, setV] = useState({ kind: 'replacement', title: '', description: '', worker_ref: '', assigned_dept: '' });
  const { run, busy } = useAction();
  const set = (k: string) => (e: React.ChangeEvent<any>) => setV({ ...v, [k]: e.target.value });
  return <Modal title="Нов сигнал" onClose={onClose} footer={<><button onClick={onClose}>Отказ</button>
    <button className="primary" disabled={busy} onClick={() => run(async () => { await api.post(`/orders/${orderId}/issues`, { ...v, assigned_dept: v.assigned_dept || undefined }); onSaved(); onClose(); }, 'Сигналът е подаден')}>Подай</button></>}>
    <div className="form c2">
      <Field label="Вид"><select value={v.kind} onChange={set('kind')}>{Object.entries(kinds.data || {}).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
      <Field label="Отдел (празно = по вида)"><select value={v.assigned_dept} onChange={set('assigned_dept')}><option value="">по подразбиране</option>{state.departments.filter(d => d.code !== 'partners').map(d => <option key={d.code} value={d.code}>{d.name}</option>)}</select></Field>
      <Field label="Заглавие" full><input value={v.title} onChange={set('title')} autoFocus /></Field>
      <Field label="Работник" full>{(workers.data?.workers || []).length ? <select value={v.worker_ref} onChange={set('worker_ref')}><option value="">—</option>{workers.data.workers.map((w: any) => <option key={w.id} value={`${w.ref_no || w.id} ${w.name_lat || w.name_cyr}`}>{w.ref_no ? `№${w.ref_no} ` : ''}{w.name_lat || w.name_cyr}</option>)}</select>
        : <input value={v.worker_ref} onChange={set('worker_ref')} placeholder="име или № от Docautomate" />}</Field>
      <Field label="Какво се случи" full><textarea rows={3} value={v.description} onChange={set('description')} /></Field>
    </div></Modal>;
}

export function Issues({ orderId }: { orderId?: number }) {
  const [open, setOpen] = useState(true);
  const list = useLoad<any>(orderId ? `/orders/${orderId}/issues` : `/issues${open ? '?open=1' : ''}`, [orderId, open]);
  const can = useCan(), user = useUser(), focus = useFocus();
  const { run, busy } = useAction();
  const [add, setAdd] = useState(false);
  const [resolve, setResolve] = useState<any | null>(null);
  const [text, setText] = useState('');
  const rows: any[] = orderId ? list.data?.rows || [] : list.data || [];
  const g = orderId ? list.data?.guarantee : null;
  const mayReport = !!orderId && (can('orders', 'write') || user.role === 'agent');
  const act = (id: number, a: string, body = {}) => run(async () => { await api.post(`/issues/${id}/${a}`, body); list.reload(); }, a === 'resolve' ? 'Сигналът е решен' : 'Записано');
  const body = <Card title="Сигнали" pad={false} actions={mayReport && <button className="primary sm" onClick={() => setAdd(true)}>Нов сигнал</button>}>
    {g?.has && <div className="body small" style={{ borderBottom: '1px solid var(--border)' }}>Гаранция {g.months} мес. от {fmtDate(g.from)} до <b>{fmtDate(g.until)}</b> {g.active ? <span className="badge ok">тече</span> : <span className="badge">изтекла</span>} · включени замени {g.included}, използвани {g.used}, остават <b>{g.left}</b></div>}
    <Loader state={list}><Table rows={rows} focus={focus} empty={<Empty title="Няма сигнали">Замяна на работник, напуснал работник, оплакване — всичко се записва тук и отива при отговорния отдел.</Empty>} cols={[
      { key: 'code', title: '№', width: 90 }, ...(orderId ? [] : [{ key: 'order_code', title: 'Заявка', render: (r: any) => <a onClick={() => navigate(`/orders/${r.order_id}?tab=issues&focus=${r.id}`)}>{r.order_code}</a> }]),
      { key: 'title', title: 'Сигнал', render: r => <div><b>{r.title}</b> <span className="small muted">{r.kind_label}</span>{r.kind === 'replacement' && r.in_guarantee != null && <span className={'badge ' + (r.in_guarantee ? 'ok' : 'warn')} style={{ marginLeft: 6 }}>{r.in_guarantee ? 'по гаранция' : 'платена замяна'}</span>}
        <div className="small muted">{r.worker_ref ? `работник: ${r.worker_ref} · ` : ''}{r.description}</div>{r.resolution && <div className="small">✓ {r.resolution}</div>}</div> },
      { key: 'assigned_dept', title: 'Отдел', render: r => <DeptBadge code={r.assigned_dept} /> }, { key: 'reported_by_name', title: 'Подал', render: r => <div>{r.reported_by_name}<div className="small muted">{fmtDateTime(r.created_at)}</div></div> },
      { key: 'status', title: 'Статус', render: r => <Status value={r.status} /> },
      { key: 'act', title: '', render: r => can('orders', 'write') ? <div className="row">{r.status === 'open' && <button className="sm" disabled={busy} onClick={() => act(r.id, 'start')}>Поемам</button>}
        {r.status !== 'resolved' ? <button className="sm primary" disabled={busy} onClick={() => { setResolve(r); setText(''); }}>Решено</button> : <button className="ghost sm" disabled={busy} onClick={() => act(r.id, 'reopen')}>Отвори</button>}</div> : null }]} /></Loader>
    {add && orderId && <IssueForm orderId={orderId} onClose={() => setAdd(false)} onSaved={list.reload} />}
    {resolve && <Modal title={`Решено: ${resolve.title}`} onClose={() => setResolve(null)} footer={<><button onClick={() => setResolve(null)}>Отказ</button><button className="primary" disabled={busy} onClick={async () => { await act(resolve.id, 'resolve', { resolution: text }); setResolve(null); }}>Запис</button></>}>
      <Field label="Как е решено" full><textarea rows={3} value={text} onChange={e => setText(e.target.value)} autoFocus /></Field></Modal>}
  </Card>;
  if (orderId) return body;
  return <><div className="page-head"><h1>Сигнали</h1></div><Tabs tabs={[['open', 'Отворени'], ['all', 'Всички']]} value={open ? 'open' : 'all'} onChange={v => setOpen(v === 'open')} />{body}</>;
}
