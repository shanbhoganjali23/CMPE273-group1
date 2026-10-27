import { Link, useParams } from 'react-router-dom';
import { api } from '../api.js';
import GraphView from '../components/GraphView.jsx';
import Waterfall from '../components/Waterfall.jsx';
import { Card, ErrorBox, Spinner } from '../components/UI.jsx';
import { usePoll } from '../hooks.js';

export default function TraceDetail() {
  const { traceId } = useParams();
  const g = usePoll(() => api.graph(traceId), 4000, [traceId]);
  return (
    <div className="stack">
      <div className="page-head"><div><Link to="/traces" className="muted">← Traces</Link><h1>Trace <span className="mono">{traceId.slice(0, 12)}…</span></h1></div></div>
      {g.loading ? <Spinner /> : g.error && !g.data ? <ErrorBox error={g.error} retry={g.reload} /> : (
        <>
          <Card title="Producer–consumer dependency graph"><GraphView graph={g.data} /></Card>
          <Card title="Span timeline"><Waterfall graph={g.data} /></Card>
        </>)}
    </div>
  );
}
