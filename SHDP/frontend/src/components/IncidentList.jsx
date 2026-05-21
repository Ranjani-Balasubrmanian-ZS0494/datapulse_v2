import { useState, useEffect, useCallback } from 'react'
import { useNavigate } from 'react-router-dom'
import { getIncidents, deleteIncident } from '../api'

// ── Status metadata ─────────────────────────────────────────────────────────
const STATUS_META = {
  DETECTING:            { color: 'bg-sky-500/20 text-sky-300',       dot: 'bg-sky-400',     label: 'Detecting',      active: true  },
  RCA_IN_PROGRESS:      { color: 'bg-purple-500/20 text-purple-300', dot: 'bg-purple-400',  label: 'RCA',            active: true  },
  PLAYBOOK_IN_PROGRESS: { color: 'bg-yellow-500/20 text-yellow-300', dot: 'bg-yellow-400',  label: 'Playbook',       active: true  },
  AWAITING_HIL:         { color: 'bg-amber-500/20 text-amber-300',   dot: 'bg-amber-400',   label: 'Needs Approval', active: false },
  FIXING:               { color: 'bg-blue-500/20 text-blue-300',     dot: 'bg-blue-400',    label: 'Fixing',         active: true  },
  RESOLVED:             { color: 'bg-emerald-500/20 text-emerald-300', dot: 'bg-emerald-400', label: 'Resolved',     active: false },
  AWAITING_MANUAL_FIX:  { color: 'bg-purple-500/20 text-purple-300', dot: 'bg-purple-400',  label: 'Manual Fix',    active: false },
  REJECTED:             { color: 'bg-red-500/20 text-red-300',        dot: 'bg-red-400',     label: 'Rejected',      active: false },
  FIX_FAILED:           { color: 'bg-red-600/20 text-red-300',        dot: 'bg-red-500',     label: 'Fix Failed',    active: false },
}

const PRIORITY_DOT = {
  P0: 'bg-red-500',
  P1: 'bg-orange-500',
  P2: 'bg-yellow-500',
  P3: 'bg-blue-500',
}

const FILTERS = [
  { id: 'all',     label: 'All' },
  { id: 'action',  label: 'Action' },
  { id: 'active',  label: 'Active' },
  { id: 'done',    label: 'Done' },
]

const ACTION_STATUSES  = new Set(['AWAITING_HIL', 'AWAITING_MANUAL_FIX', 'FIX_FAILED'])
const ACTIVE_STATUSES  = new Set(['DETECTING', 'RCA_IN_PROGRESS', 'PLAYBOOK_IN_PROGRESS', 'FIXING'])
const DONE_STATUSES    = new Set(['RESOLVED', 'REJECTED'])

function elapsed(ts, now) {
  const diff = Math.floor((now - new Date(ts)) / 1000)
  if (diff < 60)    return `${diff}s`
  if (diff < 3600)  return `${Math.floor(diff / 60)}m`
  if (diff < 86400) return `${Math.floor(diff / 3600)}h`
  return `${Math.floor(diff / 86400)}d`
}

