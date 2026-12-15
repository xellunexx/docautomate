import React from 'react';
import { fmtDate, fmtMoney } from '../api';
import { Card, DeptBadge, Empty, Kpi, Link, Loader, Table, navigate, useCan, useCurrency, useLoad } from '../ui';

export function Dashboard() {
  const d = useLoad<any>('/dashboard');
  const can = useCan(), cur = useCurrency();
  const x = d.data;
  return <>
    <div className="page-head"><h1>Табло</h1><span className="spacer" />{can('orders', 'write') && <button className="primary" onClick={() => navigate('/orders?new=1')}>Нова заявка</button>}</div>
    <Loader state={d}>{x && <>
      <div className="kpis">
        <Kpi label="Активни заявки" value={x.orders} sub={`${x.workers_needed} работници общо`} />
        <Kpi label="Чакат моя отдел" value={x.my_department.length} />
        <Kpi label="Закъснели етапи" value={x.late.length} tone={x.late.length ? 'bad' : 'ok'} />
        <Kpi label="Моите задачи" value={x.tasks.length} />
        {x.approvals != null && <Kpi label="За одобрение" value={x.approvals} tone={x.approvals ? 'warn' : undefined} sub={<Link to="/management">отвори</Link>} />}
        {x.money && <Kpi label="Вземания" value={fmtMoney(x.money.receivable, cur)} sub={x.money.overdue_amount ? `просрочени ${fmtMoney(x.money.overdue_amount, cur)}` : 'няма просрочени'} tone={x.money.overdue_amount ? 'bad' : undefined} />}
        {x.money && <Kpi label="За фактуриране" value={fmtMoney(x.money.to_invoice, cur)} sub="по подписани договори" />}
      </div>
      <div className="grid2">
        <Card title={`Чака моя отдел (${x.my_department.length})`} pad={false}>
          <Table rows={x.my_department} onRow={r => navigate(`/orders/${r.id}`)} empty={<Empty title="Няма заявки, които чакат вашия отдел" />} cols={[
            { key: 'code', title: 'Заявка', width: 120 }, { key: 'title', title: 'Какво', render: r => <div>{r.title}<div className="small muted">{r.employer_name}</div></div> },
            { key: 'stage', title: 'Етап' }, { key: 'needed_by', title: 'Нужни до', render: r => fmtDate(r.needed_by) }]} />
        </Card>
        <Card title="Моите задачи" pad={false} actions={<Link to="/tasks">всички</Link>}>
          <Table rows={x.tasks} onRow={r => navigate(r.order_id ? `/orders/${r.order_id}?tab=tasks&focus=${r.id}` : '/tasks')} empty={<Empty title="Няма отворени задачи" />} cols={[
            { key: 'title', title: 'Задача', render: r => <div>{r.title}{r.priority === 'high' && <span className="badge bad" style={{ marginLeft: 6 }}>спешно</span>}<div className="small muted">{r.order_code || 'без заявка'}</div></div> },
            { key: 'due_date', title: 'Срок', render: r => <span className={r.due_date && r.due_date < new Date().toISOString().slice(0, 10) ? 'badge bad' : ''}>{fmtDate(r.due_date)}</span> }]} />
        </Card>
        <Card title="Закъснели етапи" pad={false}>
          <Table rows={x.late} onRow={r => navigate(`/orders/${r.order_id}?tab=plan`)} empty={<Empty title="Всичко е по план" />} cols={[
            { key: 'order_code', title: 'Заявка', width: 120 }, { key: 'name', title: 'Етап' }, { key: 'department', title: 'Отдел', render: r => <DeptBadge code={r.department} /> },
            { key: 'end_date', title: 'Трябваше до', render: r => fmtDate(r.end_date) }]} />
        </Card>
        <Card title="Работниците трябват скоро" pad={false}>
          <Table rows={x.soon} onRow={r => navigate(`/orders/${r.id}`)} empty={<Empty title="Няма близки срокове" />} cols={[
            { key: 'code', title: 'Заявка', width: 120 }, { key: 'title', title: 'Какво' }, { key: 'stage', title: 'Етап сега' },
            { key: 'needed_by', title: 'Нужни до', render: r => <span>{fmtDate(r.needed_by)} {r.late && <span className="badge bad">планът не стига</span>}</span> }]} />
        </Card>
        {x.overdue && x.overdue.length > 0 && <Card title="Просрочени фактури" pad={false}>
          <Table rows={x.overdue} onRow={r => navigate(`/accounting?focus=${r.id}`)} cols={[
            { key: 'doc_no', title: '№' }, { key: 'employer_name', title: 'Работодател' }, { key: 'due_date', title: 'Падеж', render: r => fmtDate(r.due_date) },
            { key: 'open', title: 'Дължи', num: true, render: r => fmtMoney(r.open, cur) }]} />
        </Card>}
      </div>
    </>}</Loader>
  </>;
}
