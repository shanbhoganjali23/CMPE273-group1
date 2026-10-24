import { createContext, useCallback, useContext, useState } from 'react';

const TONE = {
  green: ['UP', 'COMPLETED', 'SUCCEEDED', 'RESOLVED', 'AVAILABLE', 'COMPLETE', 'OK', 'APPROVED'],
  red: ['DOWN', 'FAILED', 'ERROR', 'UNAVAILABLE', 'REJECTED'],
  blue: ['PROCESSING', 'ANALYZING', 'RECOVERING', 'VERIFYING', 'EXECUTING', 'PENDING'],
  amber: ['OPEN', 'AWAITING_APPROVAL', 'PENDING_APPROVAL', 'REVIEW_REQUIRED', 'PARTIAL'],
};
export const toneOf = (s) => Object.keys(TONE).find((t) => TONE[t].includes(s)) || 'gray';

export function Pill({ value, tone }) {
  return <span className={`pill pill-${tone || toneOf(value)}`}>{String(value).replaceAll('_', ' ')}</span>;
}
export const Card = ({ title, actions, children, className = '' }) => (
  <section className={`card ${className}`}>
    {(title || actions) && <header className="card-head"><h3>{title}</h3><div className="row gap">{actions}</div></header>}
    {children}
  </section>
);
export const Spinner = ({ label = 'Loading…' }) => <div className="state" role="status"><span className="spinner" />{label}</div>;
export const Empty = ({ title, hint }) => <div className="state empty"><strong>{title}</strong>{hint && <span>{hint}</span>}</div>;
export const ErrorBox = ({ error, retry }) => (
  <div className="state error" role="alert">
    <strong>{error?.message || 'Something went wrong'}</strong>
    {retry && <button className="btn small" onClick={retry}>Retry</button>}
  </div>
);
export function Button({ onClick, children, variant = 'default', disabled, busy, small, title, type = 'button' }) {
  return (
    <button type={type} className={`btn ${variant} ${small ? 'small' : ''}`} onClick={onClick} disabled={disabled || busy} title={title}>
      {busy && <span className="spinner tiny" />}{children}
    </button>
  );
}
export const Metric = ({ label, value, sub, tone }) => (
  <div className={`metric ${tone ? `metric-${tone}` : ''}`}><span className="metric-label">{label}</span><span className="metric-value">{value}</span>{sub && <span className="metric-sub">{sub}</span>}</div>
);
export const Field = ({ label, children, hint }) => <label className="field"><span>{label}</span>{children}{hint && <small>{hint}</small>}</label>;

const ToastCtx = createContext(() => {});
export const useToast = () => useContext(ToastCtx);
export function ToastProvider({ children }) {
  const [items, setItems] = useState([]);
  const push = useCallback((message, kind = 'info') => {
    const id = Math.random();
    setItems((x) => [...x, { id, message, kind }]);
    setTimeout(() => setItems((x) => x.filter((i) => i.id !== id)), 5000);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" aria-live="polite">{items.map((t) => <div key={t.id} className={`toast toast-${t.kind}`}>{t.message}</div>)}</div>
    </ToastCtx.Provider>
  );
}
