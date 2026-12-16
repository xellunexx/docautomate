import React, { useEffect, useState } from 'react';
import { api, fmtDateTime } from '../api';
import { Card, DeptBadge, Empty, Field, Loader, Modal, Status, Table, Tabs, navigate, useAction, useAuth, useCan, useForm, useLoad } from '../ui';

import { ROLE_LABEL, RES_LABEL } from '../labels';

export function Notifications({ onChange }: { onChange: () => void }) {
  const [unreadOnly, setUnreadOnly] = useState(false);
  const list = useLoad<any[]>(unreadOnly ? '/notifications?unread=1' : '/notifications', [unreadOnly]);
  const { run } = useAction();
  const unread = (list.data || []).filter(n => !n.is_read).map(n => n.id);
  const mark = (ids: number[]) => run(async () => { await api.post('/notifications/read', { ids }); await list.reload(); onChange(); });
  return <>
    <div className="page-head"><h1>Известия</h1><span className="spacer" />
      <label className="row small" style={{ gap: 4 }}><input type="checkbox" checked={unreadOnly} onChange={e => setUnreadOnly(e.target.checked)} /> само непрочетени</label>
      {unread.length > 0 && <button onClick={() => mark(unread)}>Маркирай всички като прочетени ({unread.length})</button>}</div>
    <div className="alert">Известието казва какво се е случило и води до записа. Самото действие се прави там.</div>
    <Card pad={false}><Loader state={list}>
      <Table rows={list.data || []} onRow={r => { if (!r.is_read) mark([r.id]); if (r.link) navigate(r.link); }} empty={<Empty title="Няма известия" />} cols={[
        { key: 'created_at', title: 'Кога', width: 130, render: r => fmtDateTime(r.created_at) }, { key: 'order_code', title: 'Заявка', width: 120 },
        { key: 'title', title: 'Известие', render: r => <div><div style={{ fontWeight: r.is_read ? 400 : 650 }}>{r.title}</div><div className="muted small">{r.body}</div>
</div> },
        { key: 'author_name', title: 'От', width: 130, render: r => r.author_name || 'система' },
        { key: 'department', title: 'За', render: r => r.department ? <DeptBadge code={r.department} /> : 'лично' },
        { key: 'severity', title: '', render: r => r.severity !== 'info' ? <span className="badge warn">внимание</span> : null }]} />
    </Loader></Card>
  </>;
}

const OVR_PRESETS: Record<string, [number, number, number]> = { none: [0, 0, 0], read: [1, 0, 0], rw: [1, 1, 0], full: [1, 1, 1] };
const presetOf = (o: any) => { const k = `${o.can_read ? 1 : 0}${o.can_write ? 1 : 0}${o.can_approve ? 1 : 0}`;
  return { '000': 'none', '100': 'read', '110': 'rw', '111': 'full' }[k] || 'custom'; };

// Ефективният достъп = роля + изключенията по модули — както го смята сървърът (core.js loadUser).
function EffectiveAccess({ role, rows, preset, ovRaw }: { role: string; rows: any[]; preset: Record<string, string>; ovRaw: Record<string, any> }) {
  const eff = Object.keys(RES_LABEL).map(res => {
    const base = rows.find((r: any) => r.role === role && r.resource === res) || { can_read: 0, can_write: 0, can_approve: 0 };
    const p = preset[res];
    let r = !!base.can_read, w = !!base.can_write, a = !!base.can_approve;
    if (p && p !== 'inherit') {
      if (p === 'custom') { const o = ovRaw[res] || {}; [r, w, a] = [!!o.can_read, !!o.can_write, !!o.can_approve]; }
      else [r, w, a] = OVR_PRESETS[p].map(x => !!x) as any;
    }
    return { res, r, w, a };
  }).filter(x => x.r);
  const lvl = (x: any) => x.a ? 'пълен' : x.w ? 'запис' : 'четене';
  return <div style={{ marginBottom: 10 }}><span className="small muted">Ефективен достъп: </span>
    {eff.length ? eff.map(x => <span key={x.res} className="badge" style={{ marginRight: 4 }}>{RES_LABEL[x.res]} <i className="muted" style={{ fontStyle: 'normal' }}>({lvl(x)})</i></span>)
      : <span className="badge bad">няма достъп до нито един модул</span>}</div>;
}

