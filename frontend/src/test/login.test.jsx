import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import Login, { signInMessage } from '../pages/Login.jsx';
import { session } from '../api.js';

const respond = (routes) => vi.fn(async (url) => {
  const body = routes[url];
  return { ok: body !== undefined, status: body !== undefined ? 200 : 401, text: async () => JSON.stringify(body ?? { message: 'no' }) };
});

afterEach(() => { cleanup(); vi.unstubAllGlobals(); session.clear(); window.history.replaceState(null, '', '/'); });

describe('Login page', () => {
  it('offers Google sign-in for SJSU accounts and keeps the local form', async () => {
    vi.stubGlobal('fetch', respond({ '/api/auth/config': { google: true, password: true, allowedDomains: ['sjsu.edu'] } }));
    render(<Login onLogin={() => {}} />);
    const link = await screen.findByRole('link', { name: /sign in with google/i });
    expect(link.getAttribute('href')).toBe('/api/auth/google/start');
    expect(screen.getByText(/@sjsu.edu account/)).toBeTruthy();
    expect(screen.getByLabelText('Username')).toBeTruthy();
  });

  it('shows only the password form when Google is not configured', async () => {
    vi.stubGlobal('fetch', respond({ '/api/auth/config': { google: false, password: true, allowedDomains: ['sjsu.edu'] } }));
    render(<Login onLogin={() => {}} />);
    await screen.findByLabelText('Username');
    expect(screen.queryByRole('link', { name: /google/i })).toBeNull();
  });

  it('explains a refused account', async () => {
    window.history.replaceState(null, '', '/login?error=domain_not_allowed');
    vi.stubGlobal('fetch', respond({ '/api/auth/config': { google: true, password: false, allowedDomains: ['sjsu.edu'] } }));
    render(<Login onLogin={() => {}} />);
    expect((await screen.findByRole('alert')).textContent).toBe('Only @sjsu.edu Google accounts can sign in.');
    expect(window.location.search).toBe('');
  });

  it('completes sign-in from the token Google sign-in returns', async () => {
    window.history.replaceState(null, '', '/login#token=abc.def');
    const onLogin = vi.fn();
    vi.stubGlobal('fetch', respond({
      '/api/auth/config': { google: true, password: false, allowedDomains: ['sjsu.edu'] },
      '/api/auth/me': { name: 'lead@sjsu.edu', role: 'approver' },
    }));
    render(<Login onLogin={onLogin} />);
    await waitFor(() => expect(onLogin).toHaveBeenCalledWith({ name: 'lead@sjsu.edu', role: 'approver' }));
    expect(session.token).toBe('abc.def');
    expect(window.location.hash).toBe('');
  });

  it('has a message for every refusal reason', () => {
    for (const code of ['not_organization_account', 'email_not_verified', 'state_mismatch', 'access_denied', 'unknown'])
      expect(signInMessage(code, ['sjsu.edu']).length).toBeGreaterThan(10);
  });
});
