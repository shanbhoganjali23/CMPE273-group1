import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api, traceIdFromEvidence } from '../api.js';
import GraphView from '../components/GraphView.jsx';
import { Button, Card, Empty, ErrorBox, Pill, Spinner, useToast } from '../components/UI.jsx';
import { fmtDateTime, fmtTime, short, usePoll } from '../hooks.js';

const STEPS = ['OPEN', 'ANALYZING', 'AWAITING_APPROVAL', 'RECOVERING', 'VERIFYING', 'RESOLVED'];
const ACTION_TITLES = {
  CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER: 'Clear the payment fault, reconcile the payment, re-reserve stock if released, retry this order',
  RESUME_WORKER_CONSUMER: 'Resume the worker consumer, wait for the queue to drain, verify the order',
};
const CATALOG_FOR_KIND = { PAYMENT_ERRORS: 'CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER', PAYMENT_LATENCY: 'CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER', QUEUE_BACKLOG: 'RESUME_WORKER_CONSUMER' };

function Stepper({ status }) {
  const at = STEPS.indexOf(status);
  return <ol className="stepper">{STEPS.map((s, i) => <li key={s} className={i < at ? 'done' : i === at ? 'now' : ''}><span>{i < at || status === 'RESOLVED' ? '✓' : i + 1}</span>{s.replaceAll('_', ' ')}</li>)}</ol>;
}

function Verification({ v }) {
  if (!v) return null;
  const rows = [['orderCompleted', 'Order completed'], ['uniquePayment', 'Exactly one successful payment'], ['stockCorrect', 'Stock reservation consistent']];
  return <ul className="checks">{rows.map(([k, l]) => <li key={k}><Pill value={v[k] ? 'OK' : 'ERROR'} /> {l}</li>)}</ul>;
}

function RecoveryFollowUp({ incidentId }) {
  const { data } = usePoll(() => api.recoveryBlocker(incidentId), 2000, [incidentId]);
  const blocker = data?.blocker;
  if (!blocker) return null;
  return (
    <div className="callout stack tight" role="status">
      <strong>Payment recovery is waiting on the Worker</strong>
      <p>The order is still processing. The Worker is paused, and RabbitMQ shows {blocker.waitingMessages} waiting {blocker.waitingMessages === 1 ? 'message' : 'messages'} with {blocker.consumerCount} active consumers.</p>
      {blocker.relatedIncidentId ? (
        <Link to={`/incidents/${blocker.relatedIncidentId}`}>Open Worker backlog incident</Link>
      ) : <p className="muted">No open backlog incident is linked to this order yet.</p>}
    </div>
  );
}

