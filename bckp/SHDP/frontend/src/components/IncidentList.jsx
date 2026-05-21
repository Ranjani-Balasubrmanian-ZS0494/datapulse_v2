import { useState, useEffect, useCallback } from 'react'
import { Link } from 'react-router-dom'
import { getIncidents, deleteIncident } from '../api'

const PRIORITY_COLORS = {
  P0: 'bg-red-600 text-white',
  P1: 'bg-orange-500 text-white',
  P2: 'bg-yellow-500 text-black',
  P3: 'bg-blue-600 text-white',
}

const STATUS_META = {
  DETECTING:            { color: 'bg-sky-500 text-white',      dot: 'bg-sky-400',    label: 'Detecting' },
  RCA_IN_PROGRESS:      { color: 'bg-yellow-500 text-black',   dot: 'bg-yellow-400', label: 'RCA Running' },
  PLAYBOOK_IN_PROGRESS: { color: 'bg-yellow-400 text-black',   dot: 'bg-yellow-300', label: 'Playbook' },
  AWAITING_HIL:         { color: 'bg-orange-500 text-white',   dot: 'bg-orange-400', label: 'Awaiting Approval' },
  FIXING:               { color: 'bg-blue-600 text-white',     dot: 'bg-blue-400',   label: 'Fixing' },
  RESOLVED:             { color: 'bg-green-600 text-white',    dot: 'bg-green-400',  label: 'Resolved' },
  AWAITING_MANUAL_FIX:  { color: 'bg-purple-600 text-white',  dot: 'bg-purple-400', label: 'Manual Fix' },
  REJECTED:             { color: 'bg-red-600 text-white',      dot: 'bg-red-400',    label: 'Rejected' },
  FIX_FAILED:           { color: 'bg-red-700 text-white',      dot: 'bg-red-500',    label: 'Fix Failed' },
}

const CATEGORY_COLORS = {
  data_quality:    'bg-orange-900 text-orange-300',
  schema_drift:    'bg-purple-900 text-purple-300',
  connectivity:    'bg-red-900 text-red-300',
  performance:     'bg-blue-900 text-blue-300',
  configuration:   'bg-teal-900 text-teal-300',
}

