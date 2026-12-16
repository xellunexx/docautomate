// Линеен календар на всички активни заявки: по един ред на заявка, етапите като ленти по седмици; отдолу срокове, плащания, задачи.
import React, { useState } from 'react';
import { fmtDate } from '../api';
import { Card, DeptBadge, Empty, Link, Loader, useAuth, useLoad } from '../ui';
import { LaneCalendar } from '../Calendar';

const DAY = 86400000;
const iso = (t: number) => new Date(t).toISOString().slice(0, 10);
const monday = (s: string) => { const t = Date.parse(s + 'T00:00:00Z'); return t - ((new Date(t).getUTCDay() + 6) % 7) * DAY; };
const MONTHS = ['яну', 'фев', 'мар', 'апр', 'май', 'юни', 'юли', 'авг', 'сеп', 'окт', 'ное', 'дек'];

export function CalendarPage() {
  const { state } = useAuth();
  const [months, setMonths] = useState(6);
  const today = iso(Date.now());
  const from = iso(Date.now() - 30 * DAY), to = iso(Date.now() + months * 30 * DAY);
  const url = `/calendar?from=${from}&to=${to}`;
  const cal = useLoad<any>(url, [url]);
  const color = (d: string) => state.departments.find(x => x.code === d)?.color || '#888';
  const weeks: number[] = []; for (let w = monday(from); w <= Date.parse(to + 'T00:00:00Z'); w += 7 * DAY) weeks.push(w);
  const heads: { label: string; span: number }[] = [];
  for (const w of weeks) { const d = iso(w), m = `${MONTHS[Number(d.slice(5, 7)) - 1]} ${d.slice(2, 4)}`; if (heads.at(-1)?.label === m) heads.at(-1)!.span++; else heads.push({ label: m, span: 1 }); }
  const hit = (w: number, a: string, b: string) => Date.parse(a + 'T00:00:00Z') < w + 7 * DAY && Date.parse(b + 'T00:00:00Z') >= w;
  return <>
    <div className="page-head"><h1>Линеен календар</h1><span className="spacer" />
      <select style={{ width: 160 }} value={months} onChange={e => setMonths(Number(e.target.value))} aria-label="Период"><option value={3}>3 месеца напред</option><option value={6}>6 месеца напред</option><option value={12}>12 месеца напред</option></select></div>
    <Card title="Всички активни заявки" pad={false}><Loader state={cal}>{(cal.data?.rows || []).length === 0 ? <Empty title="Няма активни заявки" /> :
      <div className="gantt-x"><table className="gx"><thead>
        <tr><th rowSpan={2} className="c-name">Заявка</th><th rowSpan={2}>Нужни до</th>{heads.map((h, i) => <th key={i} colSpan={h.span} className="c-month">{h.label}</th>)}</tr>
        <tr>{weeks.map(w => <th key={w} className={'c-day' + (hit(w, today, today) ? ' today' : '')}>{Number(iso(w).slice(8))}</th>)}</tr></thead>
        <tbody>{cal.data.rows.map((r: any) => <tr key={r.order.id}>
          <td className="c-name"><Link to={`/orders/${r.order.id}?tab=plan`}>{r.order.code}</Link> {r.order.title}<div className="small muted">{r.order.employer_name} · {r.order.workers_needed} р.</div></td>
          <td className="nowrap small">{fmtDate(r.order.needed_by)}</td>
          {weeks.map(w => { const s = r.items.find((i: any) => hit(w, i.start_date, i.end_date));
            const need = r.order.needed_by && hit(w, r.order.needed_by, r.order.needed_by);
            return <td key={w} className={'c-cell' + (hit(w, today, today) ? ' today' : '') + (need ? ' deadline' : '')} title={s ? `${s.name}: ${fmtDate(s.start_date)} – ${fmtDate(s.end_date)}${s.late_days ? ` · закъснение ${s.late_days} дн.` : ''}` : undefined}
              style={s ? { background: s.done ? 'var(--ok-soft)' : s.late_days ? 'var(--bad-soft)' : `color-mix(in srgb, ${color(s.department)} 30%, transparent)` } : undefined} />; })}
        </tr>)}</tbody></table>
        <div className="small muted row" style={{ padding: '6px 8px' }}>Цветът е отделът, който е на ход: {state.departments.filter(d => d.code !== 'partners').map(d => <DeptBadge key={d.code} code={d.code} />)} · зелено = готово · червено = закъснение</div>
      </div>}</Loader></Card>
    <LaneCalendar url={url} title="Срокове, плащания и задачи" />
  </>;
}
