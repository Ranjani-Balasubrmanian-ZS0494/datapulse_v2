import React, { useState, useEffect, useCallback } from 'react'
import PipelineStatus from './components/PipelineStatus.jsx'
import IncidentList from './components/IncidentList.jsx'
import IncidentDetail from './components/IncidentDetail.jsx'
import AgentLog from './components/AgentLog.jsx'
import HILPanel from './components/HILPanel.jsx'
import { getPipelineStatus, getIncidents } from './api.js'

export default function App() {
  const [incidents, setIncidents] = useState([])
  const [pipelineStatus, setPipelineStatus] = useState(null)
  const [selectedIncidentId, setSelectedIncidentId] = useState(null)
  const [loading, setLoading] = useState(true)
  const [apiError, setApiError] = useState(null)

  const selectedIncident =
    incidents.find((i) => i.id === selectedIncidentId) ?? null

  const fetchAll = useCallback(async () => {
    try {
      const [status, list] = await Promise.all([
        getPipelineStatus(),
        getIncidents(),
      ])
      setPipelineStatus(status)
      setIncidents(list)
      setApiError(null)
    } catch (err) {
      setApiError(err.message)
    } finally {
      setLoading(false)
    }
  }, [])

  // Auto-select the first incident when the list loads or refreshes
  useEffect(() => {
    if (!selectedIncidentId && incidents.length > 0) {
      setSelectedIncidentId(incidents[0].id)
    }
  }, [incidents, selectedIncidentId])

  // Poll every 3 seconds
  useEffect(() => {
    fetchAll()
    const id = setInterval(fetchAll, 3000)
    return () => clearInterval(id)
  }, [fetchAll])

  return (
    <div className="app">
      {/* ── Top bar ───────────────────────────────────────────────────── */}
      <header className="app-header">
        <div className="header-brand">
          <span className="header-logo">⚡</span>
          <span className="header-title">Self-Healing Pipeline · Monitor</span>
        </div>
        {apiError && (
          <div className="header-error">⚠ API unreachable: {apiError}</div>
        )}
      </header>

      {/* ── Body ─────────────────────────────────────────────────────── */}
      <div className="app-body">
        {/* Left sidebar — incident list */}
        <aside className="sidebar">
          <div className="sidebar-header">
            <span className="sidebar-title">Incidents</span>
          </div>
          <IncidentList
            incidents={incidents}
            selectedId={selectedIncidentId}
            loading={loading}
            onSelect={setSelectedIncidentId}
          />
        </aside>

        {/* Right main panel */}
        <main className="main-content">
          {/* Pipeline health bar */}
          <PipelineStatus status={pipelineStatus} onRefresh={fetchAll} />

          <div className="main-scroll">
            {selectedIncident ? (
              <>
                {/* Detail + Log row */}
                <div className="detail-row">
                  <IncidentDetail incident={selectedIncident} />
                  <AgentLog incident={selectedIncident} />
                </div>

                {/* HIL panel — only when awaiting approval */}
                {selectedIncident.status === 'AWAITING_HIL' && (
                  <HILPanel
                    incident={selectedIncident}
                    onDecisionComplete={fetchAll}
                  />
                )}
              </>
            ) : (
              <div className="empty-state glass">
                <div className="empty-state-icon">📊</div>
                <h3>No Incident Selected</h3>
                <p>
                  Select an incident from the list, or click &ldquo;Trigger
                  Pipeline&rdquo; to simulate a failure and start the
                  self-healing loop.
                </p>
              </div>
            )}
          </div>
        </main>
      </div>
    </div>
  )
}
