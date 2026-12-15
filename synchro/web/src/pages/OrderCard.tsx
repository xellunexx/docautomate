// Картон на заявката: методиката по етапи, линеен график, календар, договор, финанси, работници, съобщения, задачи, документи, история.
import React, { useRef, useState } from 'react';
import { api, fmtDate, fmtDateTime, fmtMoney } from '../api';
import { Card, DeptBadge, Empty, Field, Kpi, Loader, Modal, NewVersionButton, Status, Table, Tabs, VersionLinks, useAction, useAuth, useCan, useCurrency, useLinkTab, useLoad, useUser } from '../ui';
import { Gantt } from '../Gantt';
import { LaneCalendar } from '../Calendar';
import { OrderForm } from './Orders';
import { ContractPanel } from './Contracts';
import { OrderFinance } from './Accounting';
import { Thread } from './Messages';
import { TaskList } from './Tasks';
import { Housing, Issues } from './Care';

function Stages({ o, reload }: { o: any; reload: () => void }) {
  const user = useUser(), can = useCan();
  const { run, busy } = useAction();
  const boss = user.department === 'management';
  const [note, setNote] = useState<{ code: string; name: string } | null>(null);
  const [text, setText] = useState('');
  const act = (code: string, action: string, body: any = {}) => run(async () => { await api.post(`/orders/${o.id}/stages/${code}/${action}`, body); reload(); }, action === 'done' ? 'Етапът е отбелязан' : 'Етапът е върнат');
  return <div className="stage-list">
    {o.stages.map((s: any) => {
      const mine = can('orders', 'write') && (boss || s.department === user.department);
      const current = s.code === o.current_stage && o.status === 'active';
      return <div key={s.code} className={'stage ' + s.status + (current ? ' current' : '')}>
        <span className="tick">{s.status === 'done' ? '✓' : ''}</span>
        <div><b>{s.name}</b> <DeptBadge code={s.department} />{s.status === 'skipped' && <span className="badge" style={{ marginLeft: 6 }}>не се прилага</span>}
          {s.status === 'done' && <div className="small muted">{fmtDateTime(s.done_at)}{s.done_by_name ? ` · ${s.done_by_name}` : ' · автоматично'}{s.note ? ` · ${s.note}` : ''}</div>}</div>
        <div className="row">
          {s.status === 'pending' && mine && o.status === 'active' && <button className={current ? 'primary sm' : 'sm'} disabled={busy} onClick={() => { setNote({ code: s.code, name: s.name }); setText(''); }}>Готово</button>}
          {s.status === 'done' && boss && s.code !== 'request' && <button className="ghost sm" disabled={busy} onClick={() => act(s.code, 'reopen')}>Върни</button>}
        </div>
      </div>;
    })}
    {note && <Modal title={`Готово: ${note.name}`} onClose={() => setNote(null)} footer={<><button onClick={() => setNote(null)}>Отказ</button>
      <button className="primary" disabled={busy} onClick={async () => { await act(note.code, 'done', { note: text || null }); setNote(null); }}>Отбележи като готово</button></>}>
      <Field label="Бележка (по желание)" full><textarea rows={3} value={text} onChange={e => setText(e.target.value)} autoFocus /></Field>
      <div className="small muted" style={{ marginTop: 8 }}>Следващият отдел получава известие. Ако етапът свършва в друг ден от плана, графикът се измества.</div>
    </Modal>}
  </div>;
}

