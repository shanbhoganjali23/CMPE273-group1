import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import GraphView from '../components/GraphView.jsx';
import { Button, Card, Metric, Pill } from '../components/UI.jsx';

const SAMPLE_SERVICES = [
  ['control-service', 'UP', '42 ms'], ['order-service', 'UP', '38 ms'], ['inventory-service', 'UP', '31 ms'],
  ['payment-service', 'DOWN', 'timeout'], ['worker-service', 'UP', '55 ms'], ['analysis-service', 'UP', '1.2 s'],
];
const SAMPLE_GRAPH = {
  completeness: 'COMPLETE',
  gaps: [],
  nodes: [
    { id: 'n1', service: 'control-service', operation: 'POST /api/orders', kind: 'CLIENT', status: 'OK', durationMs: 12, spanId: 'span-001', traceId: 'demo-trace-2048' },
    { id: 'n2', service: 'order-service', operation: 'POST /orders', kind: 'SERVER', status: 'OK', durationMs: 38, spanId: 'span-002', traceId: 'demo-trace-2048' },
    { id: 'n3', service: 'inventory-service', operation: 'reserve stock', kind: 'INTERNAL', status: 'OK', durationMs: 31, spanId: 'span-003', traceId: 'demo-trace-2048' },
    { id: 'n4', service: 'order-service', operation: 'publish order.created', kind: 'PRODUCER', status: 'OK', durationMs: 7, spanId: 'span-004', traceId: 'demo-trace-2048', eventId: 'evt-demo-2048' },
    { id: 'n5', service: 'worker-service', operation: 'consume order.created', kind: 'CONSUMER', status: 'OK', durationMs: 55, spanId: 'span-005', traceId: 'demo-trace-2048', eventId: 'evt-demo-2048' },
    { id: 'n6', service: 'payment-service', operation: 'charge provider', kind: 'CLIENT', status: 'ERROR', durationMs: 3420, errorCode: 'PAYMENT_TIMEOUT', spanId: 'span-006', traceId: 'demo-trace-2048' },
    { id: 'n7', service: 'analysis-service', operation: 'diagnose incident', kind: 'SERVER', status: 'OK', durationMs: 1200, spanId: 'span-007', traceId: 'demo-trace-2048' },
  ],
  edges: [
    { id: 'e1', source: 'n1', target: 'n2', type: 'PARENT_CHILD' }, { id: 'e2', source: 'n2', target: 'n3', type: 'PARENT_CHILD' },
    { id: 'e3', source: 'n2', target: 'n4', type: 'PARENT_CHILD' }, { id: 'e4', source: 'n4', target: 'n5', type: 'MESSAGE_CORRELATION' },
    { id: 'e5', source: 'n5', target: 'n6', type: 'PARENT_CHILD' }, { id: 'e6', source: 'n6', target: 'n7', type: 'PARENT_CHILD' },
  ],
};

const tabs = [['overview', '◎', 'Overview'], ['services', '⛁', 'Services & queues'], ['incident', '⚠', 'Incident detail'], ['trace', '⌁', 'Trace graph'], ['simulate', 'ϟ', 'Try recovery']];

