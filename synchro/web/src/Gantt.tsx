// Линеен график на заявката: един ред на етап, седмици отгоре; светло райе = първоначален план, цвят = текущ план.
import React from 'react';
import { fmtDate } from './api';
import { DeptBadge, Progress } from './ui';

const DAY = 86400000;
const iso = (t: number) => new Date(t).toISOString().slice(0, 10);
const MONTHS = ['яну', 'фев', 'мар', 'апр', 'май', 'юни', 'юли', 'авг', 'сеп', 'окт', 'ное', 'дек'];
const monday = (s: string) => { const t = Date.parse(s + 'T00:00:00Z'); const wd = (new Date(t).getUTCDay() + 6) % 7; return t - wd * DAY; };

export function Gantt({ items, deadline, onEdit }: { items: any[]; deadline?: string | null; onEdit?: (s: any) => void }) {
  const today = iso(Date.now());
  const dates = items.flatMap(s => [s.start_date, s.end_date, s.baseline_start, s.baseline_end]).filter(Boolean) as string[];
  dates.push(today); if (deadline) dates.push(deadline);
  const lo = monday(dates.reduce((a, b) => a < b ? a : b)), hi = Date.parse(dates.reduce((a, b) => a > b ? a : b) + 'T00:00:00Z');
  const weeks = Array.from({ length: Math.min(160, Math.floor((hi - lo) / (7 * DAY)) + 1) }, (_, i) => lo + i * 7 * DAY);
  const months: { label: string; span: number }[] = [];
  for (const w of weeks) { const d = iso(w); const m = `${MONTHS[Number(d.slice(5, 7)) - 1]} ${d.slice(2, 4)}`; if (months.at(-1)?.label === m) months.at(-1)!.span++; else months.push({ label: m, span: 1 }); }
  const hit = (w: number, a?: string, b?: string) => !!a && !!b && Date.parse(a + 'T00:00:00Z') < w + 7 * DAY && Date.parse(b + 'T00:00:00Z') >= w;
  const inWeek = (w: number, d?: string | null) => !!d && hit(w, d, d);
  return <div className="gantt-x"><table className="gx">
    <thead>
      <tr><th rowSpan={2} className="c-no">№</th><th rowSpan={2} className="c-name">Етап</th><th rowSpan={2}>Отдел</th><th rowSpan={2}>Дни</th><th rowSpan={2}>Начало</th><th rowSpan={2}>Край</th>
        {months.map((m, i) => <th key={i} colSpan={m.span} className="c-month">{m.label}</th>)}{onEdit && <th rowSpan={2} />}</tr>
      <tr>{weeks.map(w => <th key={w} className={'c-day' + (inWeek(w, today) ? ' today' : '')} title={`седмица от ${fmtDate(iso(w))}`}>{Number(iso(w).slice(8))}</th>)}</tr>
    </thead>
    <tbody>{items.map((s, i) => {
      const late = s.late_days > 0;
      return <tr key={s.id}>
        <td className="c-no muted">{i + 1}</td>
        <td className="c-name"><div>{s.name}</div>
          <div className="small">{s.done ? <span className="badge ok">готово</span> : late ? <span className="badge bad">закъснение {s.late_days} дн.</span> : null}
            {s.slip_days ? <span className="muted"> {s.slip_days > 0 ? `+${s.slip_days}` : s.slip_days} дн. спрямо плана</span> : null}</div>
          {!s.done && s.pct > 0 ? <div className="row" style={{ flexWrap: 'nowrap', marginTop: 2 }}><Progress pct={s.pct} tone={late ? 'bad' : undefined} /><span className="small num">{s.pct}%</span></div> : null}
          {s.note ? <div className="small muted" style={{ whiteSpace: 'pre-wrap' }}>{s.note}</div> : null}</td>
        <td><DeptBadge code={s.department} /></td>
        <td className="num">{s.duration_days ?? ''}</td><td className="nowrap small">{fmtDate(s.start_date)}</td><td className="nowrap small">{fmtDate(s.end_date)}</td>
        {weeks.map(w => {
          const on = hit(w, s.start_date, s.end_date), base = hit(w, s.baseline_start, s.baseline_end);
          return <td key={w} className={'c-cell' + (on ? (s.done ? ' on done' : late ? ' on late' : ' on') : '') + (base && !on ? ' base' : '') + (inWeek(w, today) ? ' today' : '') + (inWeek(w, deadline) ? ' deadline' : '')}
            title={on ? `${s.name}: ${fmtDate(s.start_date)} – ${fmtDate(s.end_date)}` : base ? 'първоначален план' : undefined} />;
        })}
        {onEdit && <td><button className="ghost sm" onClick={() => onEdit(s)} aria-label={`Промени ${s.name}`}>✎</button></td>}
      </tr>;
    })}</tbody>
  </table>
  <div className="small muted" style={{ padding: '6px 8px' }}>Една колона = една седмица · райе = първоначален план · <span className="gx-key late" /> закъснение · червена линия = нужни до · синя = днес</div>
  </div>;
}
