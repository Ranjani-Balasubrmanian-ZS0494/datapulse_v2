function formatDateTime(iso) {
  if (!iso) return '—'
  return new Date(iso).toLocaleString([], {
    month: 'short', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit',
  })
}

const STATUS_CONFIG = {
  DETECTING:            { cls: 'bg-blue-500/15 text-blue-400 border-blue-500/30',     label: 'Detecting' },
  RCA_IN_PROGRESS:      { cls: 'bg-blue-500/15 text-blue-400 border-blue-500/30',     label: 'RCA In Progress' },
  PLAYBOOK_IN_PROGRESS: { cls: 'bg-blue-500/15 text-blue-400 border-blue-500/30',     label: 'Playbook In Progress' },
  AWAITING_HIL:         { cls: 'bg-yellow-500/15 text-yellow-400 border-yellow-500/30', label: 'Awaiting Approval' },
  AWAITING_MANUAL_FIX:  { cls: 'bg-yellow-500/15 text-yellow-400 border-yellow-500/30', label: 'Awaiting Manual Fix' },
  FIXING:               { cls: 'bg-orange-500/15 text-orange-400 border-orange-500/30', label: 'Fixing' },
  RESOLVED:             { cls: 'bg-green-500/15 text-green-400 border-green-500/30',   label: 'Resolved' },
  REJECTED:             { cls: 'bg-gray-500/15 text-gray-400 border-gray-500/30',      label: 'Rejected' },
  FIX_FAILED:           { cls: 'bg-red-500/15 text-red-400 border-red-500/30',         label: 'Fix Failed' },
}

const PRIORITY_CONFIG = {
  P0: 'bg-red-600 text-white',
  P1: 'bg-orange-500 text-white',
  P2: 'bg-yellow-500 text-black',
  P3: 'bg-gray-600 text-gray-200',
}

const ERROR_CATEGORY_CONFIG = {
  schema_mismatch:      { cls: 'text-orange-400', icon: '⚠' },
  connection_failure:   { cls: 'text-red-400',    icon: '🔌' },
  timeout:              { cls: 'text-yellow-400', icon: '⏱' },
  data_quality:         { cls: 'text-purple-400', icon: '🔍' },
  permission_error:     { cls: 'text-red-400',    icon: '🔒' },
  unknown:              { cls: 'text-gray-400',   icon: '?' },
}

function StatusBadge({ status }) {
  const cfg = STATUS_CONFIG[status] ?? { cls: 'bg-gray-500/15 text-gray-400 border-gray-500/30', label: status }
  return (
    <span className={`inline-flex items-center text-xs font-medium px-2 py-0.5 rounded-full border ${cfg.cls}`}>
      {cfg.label}
    </span>
  )
}

function PriorityBadge({ priority }) {
  const cls = PRIORITY_CONFIG[priority] ?? 'bg-gray-600 text-gray-200'
  return (
    <span className={`inline-flex items-center text-xs font-bold px-1.5 py-0.5 rounded ${cls}`}>
      {priority ?? 'P?'}
    </span>
  )
}

function Card({ title, badge, children }) {
  return (
    <div className="rounded-xl border border-gray-800 bg-gray-900/50 overflow-hidden">
      <div className="flex items-center justify-between px-4 py-3 border-b border-gray-800/60">
        <h3 className="text-sm font-semibold text-gray-200">{title}</h3>
        {badge}
      </div>
      <div className="px-4 py-3">{children}</div>
    </div>
  )
}

function Field({ label, value, mono = false }) {
  if (!value) return null
  return (
    <div className="mb-3">
      <p className="text-xs text-gray-500 mb-1">{label}</p>
      <p className={`text-sm text-gray-300 break-words ${mono ? 'font-mono text-xs' : ''}`}>
        {value}
      </p>
    </div>
  )
}