function IncidentCard({ inc, isSelected, now, onDelete }) {
  const navigate = useNavigate()
  const meta  = STATUS_META[inc.status] || { color: 'bg-gray-500/20 text-gray-400', dot: 'bg-gray-400', label: inc.status, active: false }
  const conf  = inc.rca_confidence != null ? Math.round(inc.rca_confidence * 100) : null
  const pDot  = PRIORITY_DOT[inc.priority]

  return (
    <div
      onClick={() => navigate(`/incidents/${inc.id}`)}
      className={`relative px-3 py-3 cursor-pointer border-b border-gray-800/60 hover:bg-gray-800/50
        transition-colors group ${isSelected ? 'bg-gray-800 border-l-2 border-l-blue-500' : ''}`}
    >
      {/* Pipeline name + priority */}
      <div className="flex items-center gap-2 mb-1.5">
        {meta.active
          ? <span className={`w-1.5 h-1.5 rounded-full animate-pulse shrink-0 ${meta.dot}`} />
          : <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${meta.dot}`} />
        }
        <span className="text-sm font-medium text-gray-100 truncate flex-1 min-w-0">
          {inc.pipeline_name || 'Unknown'}
        </span>
        {pDot && <span className={`w-2 h-2 rounded-full shrink-0 ${pDot}`} title={inc.priority} />}
      </div>

      {/* Status badge + time */}
      <div className="flex items-center gap-2">
        <span className={`text-xs px-1.5 py-0.5 rounded-md font-medium ${meta.color}`}>
          {meta.label}
        </span>
        <span className="text-xs text-gray-600 ml-auto font-mono">{elapsed(inc.created_at, now)}</span>
        <button
          onClick={e => { e.stopPropagation(); onDelete(inc.id) }}
          className="text-gray-700 hover:text-red-400 opacity-0 group-hover:opacity-100 transition text-xs"
          title="Delete"
        >✕</button>
      </div>

      {/* Confidence micro-bar */}
      {conf !== null && (
        <div className="mt-2 h-[2px] bg-gray-700 rounded-full overflow-hidden">
          <div
            className={`h-full rounded-full ${conf >= 80 ? 'bg-emerald-500' : conf >= 60 ? 'bg-yellow-500' : 'bg-red-500'}`}
            style={{ width: `${conf}%` }}
          />
        </div>
      )}
    </div>
  )
}

export default function IncidentList({ selectedId }) {
  const [incidents,   setIncidents]   = useState([])
  const [filter,      setFilter]      = useState('all')
  const [search,      setSearch]      = useState('')
  const [now,         setNow]         = useState(new Date())
  const [refreshIn,   setRefreshIn]   = useState(30)
  const [loading,     setLoading]     = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const data = await getIncidents()
      setIncidents(data || [])
    } catch (_) {}
    finally { setLoading(false) }
    setRefreshIn(30)
  }, [])

  useEffect(() => { load() }, [load])

  // Tick every second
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

  // Filter by tab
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

  // Count badges for tabs
  const tabCounts = {
    all:    incidents.length,
    action: incidents.filter(i => ACTION_STATUSES.has(i.status)).length,
    active: incidents.filter(i => ACTIVE_STATUSES.has(i.status)).length,
    done:   incidents.filter(i => DONE_STATUSES.has(i.status)).length,
  }

  return (
    <div className="w-72 shrink-0 h-full bg-gray-900 border-r border-gray-800 flex flex-col">
      {/* Header */}
      <div className="px-3 pt-3 pb-2 border-b border-gray-800">
        <div className="flex items-center justify-between mb-2">
          <span className="text-xs font-semibold text-gray-300 uppercase tracking-wider">Incidents</span>
          <div className="flex items-center gap-2">
            {loading && <span className="w-1.5 h-1.5 rounded-full bg-blue-400 animate-pulse" />}
            <button
              onClick={load}
              title={`Auto-refresh in ${refreshIn}s`}
              className="text-gray-600 hover:text-gray-300 text-xs font-mono transition"
            >
              {refreshIn}s ↺
            </button>
          </div>
        </div>

        {/* Search */}
        <input
          type="text"
          value={search}
          onChange={e => setSearch(e.target.value)}
          placeholder="Search…"
          className="w-full bg-gray-800 border border-gray-700 text-gray-200 text-xs rounded-lg px-2.5 py-1.5
            placeholder-gray-600 focus:outline-none focus:border-blue-500 transition"
        />
      </div>

      {/* Filter tabs */}
      <div className="flex border-b border-gray-800 px-1 pt-1">
        {FILTERS.map(f => (
          <button
            key={f.id}
            onClick={() => setFilter(f.id)}
            className={`flex-1 text-xs py-1.5 rounded-t-md font-medium transition relative ${
              filter === f.id
                ? 'text-white bg-gray-800'
                : 'text-gray-500 hover:text-gray-300'
            }`}
          >
            {f.label}
            {tabCounts[f.id] > 0 && (
              <span className={`ml-1 text-[10px] font-bold ${
                f.id === 'action' && tabCounts.action > 0 ? 'text-amber-400' : 'text-gray-500'
              }`}>
                {tabCounts[f.id]}
              </span>
            )}
          </button>
        ))}
      </div>

      {/* Incident cards */}
      <div className="flex-1 overflow-y-auto scrollbar-thin">
        {filtered.length === 0 ? (
          <div className="flex flex-col items-center justify-center h-32 gap-2">
            <span className="text-gray-600 text-xs">
              {search ? 'No matches' : 'No incidents'}
            </span>
          </div>
        ) : (
          filtered.map(inc => (
            <IncidentCard
              key={inc.id}
              inc={inc}
              isSelected={inc.id === selectedId}
              now={now}
              onDelete={handleDelete}
            />
          ))
        )}
      </div>
    </div>
  )
}
