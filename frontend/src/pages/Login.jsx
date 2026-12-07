import { useState } from 'react';
import { api, session } from '../api.js';
import { Button, Field } from '../components/UI.jsx';

export default function Login({ onLogin }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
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
        <Field label="Username"><input value={username} onChange={(e) => setUsername(e.target.value)} autoFocus autoComplete="username" required /></Field>
        <Field label="Password"><input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required /></Field>
        {error && <div className="state error" role="alert">{error}</div>}
        <Button type="submit" variant="primary" busy={busy}>Sign in</Button>
        <small className="muted">Approvers can approve recovery actions and run simulations; viewers have read-only access.</small>
      </form>
    </div>
  );
}
