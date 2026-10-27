import { useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api.js';
import { Button, Card, Empty, ErrorBox, Field, Pill, Spinner, useToast } from '../components/UI.jsx';
import { fmtTime, short, usePoll } from '../hooks.js';

const ITEMS = [['demo-item', 'Demo item (stock 100)'], ['premium-item', 'Premium item (stock 25)'], ['scarce-item', 'Scarce item (out of stock)']];

function OrderDetail({ id, onClose }) {
  const o = usePoll(() => api.order(id), 2000, [id]);
  const h = usePoll(() => api.orderHistory(id), 2000, [id]);
  const t = usePoll(() => api.traces(id), 4000, [id]);
  return (
    <Card title={`Order ${short(id)}`} actions={<Button small onClick={onClose}>Close</Button>} className="detail">
      {o.loading ? <Spinner /> : o.error && !o.data ? <ErrorBox error={o.error} retry={o.reload} /> : (
        <>
          <div className="row gap wrap"><Pill value={o.data.status} />{o.data.lastError && <span className="muted">{o.data.lastError}</span>}</div>
          <dl className="kv">
            <dt>Order id</dt><dd className="mono">{o.data.orderId}</dd><dt>Item</dt><dd>{o.data.item.itemId} × {o.data.item.quantity}</dd>
            <dt>Reservation generation</dt><dd>{o.data.reservationGeneration}</dd><dt>Attempt</dt><dd>{o.data.attempt} of 3</dd><dt>Version</dt><dd>{o.data.version}</dd>
          </dl>
          <h4>Processing history</h4>
          {h.data ? (
            <ul className="list compact">
              {h.data.events.map((e) => <li key={e.eventId}>Published event {short(e.eventId)} (generation {e.generation}) at {fmtTime(e.publishedAt)}</li>)}
              {h.data.outcomes.map((x) => <li key={x.outcomeId}>Outcome <Pill value={x.result} /> attempt {x.attempt} at {fmtTime(x.recordedAt)}</li>)}
              {h.data.recoveries.map((x) => <li key={x.recoveryAttemptId}>Approved recovery: {x.resolution.replaceAll('_', ' ').toLowerCase()} (generation {x.fromGeneration} → {x.toGeneration})</li>)}
              {!h.data.events.length && <li className="muted">No events yet</li>}
            </ul>
          ) : <Spinner />}
          <h4>Traces</h4>
          {t.data?.length ? <ul className="list compact">{t.data.map((x) => (
            <li key={x.traceId}><Link to={`/traces/${x.traceId}`}>{short(x.traceId)} · {x.rootOperation} · {x.spanCount} spans</Link>{x.errorCount > 0 && <> <Pill value="ERROR" /></>}{x.contextLost && <> <Pill value="PARTIAL" /></>}</li>))}</ul>
            : <p className="muted">Spans are still being collected.</p>}
        </>
      )}
    </Card>
  );
}

export default function Orders() {
  const toast = useToast();
  const [item, setItem] = useState('demo-item');
  const [qty, setQty] = useState(1);
  const [busy, setBusy] = useState(false);
  const [sel, setSel] = useState(null);
  const list = usePoll(() => api.orders(40), 2000);
  const place = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      const o = await api.placeOrder(item, Number(qty));
      toast(`Order ${short(o.orderId)} accepted (${o.status.toLowerCase()}).`, o.status === 'FAILED' ? 'error' : 'success');
      setSel(o.orderId);
      list.reload();
    } catch (err) { toast(err.message, 'error'); } finally { setBusy(false); }
  };
  return (
    <div className="stack">
      <div className="page-head"><h1>Orders</h1></div>
      <div className="grid two wide-left">
        <div className="stack">
          <Card title="Place an order">
            <form className="form" onSubmit={place}>
              <Field label="Item"><select value={item} onChange={(e) => setItem(e.target.value)}>{ITEMS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
              <Field label="Quantity" hint="1 to 100"><input type="number" min="1" max="100" value={qty} onChange={(e) => setQty(e.target.value)} required /></Field>
              <Button type="submit" variant="primary" busy={busy}>Submit order</Button>
            </form>
          </Card>
          <Card title="Orders" actions={<span className="muted small">auto-refreshing</span>}>
            {list.loading ? <Spinner /> : list.error && !list.data ? <ErrorBox error={list.error} retry={list.reload} />
              : !list.data.length ? <Empty title="No orders yet" hint="Place your first order above." /> : (
              <div className="table-wrap"><table>
                <thead><tr><th>Order</th><th>Item</th><th>Status</th><th>Gen</th><th>Attempt</th><th>Updated</th></tr></thead>
                <tbody>{list.data.map((o) => (
                  <tr key={o.orderId} className={`clickable ${sel === o.orderId ? 'selected' : ''}`} onClick={() => setSel(o.orderId)}>
                    <td className="mono">{short(o.orderId)}</td><td>{o.item.itemId} × {o.item.quantity}</td><td><Pill value={o.status} /></td>
                    <td>{o.reservationGeneration}</td><td>{o.attempt}</td><td>{fmtTime(o.updatedAt)}</td></tr>))}</tbody>
              </table></div>)}
          </Card>
        </div>
        {sel ? <OrderDetail id={sel} onClose={() => setSel(null)} /> : <Card><Empty title="Select an order" hint="See its status, processing history, trace and recovery." /></Card>}
      </div>
    </div>
  );
}
