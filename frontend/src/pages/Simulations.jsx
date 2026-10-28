import { useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api.js';
import { Button, Card, ErrorBox, Field, Pill, Spinner, useToast } from '../components/UI.jsx';
import { usePoll } from '../hooks.js';

export default function Simulations({ user }) {
  const toast = useToast();
  const sims = usePoll(api.simulations, 2000);
  const [busy, setBusy] = useState('');
  const [pay, setPay] = useState({ mode: 'error', ttlSeconds: 120, latencyMs: 5000 });
  const [pauseTtl, setPauseTtl] = useState(120);
  const [ai, setAi] = useState({ mode: 'invalid', count: 2 });
  const can = user.role === 'approver';
  const run = async (label, fn, ok) => {
    setBusy(label);
    try { await fn(); toast(ok, 'success'); sims.reload(); } catch (e) { toast(e.message, 'error'); } finally { setBusy(''); }
  };
  const p = sims.data?.payment, w = sims.data?.worker;
  return (
    <div className="stack">
      <div className="page-head"><h1>Failure simulation</h1><span className="muted">Controlled faults with automatic expiry. Then <Link to="/orders">place an order</Link> and watch <Link to="/incidents">incidents</Link>.</span></div>
      {!can && <div className="banner banner-warn">Viewers cannot change faults. Sign in as an approver to run simulations.</div>}
      {sims.loading ? <Spinner /> : sims.error && !sims.data ? <ErrorBox error={sims.error} retry={sims.reload} /> : (
        <div className="grid two">
          <Card title="Payment service" actions={p && <Pill value={p.mode === 'none' ? 'OK' : p.mode.toUpperCase()} tone={p.mode === 'none' ? 'green' : 'amber'} />}>
            <p className="muted">Error: charge calls fail (3 bounded attempts, then dead-letter and FAILED). Latency ≥ 4000 ms: calls time out so the payment outcome is unknown (REVIEW REQUIRED).</p>
            <div className="form">
              <Field label="Mode"><select value={pay.mode} onChange={(e) => setPay({ ...pay, mode: e.target.value })}><option value="error">error</option><option value="latency">latency</option><option value="none">none (clear)</option></select></Field>
              <Field label="Expires after (seconds)"><input type="number" min="1" max="300" value={pay.ttlSeconds} onChange={(e) => setPay({ ...pay, ttlSeconds: Number(e.target.value) })} /></Field>
              {pay.mode === 'latency' && <Field label="Latency (ms)" hint="5000 = timeout / unknown outcome; 2000 = slow but successful"><input type="number" min="0" max="5000" value={pay.latencyMs} onChange={(e) => setPay({ ...pay, latencyMs: Number(e.target.value) })} /></Field>}
              <Button variant="primary" disabled={!can} busy={busy === 'pay'}
                onClick={() => run('pay', () => api.paymentFault({ mode: pay.mode, ttlSeconds: pay.mode === 'none' ? 1 : pay.ttlSeconds, ...(pay.mode === 'latency' ? { latencyMs: pay.latencyMs } : {}) }), `Payment fault set to ${pay.mode}.`)}>Apply</Button>
            </div>
            {p && p.mode !== 'none' && <p><strong>Active:</strong> {p.mode}{p.latencyMs != null ? ` ${p.latencyMs} ms` : ''} · {p.ttlSeconds}s remaining</p>}
          </Card>
          <Card title="Worker consumer" actions={w && <Pill value={w.mode === 'none' ? 'OK' : 'PAUSED'} tone={w.mode === 'none' ? 'green' : 'amber'} />}>
            <p className="muted">Pause stops the consumer from reading orders.process. Orders stay PROCESSING and a backlog builds until detection opens an incident.</p>
            <div className="form">
              <Field label="Pause for (seconds)"><input type="number" min="1" max="300" value={pauseTtl} onChange={(e) => setPauseTtl(Number(e.target.value))} /></Field>
              <div className="row gap">
                <Button variant="primary" disabled={!can} busy={busy === 'pause'} onClick={() => run('pause', () => api.workerPause({ mode: 'pause', ttlSeconds: pauseTtl }), 'Consumer paused.')}>Pause consumer</Button>
                <Button disabled={!can} busy={busy === 'resume'} onClick={() => run('resume', () => api.workerPause({ mode: 'none', ttlSeconds: 1 }), 'Consumer resumed.')}>Resume now</Button>
              </div>
            </div>
            {w && w.mode !== 'none' && <p><strong>Paused</strong> · {w.ttlSeconds}s remaining</p>}
          </Card>
          <Card title="AI provider failure">
            <p className="muted">Makes the next analyses fail with invalid output, a timeout, or an outage. The incident shows an explicit "diagnosis unavailable" state and can be re-analysed.</p>
            <div className="form">
              <Field label="Failure"><select value={ai.mode} onChange={(e) => setAi({ ...ai, mode: e.target.value })}><option value="invalid">invalid output</option><option value="timeout">timeout</option><option value="unavailable">provider unavailable</option><option value="none">none (clear)</option></select></Field>
              <Field label="Number of calls" hint="Each analysis makes up to 2 attempts"><input type="number" min="1" max="20" value={ai.count} onChange={(e) => setAi({ ...ai, count: Number(e.target.value) })} /></Field>
              <Button variant="primary" disabled={!can} busy={busy === 'ai'} onClick={() => run('ai', () => api.aiFault(ai), `AI provider fault: ${ai.mode}.`)}>Apply</Button>
            </div>
          </Card>
          <Card title="Demo reset">
            <p className="muted">Clears orders, stock reservations, payments, spans, queues, incidents and faults in every service.</p>
            <Button variant="danger" disabled={!can} busy={busy === 'reset'} onClick={() => window.confirm('Reset all demo data?') && run('reset', api.reset, 'Demo data reset.')}>Reset demo data</Button>
          </Card>
        </div>)}
    </div>
  );
}
