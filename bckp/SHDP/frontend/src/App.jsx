import { useState, useEffect, useCallback } from 'react'
import PipelineDashboard from './components/PipelineDashboard.jsx'
import IncidentList from './components/IncidentList.jsx'
import IncidentDetail from './components/IncidentDetail.jsx'
import AgentLog from './components/AgentLog.jsx'
import HILPanel from './components/HILPanel.jsx'
import Integrations from './components/Integrations.jsx'
import { getPipelines, getIncidents } from './api.js'

const NAV_TABS = [
  { id: 'dashboard',    label: 'Dashboard' },
  { id: 'integrations', label: 'Integrations' },
]

export default function App() {
  const [pipelines, setPipelines] = useState([])
  const [incidents, setIncidents] = useState([])
  const [selectedPipelineName, setSelectedPipelineName] = useState(null)
  const [selectedIncidentId, setSelectedIncidentId] = useState(null)
  const [loading, setLoading] = useState(true)
  const [apiError, setApiError] = useState(null)
  const [activeTab, setActiveTab] = useState('dashboard')

  const filteredIncidents = selectedPipelineName
    ? incidents.filter((i) => i.pipeline_name === selectedPipelineName)
    : incidents

  const selectedIncident =
    incidents.find((i) => i.id === selectedIncidentId) ?? null

  const fetchAll = useCallback(async () => {
    try {
      const [pipelineList, incidentList] = await Promise.all([
        getPipelines(),
        getIncidents(),
      ])
      setPipelines(pipelineList)
      setIncidents(incidentList)
      setApiError(null)
    } catch (err) {
      setApiError(err.message)
    } finally {
      setLoading(false)
    }
  }, [])

  // Auto-select first incident when list loads / changes
  useEffect(() => {
    if (!selectedIncidentId && filteredIncidents.length > 0) {
      setSelectedIncidentId(filteredIncidents[0].id)
    }
  }, [filteredIncidents, selectedIncidentId])

  // Poll every 3 seconds
  useEffect(() => {
    fetchAll()
    const id = setInterval(fetchAll, 3000)
    return () => clearInterval(id)
  }, [fetchAll])

  const handlePipelineSelect = (name) => {
    setSelectedPipelineName(name === selectedPipelineName ? null : name)
    setSelectedIncidentId(null)
  }

  return (
    <div className="flex flex-col h-screen overflow-hidden bg-gray-950">
      {/* Header */}
      <header className="flex items-center justify-between px-6 py-3 border-b border-gray-800 bg-gray-900/80 backdrop-blur shrink-0">
        <div className="flex items-center gap-3">
          <div className="w-8 h-8 rounded-lg bg-blue-600 flex items-center justify-center text-sm font-bold text-white">
            ADF
          </div>
          <div>
            <h1 className="text-sm font-semibold text-white leading-none">
              Self-Healing Pipeline Monitor
            </h1>
            <p className="text-xs text-gray-500 mt-0.5">Azure Data Factory</p>
          </div>
        </div>

        <div className="flex items-center gap-4">
          {/* Nav tabs */}
          <nav className="flex gap-1">
            {NAV_TABS.map((tab) => (
              <button
                key={tab.id}
                onClick={() => setActiveTab(tab.id)}
                className={`text-xs px-3 py-1.5 rounded-md capitalize transition-colors
                  ${activeTab === tab.id
                    ? 'bg-gray-700 text-white'
                    : 'text-gray-400 hover:text-gray-200 hover:bg-gray-800'
                  }`}
              >
                {tab.label}
              </button>
            ))}
          </nav>

          <div className="flex items-center gap-1.5 text-xs text-gray-400">
            <span className="w-1.5 h-1.5 rounded-full bg-green-500 animate-pulse" />
            Live
          </div>
          {apiError && (
            <div className="text-xs text-red-400 bg-red-950/50 border border-red-800/50 px-3 py-1.5 rounded-lg">
              API unreachable: {apiError}
            </div>
          )}
        </div>
      </header>

      {/* Body */}
      {activeTab === 'integrations' && (
        <div className="flex-1 overflow-y-auto bg-gray-950">
          <Integrations />
        </div>
      )}
      <div className={`flex flex-1 overflow-hidden ${activeTab !== 'dashboard' ? 'hidden' : ''}`}>
        {/* Left sidebar */}
        <aside className="w-80 shrink-0 flex flex-col border-r border-gray-800 overflow-hidden">
          {/* Pipeline cards */}
          <div className="p-3 border-b border-gray-800">
            <p className="text-xs font-medium text-gray-500 uppercase tracking-wider mb-2 px-1">
              Pipelines
            </p>
            {loading ? (
              <div className="text-xs text-gray-600 px-1 py-2">Discovering pipelines...</div>
            ) : (
              <PipelineDashboard
                pipelines={pipelines}
                selectedPipelineName={selectedPipelineName}
                onSelect={handlePipelineSelect}
              />
            )}
          </div>

          {/* Incident list */}
          <div className="flex-1 overflow-hidden flex flex-col">
            <div className="flex items-center justify-between px-4 py-2.5 border-b border-gray-800">
              <p className="text-xs font-medium text-gray-500 uppercase tracking-wider">
                Incidents
                {selectedPipelineName && (
                  <span className="ml-1 text-blue-400 normal-case font-normal">
                    — {selectedPipelineName}
                  </span>
                )}
              </p>
              {selectedPipelineName && (
                <button
                  className="text-xs text-gray-500 hover:text-gray-300 transition-colors"
                  onClick={() => {
                    setSelectedPipelineName(null)
                    setSelectedIncidentId(null)
                  }}
                >
                  Clear
                </button>
              )}
            </div>
            <div className="flex-1 overflow-y-auto">
              <IncidentList
                incidents={filteredIncidents}
                selectedId={selectedIncidentId}
                loading={loading}
                onSelect={setSelectedIncidentId}
              />
            </div>
          </div>
        </aside>

        {/* Main content */}
        <main className="flex-1 overflow-y-auto bg-gray-950">
          {selectedIncident ? (
            <div className="p-5 space-y-4 min-h-full">
              {/* Detail + Log row */}
              <div className="grid grid-cols-1 xl:grid-cols-5 gap-4">
                <div className="xl:col-span-3">
                  <IncidentDetail incident={selectedIncident} />
                </div>
                <div className="xl:col-span-2">
                  <AgentLog incident={selectedIncident} />
                </div>
              </div>

              {/* HIL panel — only when awaiting a human decision */}
              {(selectedIncident.status === 'AWAITING_HIL' ||
                selectedIncident.status === 'AWAITING_MANUAL_FIX') && (
                <HILPanel
                  incident={selectedIncident}
                  onDecisionComplete={fetchAll}
                />
              )}
            </div>
          ) : (
            <div className="flex items-center justify-center h-full">
              <div className="text-center max-w-sm px-6">
                <div className="w-16 h-16 rounded-2xl bg-gray-800/60 border border-gray-700/50 flex items-center justify-center text-3xl mx-auto mb-4">
                  📊
                </div>
                <h3 className="text-base font-semibold text-gray-300 mb-2">
                  No Incident Selected
                </h3>
                <p className="text-sm text-gray-500 leading-relaxed">
                  {incidents.length === 0
                    ? 'No incidents detected yet. The system polls ADF automatically and will begin healing when a failure is found.'
                    : 'Select an incident from the sidebar to view diagnosis details and take action.'}
                </p>
              </div>
            </div>
          )}
        </main>
      </div>
    </div>
  )
}
