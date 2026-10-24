import { useMemo, useState } from 'react';
import { Pill } from './UI.jsx';

const LANES = ['control-service', 'order-service', 'inventory-service', 'worker-service', 'payment-service', 'analysis-service'];
const NODE_W = 156, NODE_H = 46, LANE_W = 186, ROW_H = 60, PAD = 20, HEAD = 34;

/** Swim-lane layout: one column per service, one row per span ordered by start time. Pure, so it is unit-tested. */
export function layoutGraph(graph) {
  const services = [...new Set(graph.nodes.map((n) => n.service))];
  const lanes = [...LANES.filter((l) => services.includes(l)), ...services.filter((s) => !LANES.includes(s))];
  const sorted = [...graph.nodes].sort((a, b) => (a.startedAt || '').localeCompare(b.startedAt || ''));
  const pos = {};
  sorted.forEach((n, i) => { pos[n.id] = { x: PAD + lanes.indexOf(n.service) * LANE_W, y: HEAD + PAD + i * ROW_H }; });
  const edges = graph.edges.filter((e) => pos[e.source] && pos[e.target]).map((e) => {
    const a = pos[e.source], b = pos[e.target];
    const x1 = a.x + NODE_W / 2, y1 = a.y + NODE_H, x2 = b.x + NODE_W / 2, y2 = b.y;
    const my = (y1 + y2) / 2;
    return { ...e, d: `M${x1},${y1} C${x1},${my} ${x2},${my} ${x2},${y2}` };
  });
  return { lanes, pos, edges, width: PAD * 2 + lanes.length * LANE_W - (LANE_W - NODE_W), height: HEAD + PAD * 2 + sorted.length * ROW_H };
}

const KIND_LABEL = { PRODUCER: 'publish', CONSUMER: 'consume', CLIENT: 'call', SERVER: 'handle', INTERNAL: 'internal' };
const clip = (s, n) => (s.length > n ? s.slice(0, n - 1) + '…' : s);

export default function GraphView({ graph }) {
  const layout = useMemo(() => layoutGraph(graph), [graph]);
  const [sel, setSel] = useState(null);
  const node = graph.nodes.find((n) => n.id === sel);
  return (
    <div>
      <div className="row gap wrap legend">
        <span><i className="swatch line" /> parent → child (proven)</span>
        <span><i className="swatch dashed" /> message correlation (unproven)</span>
        <span><i className="swatch err" /> error</span>
        <Pill value={graph.completeness} />
      </div>
      <div className="graph-scroll">
        <svg width={layout.width} height={layout.height} role="img" aria-label="Producer-consumer dependency graph">
          <defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="currentColor" /></marker></defs>
          {layout.lanes.map((l, i) => (
            <g key={l}>
              <rect x={PAD + i * LANE_W - 12} y={0} width={LANE_W - 6} height={layout.height} className="lane" />
              <text x={PAD + i * LANE_W + NODE_W / 2} y={22} textAnchor="middle" className="lane-title">{l.replace('-service', '')}</text>
            </g>
          ))}
          {layout.edges.map((e) => <path key={e.id} d={e.d} className={`edge ${e.type === 'MESSAGE_CORRELATION' ? 'edge-corr' : ''}`} markerEnd="url(#arrow)" />)}
          {graph.nodes.map((n) => {
            const p = layout.pos[n.id];
            return (
              <g key={n.id} transform={`translate(${p.x},${p.y})`} className={`gnode ${n.status === 'ERROR' ? 'gnode-err' : ''} ${sel === n.id ? 'gnode-sel' : ''} kind-${n.kind}`}
                 onClick={() => setSel(n.id === sel ? null : n.id)} tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && setSel(n.id)}>
                <rect width={NODE_W} height={NODE_H} rx="8" />
                <text x="10" y="19" className="gnode-op">{clip(n.operation.replace(/^(GET|POST|PUT) /, ''), 22)}</text>
                <text x="10" y="35" className="gnode-sub">{KIND_LABEL[n.kind] || n.kind} · {n.durationMs ?? '?'} ms{n.errorCode ? ` · ${clip(n.errorCode, 14)}` : ''}</text>
              </g>
            );
          })}
        </svg>
      </div>
      {node && (
        <div className="detail-box">
          <div className="row gap wrap"><strong>{node.operation}</strong><Pill value={node.status || 'OK'} /><span className="muted">{node.service} · {node.kind}</span></div>
          <dl className="kv">
            <dt>Span</dt><dd className="mono">{node.spanId}</dd><dt>Trace</dt><dd className="mono">{node.traceId}</dd>
            <dt>Duration</dt><dd>{node.durationMs} ms</dd>{node.errorCode && <><dt>Error</dt><dd>{node.errorCode}</dd></>}
            {node.eventId && <><dt>Message</dt><dd className="mono">{node.eventId}</dd></>}
          </dl>
        </div>
      )}
      {graph.gaps.length > 0 && (
        <div className="gaps"><strong>Gaps ({graph.gaps.length})</strong><ul>{graph.gaps.map((g, i) => <li key={i}>{g}</li>)}</ul></div>
      )}
    </div>
  );
}
