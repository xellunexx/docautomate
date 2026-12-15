// Съобщения: разговор по всяка заявка и общ канал; @име известява човека; от съобщение става задача.
import React, { useEffect, useRef, useState } from 'react';
import { api, fmtDateTime } from '../api';
import { Card, DeptBadge, Empty, Link, Loader, useAction, useCan, useLoad, useMessages, usePath, useUser } from '../ui';
import { TaskForm } from './Tasks';

const withMentions = (s: string) => s.split(/(@[\p{L}\p{N}_.-]+)/u).map((p, i) => p.startsWith('@') ? <span key={i} className="at">{p}</span> : p);

export function Thread({ orderId }: { orderId: number | null }) {
  const url = orderId ? `/orders/${orderId}/messages` : '/messages?channel=general';
  const list = useLoad<any[]>(url, [url]);
  const people = useLoad<any[]>('/people');
  const paged = useMessages(orderId || 0, list.data);
  const rows = orderId ? paged.rows : list.data || [];
  const user = useUser(), can = useCan();
  const [body, setBody] = useState('');
  const [task, setTask] = useState<any | null>(null);
  const { run, busy } = useAction();
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ block: 'nearest' }); }, [rows.length]);
  const send = () => run(async () => { await api.post('/messages', { order_id: orderId, body }); setBody(''); await list.reload(); });
  const word = body.match(/@([\p{L}\p{N}_.-]*)$/u)?.[1];
  const hints = word != null ? (people.data || []).filter(p => p.username.toLowerCase().startsWith(word.toLowerCase()) && p.id !== user.id).slice(0, 6) : [];
  return <Loader state={list}>
    {orderId && paged.older}
    <div className="thread">{rows.length === 0 ? <Empty title="Още няма съобщения">Пишете тук всичко по заявката. С @потребител известявате колега.</Empty> : rows.map(m =>
      <div key={m.id} className={'msg' + (m.author_id === user.id ? ' mine' : '')}>
        <div className="who"><b>{m.author_name || 'система'}</b><DeptBadge code={m.author_department} /><span>{fmtDateTime(m.created_at)}</span><span className="spacer" style={{ flex: 1 }} />
          {can('tasks', 'write') && <a className="small" onClick={() => setTask({ title: m.body.slice(0, 80), description: m.body, source_message_id: m.id, order_id: orderId })}>→ задача</a>}</div>
        <div className="text">{withMentions(m.body)}</div>
        {m.document_version_id && <a className="small" href={`/api/documents/${m.document_version_id}/file`} target="_blank" rel="noreferrer">📎 {m.document_title}</a>}
      </div>)}<div ref={end} /></div>
    {can('messages', 'write') && <div className="composer">
      <div style={{ flex: 1, position: 'relative' }}>
        <textarea value={body} onChange={e => setBody(e.target.value)} placeholder="Съобщение… (@потребител за известие, Ctrl+Enter за изпращане)" aria-label="Съобщение" style={{ width: '100%' }}
          onKeyDown={e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && body.trim()) send(); }} />
        {hints.length > 0 && <div className="card" style={{ position: 'absolute', bottom: '100%', left: 0, zIndex: 5, minWidth: 220 }}>{hints.map(p =>
          <a key={p.id} style={{ display: 'block', padding: '6px 10px' }} onClick={() => setBody(b => b.replace(/@[\p{L}\p{N}_.-]*$/u, '@' + p.username + ' '))}>@{p.username} <span className="muted small">{p.full_name}</span></a>)}</div>}
      </div>
      <button className="primary" disabled={busy || !body.trim()} onClick={send}>Изпрати</button>
    </div>}
    {task && <TaskForm initial={task} onClose={() => setTask(null)} onSaved={() => setTask(null)} />}
  </Loader>;
}

export function Messages() {
  const path = usePath();
  const sel = new URLSearchParams(path.split('?')[1] || '').get('order');
  const inbox = useLoad<any[]>('/messages', [path]);
  const user = useUser();
  const current = sel === null ? 'general' : sel;
  const rows = inbox.data || [];
  const items = user.role === 'agent' ? rows : [...(rows.some(r => r.order_id == null) ? [] : [{ order_id: null, title: 'Общ канал', count: 0 }]), ...rows];
  return <>
    <div className="page-head"><h1>Съобщения</h1></div>
    <div className="grid2" style={{ gridTemplateColumns: 'minmax(240px, 1fr) 2fr' }}>
      <Card pad={false} title="Разговори"><Loader state={inbox}><div className="inbox">{items.length === 0 ? <Empty title="Няма разговори" /> : items.map((r: any) => {
        const key = r.order_id == null ? 'general' : String(r.order_id);
        return <Link key={key} to={r.order_id == null ? '/messages' : `/messages?order=${r.order_id}`} className={key === current ? 'active' : ''}>
          <div className="row"><b>{r.order_code || 'Общ канал'}</b>{r.mentioned && <span className="badge warn">@вас</span>}<span className="spacer" /><span className="small muted">{r.last_at ? fmtDateTime(r.last_at) : ''}</span></div>
          <div className="small">{r.title}</div>{r.last_body && <div className="small muted" style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{r.last_author}: {r.last_body}</div>}
        </Link>; })}</div></Loader></Card>
      <Card title={current === 'general' ? 'Общ канал' : <span>{rows.find(r => String(r.order_id) === current)?.order_code} · <Link to={`/orders/${current}`}>картон на заявката</Link></span>}>
        {current === 'general' && user.role === 'agent' ? <Empty title="Изберете заявка" /> : <Thread key={current} orderId={current === 'general' ? null : Number(current)} />}
      </Card>
    </div>
  </>;
}
