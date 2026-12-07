import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import AnalysisSettings from '../pages/AnalysisSettings.jsx';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('switches between deterministic and AI diagnosis through the API', async () => {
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
  render(<AnalysisSettings />);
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

it('disables the switch if the deployment has no LLM configured', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => ({
    ok: true, text: async () => JSON.stringify({ mode: 'rules', llmModelId: null }),
  })));
  render(<AnalysisSettings />);
  expect((await screen.findByRole('switch')).disabled).toBe(true);
});