export default function DemoWorkspace() {
  const navigate = useNavigate();
  const [tab, setTab] = useState('overview');
  const [state, setState] = useState('incident');

  const recover = () => { setState('recovery'); setTab('incident'); };
  const reset = () => { setState('healthy'); setTab('overview'); };

  return (
    <div className="shell demo-shell">
      <aside className="sidebar">
        <div className="brand"><span className="logo-mark">△</span><div><strong>AgentMesh</strong><small>public sample workspace</small></div></div>
        <div className="demo-public-tag">DEMO MODE <span>●</span></div>
        <nav>{tabs.map(([key, icon, label]) => <button key={key} className={`demo-nav-link ${tab === key ? 'active' : ''}`} onClick={() => setTab(key)}><span>{icon}</span>{label}</button>)}</nav>
        <div className="userbox"><div><strong>Sample data</strong><small>Read-only workspace</small></div><button className="btn small" onClick={() => navigate('/')}>Exit demo</button></div>
      </aside>
      <main>
        <header className="topbar"><span>AgentMesh public demo</span><button className="btn small" onClick={() => navigate('/login')}>Sign in</button></header>
        <div className="content demo-content">
          <div className="demo-workspace-head"><div><span className="section-kicker">PUBLIC SAMPLE WORKSPACE</span><h1>Explore AgentMesh with sample data</h1><p className="muted">This read-only environment demonstrates the same incident workflow as the operations dashboard.</p></div><div className="row gap"><Pill value={state === 'incident' ? 'INCIDENT DETECTED' : state === 'recovery' ? 'RECOVERY VERIFIED' : 'HEALTHY'} /><Button onClick={() => navigate('/login')}>Open real dashboard</Button></div></div>
          {tab === 'overview' && <Overview state={state} setTab={setTab} />}
          {tab === 'services' && <Services state={state} />}
          {tab === 'incident' && <Incident state={state} onRecover={recover} />}
          {tab === 'trace' && <div className="stack"><div className="page-head"><h1>Trace graph</h1><span className="muted">Sample trace: demo-trace-2048</span></div><Card title="Connected request path"><GraphView graph={SAMPLE_GRAPH} /></Card></div>}
          {tab === 'simulate' && <Simulation state={state} onIncident={() => { setState('incident'); setTab('incident'); }} onRecover={recover} onReset={reset} />}
        </div>
      </main>
    </div>
  );
}

function Overview({ state, setTab }) {
  const incident = state === 'incident';
  return <div className="stack"><div className={`banner ${incident ? 'banner-warn' : 'banner-ok'}`}>{incident ? '⚠ Payment latency incident detected in the sample system.' : state === 'recovery' ? '✓ Recovery verified. Sample services are healthy.' : '✓ All sample services healthy.'} <button className="demo-inline-link" onClick={() => setTab(incident ? 'incident' : 'services')}>{incident ? 'Review incident →' : 'View services →'}</button></div><div className="grid metrics"><Metric label="Open incidents" value={incident ? 1 : 0} sub={incident ? 'payment latency' : 'none'} tone={incident ? 'warn' : 'ok'} /><Metric label="Orders completed" value={state === 'healthy' ? 128 : state === 'recovery' ? 127 : 124} sub="sample orders" tone="ok" /><Metric label="Payment errors" value={incident ? 7 : 0} sub="last 5 minutes" tone={incident ? 'bad' : 'ok'} /><Metric label="Payment p95" value={incident ? '3.42 s' : state === 'recovery' ? '840 ms' : '210 ms'} sub={incident ? '+271% baseline' : 'normal range'} tone={incident ? 'bad' : 'ok'} /></div><div className="grid two"><Card title="Service health"><div className="svc-grid">{SAMPLE_SERVICES.map(([name, status, detail]) => <div className={`svc svc-${name === 'payment-service' && incident ? 'down' : 'up'}`} key={name}><div className="row between"><strong>{name.replace('-service', '')}</strong><Pill value={name === 'payment-service' && incident ? 'DOWN' : 'UP'} /></div><small className="muted">{name === 'payment-service' && incident ? 'provider timeout' : detail}</small></div>)}</div></Card><Card title="What AgentMesh found"><ul className="list compact"><li><Pill value="TRACE" tone="blue" /> Order → Worker → Payment path connected</li><li><Pill value="EVIDENCE" tone="gray" /> Downstream payment provider timed out</li><li><Pill value="AI" tone="blue" /> Fail over provider and retry queue</li><li><Pill value="SAFE" tone="green" /> Recovery requires approval in the real dashboard</li></ul></Card></div></div>;
}