function Overview({ o, reload }: { o: any; reload: () => void }) {
  const { state } = useAuth();
  const cur = useCurrency();
  const m = o.money;
  return <div className="grid2">
    <Card title="Етапи на заявката"><Stages o={o} reload={reload} /></Card>
    <div>
      <Card title="Данни"><dl className="dl">
        <dt>Работодател</dt><dd>{o.employer_name}{o.employer_eik ? ` · ЕИК ${o.employer_eik}` : ''}</dd>
        <dt>Длъжност</dt><dd>{o.position || '—'}</dd><dt>Работници</dt><dd>{o.workers_needed}</dd>
        <dt>Вид</dt><dd>{state.visa_types[o.visa_type]}</dd><dt>От държава</dt><dd>{o.source_country || '—'}</dd>
        <dt>Заплата</dt><dd>{o.salary != null ? fmtMoney(o.salary, cur) : '—'}</dd><dt>Място на работа</dt><dd>{o.work_address || '—'}</dd>
        <dt>Получена</dt><dd>{fmtDate(o.received_on)}</dd><dt>Нужни до</dt><dd>{fmtDate(o.needed_by)}</dd>
        <dt>Отговорник</dt><dd>{o.owner_name || '—'}</dd>{o.agent_name && <><dt>Партньор</dt><dd>{o.agent_name}</dd></>}
        {o.notes && <><dt>Бележки</dt><dd className="pre">{o.notes}</dd></>}
      </dl></Card>
      {m && <Card title="Пари по заявката"><div className="kpis" style={{ marginBottom: 0 }}>
        <Kpi label="По договор" value={fmtMoney(m.contracted, cur)} sub="без ДДС" />
        <Kpi label="Фактурирано" value={fmtMoney(m.invoiced, cur)} sub="с ДДС" />
        <Kpi label="Получено" value={fmtMoney(m.received, cur)} tone="ok" />
        <Kpi label="Дължи" value={fmtMoney(m.receivable, cur)} tone={m.overdue_amount ? 'bad' : undefined} sub={m.overdue_amount ? `просрочено ${fmtMoney(m.overdue_amount, cur)}` : undefined} />
        <Kpi label="Разходи" value={fmtMoney(m.expenses, cur)} />
        <Kpi label="Марж" value={fmtMoney(m.margin, cur)} sub="фактурирано без ДДС − разходи" tone={m.margin < 0 ? 'bad' : undefined} />
      </div></Card>}
    </div>
  </div>;
}

function Plan({ o }: { o: any }) {
  const s = useLoad<any[]>(`/orders/${o.id}/schedule`);
  const can = useCan(), user = useUser();
  const { run, busy } = useAction();
  const [edit, setEdit] = useState<any | null>(null);
  const [regen, setRegen] = useState(false);
  const [start, setStart] = useState(new Date().toISOString().slice(0, 10));
  const mayRegen = can('orders', 'write') && (user.department === 'management' || can('contracts', 'write'));
  const last = (s.data || []).at(-1);
  return <Card title="Линеен график" actions={<>{last && o.needed_by && <span className={'badge ' + (last.end_date > o.needed_by ? 'bad' : 'ok')}>край {fmtDate(last.end_date)} · нужни до {fmtDate(o.needed_by)}</span>}
    {mayRegen && <button className="sm" onClick={() => setRegen(true)}>Нов график</button>}</>} pad={false}>
    <Loader state={s}>{(s.data || []).length ? <Gantt items={s.data || []} deadline={o.needed_by} onEdit={can('orders', 'write') ? setEdit : undefined} /> : <Empty title="Няма график" />}</Loader>
    {edit && <Modal title={edit.name} onClose={() => setEdit(null)} footer={<><button onClick={() => setEdit(null)}>Отказ</button>
      <button className="primary" disabled={busy} onClick={() => run(async () => { s.setData(await api.patch<any[]>(`/schedule-items/${edit.id}`, { start_date: edit.start_date, end_date: edit.end_date, note: edit.note, row_version: edit.row_version })); setEdit(null); }, 'Графикът е променен')}>Запис</button></>}>
      <div className="form c2">
        <Field label="Начало"><input type="date" value={edit.start_date || ''} onChange={e => setEdit({ ...edit, start_date: e.target.value })} /></Field>
        <Field label="Край"><input type="date" value={edit.end_date || ''} onChange={e => setEdit({ ...edit, end_date: e.target.value })} /></Field>
        <Field label="Бележка" full><textarea rows={2} value={edit.note || ''} onChange={e => setEdit({ ...edit, note: e.target.value })} /></Field>
      </div><div className="small muted" style={{ marginTop: 8 }}>Първоначален план: {fmtDate(edit.baseline_start)} – {fmtDate(edit.baseline_end)}. Той не се променя.</div>
    </Modal>}
    {regen && <Modal title="Нов линеен график" onClose={() => setRegen(false)} footer={<><button onClick={() => setRegen(false)}>Отказ</button>
      <button className="primary" disabled={busy} onClick={() => run(async () => { s.setData(await api.post<any[]>(`/orders/${o.id}/schedule/generate`, { start })); setRegen(false); }, 'Графикът е направен отново')}>Направи</button></>}>
      <Field label="Начало на първия етап"><input type="date" value={start} onChange={e => setStart(e.target.value)} /></Field>
      <div className="alert" style={{ marginTop: 10 }}>Новият график заменя и първоначалния план. Използвайте го при голяма промяна, не за всяко закъснение.</div>
    </Modal>}
  </Card>;
}

