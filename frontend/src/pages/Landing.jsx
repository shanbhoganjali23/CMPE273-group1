import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';

const services = [
  { name: 'Order', icon: '▣', state: 'Healthy', tone: 'healthy', className: 'node-order' },
  { name: 'Inventory', icon: '◇', state: 'Healthy', tone: 'healthy', className: 'node-inventory' },
  { name: 'Payment', icon: '▤', state: 'Incident', tone: 'incident', className: 'node-payment' },
  { name: 'RabbitMQ', icon: '◈', state: 'Healthy', tone: 'healthy', className: 'node-rabbit' },
  { name: 'Worker', icon: '⚙', state: 'Healthy', tone: 'healthy', className: 'node-worker' },
];

export default function Landing() {
  const navigate = useNavigate();
  const [demoState, setDemoState] = useState('incident');
  const [demoRunning, setDemoRunning] = useState(false);
  const [showIncident, setShowIncident] = useState(false);
  const [showWorkspace, setShowWorkspace] = useState(false);

  useEffect(() => {
    if (!demoRunning) return undefined;
    const states = ['healthy', 'incident', 'recovery'];
    let index = states.indexOf(demoState);
    const timer = window.setInterval(() => {
      index = (index + 1) % states.length;
      setDemoState(states[index]);
      if (index === states.length - 1) window.setTimeout(() => setDemoRunning(false), 1800);
    }, 1800);
    return () => window.clearInterval(timer);
  }, [demoRunning, demoState]);

  const startDemo = () => {
    setDemoState('healthy');
    setDemoRunning(true);
    document.getElementById('live-demo')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  };

  const trySampleWorkspace = () => {
    navigate('/demo');
  };

  const paymentState = demoState === 'healthy' ? 'Healthy' : demoState === 'recovery' ? 'Recovering' : 'Incident';

  return (
    <div className="landing-page">
      <div className="landing-grid" aria-hidden="true" />
      <header className="landing-nav">
        <button className="landing-brand" onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })}>
          <span className="landing-mark">△</span>
          <span>AgentMesh</span>
          <small>AI-ASSISTED INCIDENT RESPONSE</small>
        </button>
        <nav className="landing-links" aria-label="Landing page navigation">
          <a href="#how-it-works">How it works</a>
          <a href="#capabilities">Capabilities</a>
          <a href="#live-demo">Live demo</a>
        </nav>
        <button className="landing-login" onClick={() => navigate('/login')}>Sign in</button>
      </header>

      <main>
        <section className="landing-hero">
          <div className="landing-copy">
            <div className="live-badge"><span /> LIVE SYSTEM SIMULATION</div>
            <h1>Watch your system <em>recover</em> in real time.</h1>
            <p>AgentMesh connects traces, metrics, logs, and messages to detect incidents, explain the root cause, and coordinate safe recovery across distributed services.</p>
            <div className="landing-actions">
              <button className="landing-primary" onClick={startDemo}><span>{demoRunning ? '◌' : '▶'}</span> {demoRunning ? 'Demo running...' : 'Run the demo'}</button>
              <button className="landing-secondary" onClick={() => navigate('/login')}>Open dashboard <span>↗</span></button>
            </div>
            <div className="landing-proof"><span>✓</span> Distributed traces <span>✓</span> AI-assisted diagnosis <span>✓</span> Controlled recovery</div>
          </div>

          <div className="landing-visual" id="live-demo">
            <div className="visual-header"><span><i /> AgentMesh — Live System</span><small>Updated just now · •••</small></div>
            <div className="service-map">
              <div className="map-glow" />
              <svg className="connection-lines" viewBox="0 0 620 360" aria-hidden="true">
                <path d="M105 175 C190 80 220 80 280 118" />
                <path d="M105 175 C190 175 220 175 280 175" />
                <path d="M105 175 C190 270 220 270 280 232" />
                <path d="M340 118 C415 80 430 80 500 145" />
                <path d="M340 175 C420 175 430 175 500 175" />
                <path d="M340 232 C415 270 430 270 500 205" />
              </svg>
              {services.map((service) => (
                <div className={`service-node ${service.className} ${service.name === 'Payment' && demoState === 'incident' ? 'incident' : service.name === 'Payment' && demoState === 'recovery' ? 'recovering' : ''}`} key={service.name}>
                  <strong><span className="node-icon">{service.icon}</span>{service.name}</strong>
                  <small><i /> {service.name === 'Payment' ? paymentState : service.state}</small>
                </div>
              ))}
              <div className={`incident-card ${demoState === 'healthy' ? 'demo-healthy' : ''}`}>
                <strong>{demoState === 'healthy' ? '✓ All services healthy' : demoState === 'recovery' ? '↻ Recovery in progress' : '⚠ Payment latency detected'}</strong>
                <small>{demoState === 'healthy' ? 'Sample system is operating normally' : demoState === 'recovery' ? 'Controlled recovery action is being verified' : 'Root cause analysis in progress'}</small>
                <div className="incident-metric"><span>p95 latency</span><b>{demoState === 'healthy' ? '210ms' : demoState === 'recovery' ? '840ms' : '3.42s'}</b><em>{demoState === 'healthy' ? 'normal' : demoState === 'recovery' ? 'improving' : '+271%'}</em></div>
                <button onClick={() => setShowIncident(true)}>View incident details →</button>
              </div>
            </div>
          </div>
        </section>

        <section className="demo-console" id="demo-console">
          <div className="demo-intro"><span className="section-kicker">PUBLIC SAMPLE WORKSPACE</span><h2>Try the workflow with sample data.</h2><p>No account required. Explore a safe simulation of detection, diagnosis, and recovery using fictional service data.</p><button className="landing-primary demo-launch" onClick={trySampleWorkspace}>{showWorkspace ? 'Workspace open ↓' : 'Try AgentMesh →'}</button></div>
          {showWorkspace && <div className="public-workspace">
            <div className="workspace-head"><div><strong>AgentMesh sample workspace</strong><small>Interactive preview · no account required</small></div><button className="workspace-reset" onClick={() => { setDemoState('healthy'); setDemoRunning(false); }}>Reset sample</button></div>
            <div className="workspace-toolbar"><div className="demo-tabs" role="tablist" aria-label="Sample system states">
              {['healthy', 'incident', 'recovery'].map((state) => <button key={state} className={demoState === state ? 'selected' : ''} onClick={() => { setDemoRunning(false); setDemoState(state); }} role="tab" aria-selected={demoState === state}>{state === 'healthy' ? '✓ Healthy system' : state === 'incident' ? '⚠ Incident detected' : '↻ Recovery verified'}</button>)}
            </div><button className="workspace-play" onClick={startDemo}>{demoRunning ? 'Simulation running...' : '▶ Play simulation'}</button></div>
            <div className="workspace-grid"><div className="workspace-card"><span className="workspace-label">SERVICE HEALTH</span><strong>{demoState === 'incident' ? '4 / 5' : '5 / 5'}</strong><div className="health-bars"><i/><i/><i/><i/>{demoState === 'incident' && <i className="off"/>}</div><small>{demoState === 'incident' ? 'Payment requires attention' : demoState === 'recovery' ? 'Recovery verified' : 'All services operating normally'}</small></div><div className="workspace-card"><span className="workspace-label">P95 LATENCY</span><strong>{demoState === 'healthy' ? '210ms' : demoState === 'recovery' ? '840ms' : '3.42s'}</strong><small className={demoState === 'incident' ? 'bad-text' : 'good-text'}>{demoState === 'healthy' ? 'Normal baseline' : demoState === 'recovery' ? 'Improving after failover' : '↑ 271% above baseline'}</small></div><div className="workspace-card"><span className="workspace-label">AI RECOMMENDATION</span><strong className="recommendation">{demoState === 'incident' ? 'Fail over payment provider' : demoState === 'recovery' ? 'Verify recovery signals' : 'Continue observing'}</strong><small>Based on sample traces and metrics</small></div></div>
            <div className="workspace-actions"><button className="workspace-action" onClick={() => setShowIncident(true)}>View incident details</button><button className="workspace-action primary-action" onClick={() => { setDemoRunning(false); setDemoState('recovery'); }}>Run sample recovery</button><button className="workspace-action" onClick={() => { setDemoRunning(false); setDemoState('healthy'); }}>Clear sample incident</button></div>
            <div className="demo-note"><span>ⓘ</span> Sample data only. Sign in to access your real AgentMesh dashboard. <button onClick={() => navigate('/login')}>Sign in →</button></div>
          </div>}
        </section>

        <section className="recovery-strip" id="how-it-works">
          <div className="recovery-title"><span>⚠</span><div><strong>Incident response</strong><small>Payment service degradation</small></div></div>
          <div className="recovery-steps"><div className="done"><span>✓</span><b>Detect</b><small>Anomaly identified</small></div><div className="current"><span>✦</span><b>Diagnose</b><small>Root cause analyzed</small></div><div><span>3</span><b>Recover</b><small>Service restoring...</small></div></div>
          <div className="recovery-eta">ETA <b>~18s</b></div>
        </section>

        <section className="landing-flow">
          <article><span className="flow-icon blue">◉</span><h2>Observe</h2><p>See the full request path across services, dependencies, and queues.</p></article>
          <div className="flow-arrow">→</div>
          <article><span className="flow-icon purple">✦</span><h2>Diagnose</h2><p>Let AI correlate signals and explain the most likely root cause.</p></article>
          <div className="flow-arrow">→</div>
          <article><span className="flow-icon green">ϟ</span><h2>Recover</h2><p>Apply safe, controlled actions and verify that the system is healthy.</p></article>
        </section>

        <section className="capabilities" id="capabilities">
          <div className="section-heading"><span>BUILT FOR DISTRIBUTED SYSTEMS</span><h2>One clear view from failure to recovery.</h2></div>
          <div className="capability-grid"><article><span>⌁</span><h3>Distributed traces</h3><p>Follow a request across services and asynchronous boundaries.</p></article><article><span>✦</span><h3>AI diagnosis</h3><p>Turn noisy signals into a clear, actionable explanation.</p></article><article><span>◈</span><h3>Controlled recovery</h3><p>Use policies, approvals, and audit trails for safer actions.</p></article><article><span>▥</span><h3>Observable by design</h3><p>Metrics, logs, and traces work together in one workflow.</p></article></div>
        </section>
      </main>

      {showIncident && (
        <div className="demo-modal-backdrop" role="presentation" onClick={() => setShowIncident(false)}>
          <section className="demo-modal" role="dialog" aria-modal="true" aria-labelledby="demo-incident-title" onClick={(event) => event.stopPropagation()}>
            <div className="demo-modal-head"><div><span className="section-kicker">SAMPLE INCIDENT · INC-2048</span><h2 id="demo-incident-title">Payment latency detected</h2></div><button className="demo-modal-close" onClick={() => setShowIncident(false)} aria-label="Close incident details">×</button></div>
            <div className="demo-incident-summary"><span className="demo-alert-icon">⚠</span><div><strong>Payment service is degraded</strong><p>AgentMesh detected an increase in response latency across the sample checkout flow.</p></div><span className="demo-severity">SEV-2</span></div>
            <div className="demo-detail-grid"><div><h3>What happened?</h3><dl className="demo-kv"><dt>Started</dt><dd>Today, 14:27 UTC</dd><dt>Impact</dt><dd>Checkout requests delayed</dd><dt>Error rate</dt><dd>0.8% <em>↑ 0.6 pp</em></dd><dt>p95 latency</dt><dd>3.42s <em>↑ 271%</em></dd></dl></div><div><h3>Evidence collected</h3><ul className="demo-evidence"><li><span>✓</span> Trace latency increased after Order → Payment</li><li><span>✓</span> Payment provider timeout detected</li><li><span>✓</span> RabbitMQ retry queue remains healthy</li></ul></div></div>
            <div className="demo-root-cause"><span>✦</span><div><strong>Probable root cause</strong><p>Downstream payment-provider timeout. AgentMesh recommends failing over to the backup provider and replaying the retry queue.</p></div></div>
            <div className="demo-trace"><span className="trace-step done">Order <b>200</b></span><i>→</i><span className="trace-step done">Inventory <b>200</b></span><i>→</i><span className="trace-step bad">Payment <b>timeout</b></span><i>→</i><span className="trace-step">Worker <b>waiting</b></span></div>
            <div className="demo-modal-actions"><button className="landing-secondary" onClick={() => { setShowIncident(false); setDemoState('recovery'); }}>Preview recovery →</button><button className="demo-close-action" onClick={() => setShowIncident(false)}>Continue exploring</button></div>
          </section>
        </div>
      )}

      <footer className="landing-footer"><span>AgentMesh</span><small>Make distributed systems easier to understand.</small><button onClick={trySampleWorkspace}>Try AgentMesh →</button></footer>
    </div>
  );
}
