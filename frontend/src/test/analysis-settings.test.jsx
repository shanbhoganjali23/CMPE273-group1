import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import App from '../App.jsx';
import { session } from '../api.js';
import AnalysisSettings from '../pages/AnalysisSettings.jsx';

afterEach(() => {
  cleanup();
  session.clear();
  vi.unstubAllGlobals();
});

it('lets an approver open the settings URL and switch diagnosis modes', async () => {
  session.set('test-token', { name: 'Operator', role: 'approver' });
  let mode = 'rules';
  const save = vi.fn();
  vi.stubGlobal('fetch', vi.fn(async (path, request) => {
    expect(path).toBe('/api/settings/analysis');
    if (request.method === 'PUT') {
      mode = JSON.parse(request.body).mode;
      save(mode);
    }
    return { ok: true, text: async () => JSON.stringify({ mode, llmModelId: 'openai/gpt-oss-20b' }) };
  }));
  render(
    <MemoryRouter initialEntries={['/settings/analysis']}>
      <App />
    </MemoryRouter>
  );
  const toggle = await screen.findByRole('switch', { name: 'Use AI for diagnosis' });
  expect(toggle.getAttribute('aria-checked')).toBe('false');
  fireEvent.click(toggle);
  await waitFor(() => expect(toggle.getAttribute('aria-checked')).toBe('true'));
  expect(screen.getByRole('status').textContent).toContain('openai/gpt-oss-20b');
  await waitFor(() => expect(toggle.disabled).toBe(false));
  fireEvent.click(toggle);
  await waitFor(() => expect(toggle.getAttribute('aria-checked')).toBe('false'));
  expect(save.mock.calls).toEqual([['llm'], ['rules']]);
});

it('keeps the settings page and its API request away from viewers', async () => {
  session.set('test-token', { name: 'Viewer', role: 'viewer' });
  const fetchRequests = vi.fn(async () => ({
    ok: false, status: 503, text: async () => JSON.stringify({ message: 'Test overview unavailable' }),
  }));
  vi.stubGlobal('fetch', fetchRequests);
  render(
    <MemoryRouter initialEntries={['/settings/analysis']}>
      <App />
    </MemoryRouter>
  );
  await waitFor(() => expect(fetchRequests).toHaveBeenCalledWith('/api/platform/overview', expect.anything()));
  expect(screen.queryByRole('switch')).toBeNull();
  expect(fetchRequests.mock.calls.some(([path]) => path === '/api/settings/analysis')).toBe(false);
});

it('disables the switch if the deployment has no LLM configured', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => ({
    ok: true, text: async () => JSON.stringify({ mode: 'rules', llmModelId: null }),
  })));
  render(<AnalysisSettings />);
  expect((await screen.findByRole('switch')).disabled).toBe(true);
});
