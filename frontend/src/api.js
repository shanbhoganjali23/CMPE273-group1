// Thin client for the control service (the only backend the browser talks to). Every call hits a real API.
const BASE = '/api';
const KEY = 'agentmesh.token';

export class ApiError extends Error {
  constructor(status, code, message) { super(message); this.status = status; this.code = code; }
}

export const session = {
  get token() { return sessionStorage.getItem(KEY); },
  set(token, user) { sessionStorage.setItem(KEY, token); sessionStorage.setItem(KEY + '.user', JSON.stringify(user)); },
  get user() { try { return JSON.parse(sessionStorage.getItem(KEY + '.user')); } catch { return null; } },
  clear() { sessionStorage.removeItem(KEY); sessionStorage.removeItem(KEY + '.user'); },
};

export const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : `k-${Date.now()}-${Math.random().toString(16).slice(2)}`);

async function request(method, path, { body, key } = {}) {
  const headers = { 'Content-Type': 'application/json' };
  if (session.token) headers.Authorization = `Bearer ${session.token}`;
  if (key) headers['Idempotency-Key'] = key;
  let res;
  try {
    res = await fetch(BASE + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new ApiError(0, 'NETWORK', 'Cannot reach the AgentMesh backend.');
  }
  const text = await res.text();
  const data = text ? JSON.parse(text) : null;
  if (res.status === 401 && path !== '/auth/login') {
    session.clear();
    window.dispatchEvent(new Event('agentmesh:unauthorized'));
  }
  if (!res.ok) throw new ApiError(res.status, data?.code || 'ERROR', data?.message || `Request failed (${res.status})`);
  return data;
}

const get = (p) => request('GET', p);
export const api = {
  login: (username, password) => request('POST', '/auth/login', { body: { username, password } }),
  authConfig: () => get('/auth/config'),
  me: () => get('/auth/me'),
  overview: () => get('/platform/overview'),
  stock: () => get('/platform/stock'),
  simulations: () => get('/simulations'),
  orders: (limit = 50) => get(`/orders?limit=${limit}`),
  order: (id) => get(`/orders/${id}`),
  orderHistory: (id) => get(`/orders/${id}/history`),
  placeOrder: (itemId, quantity, key = newKey()) => request('POST', '/orders', { body: { itemId, quantity }, key }),
  incidents: (limit = 30) => get(`/incidents?limit=${limit}`),
  incident: (id) => get(`/incidents/${id}`),
  action: (id) => get(`/actions/${id}`),
  decide: (actionId, decision, expectedVersion) =>
    request('POST', `/actions/${actionId}/approval`, { body: { decision, expectedVersion }, key: newKey() }),
  proposeAction: (incidentId, actionId, targetOrderId, expectedIncidentVersion) =>
    request('POST', `/incidents/${incidentId}/actions`, { body: { actionId, targetOrderId, expectedIncidentVersion }, key: newKey() }),
  reanalyze: (incidentId) => request('POST', `/incidents/${incidentId}/analysis`),
  recoveryBlocker: (incidentId) => get(`/incidents/${incidentId}/recovery-blocker`),
  analysisMode: () => get('/settings/analysis'),
  setAnalysisMode: (mode) => request('PUT', '/settings/analysis', { body: { mode } }),
  traces: (orderId) => get(`/traces?limit=40${orderId ? `&orderId=${orderId}` : ''}`),
  graph: (traceId) => get(`/traces/${traceId}/graph`),
  paymentFault: (body) => request('POST', '/simulations/payment-fault', { body }),
  workerPause: (body) => request('POST', '/simulations/worker-pause', { body }),
  aiFault: (body) => request('POST', '/simulations/ai-provider-fault', { body }),
  reset: () => request('POST', '/admin/reset'),
};

export const traceIdFromEvidence = (incident) => {
  const rec = incident?.evidence?.records?.find((r) => r.type === 'TRACE' && r.availability === 'AVAILABLE');
  const m = rec?.data?.reference?.match(/traces\/([0-9a-f]{32})\//);
  return m ? m[1] : null;
};
