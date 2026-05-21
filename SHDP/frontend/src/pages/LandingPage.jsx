import { useState, useEffect, useCallback } from 'react'
import { useNavigate } from 'react-router-dom'
import { getIncidents, deleteIncident } from '../api'
import TopBar from '../components/TopBar'

// ── Status metadata ────────────────────────────────────────────────────────────
const STATUS_META = {
  DETECTING:            { color: 'bg-sky-50 text-sky-700 border-sky-200',             dot: 'bg-sky-500',     label: 'Detecting',      active: true  },
  RCA_IN_PROGRESS:      { color: 'bg-purple-50 text-purple-700 border-purple-200',    dot: 'bg-purple-500',  label: 'RCA',            active: true  },
  PLAYBOOK_IN_PROGRESS: { color: 'bg-amber-50 text-amber-700 border-amber-200',       dot: 'bg-amber-500',   label: 'Playbook',       active: true  },
  AWAITING_HIL:         { color: 'bg-amber-50 text-amber-700 border-amber-200',       dot: 'bg-amber-500',   label: 'Needs Approval', active: false },
  FIXING:               { color: 'bg-blue-50 text-blue-700 border-blue-200',          dot: 'bg-blue-500',    label: 'Fixing',         active: true  },
  RESOLVED:             { color: 'bg-emerald-50 text-emerald-700 border-emerald-200', dot: 'bg-emerald-500', label: 'Resolved',       active: false },
  AWAITING_MANUAL_FIX:  { color: 'bg-purple-50 text-purple-700 border-purple-200',    dot: 'bg-purple-500',  label: 'Manual Fix',     active: false },
  REJECTED:             { color: 'bg-rose-50 text-rose-700 border-rose-200',          dot: 'bg-rose-500',    label: 'Rejected',       active: false },
  FIX_FAILED:           { color: 'bg-rose-50 text-rose-700 border-rose-200',          dot: 'bg-rose-500',    label: 'Fix Failed',     active: false },
}

const PRIORITY_COLOR = {
  P0: 'bg-rose-50 text-rose-700 border-rose-200',
  P1: 'bg-orange-50 text-orange-700 border-orange-200',
  P2: 'bg-amber-50 text-amber-700 border-amber-200',
  P3: 'bg-blue-50 text-blue-700 border-blue-200',
}

const FILTERS = [
  { id: 'all',    label: 'All' },
  { id: 'action', label: 'Needs Action' },
  { id: 'active', label: 'Active' },
  { id: 'done',   label: 'Done' },
]

const ACTION_STATUSES = new Set(['AWAITING_HIL', 'AWAITING_MANUAL_FIX', 'FIX_FAILED'])
const ACTIVE_STATUSES = new Set(['DETECTING', 'RCA_IN_PROGRESS', 'PLAYBOOK_IN_PROGRESS', 'FIXING'])
const DONE_STATUSES   = new Set(['RESOLVED', 'REJECTED'])

