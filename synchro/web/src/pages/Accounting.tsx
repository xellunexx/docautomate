// Счетоводство: фактури и вземания, постъпления, разходи, заявки за плащане, справка по работодатели и заявки.
import React, { useState } from 'react';
import { api, fmtDate, fmtMoney } from '../api';
import { Card, DateInput, Empty, Field, Kpi, Loader, Modal, Status, Table, Tabs, navigate, useAction, useCan, useCurrency, useFocus, useLinkTab, useLoad } from '../ui';

/** The „Марж“ (margin) cards are hidden for now, at the operator's request; set to true to show them again. */
const SHOW_MARGIN = false;
import { TRIGGER_LABEL } from '../labels';

export function ReceiptForm({ invoice, onClose, onSaved }: { invoice: any; onClose: () => void; onSaved: () => void }) {
  const [v, setV] = useState({ amount: String(invoice.open), tx_date: new Date().toISOString().slice(0, 10), doc_no: '', method: 'bank' });
  const { run, busy } = useAction();
  return <Modal title={`Плащане по фактура ${invoice.doc_no}`} onClose={onClose} footer={<><button onClick={onClose}>Отказ</button>
    <button className="primary" disabled={busy} onClick={() => run(async () => { await api.post('/transactions', { kind: 'receipt', invoice_id: invoice.id, ...v, amount: Number(v.amount) }); onSaved(); onClose(); }, 'Плащането е записано')}>Запис</button></>}>
    <div className="form c2">
      <Field label={`Сума (остават ${invoice.open})`}><input type="number" step="0.01" value={v.amount} onChange={e => setV({ ...v, amount: e.target.value })} autoFocus /></Field>
      <Field label="Дата"><DateInput value={v.tx_date} onChange={e => setV({ ...v, tx_date: e.target.value })} /></Field>
      <Field label="Начин"><select value={v.method} onChange={e => setV({ ...v, method: e.target.value })}><option value="bank">По банка</option><option value="cash">В брой (каса)</option></select></Field>
      <Field label="Документ (извлечение)"><input value={v.doc_no} onChange={e => setV({ ...v, doc_no: e.target.value })} /></Field>
    </div></Modal>;
}