function Workers({ o }: { o: any }) {
  const w = useLoad<any>(`/orders/${o.id}/workers`);
  const x = w.data;
  return <Loader state={w}>{x && (!x.available ? <div className="alert">Базата на Docautomate не е намерена на този компютър{x.error ? `: ${x.error}` : ''}. Работниците се виждат, когато ERP работи до Docautomate.</div>
    : !x.matched ? <div className="alert">{o.employer_eik ? `В Docautomate няма работодател с ЕИК ${o.employer_eik}.` : 'Въведете ЕИК на работодателя, за да се видят работниците му от Docautomate.'}</div>
    : <>
      <div className="kpis">
        <Kpi label="Нужни" value={x.needed} /><Kpi label="В Docautomate" value={x.progress.total} tone={x.progress.total < x.needed ? 'warn' : 'ok'} />
        <Kpi label="С разрешение" value={x.progress.permits} /><Kpi label="С виза" value={x.progress.visas} /><Kpi label="Пристигнали" value={x.progress.arrived} /><Kpi label="Работят" value={x.progress.working} />
      </div>
      <Card title={`Работници на ${x.employer}${o.position ? ` · ${o.position}` : ''}`} pad={false}>
        <Table rows={x.workers} empty={<Empty title="Още няма работници за тази длъжност" />} cols={[
          { key: 'ref_no', title: '№', width: 50 }, { key: 'name_lat', title: 'Име', render: r => <div>{r.name_lat || r.name_cyr}<div className="small muted">{r.name_cyr}</div></div> },
          { key: 'position', title: 'Длъжност' }, { key: 'status', title: 'Статус', render: r => <span className="badge info">{r.status || 'Нов'}</span> },
          { key: 'permit_date', title: 'Разрешение', render: r => fmtDate(r.permit_date) }, { key: 'visa_date', title: 'Виза', render: r => fmtDate(r.visa_date) },
          { key: 'arrival_date', title: 'Пристигане', render: r => fmtDate(r.arrival_date) },
          { key: 'open', title: '', render: r => x.docautomate_url ? <a href={`${x.docautomate_url}/candidates/${r.id}`} target="_blank" rel="noreferrer">профил</a> : null }]} />
      </Card>
      <div className="small muted" style={{ marginTop: 8 }}>Данните идват от Docautomate (само четене). Документите на работниците се правят там.</div>
    </>)}</Loader>;
}