function elapsed(ts, now) {
  const diff = Math.floor((now - new Date(ts)) / 1000)
  if (diff < 60)    return `${diff}s ago`
  if (diff < 3600)  return `${Math.floor(diff / 60)}m ago`
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`
  return `${Math.floor(diff / 86400)}d ago`
}

function duration(start, end) {
  if (!start || !end) return null
  const diff = Math.floor((new Date(end) - new Date(start)) / 1000)
  if (diff < 60)   return `${diff}s`
  if (diff < 3600) return `${Math.floor(diff / 60)}m ${diff % 60}s`
  return `${Math.floor(diff / 3600)}h ${Math.floor((diff % 3600) / 60)}m`
}

function PulseDot({ color }) {
  return (
    <span className="relative flex h-2 w-2">
      <span className={`animate-ping absolute inline-flex h-full w-full rounded-full ${color} opacity-75`} />
      <span className={`relative inline-flex rounded-full h-2 w-2 ${color}`} />
    </span>
  )
}

function StatsBar({ incidents }) {
  const counts = incidents.reduce((acc, inc) => {
    acc[inc.status] = (acc[inc.status] || 0) + 1
    return acc
  }, {})

  const active   = (counts['AWAITING_HIL'] || 0) + (counts['FIXING'] || 0) + (counts['RCA_IN_PROGRESS'] || 0)
  const resolved = counts['RESOLVED'] || 0
  const manual   = counts['AWAITING_MANUAL_FIX'] || 0
  const failed   = counts['FIX_FAILED'] || 0

  return (
    <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-6">
      <div className="bg-gray-800 border border-gray-700 rounded-lg p-3 flex items-center gap-3">
        <div className="h-10 w-10 rounded-full bg-blue-900 flex items-center justify-center">
          <span className="text-blue-300 text-lg font-bold">{incidents.length}</span>
        </div>
        <div>
          <p className="text-gray-400 text-xs">Total</p>
          <p className="text-white font-semibold">Incidents</p>
        </div>
      </div>
      <div className="bg-gray-800 border border-orange-800 rounded-lg p-3 flex items-center gap-3">
        <div className="h-10 w-10 rounded-full bg-orange-900 flex items-center justify-center">
          <span className="text-orange-300 text-lg font-bold">{active}</span>
        </div>
        <div>
          <p className="text-gray-400 text-xs">Needs Attention</p>
          <p className="text-white font-semibold">Active</p>
        </div>
      </div>
      <div className="bg-gray-800 border border-green-800 rounded-lg p-3 flex items-center gap-3">
        <div className="h-10 w-10 rounded-full bg-green-900 flex items-center justify-center">
          <span className="text-green-300 text-lg font-bold">{resolved}</span>
        </div>
        <div>
          <p className="text-gray-400 text-xs">Auto-healed</p>
          <p className="text-white font-semibold">Resolved</p>
        </div>
      </div>
      <div className="bg-gray-800 border border-purple-800 rounded-lg p-3 flex items-center gap-3">
        <div className="h-10 w-10 rounded-full bg-purple-900 flex items-center justify-center">
          <span className="text-purple-300 text-lg font-bold">{manual + failed}</span>
        </div>
        <div>
          <p className="text-gray-400 text-xs">Needs Human</p>
          <p className="text-white font-semibold">Manual Fix</p>
        </div>
      </div>
    </div>
  )
}

function IncidentCard({ inc, now, onDelete }) {
  const meta   = STATUS_META[inc.status] || { color: 'bg-gray-600 text-white', dot: 'bg-gray-400', label: inc.status }
  const isLive = ['DETECTING', 'RCA_IN_PROGRESS', 'PLAYBOOK_IN_PROGRESS', 'FIXING'].includes(inc.status)
  const dur    = duration(inc.created_at, inc.resolved_at)
  const conf   = inc.rca_confidence != null ? Math.round(inc.rca_confidence * 100) : null

  return (
    <Link
      to={`/incidents/${inc.id}`}
      className="group block bg-gray-800 hover:bg-gray-750 border border-gray-700 hover:border-gray-500 rounded-xl p-5 transition-all"
    >
      {/* Top row */}
      <div className="flex items-start gap-3 mb-3">
        <div className="flex items-center gap-2 flex-1 min-w-0">
          {isLive && <PulseDot color={meta.dot} />}
          <span className="text-white font-semibold text-base truncate">
            {inc.pipeline_name || 'Unknown Pipeline'}
          </span>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          {inc.priority && (
            <span className={`px-2 py-0.5 rounded text-xs font-bold ${PRIORITY_COLORS[inc.priority] || 'bg-gray-600 text-white'}`}>
              {inc.priority}
            </span>
          )}
          <span className="text-gray-500 text-xs">{elapsed(inc.created_at, now)}</span>
          <button
            onClick={e => { e.preventDefault(); e.stopPropagation(); onDelete(inc.id) }}
            className="text-gray-600 hover:text-red-400 opacity-0 group-hover:opacity-100 transition-opacity text-sm"
            title="Delete incident"
          >✕</button>
        </div>
      </div>

      {/* Status + category */}
      <div className="flex items-center gap-2 mb-3 flex-wrap">
        <span className={`px-2 py-0.5 rounded text-xs font-semibold ${meta.color}`}>
          {meta.label}
        </span>
        {inc.platform_hint && (
          <span className="px-2 py-0.5 rounded text-xs bg-gray-700 text-gray-300">
            {inc.platform_hint}
          </span>
        )}
        {inc.rca_error_category && (
          <span className={`px-2 py-0.5 rounded text-xs font-medium ${CATEGORY_COLORS[inc.rca_error_category] || 'bg-gray-700 text-gray-300'}`}>
            {inc.rca_error_category}
          </span>
        )}
        {inc.fix_strategy && (
          <span className="px-2 py-0.5 rounded text-xs bg-blue-900 text-blue-300 font-mono">
            {inc.fix_strategy}
          </span>
        )}
      </div>

      {/* Summary */}
      {inc.summary && (
        <p className="text-gray-400 text-sm mb-3 line-clamp-2">{inc.summary}</p>
      )}

      {/* Bottom row — confidence, duration, quarantine */}
      <div className="flex items-center gap-4 text-xs text-gray-500 border-t border-gray-700 pt-3 mt-1">
        {conf !== null && (
          <div className="flex items-center gap-1.5">
            <div className="h-1.5 w-20 bg-gray-700 rounded-full overflow-hidden">
              <div
                className={`h-full rounded-full ${conf >= 80 ? 'bg-green-500' : conf >= 60 ? 'bg-yellow-500' : 'bg-red-500'}`}
                style={{ width: `${conf}%` }}
              />
            </div>
            <span className={conf >= 80 ? 'text-green-400' : conf >= 60 ? 'text-yellow-400' : 'text-red-400'}>
              {conf}% confidence
            </span>
          </div>
        )}
        {dur && (
          <span className="flex items-center gap-1">
            <span>⏱</span> {dur} to resolve
          </span>
        )}
        {inc.quarantine_ids?.length > 0 && (
          <span className="flex items-center gap-1 text-orange-400">
            <span>🔒</span> {inc.quarantine_ids.length} quarantined
          </span>
        )}
        <span className="ml-auto text-gray-600 text-xs font-mono">{inc.id?.slice(0, 8)}</span>
      </div>
    </Link>
  )
}

const ALL_STATUSES = Object.keys(STATUS_META)

export default function IncidentList() {
  const [incidents,     setIncidents]     = useState([])
  const [filterStatus,  setFilterStatus]  = useState('')
  const [filterPrio,    setFilterPrio]    = useState('')
  const [search,        setSearch]        = useState('')
  const [now,           setNow]           = useState(new Date())
  const [refreshIn,     setRefreshIn]     = useState(30)

  const load = useCallback(() => {
    getIncidents({ status: filterStatus })
      .then(setIncidents)
      .catch(() => {})
    setRefreshIn(30)
  }, [filterStatus])

  useEffect(() => { load() }, [load])

  // Tick every second for live timestamps + countdown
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
    if (!window.confirm('Delete this incident? This cannot be undone.')) return
    await deleteIncident(id)
    setIncidents(prev => prev.filter(i => i.id !== id))
  }

  const filtered = incidents.filter(inc => {
    if (filterPrio && inc.priority !== filterPrio) return false
    if (search) {
      const q = search.toLowerCase()
      return (
        inc.pipeline_name?.toLowerCase().includes(q) ||
        inc.summary?.toLowerCase().includes(q) ||
        inc.fix_strategy?.toLowerCase().includes(q) ||
        inc.rca_error_category?.toLowerCase().includes(q)
      )
    }
    return true
  })

  const awaiting = filtered.filter(i => i.status === 'AWAITING_HIL')
  const rest     = filtered.filter(i => i.status !== 'AWAITING_HIL')

  return (
    <div className="p-6">
      {/* Header */}
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-2xl font-bold text-white">Incidents</h1>
          <p className="text-gray-500 text-sm mt-0.5">Self-healing pipeline monitoring</p>
        </div>
        <div className="flex items-center gap-2 text-xs text-gray-500">
          <span>Auto-refresh in {refreshIn}s</span>
          <button
            onClick={load}
            className="px-3 py-1.5 bg-gray-700 hover:bg-gray-600 text-gray-300 rounded text-xs transition"
          >
            ↺ Refresh
          </button>
        </div>
      </div>

      {/* Stats bar */}
      <StatsBar incidents={incidents} />

      {/* Filters */}
      <div className="flex flex-wrap gap-3 mb-6">
        <input
          type="text"
          value={search}
          onChange={e => setSearch(e.target.value)}
          placeholder="Search pipelines, strategies…"
          className="bg-gray-800 border border-gray-700 text-gray-200 text-sm rounded px-3 py-2 flex-1 min-w-48 focus:outline-none focus:border-blue-500"
        />
        <select
          value={filterStatus}
          onChange={e => setFilterStatus(e.target.value)}
          className="bg-gray-800 border border-gray-700 text-gray-200 text-sm rounded px-3 py-2"
        >
          <option value="">All Statuses</option>
          {ALL_STATUSES.map(s => (
            <option key={s} value={s}>{STATUS_META[s].label}</option>
          ))}
        </select>
        <select
          value={filterPrio}
          onChange={e => setFilterPrio(e.target.value)}
          className="bg-gray-800 border border-gray-700 text-gray-200 text-sm rounded px-3 py-2"
        >
          <option value="">All Priorities</option>
          {['P0', 'P1', 'P2', 'P3'].map(p => <option key={p}>{p}</option>)}
        </select>
      </div>

      {filtered.length === 0 ? (
        <div className="text-center py-16">
          <p className="text-gray-500 text-4xl mb-3">✓</p>
          <p className="text-gray-400">No incidents found.</p>
        </div>
      ) : (
        <div className="space-y-3">
          {/* Awaiting approval — highlighted section */}
          {awaiting.length > 0 && (
            <>
              <p className="text-orange-400 text-xs font-semibold uppercase tracking-wider flex items-center gap-2">
                <PulseDot color="bg-orange-400" /> Awaiting Your Approval
              </p>
              {awaiting.map(inc => (
                <IncidentCard key={inc.id} inc={inc} now={now} onDelete={handleDelete} />
              ))}
              {rest.length > 0 && (
                <p className="text-gray-600 text-xs font-semibold uppercase tracking-wider pt-2">
                  All Incidents
                </p>
              )}
            </>
          )}
          {rest.map(inc => (
            <IncidentCard key={inc.id} inc={inc} now={now} onDelete={handleDelete} />
          ))}
        </div>
      )}
    </div>
  )
}
