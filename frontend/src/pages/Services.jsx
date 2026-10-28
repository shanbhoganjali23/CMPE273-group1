import { api } from '../api.js';
import { Card, Empty, ErrorBox, Metric, Pill, Spinner } from '../components/UI.jsx';
import { fmtTime, usePoll } from '../hooks.js';

export default function Services() {
  const ov = usePoll(api.overview, 3000);
  const stock = usePoll(api.stock, 5000);
  if (ov.loading) return <Spinner />;
  if (ov.error && !ov.data) return <ErrorBox error={ov.error} retry={ov.reload} />;
  const o = ov.data, w = o.worker, p = o.payment;
  return (
    <div className="stack">
      <div className="page-head"><h1>Services & queues</h1><span className="muted">Updated {fmtTime(o.generatedAt)}</span></div>
      <Card title="Microservice health">
        <div className="table-wrap"><table>
          <thead><tr><th>Service</th><th>Status</th><th>Readiness latency</th><th>Last checked</th><th>Detail</th></tr></thead>
          <tbody>{o.services.map((s) => <tr key={s.name}><td><strong>{s.name}</strong></td><td><Pill value={s.status} /></td><td>{s.latencyMs != null ? `${s.latencyMs} ms` : '—'}</td><td>{fmtTime(s.checkedAt)}</td><td className="muted">{s.detail || ''}</td></tr>)}</tbody>
        </table></div>
      </Card>
      <div className="grid two">
        <Card title="RabbitMQ queues & consumers">
          {!o.queues ? <ErrorBox error={{ message: 'Broker is unreachable' }} /> : (
            <div className="table-wrap"><table>
              <thead><tr><th>Queue</th><th>Ready</th><th>Consumers</th><th>Role</th></tr></thead>
              <tbody>{Object.entries(o.queues).map(([name, q]) => (
                <tr key={name}><td className="mono">{name}</td><td><Pill value={String(q.ready)} tone={name === 'orders.process' && q.ready > 0 ? 'amber' : name === 'orders.dlq' && q.ready > 0 ? 'red' : 'gray'} /></td>
                  <td>{name === 'orders.process' ? <Pill value={String(q.consumers)} tone={q.consumers ? 'green' : 'red'} /> : q.consumers}</td>
                  <td className="muted">{{ 'orders.process': 'work queue', 'orders.retry': 'delayed retries (TTL → work queue)', 'orders.dlq': 'dead letters / quarantine' }[name]}</td></tr>))}</tbody>
            </table></div>)}
          {w && <div className="grid metrics small-metrics">
            <Metric label="Consumer" value={w.consuming ? 'attached' : 'detached'} tone={w.consuming ? 'ok' : 'bad'} sub={w.fault.mode === 'pause' ? 'paused by fault' : `${w.inFlight} in flight`} />
            <Metric label="Processed" value={w.counters.processed} sub={`${w.counters.retriesScheduled} retries`} />
            <Metric label="Dead-lettered" value={w.counters.deadLettered} tone={w.counters.deadLettered ? 'bad' : undefined} sub={`${w.counters.duplicatesIgnored} duplicates ignored`} />
            <Metric label="Trace-context gaps" value={w.counters.contextGaps} tone={w.counters.contextGaps ? 'warn' : undefined} />
          </div>}
        </Card>
        <Card title="Payment service">
          {!p ? <Empty title="Payment metrics unavailable" /> : (
            <div className="grid metrics small-metrics">
              <Metric label={`Requests (${p.windowSeconds}s)`} value={p.requests} />
              <Metric label="Errors" value={p.errors} tone={p.errors ? 'bad' : undefined} />
              <Metric label="p95 latency" value={`${p.p95LatencyMs} ms`} tone={p.p95LatencyMs >= o.thresholds.latencyP95Ms ? 'warn' : undefined} />
              <Metric label="Fault mode" value={p.fault.mode} tone={p.fault.mode !== 'none' ? 'warn' : 'ok'} sub={p.fault.mode !== 'none' ? `${p.fault.ttlSeconds}s left` : ''} />
            </div>)}
          <h4>Detection thresholds</h4>
          <p className="muted">≥ {o.thresholds.paymentErrors} payment errors in {o.thresholds.windowSeconds}s · p95 ≥ {o.thresholds.latencyP95Ms} ms · backlog ≥ {o.thresholds.backlogSeconds}s · service down after consecutive failed readiness checks.</p>
        </Card>
      </div>
      <Card title="Inventory stock">
        {stock.loading ? <Spinner /> : stock.error && !stock.data ? <ErrorBox error={stock.error} retry={stock.reload} /> : (
          <div className="table-wrap"><table>
            <thead><tr><th>Item</th><th>Available</th><th>Reserved</th><th>Initial</th><th>Consistent</th></tr></thead>
            <tbody>{stock.data.map((s) => <tr key={s.itemId}><td>{s.itemId}</td><td>{s.quantity}</td><td>{s.reservedQuantity}</td><td>{s.initialQuantity}</td><td><Pill value={s.consistent ? 'OK' : 'ERROR'} /></td></tr>)}</tbody>
          </table></div>)}
      </Card>
    </div>
  );
}
