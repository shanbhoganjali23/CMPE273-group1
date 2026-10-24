import { useNavigate } from 'react-router-dom';
import { api } from '../api.js';
import { Card, Empty, ErrorBox, Pill, Spinner } from '../components/UI.jsx';
import { fmtDateTime, short, usePoll } from '../hooks.js';

export default function Incidents() {
  const nav = useNavigate();
  const list = usePoll(() => api.incidents(50), 3000);
  return (
    <div className="stack">
      <div className="page-head"><h1>Incidents</h1><span className="muted">Repeated alerts for one ongoing failure are correlated into a single incident.</span></div>
      <Card>
        {list.loading ? <Spinner /> : list.error && !list.data ? <ErrorBox error={list.error} retry={list.reload} />
          : !list.data.length ? <Empty title="No incidents" hint="Inject a failure on the Failure simulation page and place an order; an incident opens automatically." /> : (
          <div className="table-wrap"><table>
            <thead><tr><th>Incident</th><th>Type</th><th>Status</th><th>Order</th><th>Diagnosis</th><th>Alerts</th><th>Opened</th></tr></thead>
            <tbody>{list.data.map((i) => (
              <tr key={i.incidentId} className="clickable" onClick={() => nav(`/incidents/${i.incidentId}`)}>
                <td className="mono">{short(i.incidentId)}</td><td>{i.kind.replaceAll('_', ' ')}</td><td><Pill value={i.status} /></td><td className="mono">{short(i.targetOrderId)}</td>
                <td>{i.diagnosis ? <Pill value={i.diagnosis.status} /> : <span className="muted">pending</span>}</td><td>{i.alertCount}</td><td>{fmtDateTime(i.createdAt)}</td></tr>))}</tbody>
          </table></div>)}
      </Card>
    </div>
  );
}
