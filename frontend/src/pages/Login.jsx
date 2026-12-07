import { useEffect, useState } from 'react';
import { api, session } from '../api.js';
import { Button, Field } from '../components/UI.jsx';

// Reasons the control service sends back in /login?error=... after Google sign-in.
const domainsText = (domains) => (domains?.length && !domains.includes('*') ? domains.map((d) => `@${d}`).join(' or ') : 'an allowed');
export const signInMessage = (code, domains) => ({
  domain_not_allowed: `Only ${domainsText(domains)} Google accounts can sign in.`,
  not_organization_account: `Use your ${domainsText(domains)} university Google account, not a personal Google account.`,
  email_not_verified: 'Google has not verified this email address.',
  invalid_email: 'Google returned an email address that is not valid.',
  state_mismatch: 'The sign-in session expired or was started in another tab. Please try again.',
  access_denied: 'Google sign-in was cancelled.',
  not_configured: 'Google sign-in is not configured on this server.',
  google_error: 'Google sign-in failed. Please try again.',
}[code] || 'Sign-in failed. Please try again.');

export default function Login({ onLogin }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [methods, setMethods] = useState(null);

  useEffect(() => {
    let cancelled = false;
    const hash = new URLSearchParams(window.location.hash.slice(1));
    const query = new URLSearchParams(window.location.search);
    const token = hash.get('token');
    const failure = query.get('error');
    if (token || failure) window.history.replaceState(null, '', '/login'); // keep the token out of history
    api.authConfig()
      .then((m) => { if (!cancelled) { setMethods(m); if (failure) setError(signInMessage(failure, m.allowedDomains)); } })
      .catch(() => { if (!cancelled) { setMethods({ password: true, google: false }); if (failure) setError(signInMessage(failure)); } });
    if (token) {
      // Back from Google: the control service issued a normal session token; ask it who we are.
      setBusy(true);
      session.set(token, null);
      api.me()
        .then((user) => { session.set(token, user); if (!cancelled) onLogin(user); })
        .catch((err) => { session.clear(); if (!cancelled) { setError(err.message); setBusy(false); } });
    }
    return () => { cancelled = true; };
  }, []);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const r = await api.login(username, password);
      session.set(r.token, r.user);
      onLogin(r.user);
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  };

  return (
    <div className="login-wrap">
      <form className="card login" onSubmit={submit}>
        <div className="brand"><span className="logo-mark">△</span><div><strong>AgentMesh</strong><small>Sign in to the operations dashboard</small></div></div>
        {methods?.google && (
          <>
            <a className="btn primary google" href="/api/auth/google/start" aria-disabled={busy}>
              <span className="g-mark" aria-hidden="true">G</span>Sign in with Google
            </a>
            <small className="muted center">Use your {domainsText(methods.allowedDomains)} account.</small>
          </>
        )}
        {methods?.google && methods?.password && <div className="or"><span>or use a local account</span></div>}
        {methods?.password && (
          <>
            <Field label="Username"><input value={username} onChange={(e) => setUsername(e.target.value)} autoFocus={!methods.google} autoComplete="username" required /></Field>
            <Field label="Password"><input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required /></Field>
          </>
        )}
        {error && <div className="state error" role="alert">{error}</div>}
        {methods?.password && <Button type="submit" variant={methods.google ? 'default' : 'primary'} busy={busy}>Sign in</Button>}
        {!methods && <div className="state" role="status"><span className="spinner" />Loading…</div>}
        <small className="muted">Approvers can approve recovery actions and run simulations; viewers have read-only access.</small>
      </form>
    </div>
  );
}