export default function IncidentDetail({ user }) {
  const { id } = useParams();
  const toast = useToast();
  const inc = usePoll(() => api.incident(id), 2000, [id]);
  const [busy, setBusy] = useState('');
  const traceId = traceIdFromEvidence(inc.data);
  const graph = usePoll(() => (traceId ? api.graph(traceId) : Promise.resolve(null)), 5000, [traceId]);
  const live = inc.data?.recoveryActions?.find((a) => ['PENDING_APPROVAL', 'APPROVED', 'EXECUTING', 'VERIFYING'].includes(a.status));
  const action = live || inc.data?.recoveryActions?.slice(-1)[0];
  const audit = usePoll(() => (action ? api.action(action.recoveryActionId) : Promise.resolve(null)), 2000, [action?.recoveryActionId, action?.status]);
  const canAct = user.role === 'approver';

  const run = async (label, fn, ok) => {
    setBusy(label);
    try { await fn(); toast(ok, 'success'); inc.reload(); audit.reload(); } catch (e) { toast(e.message, 'error'); inc.reload(); } finally { setBusy(''); }
  };

  if (inc.loading) return <Spinner />;
  if (inc.error && !inc.data) return <ErrorBox error={inc.error} retry={inc.reload} />;
  const i = inc.data, d = i.diagnosis, ev = i.evidence.records;
  const evById = Object.fromEntries(ev.map((r) => [r.id, r]));
  const proposable = !live && i.status !== 'RESOLVED' && CATALOG_FOR_KIND[i.kind];

  return (
    <div className="stack">
      <div className="page-head">
        <div><Link to="/incidents" className="muted">← Incidents</Link><h1>{i.kind.replaceAll('_', ' ')} <Pill value={i.status} /></h1></div>
        <div className="muted right">Order <Link to="/orders">{short(i.targetOrderId)}</Link> · opened {fmtDateTime(i.createdAt)} · {i.alertCount} alert(s) correlated</div>
      </div>
      <Card><Stepper status={i.status} /></Card>

      <div className="grid two">
        <Card title="Root-cause analysis" actions={canAct && i.status !== 'RESOLVED' && <Button small busy={busy === 'ai'} onClick={() => run('ai', () => api.reanalyze(id), 'New diagnosis requested.')}>Re-run analysis</Button>}>
          {!d ? <Spinner label="Collecting evidence and requesting diagnosis…" /> : d.status === 'UNAVAILABLE' ? (
            <div className="stack tight">
              <div className="state error"><strong>Diagnosis unavailable: {d.reasonCode.replaceAll('_', ' ')}</strong><span>{d.message}</span></div>
              <p className="muted">{action?.proposedBy === 'policy' ? 'Control proposed the recovery using live checks. You can still re-run the diagnosis.'
                : action ? 'The existing recovery action is shown alongside the diagnosis.'
                  : `You can re-run the diagnosis${proposable && canAct ? ' or propose the catalogue action manually' : ''}.`}</p>
            </div>
          ) : (
            <div className="stack tight">
              <div className="row gap wrap"><Pill value="AVAILABLE" /><span className="muted">model {d.modelId} · graph </span><Pill value={d.graphCompleteness} /></div>
              <div><h4>Probable cause</h4><p>{d.probableCause}</p></div>
              <div><h4>Supporting evidence</h4>
                <ul className="list compact">{d.evidenceIds.map((e) => <li key={e}><Pill value={evById[e]?.type || '?'} tone="gray" /> <strong>{evById[e]?.source}</strong>: {evById[e]?.data.summary}</li>)}</ul></div>
              <div><h4>Uncertainty</h4><p className="muted">{d.uncertainty}</p></div>
              {d.recommendedAction && <div className="callout"><strong>Recommended:</strong> {ACTION_TITLES[d.recommendedAction.actionId] || d.recommendedAction.actionId}<br /><span className="muted">{d.recommendedAction.reason}</span></div>}
            </div>
          )}
        </Card>

        <Card title="Recovery approval">
          {!action ? (
            <div className="stack tight">
              <Empty title="No recovery action yet" hint={d ? 'The AI did not recommend a catalogue action.' : 'Waiting for diagnosis.'} />
              {proposable && canAct && <Button busy={busy === 'propose'} onClick={() => run('propose', () => api.proposeAction(id, CATALOG_FOR_KIND[i.kind], i.targetOrderId, i.version), 'Action proposed; approval required.')}>Propose catalogue action</Button>}
            </div>
          ) : (
            <div className="stack tight">
              <div className="row gap wrap"><strong>{action.actionId.replaceAll('_', ' ')}</strong><Pill value={action.status} /></div>
              <p className="muted">{ACTION_TITLES[action.actionId]}</p>
              <dl className="kv"><dt>Proposed by</dt><dd>{action.proposedBy}</dd>{action.approverIdentity && <><dt>Decision by</dt><dd>{action.approverIdentity}</dd></>}</dl>
              {action.status === 'PENDING_APPROVAL' && (
                <div className="row gap">
                  <Button variant="primary" disabled={!canAct} busy={busy === 'ok'} title={canAct ? '' : 'Approver role required'}
                    onClick={() => run('ok', () => api.decide(action.recoveryActionId, 'APPROVE', action.version), 'Approved. Recovery is executing.')}>Approve & execute</Button>
                  <Button variant="danger" disabled={!canAct} busy={busy === 'no'} title={canAct ? '' : 'Approver role required'}
                    onClick={() => run('no', () => api.decide(action.recoveryActionId, 'REJECT', action.version), 'Rejected. Nothing was executed.')}>Reject</Button>
                </div>)}
              {!canAct && action.status === 'PENDING_APPROVAL' && <small className="muted">You are signed in as a viewer; only approvers can decide.</small>}
              {audit.data && <><h4>Execution audit</h4><ul className="list compact">{audit.data.audit.map((a, n) => <li key={n}><span className="muted">{fmtTime(a.timestamp)}</span> <Pill value={a.outcome} /> <strong>{a.step}</strong> {a.detail && <span className="muted">— {a.detail}</span>}</li>)}</ul></>}
              {action.status === 'VERIFYING' && <Spinner label="Verifying business result independently…" />}
              {audit.data?.verification && <><h4>Independent verification</h4><Verification v={audit.data.verification} /></>}
              {i.status !== 'RESOLVED' && action.actionId === CATALOG_FOR_KIND.PAYMENT_ERRORS && ['VERIFYING', 'FAILED'].includes(action.status) && (
                <RecoveryFollowUp key={id} incidentId={id} />
              )}
              {action.status === 'FAILED' && <div className="state error">Recovery failed; the incident stays open. {proposable && canAct ? 'Propose the action again after checking the audit.' : ''}</div>}
              {action.status === 'FAILED' && proposable && canAct && <Button busy={busy === 'propose'} onClick={() => run('propose', () => api.proposeAction(id, CATALOG_FOR_KIND[i.kind], i.targetOrderId, i.version), 'Action proposed again.')}>Propose again</Button>}
            </div>
          )}
        </Card>
      </div>

      <Card title="Dependency graph (producer → consumer)" actions={traceId && <Link className="btn small" to={`/traces/${traceId}`}>Open trace</Link>}>
        {!traceId ? <Empty title="No trace evidence" hint="The incident's order has no recorded spans." /> : graph.loading ? <Spinner /> : graph.error && !graph.data ? <ErrorBox error={graph.error} retry={graph.reload} /> : graph.data && <GraphView graph={graph.data} />}
      </Card>

      <div className="grid two">
        <Card title="Timeline">
          <ol className="timeline">{i.timeline.map((t, n) => <li key={n}><span className="muted">{fmtTime(t.timestamp)}</span><span>{t.event}</span></li>)}</ol>
        </Card>
        <Card title={`Evidence snapshot (${ev.length} records, immutable)`}>
          {!ev.length ? <Spinner label="Collecting evidence…" /> : <ul className="list compact">{ev.map((r) => (
            <li key={r.id} className={r.availability === 'UNAVAILABLE' ? 'unavail' : ''}><Pill value={r.type} tone="gray" /> <strong>{r.source}</strong>{r.availability === 'UNAVAILABLE' && <> <Pill value="UNAVAILABLE" /></>}<br /><span className="muted">{r.data.summary}</span></li>))}</ul>}
        </Card>
      </div>
    </div>
  );
}
