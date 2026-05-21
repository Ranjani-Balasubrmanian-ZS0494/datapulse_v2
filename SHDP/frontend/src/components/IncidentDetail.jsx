import { useState, useEffect, useCallback } from 'react'
import { Link } from 'react-router-dom'
import { getIncident, submitHILDecision } from '../api'
import useWebSocket from '../hooks/useWebSocket'
import HILPanel from './HILPanel'
import AuditLog from './AuditLog'
import AgentLog from './AgentLog'
import Stepper from './Stepper'
import TopBar from './TopBar'

// ── Constants ─────────────────────────────────────────────────────────────────

const ACTIVE_STATUSES   = new Set(['DETECTING', 'RCA_IN_PROGRESS', 'PLAYBOOK_IN_PROGRESS', 'FIXING'])
const TERMINAL_STATUSES = new Set(['RESOLVED', 'REJECTED', 'FIX_FAILED', 'AWAITING_MANUAL_FIX'])

const KNOWN_STRATEGIES = [
  'retry', 'schema_patch', 'credential_rotation', 'backfill', 'encoding_patch',
  'data_truncation_fix', 'missing_column_patch', 'duplicate_key_fix',
  'dataflow_truncate_patch', 'check_constraint_drop', 'date_format_patch',
  'embedded_delimiter_in_data', 'pipeline_fault_tolerance_patch', 'manual_intervention',
]

const STATUS_DISPLAY = {
  DETECTING:            { label: 'Detecting',      color: 'bg-sky-50 text-sky-700 border-sky-200',            active: true  },
  RCA_IN_PROGRESS:      { label: 'Running RCA',    color: 'bg-purple-50 text-purple-700 border-purple-200',   active: true  },
  PLAYBOOK_IN_PROGRESS: { label: 'Selecting Fix',  color: 'bg-amber-50 text-amber-700 border-amber-200',      active: true  },
  AWAITING_HIL:         { label: 'Needs Approval', color: 'bg-amber-50 text-amber-700 border-amber-200',      active: false },
  FIXING:               { label: 'Fixing',         color: 'bg-blue-50 text-blue-700 border-blue-200',         active: true  },
  RESOLVED:             { label: 'Resolved',       color: 'bg-emerald-50 text-emerald-700 border-emerald-200',active: false },
  AWAITING_MANUAL_FIX:  { label: 'Manual Fix',     color: 'bg-purple-50 text-purple-700 border-purple-200',   active: false },
  REJECTED:             { label: 'Rejected',       color: 'bg-rose-50 text-rose-700 border-rose-200',         active: false },
  FIX_FAILED:           { label: 'Fix Failed',     color: 'bg-rose-50 text-rose-700 border-rose-200',         active: false },
}

const PRIORITY_STYLE = {
  P0: 'bg-rose-50 text-rose-700 border-rose-200',
  P1: 'bg-orange-50 text-orange-700 border-orange-200',
  P2: 'bg-amber-50 text-amber-700 border-amber-200',
  P3: 'bg-blue-50 text-blue-700 border-blue-200',
}

// ── Stage helpers ─────────────────────────────────────────────────────────────

const STAGE_DEFS = [
  { label: 'Detected'     },
  { label: 'RCA'          },
  { label: 'Proposed Fix' },
  { label: 'Approval'     },
  { label: 'Resolution'   },
]

function stageComplete(idx, inc) {
  if (!inc) return false
  const { status, rca_hypothesis, fix_strategy, decision } = inc
  if (idx === 0) return true
  if (idx === 1) return !!rca_hypothesis
  if (idx === 2) return !!fix_strategy
  if (idx === 3) return !!decision || ['FIXING', 'RESOLVED', 'FIX_FAILED', 'REJECTED', 'AWAITING_MANUAL_FIX'].includes(status)
  if (idx === 4) return TERMINAL_STATUSES.has(status)
  return false
}

