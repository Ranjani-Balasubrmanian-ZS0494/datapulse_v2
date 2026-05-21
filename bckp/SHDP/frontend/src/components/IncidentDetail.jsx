import { useState, useEffect } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { getIncident, deleteIncident } from '../api'
import useWebSocket from '../hooks/useWebSocket'
import AgentLog from './AgentLog'
import ChatHIL from './ChatHIL'
import AuditLog from './AuditLog'
import ExperienceLog from './ExperienceLog'

const DRY_RUN_STYLE = {
  PASS: 'bg-green-900 text-green-200 border-green-700',
  FAIL: 'bg-red-900 text-red-200 border-red-700',
}

export default function IncidentDetail() {
  const { id } = useParams()
  const navigate = useNavigate()
  const [incident, setIncident] = useState(null)
  const [error, setError] = useState('')

  const load = () => getIncident(id).then(setIncident).catch(e => setError(e.message))

  const handleDelete = async () => {
    if (!window.confirm('Delete this incident? This cannot be undone.')) return
    await deleteIncident(id)
    navigate('/incidents')
  }

  useEffect(() => { load() }, [id])

  // Poll every 3 s while incident is active; once terminal, do a final fresh fetch then stop
  useEffect(() => {
    const ACTIVE = ['DETECTING', 'RCA_IN_PROGRESS', 'PLAYBOOK_IN_PROGRESS', 'AWAITING_HIL', 'FIXING']
    const TERMINAL = ['RESOLVED', 'REJECTED', 'FIX_FAILED', 'AWAITING_MANUAL_FIX']
    let intervalId = null
    let finalFetched = false

    const tick = () => {
      const status = incident?.status
      if (!status) return
      if (ACTIVE.includes(status)) {
        load()
      } else if (TERMINAL.includes(status) && !finalFetched) {
        finalFetched = true
        load()             // one last fetch to get the complete persisted log
        clearInterval(intervalId)
      }
    }

    intervalId = setInterval(tick, 3000)
    return () => clearInterval(intervalId)
  }, [incident?.status, id])

  const { lastMessage } = useWebSocket(`/ws/incidents/${id}`)

  useEffect(() => {
    if (!lastMessage) return
    if (lastMessage.type === 'incident_update' && lastMessage.incident_id === id) {
      setIncident(prev => {
        if (!prev) return prev
        const updated = { ...prev, status: lastMessage.status }
        if (lastMessage.log_entry) {
          const existing = prev.agent_log || []
          const ts = lastMessage.log_entry.timestamp
          const isDup = existing.some(e => e.timestamp === ts && e.agent === lastMessage.log_entry.agent)
          updated.agent_log = isDup ? existing : [...existing, lastMessage.log_entry]
        }
        return updated
      })
    }
  }, [lastMessage, id])

  if (error) return <div className="p-6 text-red-400">{error}</div>
  if (!incident) return <div className="p-6 text-gray-400">Loading…</div>

  const confidence = incident.rca_confidence ?? null

  return (
    <div className="p-6 max-w-4xl mx-auto space-y-6">
      {/* Header */}
      <div>
        <div className="flex items-center gap-3 mb-1">
          <span className="text-2xl font-bold text-white">{incident.pipeline_name || 'Unknown Pipeline'}</span>
          <button
            onClick={handleDelete}
            className="ml-auto text-red-500 border border-red-500 hover:bg-red-500 hover:text-white px-3 py-1 rounded text-sm transition-colors"
          >
            🗑 Delete Incident
          </button>
          {incident.priority && (
            <span className="px-2 py-0.5 rounded text-xs font-bold bg-orange-600 text-white">{incident.priority}</span>
          )}
        </div>
        <div className="flex items-center gap-2 text-sm text-gray-400">
          <span className="font-medium text-blue-400">{incident.status}</span>
          {incident.platform_hint && <><span>·</span><span>{incident.platform_hint}</span></>}
        </div>
        {incident.summary && <p className="mt-2 text-gray-300">{incident.summary}</p>}
      </div>

      {/* Error Info */}
      {incident.error_message && (
        <div className="bg-red-950 border border-red-800 rounded-lg p-4">
          <p className="text-xs font-bold text-red-400 mb-1">ERROR {incident.error_code && `· ${incident.error_code}`}</p>
          <p className="text-red-200 text-sm font-mono whitespace-pre-wrap break-all overflow-hidden">{incident.error_message}</p>
        </div>
      )}

      {/* RCA */}
      {incident.rca_hypothesis && (
        <div className="bg-gray-800 border border-gray-700 rounded-lg p-4 space-y-3">
          <h2 className="font-semibold text-white">Root Cause Analysis</h2>
          <p className="text-gray-300 text-sm">{incident.rca_hypothesis}</p>

          {confidence !== null && (
            <div>
              <div className="flex justify-between text-xs text-gray-400 mb-1">
                <span>Confidence</span>
                <span className={confidence < 0.6 ? 'text-red-400' : 'text-green-400'}>
                  {(confidence * 100).toFixed(0)}%
                  {confidence < 0.6 && ' — LOW CONFIDENCE'}
                </span>
              </div>
              <div className="h-2 bg-gray-700 rounded-full overflow-hidden">
                <div
                  className={`h-full rounded-full ${confidence < 0.6 ? 'bg-red-500' : 'bg-green-500'}`}
                  style={{ width: `${(confidence * 100).toFixed(0)}%` }}
                />
              </div>
            </div>
          )}

          {incident.rca_error_category && (
            <span className="inline-block px-2 py-0.5 bg-gray-700 text-gray-300 rounded text-xs">
              {incident.rca_error_category}
            </span>
          )}

          {(incident.rca_evidence || []).length > 0 && (
            <div>
              <p className="text-xs text-gray-400 font-medium mb-1">Evidence</p>
              <ul className="list-disc list-inside text-sm text-gray-300 space-y-0.5">
                {incident.rca_evidence.map((e, i) => <li key={i}>{e}</li>)}
              </ul>
            </div>
          )}
        </div>
      )}

      {/* Playbook */}
      {incident.fix_strategy && (
        <div className="bg-gray-800 border border-gray-700 rounded-lg p-4 space-y-3">
          <div className="flex items-center gap-3">
            <h2 className="font-semibold text-white">Proposed Fix</h2>
            <span className="px-2 py-0.5 bg-blue-800 text-blue-200 rounded text-xs">{incident.fix_strategy}</span>
          </div>

          {(incident.fix_steps || []).length > 0 && (
            <ol className="list-decimal list-inside text-sm text-gray-300 space-y-1">
              {incident.fix_steps.map((s, i) => <li key={i}>{s}</li>)}
            </ol>
          )}

          {incident.fix_instructions && (
            <pre className="text-xs text-gray-400 bg-gray-900 rounded p-3 whitespace-pre-wrap overflow-auto">
              {incident.fix_instructions}
            </pre>
          )}

          {incident.dry_run_result && (
            <div className={`p-3 rounded border text-sm ${DRY_RUN_STYLE[incident.dry_run_result] || 'border-gray-700 text-gray-300'}`}>
              <span className="font-bold">Dry Run: {incident.dry_run_result}</span>
              {incident.dry_run_reasoning && <p className="mt-1 text-xs">{incident.dry_run_reasoning}</p>}
            </div>
          )}
        </div>
      )}

      {/* Source-level issue warning */}
      {incident.source_level_issue && (
        <div className="bg-red-950 border border-red-700 rounded-lg p-4 flex items-start gap-3">
          <span className="text-red-400 text-lg">⚠️</span>
          <div>
            <p className="text-red-300 font-semibold text-sm">Source-Level Issue Detected</p>
            <p className="text-red-400 text-xs mt-1">
              The same error pattern has been detected across multiple pipelines.
              Root cause is upstream — fixing this pipeline alone will not fully resolve it.
              {incident.correlated_incident_ids?.length > 0 && (
                <span> {incident.correlated_incident_ids.length} correlated incidents found.</span>
              )}
            </p>
          </div>
        </div>
      )}

      {/* Quarantine badge */}
      {incident.quarantine_ids?.length > 0 && (
        <div className="bg-orange-950 border border-orange-700 rounded-lg p-3 flex items-center gap-3">
          <span className="text-orange-300 font-semibold text-sm">
            🔒 {incident.quarantine_ids.length} rows quarantined
          </span>
          <a href="/quarantine" className="text-orange-400 hover:text-orange-200 text-xs underline ml-auto">
            View in Quarantine →
          </a>
        </div>
      )}

      {/* Chat HIL — replaces old Approve/Reject buttons */}
      <ChatHIL incident={incident} onDecision={load} />

      {/* Agent Log */}
      <AgentLog incident={incident} />

      {/* Audit Trail */}
      <AuditLog log={incident.agent_log} />

      {/* Past Experiences */}
      <ExperienceLog pipelineName={incident.pipeline_name} />
    </div>
  )
}
