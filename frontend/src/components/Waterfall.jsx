import { Pill } from './UI.jsx';

/** Span timeline: bars positioned by start offset and duration. */
export default function Waterfall({ graph }) {
  const nodes = [...graph.nodes].filter((n) => n.startedAt).sort((a, b) => a.startedAt.localeCompare(b.startedAt));
  if (!nodes.length) return null;
  const t0 = Math.min(...nodes.map((n) => Date.parse(n.startedAt)));
  const t1 = Math.max(...nodes.map((n) => Date.parse(n.startedAt) + (n.durationMs || 0)));
  const total = Math.max(t1 - t0, 1);
  return (
    <div className="waterfall" role="table" aria-label="Span timeline">
      {nodes.map((n) => {
        const off = ((Date.parse(n.startedAt) - t0) / total) * 100;
        const w = Math.max(((n.durationMs || 0) / total) * 100, 0.6);
        return (
          <div key={n.id} className="wf-row" role="row" title={`${n.service}: ${n.operation}`}>
            <span className="wf-label"><strong>{n.service.replace('-service', '')}</strong> {n.operation.replace(/^(GET|POST|PUT) /, '')}</span>
            <span className="wf-track"><span className={`wf-bar ${n.status === 'ERROR' ? 'wf-err' : ''}`} style={{ left: `${off}%`, width: `${w}%` }} /></span>
            <span className="wf-dur">{n.durationMs} ms {n.status === 'ERROR' && <Pill value="ERROR" />}</span>
          </div>
        );
      })}
      <div className="muted small">Total {total} ms across {nodes.length} spans</div>
    </div>
  );
}
