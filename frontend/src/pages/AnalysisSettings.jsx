import { useState } from 'react';
import { api } from '../api.js';
import { Card, ErrorBox, Spinner, useToast } from '../components/UI.jsx';
import { usePoll } from '../hooks.js';

export default function AnalysisSettings() {
  const settings = usePoll(api.analysisMode, 0);
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const llmEnabled = settings.data?.mode === 'llm';
  const llmModel = settings.data?.llmModelId;

  async function toggle() {
    setBusy(true);
    try {
      await api.setAnalysisMode(llmEnabled ? 'rules' : 'llm');
      await settings.reload();
    } catch (error) {
      toast(error.message, 'error');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack">
      <div className="page-head"><h1>Analysis settings</h1></div>
      {settings.loading && <Spinner />}
      {settings.error && <ErrorBox error={settings.error} retry={settings.reload} />}
      {settings.data && (
        <Card title="Incident diagnosis">
          <div className="stack tight">
            <div className="row gap wrap">
              <button type="button" role="switch" aria-checked={llmEnabled} className={`btn ${llmEnabled ? 'primary' : ''}`}
                disabled={busy || !llmModel || Boolean(settings.error)} onClick={toggle}>Use AI for diagnosis</button>
              <span role="status">{llmEnabled ? `AI enabled · ${llmModel}` : 'Deterministic rules'}</span>
            </div>
            {!llmModel && <p className="muted">Configure an LLM provider and API key on the Analysis service to enable AI.</p>}
            <p className="muted">This setting applies to new diagnoses and to unresolved incidents when you re-run analysis.</p>
          </div>
        </Card>
      )}
    </div>
  );
}
