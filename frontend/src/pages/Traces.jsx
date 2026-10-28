import { useNavigate } from 'react-router-dom';
import { api } from '../api.js';
import { Card, Empty, ErrorBox, Pill, Spinner } from '../components/UI.jsx';
import { fmtDateTime, short, usePoll } from '../hooks.js';

export default function Traces() {
  const nav = useNavigate();
  const list = usePoll(() => api.traces(), 4000);
  return (
    <div className="stack">
      <div className="page-head"><h1>Traces & dependency graph</h1><span className="muted">Each trace follows an order across HTTP and the RabbitMQ boundary.</span></div>
      <Card>
        {list.loading ? <Spinner /> : list.error && !list.data ? <ErrorBox error={list.error} retry={list.reload} />
          : !list.data.length ? <Empty title="No traces yet" hint="Place an order to generate a connected trace." /> : (
          <div className="table-wrap"><table>
            <thead><tr><th>Trace</th><th>Root</th><th>Services</th><th>Spans</th><th>Errors</th><th>Context</th><th>Started</th></tr></thead>
            <tbody>{list.data.map((t) => (
              <tr key={t.traceId} className="clickable" onClick={() => nav(`/traces/${t.traceId}`)}>
                <td className="mono">{short(t.traceId)}</td><td>{t.rootOperation || '(consumer-side trace)'}</td><td>{t.services.map((s) => s.replace('-service', '')).join(', ')}</td>
                <td>{t.spanCount}</td><td>{t.errorCount ? <Pill value="ERROR" /> : '—'}</td><td>{t.contextLost ? <Pill value="PARTIAL" /> : <Pill value="OK" />}</td><td>{fmtDateTime(t.startedAt)}</td></tr>))}</tbody>
          </table></div>)}
      </Card>
    </div>
  );
}