export function ExpenseForm({ orderId, request, onClose, onSaved }: { orderId?: number; request?: boolean; onClose: () => void; onSaved: () => void }) {
  const cats = useLoad<Record<string, string>>('/finance/categories');
  const orders = useLoad<any[]>(orderId ? null : '/orders');
  const [v, setV] = useState<any>({ category: 'state_fee', amount: '', counterparty: '', payee: '', description: '', reason: '', order_id: orderId ? String(orderId) : '', tx_date: new Date().toISOString().slice(0, 10), doc_no: '', due_date: '', method: 'bank' });
  const { run, busy } = useAction();
  const save = () => run(async () => {
    const body = { ...v, amount: Number(v.amount), order_id: v.order_id ? Number(v.order_id) : null };
    if (request) await api.post('/payment-requests', { ...body, payee: v.counterparty });
    else await api.post('/transactions', { ...body, kind: 'expense' });
    onSaved(); onClose();
  }, request ? 'Заявката за плащане е изпратена' : 'Разходът е записан');
  return <Modal title={request ? 'Заявка за плащане' : 'Нов разход'} onClose={onClose} footer={<><button onClick={onClose}>Отказ</button><button className="primary" disabled={busy} onClick={save}>{request ? 'Изпрати' : 'Запис'}</button></>}>
    <div className="form c2">
      <Field label="Вид разход"><select value={v.category} onChange={e => setV({ ...v, category: e.target.value })}>{Object.entries(cats.data || {}).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
      <Field label="Сума (с ДДС)"><input type="number" step="0.01" min="0" value={v.amount} onChange={e => setV({ ...v, amount: e.target.value })} autoFocus /></Field>
      <Field label="Получател" full><input value={v.counterparty} onChange={e => setV({ ...v, counterparty: e.target.value })} placeholder="фирма или институция" /></Field>
      {!orderId && <Field label="Заявка (по желание)" full><select value={v.order_id} onChange={e => setV({ ...v, order_id: e.target.value })}><option value="">— общ разход на офиса —</option>{(orders.data || []).filter(o => o.status === 'active').map(o => <option key={o.id} value={o.id}>{o.code} · {o.title}</option>)}</select></Field>}
      {request ? <Field label="Платете до"><DateInput value={v.due_date} onChange={e => setV({ ...v, due_date: e.target.value })} /></Field>
        : <><Field label="Дата"><DateInput value={v.tx_date} onChange={e => setV({ ...v, tx_date: e.target.value })} /></Field><Field label="Документ №"><input value={v.doc_no} onChange={e => setV({ ...v, doc_no: e.target.value })} /></Field>
          <Field label="Начин"><select value={v.method} onChange={e => setV({ ...v, method: e.target.value })}><option value="bank">По банка</option><option value="cash">В брой (каса)</option></select></Field></>}
      <Field label={request ? 'За какво' : 'Описание'} full><textarea rows={2} value={request ? v.reason : v.description} onChange={e => setV({ ...v, [request ? 'reason' : 'description']: e.target.value })} /></Field>
    </div>
    {request && <div className="small muted" style={{ marginTop: 8 }}>Над лимита в „Настройки“ заявката отива при управителя; под него — направо в счетоводството.</div>}
  </Modal>;
}

function VoidButton({ t, onDone }: { t: any; onDone: () => void }) {
  const { run, busy } = useAction();
  if (t.status === 'void') return <Status value="void" />;
  return <button className="ghost sm" disabled={busy} onClick={e => { e.stopPropagation(); const reason = window.prompt('Причина за анулиране'); if (reason) run(async () => { await api.post(`/transactions/${t.id}/void`, { reason }); onDone(); }, 'Анулирано'); }}>Анулирай</button>;
}

/** a3: small firm chip shown wherever financial rows appear in a combined list */
export const FirmChip = ({ code, name }: { code?: string | null; name?: string | null }) =>
  code ? <span className="badge" title={name || code} style={{ fontWeight: 600 }}>{code}</span> : null;

function Invoices({ rows, reload }: { rows: any[]; reload: () => void }) {
  const cur = useCurrency(), can = useCan(), focus = useFocus();
  const [pay, setPay] = useState<any | null>(null);
  return <>
    <Table rows={rows} focus={focus} empty={<Empty title="Няма фактури">Фактурите се издават от плана за плащания на договора.</Empty>} cols={[
      { key: 'firm_code', title: 'Фирма', width: 70, render: r => <FirmChip code={r.firm_code} name={r.firm_name} /> },
      { key: 'doc_no', title: '№', width: 110, render: r => <span>{r.doc_no}{(r.files || []).map((f: any) => <a key={f.vid} className="badge" style={{ marginLeft: 6 }} href={`/api/documents/${f.vid}/file`}
        target="_blank" rel="noreferrer" title={`Отваря файла на фактурата: ${f.filename}`} onClick={e => e.stopPropagation()}>PDF</a>)}</span> },
      { key: 'tx_date', title: 'Дата', render: r => fmtDate(r.tx_date) }, { key: 'employer_name', title: 'Работодател', render: r => <div>{r.employer_name}<div className="small muted">{r.order_code} · {r.description}</div></div> },
      { key: 'gross', title: 'С ДДС', num: true, render: r => fmtMoney(r.gross, cur) }, { key: 'paid', title: 'Платено', num: true, render: r => fmtMoney(r.paid, cur) },
      { key: 'open', title: 'Дължи', num: true, render: r => <b className={r.overdue ? 'bad' : ''}>{fmtMoney(r.open, cur)}</b> },
      { key: 'due_date', title: 'Падеж', render: r => <span>{fmtDate(r.due_date)} {r.overdue && <span className="badge bad">просрочена</span>}</span> },
      { key: 'act', title: '', render: r => can('finance', 'write') ? <div className="row">{r.open > 0 && <button className="sm primary" onClick={() => setPay(r)}>Плащане</button>}{r.paid === 0 && <VoidButton t={r} onDone={reload} />}</div> : null }]} />
    {pay && <ReceiptForm invoice={pay} onClose={() => setPay(null)} onSaved={reload} />}
  </>;
}

function Ledger({ kind, firm }: { kind: 'receipt' | 'expense'; firm?: string }) {
  const list = useLoad<any[]>(`/transactions?kind=${kind}${firm ? `&firm=${firm}` : ''}`);
  const cur = useCurrency(), can = useCan();
  const [add, setAdd] = useState(false);
  return <Card pad={false} actions={kind === 'expense' && can('finance', 'write') && <button className="primary sm" onClick={() => setAdd(true)}>Нов разход</button>} title={kind === 'receipt' ? 'Постъпления' : 'Разходи'}>
    <Loader state={list}><Table rows={list.data || []} onRow={r => r.order_id && navigate(`/orders/${r.order_id}?tab=finance`)} empty={<Empty title="Няма записи" />} cols={[
      { key: 'firm_code', title: 'Фирма', width: 70, render: r => <FirmChip code={r.firm_code} name={r.firm_name} /> },
      { key: 'code', title: 'Код', width: 90 }, { key: 'tx_date', title: 'Дата', render: r => fmtDate(r.tx_date) },
      kind === 'receipt' ? { key: 'invoice_no', title: 'По фактура' } : { key: 'category_label', title: 'Вид' },
      { key: 'who', title: kind === 'receipt' ? 'Работодател' : 'Получател', render: r => <div>{kind === 'receipt' ? r.employer_name : r.counterparty}<div className="small muted">{r.order_code || 'офис'} {r.description}</div></div> },
      { key: 'amount', title: 'Сума', num: true, render: r => <span style={{ textDecoration: r.status === 'void' ? 'line-through' : undefined }}>{fmtMoney(r.amount + (r.vat || 0), cur)}</span> },
      { key: 'method', title: 'Начин', render: r => r.method === 'cash' ? 'каса' : 'банка' }, { key: 'created_by_name', title: 'Записал' }, { key: 'act', title: '', render: r => can('finance', 'write') ? <VoidButton t={r} onDone={list.reload} /> : null }]} /></Loader>
    {add && <ExpenseForm onClose={() => setAdd(false)} onSaved={list.reload} />}
  </Card>;
}

/** Incoming invoice files that belong to no invoice row or order (e.g. partner invoices copied from Airtable COMMISSION). */
function IncomingFiles({ firm }: { firm?: string }) {
  const list = useLoad<any[]>(`/finance/incoming-files${firm ? `?firm=${firm}` : ''}`);
  if (!list.data?.length) return null;
  return <Card pad={false} title="Входящи фактури (файлове)">
    <Table rows={list.data} empty={<Empty title="Няма файлове" />} cols={[
      { key: 'firm_code', title: 'Фирма', width: 70, render: r => <FirmChip code={r.firm_code} name={r.firm_name} /> },
      { key: 'title', title: 'Файл', render: r => <a href={`/api/documents/${r.vid}/file`} target="_blank" rel="noreferrer" title={`Отваря ${r.filename}`}>{r.title}</a> },
      { key: 'employer_name', title: 'Работодател', render: r => r.employer_name || '—' },
      { key: 'source', title: 'Източник', render: r => r.source === 'airtable-commission' ? 'Airtable · COMMISSION' : (r.source || '—') },
      { key: 'created_at', title: 'Добавен', render: r => fmtDate(r.created_at) }]} />
  </Card>;
}

export function Requests({ orderId }: { orderId?: number }) {
  const list = useLoad<any[]>('/payment-requests');
  const cur = useCurrency(), can = useCan(), focus = useFocus();
  const { run, busy } = useAction();
  const [add, setAdd] = useState(false);
  const rows = (list.data || []).filter(r => !orderId || r.order_id === orderId);
  return <Card title="Заявки за плащане" pad={false} actions={(can('orders', 'write') || can('finance', 'write')) && <button className="sm" onClick={() => setAdd(true)}>Нова заявка за плащане</button>}>
    <Loader state={list}><Table rows={rows} focus={focus} empty={<Empty title="Няма заявки за плащане">Билети, такси, преводи — който работи по заявката, иска плащане оттук.</Empty>} cols={[
      { key: 'firm_code', title: 'Фирма', width: 70, render: r => <FirmChip code={r.firm_code} name={r.firm_name} /> },
      { key: 'code', title: '№', width: 90 }, { key: 'order_code', title: 'Заявка', render: r => r.order_code || 'офис' }, { key: 'category_label', title: 'Вид' },
      { key: 'payee', title: 'Получател', render: r => <div>{r.payee}<div className="small muted">{r.reason}</div></div> }, { key: 'amount', title: 'Сума', num: true, render: r => fmtMoney(r.amount, cur) },
      { key: 'requested_by_name', title: 'Поискал' }, { key: 'due_date', title: 'До', render: r => fmtDate(r.due_date) }, { key: 'status', title: 'Статус', render: r => <Status value={r.status} /> },
      { key: 'act', title: '', render: r => r.status === 'approved' && can('finance', 'write') ? <button className="sm primary" disabled={busy} onClick={() => run(async () => { await api.post(`/payment-requests/${r.id}/pay`, {}); list.reload(); }, 'Изплатено и записано като разход')}>Плати</button> : null }]} /></Loader>
    {add && <ExpenseForm request orderId={orderId} onClose={() => setAdd(false)} onSaved={list.reload} />}
  </Card>;
}

export function OrderFinance({ order, onChange }: { order: any; onChange: () => void }) {
  const f = useLoad<any>(`/orders/${order.id}/finance`, [order.id]);
  const cur = useCurrency(), can = useCan();
  const [add, setAdd] = useState(false);
  const reload = () => { f.reload(); onChange(); };
  const s = f.data?.summary;
  return <Loader state={f}>{f.data && <>
    <div className="kpis">
      <Kpi label="По договор" value={fmtMoney(s.contracted, cur)} sub="без ДДС" /><Kpi label="Остава за фактуриране" value={fmtMoney(s.to_invoice, cur)} />
      <Kpi label="Фактурирано" value={fmtMoney(s.invoiced, cur)} /><Kpi label="Получено" value={fmtMoney(s.received, cur)} tone="ok" />
      <Kpi label="Дължи" value={fmtMoney(s.receivable, cur)} tone={s.overdue_amount ? 'bad' : undefined} /><Kpi label="Разходи" value={fmtMoney(s.expenses, cur)} />{SHOW_MARGIN && <Kpi label="Марж" value={fmtMoney(s.margin, cur)} tone={s.margin < 0 ? 'bad' : undefined} />}
    </div>
    <Card title="Фактури" pad={false}><Invoices rows={f.data.invoices} reload={reload} /></Card>
    <Card title="Разходи по заявката" pad={false} actions={can('finance', 'write') && <button className="sm" onClick={() => setAdd(true)}>Нов разход</button>}>
      <Table rows={f.data.expenses} empty={<Empty title="Няма разходи" />} cols={[{ key: 'tx_date', title: 'Дата', render: r => fmtDate(r.tx_date) }, { key: 'category_label', title: 'Вид' }, { key: 'counterparty', title: 'Получател' },
        { key: 'description', title: 'Описание' }, { key: 'amount', title: 'Сума', num: true, render: r => <span style={{ textDecoration: r.status === 'void' ? 'line-through' : undefined }}>{fmtMoney(r.amount + r.vat, cur)}</span> }]} />
    </Card>
    <Requests orderId={order.id} />
    {add && <ExpenseForm orderId={order.id} onClose={() => setAdd(false)} onSaved={reload} />}
  </>}</Loader>;
}

export function Accounting() {
  const [tab, setTab] = useLinkTab('invoices');
  const firms = useLoad<any[]>('/firms');
  const [firm, setFirm] = useState('');
  const fq = firm ? `?firm=${firm}` : '';
  const sum = useLoad<any>(`/finance/summary${fq}`);
  const inv = useLoad<any[]>(`/transactions?kind=invoice${firm ? `&firm=${firm}` : ''}`);
  const cur = useCurrency(), can = useCan();
  const { run, busy } = useAction();
  const t = sum.data?.total;
  const reload = () => { sum.reload(); inv.reload(); };
  return <>
    <div className="page-head"><h1>Счетоводство</h1>
      {(firms.data || []).length > 1 && <select value={firm} onChange={e => setFirm(e.target.value)} style={{ marginLeft: 16 }}>
        <option value="">Всички фирми</option>
        {(firms.data || []).map(f => <option key={f.id} value={f.id}>{f.code} · {f.name}</option>)}
      </select>}
      {firm && firms.data && <FirmChip code={firms.data.find(f => String(f.id) === firm)?.code} name={firms.data.find(f => String(f.id) === firm)?.name} />}
      <span className="spacer" /><span className="muted small">Excel:</span>
      {[['invoices', 'Фактури'], ['receipts', 'Постъпления'], ['expenses', 'Разходи'], ['employers', 'По работодатели']].map(([k, l]) => <a key={k} className="btn sm" href={`/api/export/${k}.csv${fq}`} download>{l}</a>)}</div>
    <Loader state={sum}>{t && <div className="kpis">
      <Kpi label="По подписани договори" value={fmtMoney(t.contracted, cur)} sub="без ДДС" /><Kpi label="За фактуриране" value={fmtMoney(t.to_invoice, cur)} />
      <Kpi label="Вземания" value={fmtMoney(t.receivable, cur)} /><Kpi label="Просрочени" value={fmtMoney(t.overdue_amount, cur)} tone={t.overdue_amount ? 'bad' : 'ok'} />
      <Kpi label="Получено" value={fmtMoney(t.received, cur)} tone="ok" /><Kpi label="Разходи" value={fmtMoney(t.expenses, cur)} />{SHOW_MARGIN && <Kpi label="Марж" value={fmtMoney(t.margin, cur)} />}
    </div>}</Loader>
    <Tabs tabs={[['invoices', 'Фактури'], ['due', 'За фактуриране'], ['receipts', 'Постъпления'], ['expenses', 'Разходи'], ['requests', 'Заявки за плащане'], ['report', 'По работодатели и заявки']]} value={tab} onChange={setTab} />
    {tab === 'invoices' && <Card pad={false} title="Фактури и вземания"><Loader state={inv}><Invoices rows={inv.data || []} reload={reload} /></Loader></Card>}
    {tab === 'due' && <Card pad={false} title="Плащания по договори, които са дължими"><Loader state={sum}><Table rows={sum.data?.to_invoice || []} empty={<Empty title="Няма дължими плащания без фактура" />} cols={[
      { key: 'due_date', title: 'Падеж', render: r => fmtDate(r.due_date) }, { key: 'employer_name', title: 'Работодател' }, { key: 'order_code', title: 'Заявка' }, { key: 'contract_code', title: 'Договор' },
      { key: 'label', title: 'Плащане', render: r => <div>{r.label}<div className="small muted">{r.trigger_stage ? TRIGGER_LABEL[r.trigger_stage] : ''}</div></div> }, { key: 'amount', title: 'Без ДДС', num: true, render: r => fmtMoney(r.amount, cur) },
      { key: 'act', title: '', render: r => can('finance', 'write') ? <button className="sm primary" disabled={busy} onClick={() => run(async () => { await api.post(`/contract-payments/${r.id}/invoice`, {}); reload(); }, 'Фактурата е издадена')}>Издай фактура</button> : null }]} /></Loader></Card>}
    {tab === 'receipts' && <Ledger kind="receipt" firm={firm} />}
    {tab === 'expenses' && <><Ledger kind="expense" firm={firm} /><IncomingFiles firm={firm} /></>}
    {tab === 'requests' && <Requests />}
    {tab === 'report' && <Loader state={sum}>{sum.data && <>
      {!firm && sum.data.byFirm?.length > 1 && <Card title="По фирми" pad={false}><Table rows={sum.data.byFirm} empty={<Empty title="Няма движения" />} cols={[
        { key: 'firm_code', title: 'Фирма', width: 70, render: r => <FirmChip code={r.firm_code} name={r.firm_name} /> }, { key: 'firm_name', title: 'Име' },
        { key: 'invoiced', title: 'Фактурирано', num: true, render: r => fmtMoney(r.invoiced, cur) }, { key: 'received', title: 'Получено', num: true, render: r => fmtMoney(r.received, cur) },
        { key: 'expenses', title: 'Разходи', num: true, render: r => fmtMoney(r.expenses, cur) }, { key: 'margin', title: 'Марж', num: true, render: r => fmtMoney(r.margin, cur) }]} /></Card>}
      <Card title="По работодатели" pad={false}><Table rows={sum.data.byEmployer} empty={<Empty title="Още няма движения" />} cols={[
        { key: 'name', title: 'Работодател' }, { key: 'contracted', title: 'Договорено', num: true, render: r => fmtMoney(r.contracted, cur) }, { key: 'invoiced', title: 'Фактурирано', num: true, render: r => fmtMoney(r.invoiced, cur) },
        { key: 'received', title: 'Получено', num: true, render: r => fmtMoney(r.received, cur) }, { key: 'receivable', title: 'Дължи', num: true, render: r => fmtMoney(r.receivable, cur) },
        { key: 'overdue_amount', title: 'Просрочено', num: true, render: r => r.overdue_amount ? <b className="bad">{fmtMoney(r.overdue_amount, cur)}</b> : '—' }, { key: 'margin', title: 'Марж', num: true, render: r => fmtMoney(r.margin, cur) }]} /></Card>
      <Card title="По заявки" pad={false}><Table rows={sum.data.byOrder} onRow={r => navigate(`/orders/${r.id}?tab=finance`)} empty={<Empty title="Още няма движения" />} cols={[
        { key: 'code', title: 'Заявка' }, { key: 'employer_name', title: 'Работодател' }, { key: 'contracted', title: 'Договорено', num: true, render: r => fmtMoney(r.contracted, cur) },
        { key: 'received', title: 'Получено', num: true, render: r => fmtMoney(r.received, cur) }, { key: 'expenses', title: 'Разходи', num: true, render: r => fmtMoney(r.expenses, cur) },
        { key: 'margin', title: 'Марж', num: true, render: r => fmtMoney(r.margin, cur) }, { key: 'status', title: '', render: r => <Status value={r.status} /> }]} /></Card>
      <Card title="Разходи по вид" pad={false}><Table rows={sum.data.byCategory} empty={<Empty title="Няма разходи" />} cols={[{ key: 'label', title: 'Вид' }, { key: 'n', title: 'Брой', num: true }, { key: 'amount', title: 'Сума', num: true, render: r => fmtMoney(r.amount, cur) }]} /></Card>
    </>}</Loader>}
  </>;
}