function activeStageIndex(inc) {
  if (!inc) return 0
  const { status, rca_hypothesis, fix_strategy } = inc
  if (TERMINAL_STATUSES.has(status) || status === 'FIXING') return 4
  if (status === 'AWAITING_HIL')         return 3
  if (status === 'PLAYBOOK_IN_PROGRESS') return 2
  if (status === 'RCA_IN_PROGRESS')      return 1
  // Field-based fallback for intermediate states
  if (fix_strategy)    return 3
  if (rca_hypothesis)  return 2
  return 0
}

function buildStages(inc) {
  const activeIdx = activeStageIndex(inc)
  return STAGE_DEFS.map((def, i) => {
    const complete = stageComplete(i, inc)
    return { ...def, complete, active: !complete && i === activeIdx }
  })
}

// ── Shared small components ───────────────────────────────────────────────────

function StatusBadge({ status }) {
  const meta = STATUS_DISPLAY[status] || { label: status, color: 'bg-slate-50 text-slate-600 border-slate-200', active: false }
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium border ${meta.color}`}>
      <span className={`w-1.5 h-1.5 rounded-full bg-current opacity-60 ${meta.active ? 'animate-pulse' : ''}`} />
      {meta.label}
    </span>
  )
}

function ConfidenceArc({ confidence }) {
  const r      = 22
  const circ   = 2 * Math.PI * r
  const pct    = confidence ?? 0
  const offset = circ * (1 - pct)
  const stroke = pct >= 0.8 ? '#10b981' : pct >= 0.6 ? '#d97706' : '#ef4444'
  const label  = pct >= 0.8 ? 'text-emerald-600' : pct >= 0.6 ? 'text-amber-600' : 'text-rose-600'
  return (
    <div className="flex items-center gap-3">
      <div className="relative flex items-center justify-center w-14 h-14 shrink-0">
        <svg width="56" height="56" viewBox="0 0 56 56">
          <circle cx="28" cy="28" r={r} fill="none" stroke="#e2e8f0" strokeWidth="4" />
          <circle cx="28" cy="28" r={r} fill="none"
            stroke={stroke} strokeWidth="4"
            strokeDasharray={circ.toFixed(2)} strokeDashoffset={offset.toFixed(2)}
            strokeLinecap="round" transform="rotate(-90 28 28)"
            style={{ transition: 'stroke-dashoffset 0.5s ease' }}
          />
        </svg>
        <span className={`absolute text-xs font-bold font-mono ${label}`}>{Math.round(pct * 100)}%</span>
      </div>
      <div>
        <p className="text-xs text-slate-500 mb-0.5">Confidence</p>
        <p className={`text-sm font-semibold ${label}`}>
          {pct >= 0.8 ? 'High' : pct >= 0.6 ? 'Medium' : 'Low'}
          {pct < 0.6 && <span className="text-rose-500 text-xs font-normal ml-1">— review manually</span>}
        </p>
      </div>
    </div>
  )
}

// ── Stage panels ──────────────────────────────────────────────────────────────

function DetectedPanel({ incident }) {
  return (
    <div className="space-y-5">
      {/* Priority + platform chips */}
      <div className="flex flex-wrap gap-2">
        {incident.priority && (
          <span className={`px-2.5 py-1 rounded-full text-xs font-semibold border ${PRIORITY_STYLE[incident.priority] || 'bg-slate-50 text-slate-600 border-slate-200'}`}>
            {incident.priority}
          </span>
        )}
        {incident.platform_hint && (
          <span className="px-2.5 py-1 rounded-full text-xs font-mono bg-slate-100 text-slate-600 border border-slate-200">
            {incident.platform_hint}
          </span>
        )}
        {incident.source_level_issue && (
          <span className="px-2.5 py-1 rounded-full text-xs bg-orange-50 text-orange-700 border border-orange-200">
            ⚠ Source-level issue
          </span>
        )}
      </div>

      {/* Agent 1 summary */}
      {incident.summary && (
        <p className="text-sm text-slate-700 leading-relaxed">{incident.summary}</p>
      )}

      {/* Error block */}
      {incident.error_message && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 p-4">
          <p className="text-xs font-semibold text-rose-600 uppercase tracking-wider mb-2">
            Error{incident.error_code ? ` · ${incident.error_code}` : ''}
          </p>
          <p className="text-sm text-rose-800 font-mono whitespace-pre-wrap break-all leading-relaxed">
            {incident.error_message}
          </p>
        </div>
      )}

      {incident.run_id && (
        <p className="text-xs text-slate-400 font-mono">run_id: {incident.run_id}</p>
      )}
    </div>
  )
}

function RCAPanel({ incident }) {
  if (!incident.rca_hypothesis) {
    return (
      <div className="flex items-center gap-3 py-8">
        <span className="w-4 h-4 border-2 border-slate-200 border-t-blue-500 rounded-full animate-spin shrink-0" />
        <p className="text-slate-500 text-sm">Analysing root cause…</p>
      </div>
    )
  }
  return (
    <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
      <div className="space-y-5">
        <div>
          <p className="text-xs font-semibold text-slate-500 uppercase tracking-wider mb-2">Root Cause</p>
          <p className="text-slate-800 text-sm leading-relaxed">{incident.rca_hypothesis}</p>
        </div>

        {incident.rca_confidence != null && <ConfidenceArc confidence={incident.rca_confidence} />}

        {incident.rca_error_category && (
          <span className="inline-block px-2.5 py-1 bg-slate-100 text-slate-700 rounded-full text-xs font-mono border border-slate-200">
            {incident.rca_error_category}
          </span>
        )}
      </div>

      <div className="space-y-5">
        {(incident.rca_evidence || []).length > 0 && (
          <div>
            <p className="text-xs font-semibold text-slate-500 uppercase tracking-wider mb-2">Evidence</p>
            <ul className="space-y-1.5">
              {incident.rca_evidence.map((e, i) => (
                <li key={i} className="flex items-start gap-2 text-sm text-slate-600">
                  <span className="text-slate-300 shrink-0 mt-1">•</span>
                  <span className="leading-relaxed">{e}</span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {incident.source_level_issue && incident.correlated_incident_ids?.length > 0 && (
          <div className="rounded-lg border border-orange-200 bg-orange-50 p-3 text-sm text-orange-700">
            ⚠ {incident.correlated_incident_ids.length} correlated incident{incident.correlated_incident_ids.length !== 1 ? 's' : ''} — root cause is upstream.
          </div>
        )}
      </div>
    </div>
  )
}

const DRY_RUN_PILL = {
  safe:    'bg-emerald-50 text-emerald-700 border-emerald-200',
  unsafe:  'bg-rose-50 text-rose-700 border-rose-200',
  PASS:    'bg-emerald-50 text-emerald-700 border-emerald-200',
  FAIL:    'bg-rose-50 text-rose-700 border-rose-200',
  unknown: 'bg-slate-100 text-slate-600 border-slate-200',
}

function FixPanel({ incident }) {
  if (!incident.fix_strategy) {
    return (
      <div className="flex items-center gap-3 py-8">
        <span className="w-4 h-4 border-2 border-slate-200 border-t-purple-500 rounded-full animate-spin shrink-0" />
        <p className="text-slate-500 text-sm">Selecting remediation strategy…</p>
      </div>
    )
  }
  return (
    <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
      <div className="space-y-5">
        <div>
          <p className="text-xs font-semibold text-slate-500 uppercase tracking-wider mb-2">Strategy</p>
          <span className="inline-block px-3 py-1.5 bg-blue-50 border border-blue-200 text-blue-700 rounded-lg text-sm font-mono font-medium">
            {incident.fix_strategy}
          </span>
        </div>

        {incident.dry_run_result && (
          <div>
            <p className="text-xs font-semibold text-slate-500 uppercase tracking-wider mb-2">Dry Run</p>
            <div className="flex items-start gap-3">
              <span className={`px-2.5 py-1 rounded-full text-xs font-semibold border shrink-0 ${DRY_RUN_PILL[incident.dry_run_result] || DRY_RUN_PILL.unknown}`}>
                {incident.dry_run_result.toUpperCase()}
              </span>
              {incident.dry_run_reasoning && (
                <p className="text-xs text-slate-500 leading-relaxed pt-1">{incident.dry_run_reasoning}</p>
              )}
            </div>
          </div>
        )}

        {incident.fix_instructions && (
          <div>
            <p className="text-xs font-semibold text-slate-500 uppercase tracking-wider mb-2">Instructions</p>
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm text-slate-700 leading-relaxed whitespace-pre-wrap font-mono max-h-52 overflow-y-auto">
              {incident.fix_instructions}
            </div>
          </div>
        )}
      </div>

      <div className="space-y-5">
        {(incident.fix_steps || []).length > 0 && (
          <div>
            <p className="text-xs font-semibold text-slate-500 uppercase tracking-wider mb-2">Steps</p>
            <ol className="space-y-2.5">
              {incident.fix_steps.map((s, i) => (
                <li key={i} className="flex items-start gap-3 text-sm text-slate-700">
                  <span className="w-5 h-5 rounded-full bg-slate-100 border border-slate-200 text-slate-500 text-xs font-semibold flex items-center justify-center shrink-0 mt-0.5">
                    {i + 1}
                  </span>
                  <span className="leading-relaxed">{s}</span>
                </li>
              ))}
            </ol>
          </div>
        )}

        {incident.quarantine_ids?.length > 0 && (
          <div className="px-3 py-2.5 rounded-lg border border-amber-200 bg-amber-50 text-sm text-amber-700">
            {incident.quarantine_ids.length} rows quarantined
          </div>
        )}
      </div>
    </div>
  )
}

function ApprovalPanel({ incident, onRefresh }) {
  const decided = incident.decision === 'approve' || incident.decision === 'reject'
  return (
    <div className="space-y-4">
      {decided && (
        <div className={`flex items-start gap-3 rounded-lg border p-3 ${
          incident.decision === 'approve' ? 'bg-emerald-50 border-emerald-200' : 'bg-rose-50 border-rose-200'
        }`}>
          <span className={`text-base shrink-0 ${incident.decision === 'approve' ? 'text-emerald-600' : 'text-rose-600'}`}>
            {incident.decision === 'approve' ? '✓' : '✗'}
          </span>
          <div>
            <p className={`text-sm font-medium ${incident.decision === 'approve' ? 'text-emerald-700' : 'text-rose-700'}`}>
              Fix {incident.decision === 'approve' ? 'approved' : 'rejected'}
            </p>
            {incident.reviewed_by && (
              <p className="text-xs text-slate-500 mt-0.5">by {incident.reviewed_by}</p>
            )}
          </div>
        </div>
      )}
      {/* HILPanel handles both AWAITING_HIL form and decided state */}
      <HILPanel incident={incident} onDecision={() => onRefresh()} />
    </div>
  )
}

function RetrySection({ incident, onRefresh }) {
  const [strategy, setStrategy] = useState(incident.fix_strategy || '')
  const [custom,   setCustom]   = useState('')
  const [email,    setEmail]    = useState('')
  const [loading,  setLoading]  = useState(false)
  const [errMsg,   setErrMsg]   = useState('')

  const finalStrategy = custom.trim() || strategy

  const handleRetry = async () => {
    if (!finalStrategy) { setErrMsg('Select or enter a strategy first.'); return }
    setLoading(true); setErrMsg('')
    try {
      await submitHILDecision(incident.id, 'approve', email || 'engineer', finalStrategy)
      onRefresh()
    } catch (e) {
      setErrMsg(e.message || 'Retry failed.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-4">
      <p className="text-sm font-semibold text-slate-700">
        {incident.status === 'FIX_FAILED' ? 'Fix Failed — Retry with a different strategy' : 'Manual Fix Required'}
      </p>

      {incident.fix_strategy && (
        <div className="flex items-center gap-2">
          <span className="text-xs text-slate-500">Previous:</span>
          <span className="px-2 py-0.5 bg-rose-50 text-rose-600 rounded text-xs font-mono line-through border border-rose-200">
            {incident.fix_strategy}
          </span>
        </div>
      )}

      <div>
        <label className="block text-xs font-medium text-slate-600 mb-1">Override strategy</label>
        <select
          value={strategy}
          onChange={e => { setStrategy(e.target.value); setCustom('') }}
          className="w-full border border-slate-200 bg-white text-slate-700 text-sm rounded-lg px-3 py-2 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent"
        >
          <option value="">— select strategy —</option>
          {KNOWN_STRATEGIES.map(s => <option key={s} value={s}>{s}</option>)}
        </select>
      </div>

      <div>
        <label className="block text-xs font-medium text-slate-600 mb-1">Or type custom strategy</label>
        <input
          type="text"
          value={custom}
          onChange={e => { setCustom(e.target.value); setStrategy('') }}
          placeholder="e.g. dataflow_truncate_patch"
          className="w-full border border-slate-200 bg-white text-slate-700 text-sm rounded-lg px-3 py-2 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent font-mono"
        />
      </div>

      <input
        type="email"
        value={email}
        onChange={e => setEmail(e.target.value)}
        placeholder="Your email (optional)"
        className="w-full border border-slate-200 bg-white text-slate-700 text-sm rounded-lg px-3 py-2 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent"
      />

      {finalStrategy && <p className="text-xs text-blue-600 font-mono">Will run: {finalStrategy}</p>}
      {errMsg        && <p className="text-xs text-rose-600">{errMsg}</p>}

      <button
        onClick={handleRetry}
        disabled={loading || !finalStrategy}
        className="w-full py-2 bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold rounded-lg transition disabled:opacity-40 disabled:cursor-not-allowed"
      >
        {loading ? 'Running…' : 'Retry Fix'}
      </button>
    </div>
  )
}

function ResolutionPanel({ incident, onRefresh }) {
  const [auditOpen, setAuditOpen] = useState(false)
  const { status } = incident
  const isTerminal = TERMINAL_STATUSES.has(status)

  return (
    <div className="space-y-5">
      {/* Status outcome */}
      {!isTerminal ? (
        <div className="flex items-center gap-3 py-4">
          <span className="w-4 h-4 border-2 border-slate-200 border-t-blue-500 rounded-full animate-spin shrink-0" />
          <p className="text-slate-500 text-sm">Executing fix…</p>
        </div>
      ) : (
        <div className={`flex items-center gap-3 rounded-lg border p-4 ${
          status === 'RESOLVED' ? 'bg-emerald-50 border-emerald-200' : 'bg-rose-50 border-rose-200'
        }`}>
          <span className={`text-xl ${status === 'RESOLVED' ? 'text-emerald-600' : 'text-rose-600'}`}>
            {status === 'RESOLVED' ? '✓' : '✗'}
          </span>
          <div>
            <p className={`text-sm font-semibold ${status === 'RESOLVED' ? 'text-emerald-700' : 'text-rose-700'}`}>
              {STATUS_DISPLAY[status]?.label || status}
            </p>
            {status === 'RESOLVED' && (
              <p className="text-xs text-emerald-600 mt-0.5">Pipeline self-healed successfully</p>
            )}
          </div>
        </div>
      )}

      {/* Post-fix run details */}
      {(incident.post_fix_run_id || incident.post_fix_result) && (
        <div className="rounded-lg border border-slate-200 bg-slate-50 p-4 space-y-2">
          {incident.post_fix_run_id && (
            <p className="text-xs text-slate-500">
              <span className="font-medium text-slate-700">Post-fix run:</span>{' '}
              <span className="font-mono">{incident.post_fix_run_id}</span>
            </p>
          )}
          {incident.post_fix_result && (
            <p className="text-xs text-slate-500">
              <span className="font-medium text-slate-700">Result:</span>{' '}
              <span className={`font-mono ${
                incident.post_fix_result === 'succeeded' ? 'text-emerald-600' :
                incident.post_fix_result === 'failed'    ? 'text-rose-600'    : 'text-slate-600'
              }`}>{incident.post_fix_result}</span>
            </p>
          )}
        </div>
      )}

      {/* Retry section for failed/manual states */}
      {(status === 'FIX_FAILED' || status === 'AWAITING_MANUAL_FIX') && (
        <RetrySection incident={incident} onRefresh={onRefresh} />
      )}

      {/* Audit trail toggle */}
      <div>
        <button
          onClick={() => setAuditOpen(o => !o)}
          className="text-sm text-blue-600 hover:text-blue-700 font-medium transition"
        >
          {auditOpen ? '▼ Hide audit trail' : '▶ View full audit trail'}
        </button>
        {auditOpen && <div className="mt-3"><AuditLog log={incident.agent_log} /></div>}
      </div>
    </div>
  )
}

// ── Main component ─────────────────────────────────────────────────────────────

export default function IncidentDetail({ id }) {
  const [incident,      setIncident]      = useState(null)
  const [error,         setError]         = useState('')
  const [selectedStage, setSelectedStage] = useState(0)
  const [logOpen,       setLogOpen]       = useState(false)

  const load = useCallback(() => {
    if (!id) return
    getIncident(id).then(setIncident).catch(e => setError(e.message))
  }, [id])

  useEffect(() => {
    setIncident(null)
    setError('')
    load()
  }, [id, load])

  // Polling: 3s while active, one final fetch on terminal, then stop
  useEffect(() => {
    let intervalId   = null
    let finalFetched = false

    const tick = () => {
      const status = incident?.status
      if (!status) return
      if (ACTIVE_STATUSES.has(status)) {
        load()
      } else if (TERMINAL_STATUSES.has(status) && !finalFetched) {
        finalFetched = true
        load()
        clearInterval(intervalId)
      }
    }

    intervalId = setInterval(tick, 3000)
    return () => clearInterval(intervalId)
  }, [incident?.status, load])

  // ── WebSocket live updates — ALL LOGIC PRESERVED VERBATIM ──────────────────
  const { lastMessage } = useWebSocket(id ? `/ws/incidents/${id}` : null)
  useEffect(() => {
    if (!lastMessage) return
    if (lastMessage.type === 'incident_update' && lastMessage.incident_id === id) {
      setIncident(prev => {
        if (!prev) return prev
        const updated = { ...prev, status: lastMessage.status }
        if (lastMessage.log_entry) {
          const existing = prev.agent_log || []
          const ts    = lastMessage.log_entry.timestamp
          const isDup = existing.some(e => e.timestamp === ts && e.agent === lastMessage.log_entry.agent)
          updated.agent_log = isDup ? existing : [...existing, lastMessage.log_entry]
        }
        return updated
      })
    }
  }, [lastMessage, id])
  // ───────────────────────────────────────────────────────────────────────────

  // Auto-advance stepper as incident progresses
  useEffect(() => {
    if (incident) setSelectedStage(activeStageIndex(incident))
  }, [incident?.status, incident?.rca_hypothesis, incident?.fix_strategy, incident?.decision])

  // ── Render guards ──────────────────────────────────────────────────────────

  if (error) return (
    <div className="flex items-center justify-center h-full bg-white">
      <p className="text-rose-600 text-sm">{error}</p>
    </div>
  )

  if (!incident) return (
    <div className="flex items-center justify-center h-full gap-2 text-slate-400 text-sm bg-white">
      <span className="w-4 h-4 border-2 border-slate-200 border-t-blue-500 rounded-full animate-spin" />
      Loading…
    </div>
  )

  // ── Derived display values ─────────────────────────────────────────────────

  const stages    = buildStages(incident)
  const isRunning = ACTIVE_STATUSES.has(incident.status)
  const logCount  = incident.agent_log?.length || 0
  const createdAt = incident.created_at
    ? new Date(incident.created_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
    : ''

  const panels = [
    <DetectedPanel   key="detected"   incident={incident} />,
    <RCAPanel        key="rca"        incident={incident} />,
    <FixPanel        key="fix"        incident={incident} />,
    <ApprovalPanel   key="approval"   incident={incident} onRefresh={load} />,
    <ResolutionPanel key="resolution" incident={incident} onRefresh={load} />,
  ]

  // ── Layout ─────────────────────────────────────────────────────────────────

  return (
    <div className="flex flex-col h-full bg-white overflow-hidden">

      {/* ── Top bar ── */}
      <TopBar />

      {/* ── Breadcrumb ── */}
      <div className="border-b border-slate-100 shrink-0">
        <div className="max-w-6xl mx-auto px-6 py-3">
          <nav className="flex items-center gap-1.5 text-sm">
            <Link to="/" className="text-blue-600 hover:text-blue-700 transition-colors">
              Incidents
            </Link>
            <span className="text-slate-400">›</span>
            <span className="text-slate-600 truncate">{incident.pipeline_name || 'Unknown Pipeline'}</span>
          </nav>
        </div>
      </div>

      {/* ── Header strip ── */}
      <div className="border-b border-slate-200 mb-6 shrink-0">
        <div className="max-w-6xl mx-auto px-6 py-5 flex items-center justify-between gap-4">
          <div className="min-w-0">
            <h1 className="text-xl font-semibold text-slate-900 leading-tight truncate">
              {incident.pipeline_name || 'Unknown Pipeline'}
            </h1>
            <p className="text-xs text-slate-400 font-mono mt-0.5">{createdAt}</p>
          </div>
          <div className="flex items-center gap-2 shrink-0 flex-wrap justify-end">
            {incident.priority && (
              <span className={`px-2.5 py-1 rounded-full text-xs font-semibold border ${PRIORITY_STYLE[incident.priority] || 'bg-slate-50 text-slate-600 border-slate-200'}`}>
                {incident.priority}
              </span>
            )}
            <StatusBadge status={incident.status} />
          </div>
        </div>
      </div>

      {/* ── Stepper ── */}
      <div className="bg-slate-50 border-b border-slate-200 shrink-0">
        <div className="max-w-6xl mx-auto px-6 py-5">
          <Stepper stages={stages} selected={selectedStage} onSelect={setSelectedStage} />
        </div>
      </div>

      {/* ── Stage content panel ── */}
      <div className="flex-1 overflow-y-auto py-6 min-h-0">
        <div className="max-w-6xl mx-auto px-6">
          <h2 className="text-sm font-semibold text-slate-900 mb-5">
            {STAGE_DEFS[selectedStage].label}
          </h2>
          {panels[selectedStage]}
        </div>
      </div>

      {/* ── Live agent activity strip (collapsible) ── */}
      <div className="shrink-0 border-t border-slate-200">
        <div className="max-w-6xl mx-auto">
          <button
            onClick={() => setLogOpen(o => !o)}
            className="w-full px-6 py-2.5 flex items-center gap-2 text-sm text-slate-500 hover:bg-slate-50 transition-colors text-left"
          >
            <span className="text-xs text-slate-400">{logOpen ? '▼' : '▶'}</span>
            <span className="font-medium">Agent Activity</span>
            {isRunning && <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse" />}
            <span className="ml-auto text-xs text-slate-400 font-mono">{logCount} entries</span>
          </button>
          {logOpen && (
            <div className="max-h-[40vh] overflow-y-auto px-6 pb-4">
              <AgentLog incident={incident} />
            </div>
          )}
        </div>
      </div>

    </div>
  )
}