function elapsed(ts, now) {
  const diff = Math.floor((now - new Date(ts)) / 1000)
  if (diff < 60)    return `${diff}s ago`
  if (diff < 3600)  return `${Math.floor(diff / 60)}m ago`
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`
  return `${Math.floor(diff / 86400)}d ago`
}

function fmtMttr(ms) {
  if (ms == null) return '—'
  const mins = Math.round(ms / 60000)
  if (mins < 60) return `${mins}m`
  return `${(ms / 3600000).toFixed(1)}h`
}

function MetricCard({ label, value, sub, accent }) {
  return (
    <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm flex flex-col gap-1">
      <p className="text-xs font-medium text-slate-500 uppercase tracking-wider">{label}</p>
      <p className={`text-3xl font-bold ${accent}`}>{value}</p>
      {sub && <p className="text-xs text-slate-400">{sub}</p>}
    </div>
  )
}

function IncidentRow({ inc, now, onDelete }) {
  const navigate = useNavigate()
  const meta = STATUS_META[inc.status] || {
    color: 'bg-slate-50 text-slate-600 border-slate-200',
    dot: 'bg-slate-400',
    label: inc.status,
    active: false,
  }
  const conf = inc.rca_confidence != null ? Math.round(inc.rca_confidence * 100) : null

  return (
    <div
      onClick={() => navigate(`/incidents/${inc.id}`)}
      className="bg-white border border-slate-200 rounded-xl px-5 py-4 cursor-pointer hover:border-blue-300 hover:shadow-sm transition-all group"
    >
      <div className="flex items-center gap-4">
        <div className={`w-2 h-2 rounded-full shrink-0 ${meta.dot} ${meta.active ? 'animate-pulse' : ''}`} />

        <div className="flex-1 min-w-0">
          <p className="text-sm font-semibold text-slate-900 truncate">{inc.pipeline_name || 'Unknown Pipeline'}</p>
          {inc.rca_error_category && (
            <p className="text-xs text-slate-500 mt-0.5 font-mono">{inc.rca_error_category}</p>
          )}
        </div>

        {inc.fix_strategy && (
          <span className="hidden sm:inline-block px-2 py-0.5 bg-slate-100 text-slate-600 text-xs font-mono rounded border border-slate-200 shrink-0">
            {inc.fix_strategy}
          </span>
        )}

        {conf !== null && (
          <div className="hidden md:flex items-center gap-2 shrink-0">
            <div className="w-20 h-1.5 bg-slate-100 rounded-full overflow-hidden">
              <div
                className={`h-full rounded-full ${conf >= 80 ? 'bg-emerald-500' : conf >= 60 ? 'bg-amber-500' : 'bg-rose-500'}`}
                style={{ width: `${conf}%` }}
              />
            </div>
            <span className={`text-xs font-mono ${conf >= 80 ? 'text-emerald-600' : conf >= 60 ? 'text-amber-600' : 'text-rose-600'}`}>
              {conf}%
            </span>
          </div>
        )}

        {inc.priority && (
          <span className={`px-2 py-0.5 rounded-full text-xs font-semibold border shrink-0 ${PRIORITY_COLOR[inc.priority] || 'bg-slate-50 text-slate-600 border-slate-200'}`}>
            {inc.priority}
          </span>
        )}

        <span className={`px-2.5 py-1 rounded-full text-xs font-medium border shrink-0 ${meta.color}`}>
          {meta.label}
        </span>

        <span className="text-xs text-slate-400 font-mono shrink-0 w-16 text-right">
          {elapsed(inc.created_at, now)}
        </span>

        <button
          onClick={e => { e.stopPropagation(); onDelete(inc.id) }}
          className="text-slate-300 hover:text-rose-500 opacity-0 group-hover:opacity-100 transition text-sm shrink-0"
          title="Delete"
        >✕</button>
      </div>
    </div>
  )
}

export default function LandingPage() {
  const [incidents, setIncidents] = useState([])
  const [filter,    setFilter]    = useState('all')
  const [search,    setSearch]    = useState('')
  const [now,       setNow]       = useState(new Date())
  const [loading,   setLoading]   = useState(false)
  const [refreshIn, setRefreshIn] = useState(30)

  const load = useCallback(async () => {
    setLoading(true)
    try { setIncidents((await getIncidents()) || []) } catch (_) {}
    finally { setLoading(false) }
    setRefreshIn(30)
  }, [])

  useEffect(() => { load() }, [load])

  useEffect(() => {
    const t = setInterval(() => {
      setNow(new Date())
      setRefreshIn(prev => {
        if (prev <= 1) { load(); return 30 }
        return prev - 1
      })
    }, 1000)
    return () => clearInterval(t)
  }, [load])

  const handleDelete = async (id) => {
    if (!window.confirm('Delete this incident?')) return
    await deleteIncident(id)
    setIncidents(prev => prev.filter(i => i.id !== id))
  }

  // ── Metrics ──────────────────────────────────────────────────────────────────
  const activeCount      = incidents.filter(i => ACTIVE_STATUSES.has(i.status)).length
  const hilCount         = incidents.filter(i => i.status === 'AWAITING_HIL').length
  const resolvedCount    = incidents.filter(i => i.status === 'RESOLVED').length
  const resolvedWithTime = incidents.filter(i => i.status === 'RESOLVED' && i.created_at && i.updated_at)
  const avgMttrMs        = resolvedWithTime.length === 0 ? null
    : resolvedWithTime.reduce((s, i) => s + (new Date(i.updated_at) - new Date(i.created_at)), 0) / resolvedWithTime.length

  // ── Filtering ─────────────────────────────────────────────────────────────────
  const tabCounts = {
    all:    incidents.length,
    action: incidents.filter(i => ACTION_STATUSES.has(i.status)).length,
    active: activeCount,
    done:   incidents.filter(i => DONE_STATUSES.has(i.status)).length,
  }

  const filtered = incidents.filter(inc => {
    if (filter === 'action' && !ACTION_STATUSES.has(inc.status)) return false
    if (filter === 'active' && !ACTIVE_STATUSES.has(inc.status)) return false
    if (filter === 'done'   && !DONE_STATUSES.has(inc.status))   return false
    if (search) {
      const q = search.toLowerCase()
      return (
        inc.pipeline_name?.toLowerCase().includes(q) ||
        inc.fix_strategy?.toLowerCase().includes(q) ||
        inc.rca_error_category?.toLowerCase().includes(q)
      )
    }
    return true
  })

  // h-full overflow-y-auto: LandingPage is its own scroll container within
  // #root { overflow: hidden }, which lets sticky header and page scroll both work.
  return (
    <div className="h-full overflow-y-auto bg-slate-50">

      <TopBar />

      <main className="max-w-6xl mx-auto px-6">

        {/* ── Metrics strip ── */}
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 mt-8 mb-8">
          <MetricCard
            label="Active"
            value={activeCount}
            sub={activeCount === 1 ? 'pipeline processing' : 'pipelines processing'}
            accent={activeCount > 0 ? 'text-blue-600' : 'text-slate-800'}
          />
          <MetricCard
            label="Awaiting HIL"
            value={hilCount}
            sub={hilCount === 0 ? 'No action needed' : 'Need your approval'}
            accent={hilCount > 0 ? 'text-amber-600' : 'text-slate-800'}
          />
          <MetricCard
            label="Resolved"
            value={resolvedCount}
            sub="total healed"
            accent="text-emerald-600"
          />
          <MetricCard
            label="Avg MTTR"
            value={fmtMttr(avgMttrMs)}
            sub={resolvedWithTime.length > 0
              ? `from ${resolvedWithTime.length} incident${resolvedWithTime.length !== 1 ? 's' : ''}`
              : 'No resolved incidents yet'}
            accent="text-slate-800"
          />
        </div>

        {/* ── Incidents section ── */}
        <div className="pb-8">
          <div className="flex items-center gap-3 mb-4 flex-wrap">
            <h2 className="text-base font-semibold text-slate-900 mr-1">Incidents</h2>

            {/* Filter pills */}
            <div className="flex gap-1.5 flex-wrap">
              {FILTERS.map(f => (
                <button
                  key={f.id}
                  onClick={() => setFilter(f.id)}
                  className={`px-3 py-1 rounded-full text-xs font-medium transition-colors ${
                    filter === f.id
                      ? 'bg-blue-600 text-white'
                      : 'bg-white border border-slate-200 text-slate-600 hover:border-blue-300'
                  }`}
                >
                  {f.label}
                  {tabCounts[f.id] > 0 && (
                    <span className={`ml-1 ${
                      filter === f.id
                        ? 'opacity-80'
                        : f.id === 'action' && tabCounts.action > 0
                          ? 'text-amber-600'
                          : 'text-slate-400'
                    }`}>
                      {tabCounts[f.id]}
                    </span>
                  )}
                </button>
              ))}
            </div>

            {/* Search + refresh */}
            <div className="ml-auto flex items-center gap-2">
              {loading && <span className="w-1.5 h-1.5 rounded-full bg-blue-500 animate-pulse" />}
              <input
                type="text"
                value={search}
                onChange={e => setSearch(e.target.value)}
                placeholder="Search pipelines…"
                className="border border-slate-200 bg-white text-slate-700 text-sm rounded-lg px-3 py-1.5 w-48 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent placeholder-slate-400"
              />
              <button
                onClick={load}
                title={`Auto-refresh in ${refreshIn}s`}
                className="text-xs text-slate-400 hover:text-blue-600 font-mono transition-colors shrink-0"
              >
                {refreshIn}s ↺
              </button>
            </div>
          </div>

          {/* Incident rows */}
          <div className="space-y-2">
            {filtered.length === 0 ? (
              <div className="bg-white border border-slate-200 rounded-xl p-10 text-center">
                <p className="text-slate-400 text-sm">
                  {search ? 'No matching incidents' : 'No incidents'}
                </p>
              </div>
            ) : (
              filtered.map(inc => (
                <IncidentRow
                  key={inc.id}
                  inc={inc}
                  now={now}
                  onDelete={handleDelete}
                />
              ))
            )}
          </div>
        </div>

      </main>
    </div>
  )
}
