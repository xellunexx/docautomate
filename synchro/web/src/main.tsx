import React, { useCallback, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './styles.css';
import { api, AuthState } from './api';
import { AuthCtx, ErrorBoundary, Field, Link, RouterProvider, ToastProvider, navigate, useAction, useAuth, useForm, useLoad, usePath } from './ui';
import { Dashboard } from './pages/Dashboard';
import { Orders } from './pages/Orders';
import { OrderCard } from './pages/OrderCard';
import { Contracts } from './pages/Contracts';
import { Accounting } from './pages/Accounting';
import { Messages } from './pages/Messages';
import { Tasks } from './pages/Tasks';
import { CalendarPage } from './pages/CalendarPage';
import { Employers } from './pages/Employers';
import { Management } from './pages/Management';
import { Housing, Issues } from './pages/Care';
import { Access, Notifications, Settings } from './pages/Admin';

type Nav = { to: string; label: string; res?: string; dept?: string; admin?: boolean; master?: boolean; approve?: boolean };
const NAV: (Nav | null)[] = [
  { to: '/', label: 'Табло' }, { to: '/orders', label: 'Заявки', res: 'orders', dept: 'sales' }, { to: '/calendar', label: 'Линеен календар', res: 'calendar' },
  { to: '/messages', label: 'Съобщения', res: 'messages' }, { to: '/tasks', label: 'Задачи', res: 'tasks' }, null,
  { to: '/issues', label: 'Сигнали и замени', res: 'orders', dept: 'recruitment' }, { to: '/housing', label: 'Настаняване', res: 'orders', dept: 'coordination' },
  { to: '/contracts', label: 'Договори', res: 'contracts', dept: 'contracts' }, { to: '/accounting', label: 'Счетоводство', res: 'finance', dept: 'accounting' },
  { to: '/management', label: 'Управител', res: 'approvals', dept: 'management', approve: true }, null,
  { to: '/employers', label: 'Работодатели', res: 'employers' }, { to: '/notifications', label: 'Известия' }, { to: '/settings', label: 'Настройки', admin: true }, { to: '/access', label: 'Фирмен достъп', master: true },
];

function Shell() {
  const { state, reload } = useAuth();
  const user = state.user!;
  const path = usePath().split('?')[0];
  const [open, setOpen] = useState(false);
  const [theme, setTheme] = useState(() => { try { return localStorage.getItem('erp-theme') || 'light'; } catch { return 'light'; } });
  useEffect(() => { document.documentElement.dataset.theme = theme; try { localStorage.setItem('erp-theme', theme); } catch { /* private mode */ } }, [theme]);
  const notes = useLoad<any[]>('/notifications?unread=1', [path]);
  const unread = (notes.data || []).length;
  const dept = state.departments.find(d => d.code === user.department);
  const [q, setQ] = useState('');
  const results = useLoad<any[]>(q.trim().length >= 2 ? '/search?q=' + encodeURIComponent(q.trim()) : null);
  const target: Record<string, (id: number) => string> = { order: id => `/orders/${id}`, employer: id => `/employers?focus=${id}` };
  const kindLabel: Record<string, string> = { order: 'Заявка', employer: 'Работодател' };
  const seg = path.split('/');
  let page: React.ReactNode;
  if (path === '/') page = <Dashboard />;
  else if (seg[1] === 'orders' && seg[2]) page = <OrderCard id={Number(seg[2])} />;
  else if (seg[1] === 'orders') page = <Orders />;
  else if (seg[1] === 'contracts') page = <Contracts />;
  else if (seg[1] === 'accounting') page = <Accounting />;
  else if (seg[1] === 'messages') page = <Messages />;
  else if (seg[1] === 'tasks') page = <Tasks />;
  else if (seg[1] === 'calendar') page = <CalendarPage />;
  else if (seg[1] === 'employers') page = <Employers />;
  else if (seg[1] === 'issues') page = <Issues />;
  else if (seg[1] === 'housing') page = <Housing />;
  else if (seg[1] === 'management') page = <Management />;
  else if (seg[1] === 'notifications') page = <Notifications onChange={notes.reload} />;
  else if (seg[1] === 'access') page = user.is_master ? <Access /> : <div className="card"><div className="empty"><b>Само за главния администратор</b>Достъпът между фирмите се управлява от главния администратор.</div></div>;
  else if (seg[1] === 'settings') page = user.role === 'admin' ? <Settings /> : <div className="card"><div className="empty"><b>Само за администратори</b>Настройките, потребителите и правата се управляват от администратор.</div></div>;
  else page = <div className="card"><div className="empty"><b>Няма такава страница</b><Link to="/">Към таблото</Link></div></div>;

  return <div className="shell">
    <aside className={'side' + (open ? ' open' : '')}>
      <div className="brand">SYNCHRO<small>{state.settings.company_name || 'Офис: заявки, договори, счетоводство'}</small></div>
      <nav className="nav">{NAV.map((n, i) => {
        if (!n) return <div key={i} className="sep" />;
        if (n.admin && user.role !== 'admin') return null;
        if (n.master && !user.is_master) return null;
        if (n.res && !user.perms[n.res]?.[n.approve ? 'approve' : 'read']) return null;
        const c = state.departments.find(d => d.code === n.dept)?.color;
        const active = n.to === '/' ? path === '/' : path.startsWith(n.to);
        return <Link key={n.to} to={n.to} className={active ? 'active' : ''} style={{ ['--c' as any]: c }} onClick={() => setOpen(false)}>
          <span className="dot" />{n.label}{n.to === '/notifications' && unread > 0 && <span className="count">{unread}</span>}</Link>;
      })}</nav>
      <div className="side-foot"><b>{user.full_name}</b>{dept?.name}
        {(state.firms || []).length > 1 && <label className="field" style={{ marginTop: 8 }}><span>Работна фирма</span>
          <select value={state.active_firm_id ?? ''} onChange={async e => { await api.post('/auth/active-firm', { firm_id: Number(e.target.value) }); window.location.reload(); }} aria-label="Работна фирма">
            {(state.firms || []).map(f => <option key={f.id} value={f.id}>{f.code} · {f.name}</option>)}
          </select></label>}
        <div className="row" style={{ marginTop: 8 }}>
          <button className="sm" onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>{theme === 'dark' ? 'Светла тема' : 'Тъмна тема'}</button>
          <button className="sm" onClick={async () => { await api.post('/auth/logout'); await reload(); navigate('/'); }}>Изход</button>
        </div>
        {document.cookie.split('; ').includes('portal=synchro') && <a className="btn sm" style={{ marginTop: 8 }} href="/portal">Към Docautomate / избор</a>}</div>
    </aside>
    <div className="main dept-bar" style={{ ['--dept' as any]: dept?.color }}>
      <div className="topbar">
        <button className="menu-btn sm" onClick={() => setOpen(o => !o)} aria-label="Меню">☰</button>
        <div className="search">
          <input placeholder="Търсене: заявки, работодатели, ЕИК" value={q} onChange={e => setQ(e.target.value)} aria-label="Търсене" />
          {q.trim().length >= 2 && <div className="card" style={{ position: 'absolute', left: 0, right: 0, top: 38, zIndex: 30, maxHeight: 360, overflow: 'auto' }}>
            {(results.data || []).length === 0 ? <div className="empty">Няма резултати</div> : (results.data || []).map((r, i) =>
              <a key={i} style={{ display: 'block', padding: '8px 12px', borderBottom: '1px solid var(--border)', color: 'var(--text)' }} onClick={() => { setQ(''); navigate(target[r.kind](r.ref_id)); }}>
                <span className="badge">{kindLabel[r.kind]}</span> <b>{r.code}</b> {r.title} <span className="muted small">{r.body}</span></a>)}
          </div>}
        </div>
        <span className="spacer" style={{ flex: 1 }} />
        <Link to="/notifications" className="muted">Известия{unread > 0 ? ` (${unread})` : ''}</Link>
      </div>
      <main className="content" onClick={() => open && setOpen(false)}><ErrorBoundary resetKey={path}>{page}</ErrorBoundary></main>
    </div>
  </div>;
}

function Login({ setup }: { setup: boolean }) {
  const { reload } = useAuth();
  const f = useForm({ username: '', password: '', full_name: '', company_name: '' });
  const { run, busy } = useAction();
  const submit = (e: React.FormEvent) => { e.preventDefault(); run(async () => { await api.post(setup ? '/auth/setup' : '/auth/login', f.v); await reload(); }); };
  return <div className="login"><form className="card" onSubmit={submit}><header><h2>Synchro{setup ? ': първоначална настройка' : ''}</h2></header>
    <div className="body form">
      {setup && <div className="alert">Системата е празна. Създайте първия администратор; останалите служители се добавят от „Настройки“.</div>}
      {setup && <Field label="Фирма"><input {...f.bind('company_name')} /></Field>}
      {setup && <Field label="Име и фамилия"><input {...f.bind('full_name')} required /></Field>}
      <Field label="Потребителско име"><input {...f.bind('username')} required autoFocus autoComplete="username" /></Field>
      <Field label={setup ? 'Парола (поне 8 символа)' : 'Парола'}><input type="password" {...f.bind('password')} required minLength={setup ? 8 : 1} autoComplete={setup ? 'new-password' : 'current-password'} /></Field>
      <button className="primary" disabled={busy}>{setup ? 'Създай администратор' : 'Вход'}</button>
    </div></form></div>;
}

function App() {
  const [state, setState] = useState<AuthState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(async () => { try { setState(await api.get<AuthState>('/auth/state')); setError(null); } catch (e: any) { setError(e.message); } }, []);
  useEffect(() => { reload(); const f = () => reload(); window.addEventListener('erp:unauthorized', f); return () => window.removeEventListener('erp:unauthorized', f); }, [reload]);
  if (error) return <div className="login"><div className="alert bad">Няма връзка със сървъра: {error} <button className="sm" onClick={reload}>Опитай отново</button></div></div>;
  if (!state) return <div className="empty">Зареждане…</div>;
  return <AuthCtx.Provider value={{ state, reload }}>{state.user ? <Shell /> : <Login setup={state.needs_setup} />}</AuthCtx.Provider>;
}

createRoot(document.getElementById('root')!).render(<RouterProvider><ToastProvider><App /></ToastProvider></RouterProvider>);