function Services({ state }) {
  const incident = state === 'incident';
  return <div className="stack"><div className="page-head"><h1>Services & queues</h1><span className="muted">Sample infrastructure health</span></div><Card title="Microservice health"><div className="table-wrap"><table><thead><tr><th>Service</th><th>Status</th><th>Readiness</th><th>Detail</th></tr></thead><tbody>{SAMPLE_SERVICES.map(([name, status, latency]) => <tr key={name}><td><strong>{name}</strong></td><td><Pill value={name === 'payment-service' && incident ? 'DOWN' : status} /></td><td>{name === 'payment-service' && incident ? 'timeout' : latency}</td><td className="muted">{name === 'payment-service' && incident ? 'provider did not respond' : 'reachable'}</td></tr>)}</tbody></table></div></Card><Card title="RabbitMQ queues & consumers"><div className="table-wrap"><table><thead><tr><th>Queue</th><th>Ready</th><th>Consumers</th><th>Role</th></tr></thead><tbody><tr><td className="mono">orders.process</td><td><Pill value={incident ? '12' : '0'} tone={incident ? 'amber' : 'green'} /></td><td><Pill value="1" tone="green" /></td><td className="muted">work queue</td></tr><tr><td className="mono">orders.retry</td><td><Pill value={incident ? '3' : '0'} tone="gray" /></td><td>0</td><td className="muted">delayed retries</td></tr><tr><td className="mono">orders.dlq</td><td><Pill value={incident ? '1' : '0'} tone={incident ? 'red' : 'gray'} /></td><td>0</td><td className="muted">dead letters</td></tr></tbody></table></div></Card></div>;
}

function Incident({ state, onRecover }) {
  const incident = state === 'incident';
  return <div className="stack"><div className="page-head"><div><h1>Payment latency <Pill value={incident ? 'OPEN' : 'RESOLVED'} /></h1><span className="muted">Sample incident INC-2048 · order demo-order-2048</span></div></div><Card title="Incident lifecycle"><ol className="stepper"><li className="done"><span>✓</span>Detected</li><li className="done"><span>✓</span>Analyzed</li><li className={incident ? 'now' : 'done'}><span>{incident ? '3' : '✓'}</span>Approval</li><li className={state === 'recovery' ? 'done' : ''}><span>{state === 'recovery' ? '✓' : '4'}</span>Recovery</li><li className={state === 'recovery' ? 'done' : ''}><span>{state === 'recovery' ? '✓' : '5'}</span>Verified</li></ol></Card><div className="grid two"><Card title="AI root-cause analysis"><div className="stack tight"><div className="row gap"><Pill value="AVAILABLE" /><span className="muted">sample analysis</span></div><h4>Probable cause</h4><p>Downstream payment-provider timeout caused elevated latency and retry activity.</p><h4>Supporting evidence</h4><ul className="list compact"><li><Pill value="TRACE" tone="gray" /> Payment span exceeded the 3-second threshold</li><li><Pill value="METRIC" tone="gray" /> p95 latency rose from 210 ms to 3.42 s</li><li><Pill value="QUEUE" tone="gray" /> Retry queue contains three messages</li></ul><div className="callout"><strong>Recommended:</strong> Fail over to backup provider and replay the retry queue.</div></div></Card><Card title="Recovery action"><div className="stack tight"><div className="row gap"><strong>{state === 'recovery' ? 'RECOVERY VERIFIED' : 'FAILOVER_PAYMENT_PROVIDER'}</strong><Pill value={state === 'recovery' ? 'RESOLVED' : 'PENDING_APPROVAL'} /></div><p className="muted">In the real dashboard this action requires an approver. In this public demo it is simulated safely.</p>{incident ? <Button variant="primary" onClick={onRecover}>Run sample recovery</Button> : <div className="banner banner-ok">✓ Backup provider selected and retry queue verified.</div>}</div></Card></div><Card title="Dependency graph"><GraphView graph={SAMPLE_GRAPH} /></Card></div>;
}

function Simulation({ state, onIncident, onRecover, onReset }) {
  return <div className="stack"><div className="page-head"><h1>Try recovery</h1><span className="muted">Safe, fictional simulation</span></div><div className="banner banner-warn">This demo never changes your real services or data.</div><div className="grid two"><Card title="Payment provider fault"><p className="muted">Simulate a downstream timeout and watch the incident evidence change.</p><Button variant="primary" onClick={onIncident}>Inject sample latency</Button></Card><Card title="Controlled recovery"><p className="muted">Preview the recommended failover and verification workflow.</p><Button variant="primary" onClick={onRecover}>Run sample recovery</Button></Card><Card title="Current state"><Metric label="System state" value={state === 'incident' ? 'Incident detected' : state === 'recovery' ? 'Recovery verified' : 'Healthy'} tone={state === 'incident' ? 'bad' : 'ok'} /></Card><Card title="Reset workspace"><p className="muted">Return the public demo to its healthy starting state.</p><Button onClick={onReset}>Reset sample</Button></Card></div></div>;
}
