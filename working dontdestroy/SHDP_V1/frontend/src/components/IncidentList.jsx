function timeAgo(iso) {
  if (!iso) return ''
  const diff = Date.now() - new Date(iso).getTime()
  const secs = Math.floor(diff / 1000)
  if (secs < 60) return `${secs}s ago`
  const mins = Math.floor(secs / 60)
  if (mins < 60) return `${mins}m ago`
  const hrs = Math.floor(mins / 60)
  if (hrs < 24) return `${hrs}h ago`
  return `${Math.floor(hrs / 24)}d ago`
}

const PLATFORM_CONFIG = {
  adf:        { label: 'ADF',        cls: 'bg-blue-900/40 text-blue-300' },
  synapse:    { label: 'Synapse',    cls: 'bg-purple-900/40 text-purple-300' },
  airflow:    { label: 'Airflow',    cls: 'bg-green-900/40 text-green-300' },
  databricks: { label: 'Databricks', cls: 'bg-orange-900/40 text-orange-300' },
  generic:    { label: 'Generic',    cls: 'bg-gray-800 text-gray-400' },
}

function PlatformBadge({ platform }) {
  const cfg = PLATFORM_CONFIG[platform?.toLowerCase()] ?? { label: platform ?? '', cls: 'bg-gray-800 text-gray-400' }
  if (!platform) return null
  return (
    <span className={"inline-flex items-center text-xs px-1 py-0.5 rounded font-medium " + cfg.cls}>
      {cfg.label}
    </span>
  )
}

const PRIORITY_CONFIG = {
  P0: 'bg-red-600 text-white',
  P1: 'bg-orange-500 text-white',
  P2: 'bg-yellow-500 text-black',
  P3: 'bg-gray-600 text-gray-200',
}

const STATUS_CONFIG = {
  DETECTING:            { cls: 'text-blue-400',   label: 'Detecting' },
  RCA_IN_PROGRESS:      { cls: 'text-blue-400',   label: 'RCA' },
  PLAYBOOK_IN_PROGRESS: { cls: 'text-blue-400',   label: 'Playbook' },
  AWAITING_HIL:         { cls: 'text-yellow-400', label: 'Awaiting Approval' },
  AWAITING_MANUAL_FIX:  { cls: 'text-yellow-400', label: 'Manual Fix' },
  FIXING:               { cls: 'text-orange-400', label: 'Fixing' },
  RESOLVED:             { cls: 'text-green-400',  label: 'Resolved' },
  REJECTED:             { cls: 'text-gray-500',   label: 'Rejected' },
  FIX_FAILED:           { cls: 'text-red-400',    label: 'Fix Failed' },
}

function PriorityBadge({ priority }) {
  const cls = PRIORITY_CONFIG[priority] ?? 'bg-gray-600 text-gray-200'
  return (
    <span className={`inline-flex items-center text-xs font-bold px-1.5 py-0.5 rounded ${cls}`}>
      {priority ?? 'P?'}
    </span>
  )
}

function StatusChip({ status }) {
  const cfg = STATUS_CONFIG[status] ?? { cls: 'text-gray-400', label: status }
  return <span className={`text-xs font-medium ${cfg.cls}`}>{cfg.label}</span>
}

const ACTIVE_STATUSES = new Set([
  'DETECTING', 'RCA_IN_PROGRESS', 'PLAYBOOK_IN_PROGRESS',
  'AWAITING_HIL', 'AWAITING_MANUAL_FIX', 'FIXING',
])

export default function IncidentList({ incidents, selectedId, loading, onSelect }) {
  if (loading) {
    return (
      <div className="flex items-center justify-center py-8">
        <span className="text-xs text-gray-600">Loading...</span>
      </div>
    )
  }

  if (!incidents || incidents.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-10 px-4 text-center">
        <div className="text-2xl mb-2">✓</div>
        <p className="text-xs text-gray-500">No incidents</p>
        <p className="text-xs text-gray-700 mt-1">Failures are auto-detected from all configured platforms</p>
      </div>
    )
  }

  return (
    <div className="divide-y divide-gray-800/60">
      {incidents.map((incident) => {
        const isSelected = incident.id === selectedId
        const isActive = ACTIVE_STATUSES.has(incident.status)
        return (
          <div
            key={incident.id}
            onClick={() => onSelect(incident.id)}
            className={`
              px-4 py-3 cursor-pointer transition-colors
              ${isSelected
                ? 'bg-blue-600/10 border-l-2 border-l-blue-500'
                : 'hover:bg-gray-900/60 border-l-2 border-l-transparent'}
            `}
          >
            {/* Priority + Pipeline name */}
            <div className="flex items-center gap-2 min-w-0">
              <PriorityBadge priority={incident.priority} />
              <span className="text-xs font-medium text-gray-300 truncate flex-1">
                {incident.pipeline_name || 'Unknown Pipeline'}
              </span>
              <PlatformBadge platform={incident.platform} />
              {isActive && (
                <span className="w-1.5 h-1.5 rounded-full bg-blue-400 animate-pulse shrink-0" />
              )}
            </div>

            {/* Error summary */}
            <p className="text-xs text-gray-500 mt-1 line-clamp-2 leading-relaxed">
              {incident.error_message || 'Pipeline failure detected'}
            </p>

            {/* Status + Time */}
            <div className="flex items-center justify-between mt-1.5">
              <StatusChip status={incident.status} />
              <span className="text-xs text-gray-700">{timeAgo(incident.created_at)}</span>
            </div>
          </div>
        )
      })}
    </div>
  )
}
