import { useEffect, useState } from 'react';
import { NavLink, Navigate, Route, Routes, useNavigate } from 'react-router-dom';
import { session } from './api.js';
import Login from './pages/Login.jsx';
import Overview from './pages/Overview.jsx';
import Orders from './pages/Orders.jsx';
import Services from './pages/Services.jsx';
import Incidents from './pages/Incidents.jsx';
import IncidentDetail from './pages/IncidentDetail.jsx';
import Traces from './pages/Traces.jsx';
import TraceDetail from './pages/TraceDetail.jsx';
import Simulations from './pages/Simulations.jsx';
import AnalysisSettings from './pages/AnalysisSettings.jsx';
import Landing from './pages/Landing.jsx';
import DemoWorkspace from './pages/DemoWorkspace.jsx';

const NAV = [['/', 'Overview', '◎'], ['/orders', 'Orders', '▤'], ['/services', 'Services & queues', '⛁'], ['/incidents', 'Incidents', '⚠'],
  ['/traces', 'Traces & graph', '⌥'], ['/simulations', 'Failure simulation', '⚡']];

export default function App() {
  const [user, setUser] = useState(session.user);
  const [menu, setMenu] = useState(false);
  const nav = useNavigate();
  useEffect(() => {
    const out = () => { setUser(null); nav('/login'); };
    window.addEventListener('agentmesh:unauthorized', out);
    return () => window.removeEventListener('agentmesh:unauthorized', out);
  }, [nav]);

  if (!user) {
    return (
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route path="/demo" element={<DemoWorkspace />} />
        <Route path="/login" element={<Login onLogin={(u) => { setUser(u); nav('/'); }} />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    );
  }
  return (
    <div className="shell">
      <aside className={`sidebar ${menu ? 'open' : ''}`}>
        <div className="brand"><span className="logo-mark">△</span><div><strong>AgentMesh</strong><small>incident response for async systems</small></div></div>
        <nav onClick={() => setMenu(false)}>
          {NAV.map(([to, label, icon]) => <NavLink key={to} to={to} end={to === '/'} className={({ isActive }) => (isActive ? 'active' : '')}><span>{icon}</span>{label}</NavLink>)}
        </nav>
        <div className="userbox">
          <div><strong>{user.name}</strong><small>{user.role}</small></div>
          <button className="btn small" onClick={() => { session.clear(); setUser(null); nav('/login'); }}>Sign out</button>
        </div>
      </aside>
      <main>
        <header className="topbar"><button className="btn small menu-btn" onClick={() => setMenu(!menu)} aria-label="Toggle navigation">☰</button><span className="topbar-title">AgentMesh operations dashboard</span><span className="topbar-status"><i /> Live monitoring</span></header>
        <div className="content">
          <Routes>
            <Route path="/" element={<Overview user={user} />} />
            <Route path="/orders" element={<Orders />} />
            <Route path="/services" element={<Services />} />
            <Route path="/incidents" element={<Incidents />} />
            <Route path="/incidents/:id" element={<IncidentDetail user={user} />} />
            <Route path="/traces" element={<Traces />} />
            <Route path="/traces/:traceId" element={<TraceDetail />} />
            <Route path="/simulations" element={<Simulations user={user} />} />
            <Route path="/settings/analysis" element={user.role === 'approver' ? <AnalysisSettings /> : <Navigate to="/" replace />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </div>
      </main>
    </div>
  );
}
