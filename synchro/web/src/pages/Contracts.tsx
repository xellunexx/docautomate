// Договори с работодателите: списък и панелът на договора в картона на заявката (условия, план за плащания, анекси, версии).
import React, { useState } from 'react';
import { api, fmtDate, fmtDateTime, fmtMoney } from '../api';
import { Card, Empty, Field, Loader, Modal, Status, Table, navigate, useAction, useCan, useCurrency, useFilter, useLoad } from '../ui';
import { TRIGGER_LABEL } from '../labels';

export function Contracts() {
  const list = useLoad<any[]>('/contracts');
  const cur = useCurrency();
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('');
  const rows = useFilter((list.data || []).filter(c => !status || c.status === status), q, r => [r.code, r.order_code, r.order_title, r.employer_name].join(' '));
  return <>
    <div className="page-head"><h1>Договори</h1><span className="spacer" />
      <select style={{ width: 170 }} value={status} onChange={e => setStatus(e.target.value)} aria-label="Статус"><option value="">Всички</option><option value="draft">Проекти</option><option value="review">За одобрение</option><option value="signed">Подписани</option><option value="terminated">Прекратени</option></select>
      <input style={{ width: 220 }} placeholder="Търси" value={q} onChange={e => setQ(e.target.value)} aria-label="Търси договор" /></div>
    <div className="alert" style={{ marginBottom: 12 }}>Нов договор се прави от картона на заявката, раздел „Договор“.</div>
    <Card pad={false}><Loader state={list}><Table rows={rows} onRow={r => navigate(`/orders/${r.order_id}?tab=contract`)} empty={<Empty title="Няма договори" />} cols={[
      { key: 'code', title: 'Договор', width: 100 }, { key: 'order_code', title: 'Заявка', render: r => <div>{r.order_code}<div className="small muted">{r.order_title}</div></div> },
      { key: 'employer_name', title: 'Работодател' }, { key: 'workers', title: 'Работници', num: true }, { key: 'total', title: 'Стойност', num: true, render: r => fmtMoney(r.total, cur) },
      { key: 'paid_amount', title: 'Платено', num: true, render: r => fmtMoney(r.paid_amount, cur) }, { key: 'signed_on', title: 'Подписан', render: r => fmtDate(r.signed_on) },
      { key: 'valid_until', title: 'Валиден до', render: r => fmtDate(r.valid_until) }, { key: 'status', title: 'Статус', render: r => <Status value={r.status} /> }]} /></Loader></Card>
  </>;
}

function NewContract({ order, onDone }: { order: any; onDone: () => void }) {
  const [v, setV] = useState({ fee_per_worker: '', workers: String(order.workers_needed), valid_until: '', terms: '', guarantee_months: '6', replacements_included: '1' });
  const { run, busy } = useAction();
  return <Card title="Нов договор">
    <div className="form c3">
      <Field label="Такса за работник (без ДДС)"><input type="number" min="0" step="0.01" value={v.fee_per_worker} onChange={e => setV({ ...v, fee_per_worker: e.target.value })} autoFocus /></Field>
      <Field label="Брой работници"><input type="number" min="1" value={v.workers} onChange={e => setV({ ...v, workers: e.target.value })} /></Field>
      <Field label="Валиден до"><input type="date" value={v.valid_until} onChange={e => setV({ ...v, valid_until: e.target.value })} /></Field>
      <Field label="Гаранция за замяна (месеци от пристигането)"><input type="number" min="0" value={v.guarantee_months} onChange={e => setV({ ...v, guarantee_months: e.target.value })} /></Field>
      <Field label="Безплатни замени в гаранцията"><input type="number" min="0" value={v.replacements_included} onChange={e => setV({ ...v, replacements_included: e.target.value })} /></Field>
      <Field label="Условия" full><textarea rows={3} value={v.terms} onChange={e => setV({ ...v, terms: e.target.value })} placeholder="срок за плащане, какво покрива таксата, неустойки…" /></Field>
    </div>
    <div className="row" style={{ marginTop: 10 }}><span className="small muted">Планът за плащания се прави сам (аванс, при разрешения, при пристигане) и може да се промени.</span><span className="spacer" />
      <button className="primary" disabled={busy} onClick={() => run(async () => { await api.post(`/orders/${order.id}/contract`, { ...v, fee_per_worker: Number(v.fee_per_worker || 0), workers: Number(v.workers), guarantee_months: Number(v.guarantee_months || 0), replacements_included: Number(v.replacements_included || 0) }); onDone(); }, 'Договорът е създаден')}>Създай договор</button></div>
  </Card>;
}

