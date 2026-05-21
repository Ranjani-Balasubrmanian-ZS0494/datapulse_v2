import { BrowserRouter, Routes, Route, NavLink, Navigate } from 'react-router-dom'
import { useState, useEffect } from 'react'
import IncidentList from './components/IncidentList'
import IncidentDetail from './components/IncidentDetail'
import NotificationBell from './components/NotificationBell'
import QuarantineViewer from './components/QuarantineViewer'
import RuleManager from './components/RuleManager'
import AnalyticsDashboard from './components/AnalyticsDashboard'

function useBackendStatus() {
  const [status, setStatus] = useState('checking')
  useEffect(() => {
    const check = () =>
      fetch('http://localhost:8000/health')
        .then(r => r.ok ? setStatus('ok') : setStatus('degraded'))
        .catch(() => setStatus('offline'))
    check()
    const t = setInterval(check, 30000)
    return () => clearInterval(t)
  }, [])
  return status
}

function StatusDot({ status }) {
  const styles = {
    ok:       { dot: 'bg-green-400',  label: 'System Online',  text: 'text-green-400' },
    degraded: { dot: 'bg-yellow-400', label: 'Degraded',       text: 'text-yellow-400' },
    offline:  { dot: 'bg-red-400',    label: 'Offline',        text: 'text-red-400' },
    checking: { dot: 'bg-gray-400',   label: 'Connecting…',    text: 'text-gray-400' },
  }
  const s = styles[status] || styles.checking
  return (
    <div className="flex items-center gap-1.5 text-xs">
      <span className={`relative flex h-2 w-2`}>
        {status === 'ok' && (
          <span className={`animate-ping absolute inline-flex h-full w-full rounded-full ${s.dot} opacity-60`} />
        )}
        <span className={`relative inline-flex rounded-full h-2 w-2 ${s.dot}`} />
      </span>
      <span className={s.text}>{s.label}</span>
    </div>
  )
}

function Nav() {
  const backendStatus = useBackendStatus()

  const linkClass = ({ isActive }) =>
    `px-4 py-2 rounded-lg text-sm font-medium transition-colors ${
      isActive
        ? 'bg-gray-700 text-white'
        : 'text-gray-400 hover:text-white hover:bg-gray-800'
    }`

  return (
    <header className="bg-gray-900 border-b border-gray-800 sticky top-0 z-40 backdrop-blur">
      <div className="max-w-6xl mx-auto px-6 h-14 flex items-center gap-6">
        {/* Logo */}
        <div className="flex items-center gap-2 shrink-0">
          <div className="h-7 w-7 bg-blue-600 rounded-md flex items-center justify-center">
            <span className="text-white text-xs font-bold">DP</span>
          </div>
          <span className="text-white font-bold text-base tracking-tight">DataPulse</span>
        </div>

        {/* Nav links */}
        <nav className="flex items-center gap-1 flex-1">
          <NavLink to="/incidents"  className={linkClass}>Incidents</NavLink>
          <NavLink to="/quarantine" className={linkClass}>Quarantine</NavLink>
          <NavLink to="/rules"      className={linkClass}>Fix Rules</NavLink>
          <NavLink to="/analytics"  className={linkClass}>Analytics</NavLink>
        </nav>

        {/* Right side */}
        <div className="flex items-center gap-4 shrink-0">
          <StatusDot status={backendStatus} />
          <NotificationBell />
        </div>
      </div>
    </header>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <div className="min-h-screen bg-gray-950 text-gray-100">
        <Nav />
        <main className="max-w-6xl mx-auto">
          <Routes>
            <Route path="/"              element={<Navigate to="/incidents" replace />} />
            <Route path="/incidents"     element={<IncidentList />} />
            <Route path="/incidents/:id" element={<IncidentDetail />} />
            <Route path="/quarantine"    element={<QuarantineViewer />} />
            <Route path="/rules"         element={<RuleManager />} />
            <Route path="/analytics"     element={<AnalyticsDashboard />} />
          </Routes>
        </main>
      </div>
    </BrowserRouter>
  )
}
