import { Link } from 'react-router-dom';
import { api } from '../api.js';
import { Card, Empty, ErrorBox, Metric, Pill, Spinner } from '../components/UI.jsx';
import { fmtTime, short, usePoll } from '../hooks.js';

const FLOW = ['Order', 'Failure', 'Detection', 'Trace graph', 'AI diagnosis', 'Approval', 'Recovery', 'Verified'];

export default function Overview({ user }) {
  const ov = usePoll(api.overview, 3000);
  const inc = usePoll(() => api.incidents(6), 3000);
  if (ov.loading) return <Spinner />;
  if (ov.error && !ov.data) return <ErrorBox error={ov.error} retry={ov.reload} />;
  const o = ov.data;
  const down = o.services.filter((s) => s.status === 'DOWN');
  const orders = o.orders?.ordersByStatus || {};
  const q = o.queues?.['orders.process'];
  const pay = o.payment;
  return (
    <div className="stack">
      <div className="page-head"><h1>Overview</h1><span className="muted">Updated {fmtTime(o.generatedAt)}</span></div>
      <div className={`banner ${down.length || o.incidents.open ? 'banner-warn' : 'banner-ok'}`}>
        {down.length ? <>⚠ {down.map((s) => s.name).join(', ')} unavailable.</> : o.incidents.open ? <>⚠ {o.incidents.open} open incident(s) need attention.</> : <>✓ All services healthy, no open incidents.</>}
        {' '}<Link to="/incidents">View incidents →</Link>
      </div>
      <div className="grid metrics">
        <Metric label="Open incidents" value={o.incidents.open} sub={`${o.incidents.total} total`} tone={o.incidents.open ? 'warn' : 'ok'} />
        <Metric label="Orders completed" value={orders.COMPLETED || 0} sub={`${orders.PROCESSING || 0} processing`} tone="ok" />
        <Metric label="Orders failed / review" value={(orders.FAILED || 0) + (orders.REVIEW_REQUIRED || 0)} sub={`${orders.PENDING || 0} pending`} tone={(orders.FAILED || orders.REVIEW_REQUIRED) ? 'bad' : undefined} />
        <Metric label="orders.process backlog" value={q ? q.ready : '—'} sub={q ? `${q.consumers} consumer(s)` : 'broker unreachable'} tone={q && q.ready > 0 ? 'warn' : undefined} />
        <Metric label="Payment errors" value={pay ? pay.errors : '—'} sub={pay ? `last ${pay.windowSeconds}s` : ''} tone={pay && pay.errors ? 'bad' : undefined} />
        <Metric label="Payment p95" value={pay ? `${pay.p95LatencyMs} ms` : '—'} sub={pay?.fault?.mode !== 'none' ? `fault: ${pay?.fault?.mode}` : 'no fault'} />
      </div>
      <div className="grid two">
        <Card title="Service health">
          <div className="svc-grid">
            {o.services.map((s) => (
              <div key={s.name} className={`svc svc-${s.status === 'UP' ? 'up' : 'down'}`}>
                <div className="row between"><strong>{s.name.replace('-service', '')}</strong><Pill value={s.status} /></div>
                <small className="muted">{s.status === 'UP' ? (s.latencyMs != null ? `${s.latencyMs} ms` : 'reachable') : s.detail}</small>
              </div>
            ))}
          </div>
        </Card>
        <Card title="Recent incidents" actions={<Link className="btn small" to="/incidents">All</Link>}>
          {inc.loading ? <Spinner /> : inc.error && !inc.data ? <ErrorBox error={inc.error} retry={inc.reload} />
            : inc.data.length === 0 ? <Empty title="No incidents yet" hint="Trigger a failure from Failure simulation, then place an order." />
            : <ul className="list">{inc.data.map((i) => (
              <li key={i.incidentId}><Link to={`/incidents/${i.incidentId}`} className="row between wrap"><span><strong>{i.kind.replaceAll('_', ' ')}</strong> · order {short(i.targetOrderId)}</span><Pill value={i.status} /></Link></li>))}</ul>}
        </Card>
      </div>
      <Card title="Demonstration flow">
        <ol className="flow">{FLOW.map((s, i) => <li key={s}><span>{i + 1}</span>{s}</li>)}</ol>
        <p className="muted">1) <Link to="/orders">Place an order</Link> · 2) <Link to="/simulations">Inject a failure</Link> and order again · 3) Open the <Link to="/incidents">incident</Link>, review the trace graph and diagnosis ·
          4) {user.role === 'approver' ? 'Approve' : 'Ask an approver to approve'} the recovery and watch it verify.</p>
      </Card>
    </div>
  );
}