function UserForm({ initial, onClose, onSaved }: { initial?: any; onClose: () => void; onSaved: () => void }) {
  const f = useForm({ username: '', full_name: '', role: 'sales', phone: '', email: '', password: '', active: 1, ...(initial || {}) });
  const { run, busy } = useAction();
  const [uid, setUid] = useState<number | undefined>(initial?.id);
  const ov = useLoad<any[]>(uid ? `/users/${uid}/overrides` : null);
  const perms = useLoad<any>('/permissions');
  const [preset, setPreset] = useState<Record<string, string>>({});
  const [ovRaw, setOvRaw] = useState<Record<string, any>>({});
  useEffect(() => { if (ov.data) { const p: Record<string, string> = {}, raw: Record<string, any> = {};
    for (const o of ov.data) { p[o.resource] = presetOf(o); raw[o.resource] = o; } setPreset(p); setOvRaw(raw); } }, [ov.data]);
  const ovRows = () => Object.entries(preset).filter(([, p]) => p && p !== 'inherit').map(([res, p]) => {
    const [r, w, a] = p === 'custom' ? [+!!ovRaw[res].can_read, +!!ovRaw[res].can_write, +!!ovRaw[res].can_approve] : OVR_PRESETS[p];
    return { resource: res, can_read: r, can_write: w, can_approve: a };
  });
  const save = () => run(async () => {
    const body: any = { ...f.v, active: !!Number(f.v.active) };
    if (!body.password) delete body.password;
    if (!uid) {
      const r = await api.post<any>('/users', body);
      setUid(r.id);
      const rows = ovRows();
      if (rows.length) await api.put(`/users/${r.id}/overrides`, { rows });
      onSaved(); return; // остава отворено — модулите вече са приложени, остава донастройка при нужда
    }
    await api.patch(`/users/${uid}`, body);
    if (ov.data) await api.put(`/users/${uid}/overrides`, { rows: ovRows() });
    onSaved(); onClose();
  }, 'Потребителят е записан');
  return <Modal wide title={uid ? `Потребител ${f.v.username}` : 'Нов потребител'} onClose={onClose}
    footer={<><button onClick={onClose}>Отказ</button><button className="primary" disabled={busy} onClick={save}>{uid ? 'Запис' : 'Създай и продължи'}</button></>}>
    <div className="form c2">
      <Field label="Потребителско име"><input {...f.bind('username')} disabled={!!uid} autoFocus /></Field>
      <Field label="Име и фамилия"><input {...f.bind('full_name')} /></Field>
      <Field label="Роля (определя отдела и правата)"><select {...f.bind('role')}>{Object.entries(ROLE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
      <Field label="Статус"><select {...f.bind('active')}><option value={1}>Активен</option><option value={0}>Деактивиран</option></select></Field>
      <Field label="Телефон"><input {...f.bind('phone')} /></Field>
      <Field label="Имейл"><input type="email" {...f.bind('email')} /></Field>
      <Field label={uid ? 'Нова парола (празно = без промяна)' : 'Парола (поне 8 символа)'} full><input type="password" {...f.bind('password')} autoComplete="new-password" /></Field>
    </div>
    <div style={{ marginTop: 14 }}>
      <h3 style={{ margin: '0 0 4px' }}>Достъп по модули</h3>
      <div className="muted small" style={{ marginBottom: 8 }}>Ролята определя основния достъп. Тук може да добавите други модули към потребителя или да ограничите част от тях — така един човек покрива няколко звена. Промените важат веднага.</div>
      {perms.data && <EffectiveAccess role={f.v.role} rows={perms.data.rows} preset={preset} ovRaw={ovRaw} />}
      <div style={{ maxHeight: 240, overflow: 'auto' }}><table className="t"><tbody>
        {Object.keys(RES_LABEL).map(res => <tr key={res}><td style={{ width: '55%' }}>{RES_LABEL[res]}</td><td>
          <select value={preset[res] ?? 'inherit'} disabled={!perms.data} onChange={e => setPreset(p => ({ ...p, [res]: e.target.value }))}>
            <option value="inherit">По подразбиране (ролята)</option>
            <option value="none">Без достъп</option>
            <option value="read">Само четене</option>
            <option value="rw">Четене + запис</option>
            <option value="full">Пълен достъп</option>
            {preset[res] === 'custom' && <option value="custom">Персонализирано</option>}
          </select></td></tr>)}
      </tbody></table></div>
    </div>
  </Modal>;
}

function Permissions() {
  const p = useLoad<any>('/permissions');
  const can = useCan();
  const [rows, setRows] = useState<any[]>([]);
  const [role, setRole] = useState('sales');
  const { run, busy } = useAction();
  useEffect(() => { if (p.data) setRows(p.data.rows); }, [p.data]);
  const toggle = (res: string, k: string) => setRows(x => x.map(r => r.role === role && r.resource === res ? { ...r, [k]: r[k] ? 0 : 1 } : r));
  const write = can('settings', 'write') && role !== 'admin';
  return <Card title="Права по роли" actions={<><select style={{ width: 200 }} value={role} onChange={e => setRole(e.target.value)}>{(p.data?.roles || []).map((r: string) => <option key={r} value={r}>{ROLE_LABEL[r] || r}</option>)}</select>
    {write && <button className="primary" disabled={busy} onClick={() => run(async () => { await api.put('/permissions', { rows: rows.filter(r => r.role === role) }); await p.reload(); }, 'Правата са записани')}>Запис</button>}</>} pad={false}>
    <Loader state={p}><div className="table-wrap"><table className="t"><thead><tr><th>Модул</th><th>Четене</th><th>Запис</th><th>Одобрение</th></tr></thead>
      <tbody>{rows.filter(r => r.role === role).map(r => <tr key={r.resource}><td>{RES_LABEL[r.resource] || r.resource}</td>
        {['can_read', 'can_write', 'can_approve'].map(k => <td key={k}><input type="checkbox" checked={!!r[k]} disabled={!write} onChange={() => toggle(r.resource, k)} aria-label={`${RES_LABEL[r.resource]} ${k}`} /></td>)}</tr>)}</tbody></table></div>
      {role === 'admin' && <div className="body muted small">Правата на администратора не се променят.</div>}</Loader>
  </Card>;
}

function Events() {
  const list = useLoad<any[]>('/events');
  const can = useCan();
  const { run } = useAction();
  const [open, setOpen] = useState<any | null>(null);
  return <Card title="Журнал на събитията" actions={<button className="sm" onClick={() => list.reload()}>Обнови</button>} pad={false}><Loader state={list}>
    <Table rows={list.data || []} onRow={setOpen} empty={<Empty title="Няма събития">Събитие се записва при всяка значима промяна.</Empty>} cols={[
      { key: 'id', title: '#', width: 50 }, { key: 'ts', title: 'Кога', render: r => fmtDateTime(r.ts) }, { key: 'type', title: 'Събитие', render: r => <span className="mono">{r.type}</span> },
      { key: 'order_code', title: 'Заявка' }, { key: 'origin_module', title: 'Източник' }, { key: 'user_name', title: 'Потребител' },
      { key: 'status', title: 'Обработка', render: r => <Status value={r.status} /> }, { key: 'attempts', title: 'Опити', num: true },
      { key: 'act', title: '', render: r => r.status === 'failed' && can('events', 'write') ? <button className="sm" onClick={e => { e.stopPropagation(); run(async () => { await api.post(`/events/${r.id}/retry`); await list.reload(); }, 'Събитието е върнато за обработка'); }}>Повтори</button> : null }]} />
    {open && <Modal wide title={`Събитие #${open.id} · ${open.type}`} onClose={() => setOpen(null)}>
      <dl className="dl"><dt>Заявка</dt><dd>{open.order_code || '—'}</dd><dt>Източник</dt><dd>{open.origin_module}</dd><dt>Потребител</dt><dd>{open.user_name || 'система'}</dd><dt>Време</dt><dd>{fmtDateTime(open.ts)}</dd>
        <dt>Засегнати модули</dt><dd>{JSON.parse(open.affected_modules || '[]').join(', ') || '—'}</dd><dt>Одобрение</dt><dd>{open.approval_status || 'не се изисква'}</dd>
        <dt>Статус</dt><dd><Status value={open.status} /> {open.last_error && <span className="badge bad">{open.last_error}</span>}</dd>
        <dt>Предишна стойност</dt><dd className="mono pre">{open.prev_value || '—'}</dd><dt>Нова стойност</dt><dd className="mono pre">{open.new_value || '—'}</dd></dl>
      <h3 style={{ marginTop: 14 }}>Извършени операции</h3>
      <table className="t"><thead><tr><th>Операция</th><th>Резултат</th><th>Детайли</th></tr></thead><tbody>{JSON.parse(open.effects || '[]').map((f: any, i: number) =>
        <tr key={i}><td className="mono">{f.handler}</td><td><span className={'badge ' + (f.status === 'ok' ? 'ok' : 'bad')}>{f.status === 'ok' ? 'изпълнена' : 'грешка'}</span></td><td className="mono pre">{f.result}</td></tr>)}</tbody></table>
    </Modal>}
  </Loader></Card>;
}

function Method() {
  const st = useLoad<any[]>('/stage-templates');
  const { state, reload } = useAuth();
  const [rows, setRows] = useState<any[]>([]);
  const { run, busy } = useAction();
  useEffect(() => { if (st.data) setRows(st.data); }, [st.data]);
  const set = (i: number, k: string, v: string) => setRows(x => x.map((r, j) => j === i ? { ...r, [k]: v } : r));
  return <Card title="Методика: етапи и дни по вид" pad={false} actions={<button className="primary" disabled={busy} onClick={() => run(async () => { st.setData(await api.put('/stage-templates', { rows })); await reload(); }, 'Методиката е записана')}>Запис</button>}>
    <Loader state={st}><div className="table-wrap"><table className="t"><thead><tr><th>Етап</th><th>Отдел</th><th className="num">Единно / Виза Д</th><th className="num">Сезонна</th><th className="num">Удължаване</th></tr></thead>
      <tbody>{rows.map((r, i) => <tr key={r.code}><td><input value={r.name} onChange={e => set(i, 'name', e.target.value)} aria-label="Етап" /></td><td><DeptBadge code={r.department} /></td>
        {['days_single', 'days_season', 'days_extension'].map(k => <td key={k}><input type="number" min="0" style={{ width: 80 }} value={r[k]} onChange={e => set(i, k, e.target.value)} aria-label={k} /></td>)}</tr>)}</tbody></table></div>
      <div className="body small muted">0 дни = етапът не се прилага за този вид. Промяната важи за новите заявки и за „Нов график“. Видове: {Object.values(state.visa_types).join(', ')}.</div></Loader>
  </Card>;
}

export function Access() {
  const grants = useLoad<any[]>('/access/grants');
  const firms = useLoad<any[]>('/access/firms');
  const { run, busy } = useAction();
  const [draft, setDraft] = useState<Record<number, { firm_ids: number[]; primary_firm_id: number | null }>>({});
  useEffect(() => {
    if (!grants.data) return;
    setDraft(Object.fromEntries(grants.data.map(u => [u.id, { firm_ids: (u.firms || []).map((f: any) => f.firm_id), primary_firm_id: u.primary_firm_id ?? (u.firms?.[0]?.firm_id ?? null) }])));
  }, [grants.data]);
  const toggle = (uid: number, firmId: number) => setDraft(d => {
    const cur = d[uid] || { firm_ids: [], primary_firm_id: null };
    const firm_ids = cur.firm_ids.includes(firmId) ? cur.firm_ids.filter(x => x !== firmId) : [...cur.firm_ids, firmId].sort((a, b) => a - b);
    return { ...d, [uid]: { firm_ids, primary_firm_id: firm_ids.includes(cur.primary_firm_id as number) ? cur.primary_firm_id : firm_ids[0] ?? null } };
  });
  const primary = (uid: number, firmId: number) => setDraft(d => ({ ...d, [uid]: { ...(d[uid] || { firm_ids: [] }), primary_firm_id: firmId } }));
  const save = (u: any) => run(async () => {
    const d = draft[u.id] || { firm_ids: [], primary_firm_id: null };
    await api.put(`/access/grants/${u.id}`, d);
    await grants.reload();
  }, `Достъпът на ${u.full_name} е записан`);
  return <>
    <div className="page-head"><h1>Фирмен достъп</h1><span className="spacer" /><button className="sm" onClick={() => { grants.reload(); firms.reload(); }}>Обнови</button></div>
    <div className="alert">Достъпът между фирмите е изключение, не норма. Само главният администратор го дава или отнема; всяка промяна пази кой и кога я е направил.</div>
    <Card pad={false}><Loader state={grants.data ? firms : grants}>
      <div className="table-wrap"><table className="t"><thead><tr><th>Потребител</th><th>Роля</th>{(firms.data || []).map((f: any) => <th key={f.id}>{f.code}<div className="small muted">{f.name}</div></th>)}<th>Основна</th><th>Одит</th><th></th></tr></thead>
        <tbody>{(grants.data || []).map(u => {
          const d = draft[u.id] || { firm_ids: [], primary_firm_id: null };
          return <tr key={u.id}>
            <td><b>{u.full_name}</b><div className="small muted">{u.username}{u.is_master ? ' · главен администратор' : ''}</div></td>
            <td>{ROLE_LABEL[u.role] || u.role}<div>{u.active ? <span className="badge ok">активен</span> : <span className="badge">неактивен</span>}</div></td>
            {(firms.data || []).map((f: any) => <td key={f.id}><input type="checkbox" checked={d.firm_ids.includes(f.id)} onChange={() => toggle(u.id, f.id)} aria-label={`${u.username} ${f.code}`} /></td>)}
            <td><select value={d.primary_firm_id ?? ''} onChange={e => primary(u.id, Number(e.target.value))} aria-label="Основна фирма">
              {!d.firm_ids.length && <option value="">—</option>}{d.firm_ids.map(id => { const f = (firms.data || []).find((x: any) => x.id === id); return <option key={id} value={id}>{f?.code || id}</option>; })}</select></td>
            <td className="small muted">{(u.firms || []).map((f: any) => <div key={f.firm_id}>{f.code}: {f.granted_by_name || '—'} · {fmtDateTime(f.granted_at)}</div>)}</td>
            <td><button className="primary sm" disabled={busy} onClick={() => save(u)}>Запис</button></td>
          </tr>;
        })}</tbody></table></div>
    </Loader></Card>
  </>;
}

export function Settings() {
  const { state, reload } = useAuth();
  const can = useCan();
  const [tab, setTab] = useState('users');
  const users = useLoad<any[]>('/users');
  const [edit, setEdit] = useState<any | null>(null);
  const f = useForm({ company_name: '', currency: 'EUR', vat_pct: '20', payment_approval_limit: '500', payment_term_days: '7', plan_advance_pct: '30', plan_permits_pct: '40', plan_arrival_pct: '30', needed_by_warn_days: '14', docautomate_url: '', ...state.settings });
  const { run, busy } = useAction();
  return <>
    <div className="page-head"><h1>Настройки</h1><span className="spacer" />{tab === 'users' && <button className="primary" onClick={() => setEdit({})}>Нов потребител</button>}</div>
    <Tabs tabs={[['users', 'Потребители'], ['perms', 'Права'], ['company', 'Фирма и параметри'], ['method', 'Методика'], ...(can('events') ? [['events', 'Журнал'] as [string, string]] : [])]} value={tab} onChange={setTab} />
    {tab === 'users' && <Card pad={false}><Loader state={users}><Table rows={users.data || []} onRow={setEdit} cols={[
      { key: 'full_name', title: 'Име' }, { key: 'username', title: 'Потребител' }, { key: 'role', title: 'Роля', render: r => ROLE_LABEL[r.role] || r.role },
      { key: 'department', title: 'Отдел', render: r => <DeptBadge code={r.department} /> }, { key: 'phone', title: 'Телефон' }, { key: 'email', title: 'Имейл' },
      { key: 'active', title: 'Статус', render: r => r.active ? <span className="badge ok">активен</span> : <span className="badge">деактивиран</span> }]} /></Loader></Card>}
    {tab === 'perms' && <Permissions />}
    {tab === 'method' && <Method />}
    {tab === 'events' && <Events />}
    {tab === 'company' && <Card title="Фирма и параметри" actions={<button className="primary" disabled={busy} onClick={() => run(async () => { await api.put('/settings', f.v); await reload(); }, 'Настройките са записани')}>Запис</button>}>
      <div className="form c3">
        <Field label="Фирма" full><input {...f.bind('company_name')} /></Field>
        <Field label="Валута"><input {...f.bind('currency')} /></Field>
        <Field label="ДДС %"><input type="number" step="0.1" {...f.bind('vat_pct')} /></Field>
        <Field label="Срок за плащане на фактура (дни)"><input type="number" min="0" {...f.bind('payment_term_days')} /></Field>
        <Field label="Аванс при подписване %"><input type="number" step="1" {...f.bind('plan_advance_pct')} /></Field>
        <Field label="При разрешения %"><input type="number" step="1" {...f.bind('plan_permits_pct')} /></Field>
        <Field label="При пристигане %"><input type="number" step="1" {...f.bind('plan_arrival_pct')} /></Field>
        <Field label="Плащания над тази сума чакат управителя"><input type="number" min="0" {...f.bind('payment_approval_limit')} /></Field>
        <Field label="Напомняне за срока на работниците (дни преди)"><input type="number" min="0" {...f.bind('needed_by_warn_days')} /></Field>
        <Field label="Адрес на Docautomate (за линк към профила)"><input {...f.bind('docautomate_url')} /></Field>
      </div></Card>}
    {edit && <UserForm initial={edit.id ? edit : undefined} onClose={() => setEdit(null)} onSaved={users.reload} />}
  </>;
}