function PlanEditor({ c, onClose, onSaved }: { c: any; onClose: () => void; onSaved: (c: any) => void }) {
  const fixed = c.payments.filter((p: any) => p.status !== 'planned');
  const [rows, setRows] = useState<any[]>(c.payments.filter((p: any) => p.status === 'planned').map((p: any) => ({ label: p.label, trigger_stage: p.trigger_stage || '', amount: String(p.amount), due_date: p.due_date || '' })));
  const { run, busy } = useAction();
  const cur = useCurrency();
  const sum = fixed.reduce((s: number, p: any) => s + p.amount, 0) + rows.reduce((s, r) => s + (Number(r.amount) || 0), 0);
  const set = (i: number, k: string, val: string) => setRows(x => x.map((r, j) => j === i ? { ...r, [k]: val } : r));
  return <Modal wide title={`План за плащания · ${c.code}`} onClose={onClose} footer={<><span className={Math.abs(sum - c.total) > 0.01 ? 'badge bad' : 'badge ok'}>общо {fmtMoney(sum, cur)} от {fmtMoney(c.total, cur)}</span><span className="spacer" style={{ flex: 1 }} />
    <button onClick={onClose}>Отказ</button><button className="primary" disabled={busy} onClick={() => run(async () => { onSaved(await api.put(`/contracts/${c.id}/payments`, { rows: rows.map(r => ({ ...r, amount: Number(r.amount) })) })); onClose(); }, 'Планът е записан')}>Запис</button></>}>
    {fixed.length > 0 && <div className="small muted" style={{ marginBottom: 8 }}>Фактурираните и платените плащания не се променят: {fixed.map((p: any) => `${p.label} ${fmtMoney(p.amount, cur)}`).join(', ')}.</div>}
    <table className="t"><thead><tr><th>Плащане</th><th>Кога става дължимо</th><th className="num">Сума без ДДС</th><th>Падеж</th><th /></tr></thead><tbody>
      {rows.map((r, i) => <tr key={i}><td><input value={r.label} onChange={e => set(i, 'label', e.target.value)} aria-label="Плащане" /></td>
        <td><select value={r.trigger_stage} onChange={e => set(i, 'trigger_stage', e.target.value)} aria-label="Кога"><option value="">по дата</option>{Object.entries(TRIGGER_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></td>
        <td><input type="number" step="0.01" value={r.amount} onChange={e => set(i, 'amount', e.target.value)} aria-label="Сума" /></td>
        <td><input type="date" value={r.due_date} onChange={e => set(i, 'due_date', e.target.value)} aria-label="Падеж" /></td>
        <td><button className="ghost sm" onClick={() => setRows(x => x.filter((_, j) => j !== i))} aria-label="Махни">✕</button></td></tr>)}
    </tbody></table>
    <button className="sm" style={{ marginTop: 8 }} onClick={() => setRows(x => [...x, { label: 'Плащане', trigger_stage: '', amount: '0', due_date: '' }])}>+ ред</button>
  </Modal>;
}

function AmendmentForm({ c, onClose, onSaved }: { c: any; onClose: () => void; onSaved: (c: any) => void }) {
  const [v, setV] = useState({ title: '', reason: '', new_workers: '', new_fee_per_worker: '', new_valid_until: '' });
  const { run, busy } = useAction();
  return <Modal title={`Анекс към ${c.code}`} onClose={onClose} footer={<><button onClick={onClose}>Отказ</button><button className="primary" disabled={busy} onClick={() => run(async () => { onSaved(await api.post(`/contracts/${c.id}/amendments`, v)); onClose(); }, 'Анексът е изпратен на управителя')}>Изпрати за одобрение</button></>}>
    <div className="form c2">
      <Field label="Заглавие" full><input value={v.title} onChange={e => setV({ ...v, title: e.target.value })} placeholder={`Анекс към ${c.code}`} autoFocus /></Field>
      <Field label={`Нов брой работници (сега ${c.workers})`}><input type="number" min="1" value={v.new_workers} onChange={e => setV({ ...v, new_workers: e.target.value })} /></Field>
      <Field label={`Нова такса (сега ${c.fee_per_worker})`}><input type="number" min="0" step="0.01" value={v.new_fee_per_worker} onChange={e => setV({ ...v, new_fee_per_worker: e.target.value })} /></Field>
      <Field label="Нов срок на договора"><input type="date" value={v.new_valid_until} onChange={e => setV({ ...v, new_valid_until: e.target.value })} /></Field>
      <Field label="Причина" full><textarea rows={3} value={v.reason} onChange={e => setV({ ...v, reason: e.target.value })} /></Field>
    </div></Modal>;
}

export function ContractPanel({ order, onChange }: { order: any; onChange: () => void }) {
  const c = useLoad<any>(`/orders/${order.id}/contract`, [order.id]);
  const can = useCan(), cur = useCurrency();
  const { run, busy } = useAction();
  const [plan, setPlan] = useState(false);
  const [amend, setAmend] = useState(false);
  const [edit, setEdit] = useState<any | null>(null);
  const [version, setVersion] = useState<any | null>(null);
  const done = (x: any) => { c.setData(x); onChange(); };
  const act = (a: string, body = {}) => run(async () => done(await api.post(`/contracts/${c.data.id}/${a}`, body)), a === 'sign' ? 'Договорът е подписан' : a === 'submit' ? 'Изпратен за одобрение' : 'Договорът е прекратен');
  return <Loader state={c}>{c.data == null ? (can('contracts', 'write') ? <NewContract order={order} onDone={() => { c.reload(); onChange(); }} /> : <Empty title="Още няма договор" />) : (() => {
    const x = c.data, draft = ['draft', 'review'].includes(x.status);
    return <>
      <Card title={<span>{x.code} <Status value={x.status} /></span>} actions={<>
        {draft && can('contracts', 'write') && <button className="sm" onClick={() => setEdit({ fee_per_worker: x.fee_per_worker, workers: x.workers, valid_until: x.valid_until || '', terms: x.terms || '', guarantee_months: x.guarantee_months, replacements_included: x.replacements_included, row_version: x.row_version })}>Промени</button>}
        {x.status === 'draft' && can('contracts', 'write') && <button className="sm" disabled={busy} onClick={() => act('submit')}>Изпрати за одобрение</button>}
        {draft && can('approvals', 'approve') && <button className="primary sm" disabled={busy} onClick={() => act('sign', { signed_on: new Date().toISOString().slice(0, 10) })}>Одобри и подпиши</button>}
        {x.status === 'signed' && can('contracts', 'write') && <button className="sm" onClick={() => setAmend(true)}>Анекс</button>}
        {x.status === 'signed' && can('approvals', 'approve') && <button className="ghost sm" disabled={busy} onClick={() => { const reason = window.prompt('Причина за прекратяване'); if (reason) act('terminate', { reason }); }}>Прекрати</button>}
      </>}>
        <dl className="dl">
          <dt>Работодател</dt><dd>{x.employer_name}</dd><dt>Работници</dt><dd>{x.workers}</dd><dt>Такса за работник</dt><dd>{fmtMoney(x.fee_per_worker, cur)}</dd>
          <dt>Стойност</dt><dd><b>{fmtMoney(x.total, cur)}</b> без ДДС · ДДС {x.vat_pct}%</dd><dt>Подписан</dt><dd>{fmtDate(x.signed_on)}</dd><dt>Валиден до</dt><dd>{fmtDate(x.valid_until)}</dd>
          <dt>Гаранция</dt><dd>{x.guarantee_months ? `${x.guarantee_months} мес., ${x.replacements_included} безплатни замени` : 'без гаранция за замяна'}</dd>
          {x.terms && <><dt>Условия</dt><dd className="pre">{x.terms}</dd></>}
        </dl>
        {x.status === 'review' && !can('approvals', 'approve') && <div className="alert" style={{ marginTop: 10 }}>Договорът чака одобрение от управител.</div>}
      </Card>
      <Card title="План за плащания" pad={false} actions={x.status !== 'terminated' && can('contracts', 'write') && <button className="sm" onClick={() => setPlan(true)}>Промени плана</button>}>
        <Table rows={x.payments} cols={[
          { key: 'label', title: 'Плащане' }, { key: 'trigger_stage', title: 'Става дължимо', render: r => r.trigger_stage ? TRIGGER_LABEL[r.trigger_stage] || r.trigger_stage : 'по дата' },
          { key: 'amount', title: 'Без ДДС', num: true, render: r => fmtMoney(r.amount, cur) }, { key: 'due_date', title: 'Падеж', render: r => fmtDate(r.due_date) },
          { key: 'status', title: 'Статус', render: r => <span><Status value={r.status} /> {r.invoice_no && <span className="small muted">ф-ра {r.invoice_no}</span>}</span> },
          { key: 'act', title: '', render: r => r.status === 'planned' && x.status === 'signed' && can('finance', 'write') ? <button className="sm" disabled={busy} onClick={() => run(async () => done(await api.post(`/contract-payments/${r.id}/invoice`, {})), 'Фактурата е издадена')}>Издай фактура</button> : null }]} />
      </Card>
      {x.amendments.length > 0 && <Card title="Анекси" pad={false}><Table rows={x.amendments} cols={[
        { key: 'code', title: '№', width: 100 }, { key: 'title', title: 'Анекс', render: r => <div>{r.title}<div className="small muted">{r.reason}</div></div> },
        { key: 'changes', title: 'Промени', render: r => [r.new_workers && `работници ${r.new_workers}`, r.new_fee_per_worker != null && `такса ${fmtMoney(r.new_fee_per_worker, cur)}`, r.new_valid_until && `срок ${fmtDate(r.new_valid_until)}`].filter(Boolean).join(', ') },
        { key: 'requested_by_name', title: 'Поискал' }, { key: 'status', title: 'Решение', render: r => <span><Status value={r.status} /> <span className="small muted">{r.decided_by_name} {r.decision_note}</span></span> }]} /></Card>}
      {x.versions.length > 0 && <Card title="Версии" pad={false}><Table rows={x.versions} onRow={r => run(async () => setVersion(await api.get(`/contract-versions/${r.id}`)))} cols={[
        { key: 'version', title: 'v', width: 40 }, { key: 'reason', title: 'Причина' }, { key: 'created_by_name', title: 'Кой' }, { key: 'created_at', title: 'Кога', render: r => fmtDateTime(r.created_at) }]} /></Card>}
      {plan && <PlanEditor c={x} onClose={() => setPlan(false)} onSaved={done} />}
      {amend && <AmendmentForm c={x} onClose={() => setAmend(false)} onSaved={done} />}
      {edit && <Modal title={`Промени ${x.code}`} onClose={() => setEdit(null)} footer={<><button onClick={() => setEdit(null)}>Отказ</button>
        <button className="primary" disabled={busy} onClick={() => run(async () => { done(await api.patch(`/contracts/${x.id}`, { ...edit, fee_per_worker: Number(edit.fee_per_worker), workers: Number(edit.workers), guarantee_months: Number(edit.guarantee_months || 0), replacements_included: Number(edit.replacements_included || 0) })); setEdit(null); }, 'Записано')}>Запис</button></>}>
        <div className="form c2">
          <Field label="Такса за работник"><input type="number" step="0.01" value={edit.fee_per_worker} onChange={e => setEdit({ ...edit, fee_per_worker: e.target.value })} /></Field>
          <Field label="Брой работници"><input type="number" min="1" value={edit.workers} onChange={e => setEdit({ ...edit, workers: e.target.value })} /></Field>
          <Field label="Валиден до"><input type="date" value={edit.valid_until} onChange={e => setEdit({ ...edit, valid_until: e.target.value })} /></Field>
          <Field label="Гаранция (месеци)"><input type="number" min="0" value={edit.guarantee_months} onChange={e => setEdit({ ...edit, guarantee_months: e.target.value })} /></Field>
          <Field label="Безплатни замени"><input type="number" min="0" value={edit.replacements_included} onChange={e => setEdit({ ...edit, replacements_included: e.target.value })} /></Field>
          <Field label="Условия" full><textarea rows={3} value={edit.terms} onChange={e => setEdit({ ...edit, terms: e.target.value })} /></Field>
        </div><div className="small muted" style={{ marginTop: 8 }}>Промяна връща договора в проект; при нова стойност планът за плащания се преизчислява.</div></Modal>}
      {version && <Modal wide title={`${x.code} · версия ${version.version}`} onClose={() => setVersion(null)}>
        <dl className="dl"><dt>Причина</dt><dd>{version.reason}</dd><dt>Работници</dt><dd>{version.snapshot.workers}</dd><dt>Такса</dt><dd>{fmtMoney(version.snapshot.fee_per_worker, cur)}</dd>
          <dt>Стойност</dt><dd>{fmtMoney(version.snapshot.total, cur)}</dd><dt>Валиден до</dt><dd>{fmtDate(version.snapshot.valid_until)}</dd>
          <dt>Плащания</dt><dd>{(version.snapshot.payments || []).map((p: any) => `${p.label}: ${fmtMoney(p.amount, cur)}`).join(' · ')}</dd></dl></Modal>}
    </>;
  })()}</Loader>;
}
