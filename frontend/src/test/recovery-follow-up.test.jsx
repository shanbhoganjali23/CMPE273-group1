import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import IncidentDetail from '../pages/IncidentDetail.jsx';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('links a stalled payment recovery to the backlog without adding another approval button', async () => {
  const data = {
    '/api/incidents/payment-incident': {
      kind: 'PAYMENT_ERRORS', status: 'VERIFYING', targetOrderId: 'demo-order',
      evidence: { records: [] }, timeline: [],
      recoveryActions: [{
        recoveryActionId: 'payment-retry', actionId: 'CLEAR_PAYMENT_FAULT_AND_RETRY_ORDER', status: 'VERIFYING',
      }],
    },
    '/api/actions/payment-retry': { audit: [] },
    '/api/incidents/payment-incident/recovery-blocker': {
      blocker: { waitingMessages: 1, consumerCount: 0, relatedIncidentId: 'worker-backlog' },
    },
  };
  vi.stubGlobal('fetch', vi.fn(async (path) => ({ ok: true, text: async () => JSON.stringify(data[path]) })));
  render(
    <MemoryRouter initialEntries={['/incidents/payment-incident']} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <Routes><Route path="/incidents/:id" element={<IncidentDetail user={{ role: 'approver' }} />} /></Routes>
    </MemoryRouter>,
  );
  expect(await screen.findByText('Payment recovery is waiting on the Worker')).toBeTruthy();
  expect(screen.getByRole('link', { name: 'Open Worker backlog incident' }).getAttribute('href')).toBe('/incidents/worker-backlog');
  expect(screen.queryByRole('button', { name: 'Approve & execute' })).toBeNull();
});

it('explains a policy proposal when the LLM diagnosis is unavailable', async () => {
  const data = {
    '/api/incidents/worker-backlog': {
      kind: 'QUEUE_BACKLOG', status: 'AWAITING_APPROVAL', targetOrderId: 'demo-order', evidence: { records: [] }, timeline: [],
      diagnosis: { status: 'UNAVAILABLE', reasonCode: 'PROVIDER_UNAVAILABLE', message: 'The provider could not answer.' },
      recoveryActions: [{ recoveryActionId: 'worker-resume', actionId: 'RESUME_WORKER_CONSUMER',
        status: 'PENDING_APPROVAL', proposedBy: 'policy' }],
    },
    '/api/actions/worker-resume': { audit: [] },
  };
  vi.stubGlobal('fetch', vi.fn(async (path) => ({ ok: true, text: async () => JSON.stringify(data[path]) })));
  render(
    <MemoryRouter initialEntries={['/incidents/worker-backlog']} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <Routes><Route path="/incidents/:id" element={<IncidentDetail user={{ role: 'approver' }} />} /></Routes>
    </MemoryRouter>,
  );
  expect(await screen.findByText(/Control proposed the recovery using live checks/)).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Approve & execute' })).toBeTruthy();
});
