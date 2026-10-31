import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { layoutGraph } from '../components/GraphView.jsx';
import GraphView from '../components/GraphView.jsx';
import { toneOf } from '../components/UI.jsx';
import { traceIdFromEvidence } from '../api.js';

const graph = {
  traceId: 'a'.repeat(32), completeness: 'PARTIAL', gaps: ['No consumer span recorded for message m'],
  nodes: [
    { id: 't:1', traceId: 't', spanId: '1', service: 'order-service', operation: 'POST /orders', kind: 'SERVER', status: 'OK', startedAt: '2026-01-01T00:00:00.000Z', durationMs: 30 },
    { id: 't:2', traceId: 't', spanId: '2', service: 'worker-service', operation: 'worker.consume order.created', kind: 'CONSUMER', status: 'OK', startedAt: '2026-01-01T00:00:01.000Z', durationMs: 20 },
    { id: 't:3', traceId: 't', spanId: '3', service: 'payment-service', operation: 'POST /internal/payments', kind: 'SERVER', status: 'ERROR', errorCode: 'PAYMENT_FAULT_INJECTED', startedAt: '2026-01-01T00:00:02.000Z', durationMs: 5 },
  ],
  edges: [{ id: 'e1', source: 't:1', target: 't:2', type: 'MESSAGE_CORRELATION' }, { id: 'e2', source: 't:2', target: 't:3', type: 'PARENT_CHILD' }],
};

describe('graph layout', () => {
  it('places one swim-lane per service and orders spans by start time', () => {
    const l = layoutGraph(graph);
    expect(l.lanes).toEqual(['order-service', 'worker-service', 'payment-service']);
    expect(l.pos['t:1'].y).toBeLessThan(l.pos['t:2'].y);
    expect(l.pos['t:2'].x).toBeGreaterThan(l.pos['t:1'].x);
    expect(l.edges).toHaveLength(2);
  });
  it('renders nodes, gaps and the error code', () => {
    render(<GraphView graph={graph} />);
    expect(screen.getByText(/No consumer span recorded/)).toBeTruthy();
    expect(screen.getByText(/PAYMENT_FAULT/)).toBeTruthy();
    expect(screen.getByText('PARTIAL')).toBeTruthy();
  });
});

describe('helpers', () => {
  it('maps statuses to tones', () => {
    expect(toneOf('FAILED')).toBe('red');
    expect(toneOf('AWAITING_APPROVAL')).toBe('amber');
    expect(toneOf('RESOLVED')).toBe('green');
  });
  it('extracts the trace id from incident evidence', () => {
    const id = 'b'.repeat(32);
    const inc = { evidence: { records: [{ type: 'TRACE', availability: 'AVAILABLE', data: { reference: `analysis-service:/traces/${id}/graph` } }] } };
    expect(traceIdFromEvidence(inc)).toBe(id);
    expect(traceIdFromEvidence({ evidence: { records: [] } })).toBeNull();
  });
});