function RCASection({ incident }) {
  const { rca_hypothesis, rca_confidence, rca_evidence, rca_error_category, status } = incident
  const isInProgress = status === 'RCA_IN_PROGRESS'

  if (!rca_hypothesis && !isInProgress) {
    return <p className="text-xs text-gray-600">Not yet started.</p>
  }
  if (!rca_hypothesis && isInProgress) {
    return (
      <div className="flex items-center gap-2 text-xs text-blue-400">
        <span className="animate-pulse">Analysing...</span>
      </div>
    )
  }

  const confidence = typeof rca_confidence === 'number' ? rca_confidence : 0
  const pct = Math.round(confidence * 100)
  const barColor = confidence >= 0.8 ? 'bg-green-500' : confidence >= 0.6 ? 'bg-yellow-500' : 'bg-red-500'
  const catCfg = ERROR_CATEGORY_CONFIG[rca_error_category] ?? ERROR_CATEGORY_CONFIG.unknown
  const evidence = Array.isArray(rca_evidence) ? rca_evidence : rca_evidence ? [rca_evidence] : []

  return (
    <div className="space-y-3">
      {rca_error_category && (
        <div className={`text-xs font-medium ${catCfg.cls}`}>
          {catCfg.icon} {rca_error_category.replace(/_/g, ' ').toUpperCase()}
        </div>
      )}

      <p className="text-sm text-gray-300 leading-relaxed">{rca_hypothesis}</p>

      {/* Confidence bar */}
      <div>
        <div className="flex justify-between text-xs text-gray-500 mb-1">
          <span>Confidence</span>
          <span className={confidence >= 0.6 ? 'text-green-400' : 'text-red-400'}>{pct}%</span>
        </div>
        <div className="h-1.5 bg-gray-800 rounded-full overflow-hidden">
          <div
            className={`h-full rounded-full transition-all ${barColor}`}
            style={{ width: `${pct}%` }}
          />
        </div>
        {confidence < 0.6 && (
          <p className="text-xs text-orange-400 mt-1">Low confidence — manual review recommended</p>
        )}
      </div>

      {/* Evidence list */}
      {evidence.length > 0 && (
        <div>
          <p className="text-xs text-gray-500 mb-1.5">Evidence</p>
          <ul className="space-y-1">
            {evidence.map((e, i) => (
              <li key={i} className="flex gap-2 text-xs text-gray-400">
                <span className="text-gray-600 shrink-0">•</span>
                <span>{e}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

function PlaybookSection({ incident }) {
  const { fix_strategy, fix_steps, status } = incident
  const isInProgress = status === 'PLAYBOOK_IN_PROGRESS'

  if (!fix_strategy && !isInProgress) {
    return <p className="text-xs text-gray-600">Not yet started.</p>
  }
  if (!fix_strategy && isInProgress) {
    return (
      <div className="flex items-center gap-2 text-xs text-blue-400">
        <span className="animate-pulse">Selecting playbook...</span>
      </div>
    )
  }

  const steps = Array.isArray(fix_steps) ? fix_steps : []

  return (
    <div className="space-y-3">
      <div className="inline-flex items-center text-xs font-semibold px-2 py-1 rounded-md bg-orange-500/10 text-orange-400 border border-orange-500/20">
        {fix_strategy}
      </div>

      {steps.length > 0 && (
        <ol className="space-y-1.5">
          {steps.map((step, i) => (
            <li key={i} className="flex gap-3 text-xs text-gray-400">
              <span className="shrink-0 w-4 h-4 rounded-full bg-gray-800 flex items-center justify-center text-gray-500 font-mono text-xs">
                {i + 1}
              </span>
              <span className="leading-relaxed">{step}</span>
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}

/* Main component */
export default function IncidentDetail({ incident }) {
  if (!incident) return null

  return (
    <div className="space-y-3">
      {/* Header card */}
      <Card
        title="Incident"
        badge={<StatusBadge status={incident.status} />}
      >
        <div className="flex items-center gap-2 mb-3">
          <PriorityBadge priority={incident.priority} />
          <span className="text-xs text-gray-500 font-mono truncate">{incident.id}</span>
          <span className="text-xs text-gray-700 ml-auto shrink-0">
            {formatDateTime(incident.created_at)}
          </span>
        </div>

        <div className="flex items-center gap-2 mb-1">
          <span className="text-xs text-gray-500">Pipeline</span>
          {incident.platform && (
            <span className={"inline-flex items-center text-xs px-1.5 py-0.5 rounded font-medium " + (
              incident.platform === 'adf' ? 'bg-blue-900/40 text-blue-300' :
              incident.platform === 'synapse' ? 'bg-purple-900/40 text-purple-300' :
              'bg-gray-800/40 text-gray-400'
            )}>
              {incident.platform.toUpperCase()}
            </span>
          )}
        </div>
        <p className="text-sm text-gray-300 break-words mb-3">{incident.pipeline_name}</p>
        <Field label="Run ID" value={incident.run_id} mono />
        <Field label="Failed Activity" value={incident.failed_activity} />
        <Field label="Error Code" value={incident.error_code} mono />

        {incident.error_message && (
          <div className="mt-2">
            <p className="text-xs text-gray-500 mb-1">Error Message</p>
            <div className="bg-red-950/30 border border-red-900/30 rounded-lg px-3 py-2">
              <p className="text-xs text-red-400 font-mono leading-relaxed break-words">
                {incident.error_message}
              </p>
            </div>
          </div>
        )}

        {incident.decided_at && (
          <div className="mt-3 pt-3 border-t border-gray-800/60 flex items-center gap-2 text-xs text-gray-500">
            <span className={incident.decision === 'approve' ? 'text-green-400' : 'text-red-400'}>
              {incident.decision === 'approve' ? '✓ Approved' : '✕ Rejected'}
            </span>
            <span>by {incident.engineer_email}</span>
            <span className="ml-auto">{formatDateTime(incident.decided_at)}</span>
          </div>
        )}
      </Card>

      {/* RCA card */}
      <Card
        title="Root Cause Analysis"
        badge={
          incident.rca_confidence != null && (
            <span className="text-xs text-gray-500">
              {Math.round(incident.rca_confidence * 100)}% confidence
            </span>
          )
        }
      >
        <RCASection incident={incident} />
      </Card>

      {/* Playbook card */}
      <Card
        title="Remediation Playbook"
        badge={
          incident.fix_strategy && (
            <span className="text-xs font-medium text-orange-400">{incident.fix_strategy}</span>
          )
        }
      >
        <PlaybookSection incident={incident} />
      </Card>
    </div>
  )
}