function Documents({ o }: { o: any }) {
  const list = useLoad<any[]>(`/orders/${o.id}/documents`);
  const cats = useLoad<Record<string, string>>('/document-categories');
  const can = useCan();
  const ref = useRef<HTMLInputElement>(null);
  const [cat, setCat] = useState('contract');
  const { run, busy } = useAction();
  const upload = (file: File) => run(async () => {
    const fd = new FormData(); fd.append('file', file); fd.append('category', cat);
    const res = await fetch(`/api/orders/${o.id}/documents`, { method: 'POST', credentials: 'same-origin', body: fd });
    const data = await res.json().catch(() => null);
    if (!res.ok) throw new Error(data?.error || `Грешка ${res.status}`);
    list.reload();
  }, 'Документът е качен');
  return <Card title="Документи" pad={false} actions={can('documents', 'write') && <>
    <select style={{ width: 200 }} value={cat} onChange={e => setCat(e.target.value)} aria-label="Вид документ">{Object.entries(cats.data || {}).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
    <input ref={ref} type="file" style={{ display: 'none' }} onChange={e => { const f = e.target.files?.[0]; e.target.value = ''; if (f) upload(f); }} />
    <button className="primary sm" disabled={busy} onClick={() => ref.current?.click()}>Качи файл</button></>}>
    <Loader state={list}><Table rows={list.data || []} empty={<Empty title="Няма документи">Тук стоят договорът, анексите, фактурите и кореспонденцията по заявката. Документите на работниците са в Docautomate.</Empty>} cols={[
      { key: 'title', title: 'Документ' }, { key: 'category_label', title: 'Вид' }, { key: 'v', title: 'Версии', render: r => <VersionLinks doc={r} /> },
      { key: 'created_by_name', title: 'Качил' }, { key: 'created_at', title: 'Кога', render: r => fmtDateTime(r.created_at) },
      { key: 'act', title: '', render: r => can('documents', 'write') ? <NewVersionButton doc={r} onDone={list.reload} /> : null }]} /></Loader>
  </Card>;
}

function History({ o }: { o: any }) {
  const list = useLoad<any[]>(`/orders/${o.id}/history`);
  return <Card pad={false} title="История"><Loader state={list}><Table rows={list.data || []} cols={[
    { key: 'ts', title: 'Кога', width: 140, render: r => fmtDateTime(r.ts) }, { key: 'user_name', title: 'Кой', width: 160, render: r => r.user_name || 'система' },
    { key: 'type', title: 'Какво', render: r => <div><b>{r.label}</b> <span className="muted small">{r.text}</span></div> }]} /></Loader></Card>;
}

export function OrderCard({ id }: { id: number }) {
  const o = useLoad<any>(`/orders/${id}`, [id]);
  const can = useCan(), user = useUser();
  const [tab, setTab] = useLinkTab('overview');
  const [edit, setEdit] = useState(false);
  const { run, busy } = useAction();
  const x = o.data;
  const tabs: [string, string][] = [['overview', 'Етапи'], ['plan', 'Линеен график'], ['calendar', 'Календар']];
  if (can('contracts')) tabs.push(['contract', 'Договор']);
  if (can('finance')) tabs.push(['finance', 'Финанси']);
  if (can('workers')) tabs.push(['workers', 'Работници']);
  tabs.push(['housing', 'Настаняване'], ['issues', 'Сигнали'], ['messages', 'Съобщения'], ['tasks', 'Задачи'], ['documents', 'Документи'], ['history', 'История']);
  const setStatus = (status: string) => run(async () => { await api.post(`/orders/${id}/status`, { status }); o.reload(); }, 'Статусът е сменен');
  return <Loader state={o}>{x && <>
    <div className="page-head"><h1>{x.code} · {x.title}</h1><Status value={x.status} />{x.status === 'active' && x.current_stage_name && <span className="muted">сега: {x.current_stage_name}</span>}
      <span className="spacer" />
      {can('orders', 'write') && <button onClick={() => setEdit(true)}>Промени</button>}
      {can('orders', 'write') && x.status === 'active' && <button disabled={busy} onClick={() => setStatus('on_hold')}>Спри</button>}
      {can('orders', 'write') && x.status === 'on_hold' && <button disabled={busy} onClick={() => setStatus('active')}>Пусни отново</button>}
      {can('approvals', 'approve') && ['active', 'on_hold'].includes(x.status) && <button className="ghost" disabled={busy} onClick={() => setStatus('cancelled')}>Откажи заявката</button>}
    </div>
    <div className="muted" style={{ marginTop: -8, marginBottom: 12 }}>{x.employer_name} · {x.workers_needed} работници{x.needed_by ? ` · нужни до ${fmtDate(x.needed_by)}` : ''}{x.open_tasks ? ` · ${x.open_tasks} отворени задачи` : ''}</div>
    <Tabs tabs={tabs} value={tab} onChange={setTab} />
    {tab === 'overview' && <Overview o={x} reload={o.reload} />}
    {tab === 'plan' && <Plan o={x} />}
    {tab === 'calendar' && <LaneCalendar url={`/orders/${id}/calendar`} title="Календар на заявката" />}
    {tab === 'contract' && <ContractPanel order={x} onChange={o.reload} />}
    {tab === 'finance' && <OrderFinance order={x} onChange={o.reload} />}
    {tab === 'workers' && <Workers o={x} />}
    {tab === 'messages' && <Card title="Съобщения по заявката"><Thread orderId={id} /></Card>}
    {tab === 'tasks' && <TaskList url={`/orders/${id}/tasks`} orderId={id} />}
    {tab === 'housing' && <Housing orderId={id} />}
    {tab === 'issues' && <Issues orderId={id} />}
    {tab === 'documents' && <Documents o={x} />}
    {tab === 'history' && <History o={x} />}
    {edit && <OrderForm initial={x} onClose={() => setEdit(false)} onSaved={() => o.reload()} />}
    {user.role === 'agent' && <div className="small muted" style={{ marginTop: 12 }}>Виждате само заявките, по които работите.</div>}
  </>}</Loader>;
}
