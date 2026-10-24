import { useCallback, useEffect, useRef, useState } from 'react';

/** Poll an async function. Keeps the last good data while refreshing; exposes loading and error states. */
export function usePoll(fn, intervalMs = 3000, deps = []) {
  const [state, setState] = useState({ data: undefined, error: null, loading: true });
  const fnRef = useRef(fn);
  fnRef.current = fn;
  const run = useCallback(async () => {
    try {
      const data = await fnRef.current();
      setState({ data, error: null, loading: false });
    } catch (error) {
      setState((s) => ({ data: s.data, error, loading: false }));
    }
  }, []);
  useEffect(() => {
    let alive = true;
    setState((s) => ({ ...s, loading: s.data === undefined }));
    run();
    const t = intervalMs ? setInterval(() => alive && run(), intervalMs) : null;
    return () => { alive = false; if (t) clearInterval(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [intervalMs, run, ...deps]);
  return { ...state, reload: run };
}

export const fmtTime = (iso) => (iso ? new Date(iso).toLocaleTimeString() : '—');
export const fmtDateTime = (iso) => (iso ? new Date(iso).toLocaleString() : '—');
export const short = (id) => (id ? String(id).slice(0, 8) : '—');
