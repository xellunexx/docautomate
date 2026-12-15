import React, { useState } from 'react';
import { api } from '../api';
import { Card, Empty, Field, Loader, Modal, Table, useAction, useCan, useFilter, useFocus, useForm, useLoad } from '../ui';

function EmployerForm({ initial, onClose, onSaved }: { initial?: any; onClose: () => void; onSaved: () => void }) {
  const f = useForm({ name: '', eik: '', vat_no: '', mol: '', contact_person: '', phone: '', email: '', address: '', notes: '', ...(initial || {}) });
  const { run, busy } = useAction();
  const save = () => run(async () => { if (initial?.id) await api.patch(`/employers/${initial.id}`, f.v); else await api.post('/employers', f.v); onSaved(); onClose(); }, 'Записано');
  return <Modal title={initial?.id ? initial.name : 'Нов работодател'} onClose={onClose} footer={<><button onClick={onClose}>Отказ</button><button className="primary" disabled={busy} onClick={save}>Запис</button></>}>
    <div className="form c2">
      <Field label="Име на фирмата" full><input {...f.bind('name')} autoFocus /></Field>
      <Field label="ЕИК"><input {...f.bind('eik')} inputMode="numeric" /></Field><Field label="ДДС №"><input {...f.bind('vat_no')} /></Field>
      <Field label="Управител (МОЛ)"><input {...f.bind('mol')} /></Field><Field label="Лице за контакт"><input {...f.bind('contact_person')} /></Field>
      <Field label="Телефон"><input {...f.bind('phone')} /></Field><Field label="Имейл"><input type="email" {...f.bind('email')} /></Field>
      <Field label="Адрес" full><input {...f.bind('address')} /></Field>
      <Field label="Бележки" full><textarea rows={3} {...f.bind('notes')} /></Field>
    </div></Modal>;
}

function ImportFromDocautomate({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const list = useLoad<any>('/docautomate/employers');
  const [sel, setSel] = useState<string[]>([]);
  const { run, busy } = useAction();
  const rows = (list.data?.rows || []).filter((r: any) => r.eik && !r.in_erp);
  return <Modal wide title="Работодатели от Docautomate" onClose={onClose} footer={<><button onClick={onClose}>Затвори</button>
    <button className="primary" disabled={busy || !sel.length} onClick={() => run(async () => { const r = await api.post<any>('/docautomate/employers/import', { eiks: sel }); onSaved(); onClose(); return r; }, 'Добавени')}>Добави избраните ({sel.length})</button></>}>
    <Loader state={list}>{list.data && !list.data.available ? <div className="alert">Базата на Docautomate не е намерена на този компютър.</div>
      : <Table rows={rows} empty={<Empty title="Всички работодатели с ЕИК вече са тук" />} cols={[
        { key: 'sel', title: '', width: 30, render: r => <input type="checkbox" aria-label={r.name} checked={sel.includes(r.eik)} onChange={e => setSel(s => e.target.checked ? [...s, r.eik] : s.filter(x => x !== r.eik))} /> },
        { key: 'name', title: 'Име' }, { key: 'eik', title: 'ЕИК' }, { key: 'rep_name', title: 'Представител' }, { key: 'address', title: 'Адрес' }]} />}
    </Loader></Modal>;
}

export function Employers() {
  const list = useLoad<any[]>('/employers');
  const can = useCan(), focus = useFocus();
  const [edit, setEdit] = useState<any | null>(null);
  const [imp, setImp] = useState(false);
  const [q, setQ] = useState('');
  const rows = useFilter(list.data, q, r => [r.name, r.eik, r.mol, r.contact_person, r.phone].join(' '));
  return <>
    <div className="page-head"><h1>Работодатели</h1><span className="spacer" />
      <input style={{ width: 240 }} placeholder="Търси име, ЕИК, телефон" value={q} onChange={e => setQ(e.target.value)} aria-label="Търси работодател" />
      {can('employers', 'write') && <><button onClick={() => setImp(true)}>От Docautomate</button><button className="primary" onClick={() => setEdit({})}>Нов работодател</button></>}</div>
    <Card pad={false}><Loader state={list}><Table rows={rows} focus={focus} onRow={can('employers', 'write') ? setEdit : undefined} empty={<Empty title="Още няма работодатели">Добавете ги ръчно или ги вземете от Docautomate.</Empty>} cols={[
      { key: 'code', title: 'Код', width: 90 }, { key: 'name', title: 'Име' }, { key: 'eik', title: 'ЕИК' }, { key: 'mol', title: 'Управител' },
      { key: 'phone', title: 'Телефон' }, { key: 'email', title: 'Имейл' }, { key: 'active_orders', title: 'Активни заявки', num: true }]} /></Loader></Card>
    {edit && <EmployerForm initial={edit.id ? edit : undefined} onClose={() => setEdit(null)} onSaved={list.reload} />}
    {imp && <ImportFromDocautomate onClose={() => setImp(false)} onSaved={list.reload} />}
  </>;
}
