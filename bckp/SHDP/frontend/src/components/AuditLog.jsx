/**
 * AuditLog.jsx — Full incident lifecycle timeline
 */

const AGENT_META = {
  SIGNAL_FUSION:  { bg: 'bg-blue-700',   text: 'text-blue-100',   dot: 'bg-blue-400',   label: 'Signal Fusion' },
  PRE_VALIDATION: { bg: 'bg-sky-700',    text: 'text-sky-100',    dot: 'bg-sky-400',    label: 'Pre-Validation' },
  RCA:            { bg: 'bg-purple-700', text: 'text-purple-100', dot: 'bg-purple-400', label: 'RCA' },
  PLAYBOOK:       { bg: 'bg-orange-700', text: 'text-orange-100', dot: 'bg-orange-400', label: 'Playbook' },
  FIX_EXECUTOR:   { bg: 'bg-green-700',  text: 'text-green-100',  dot: 'bg-green-400',  label: 'Fix Executor' },
  HIL:            { bg: 'bg-yellow-600', text: 'text-yellow-100', dot: 'bg-yellow-400', label: 'HIL' },
  HIL_CHAT:       { bg: 'bg-teal-700',   text: 'text-teal-100',   dot: 'bg-teal-400',   label: 'HIL Chat' },
}

function fmtTime(ts) {
  if (!ts) return ''
  try { return new Date(ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) }
  catch (_) { return ts }
}

function agentMeta(agent) {
  const key = (agent || '').toUpperCase().replace(/[\s-]/g, '_')
  return AGENT_META[key] || { bg: 'bg-gray-600', text: 'text-gray-100', dot: 'bg-gray-400', label: agent || '?' }
}

function isError(action)   { return (action || '').toLowerCase().includes('error') || ['fallback', 'manual_fix', 'timeout'].includes((action || '').toLowerCase()) }
function isSuccess(action) { return ['resolved', 'completed', 'triggered'].includes((action || '').toLowerCase()) }
function isPoll(action)    { return ['polling', 'validating'].includes((action || '').toLowerCase()) }

function TimelineDot({ action }) {
  const base = 'absolute -left-[5px] top-1.5 w-2.5 h-2.5 rounded-full border-2 border-gray-900'
  if (isError(action))   return <span className={`${base} bg-red-500`} />
  if (isSuccess(action)) return <span className={`${base} bg-green-500`} />
  if (isPoll(action))    return <span className={`${base} bg-blue-400`} />
  return                        <span className={`${base} bg-gray-500`} />
}

function EntryCard({ entry }) {
  const meta   = agentMeta(entry.agent)
  const action = (entry.action || '').toLowerCase()
  const hilDecision = (entry.agent || '').toUpperCase() === 'HIL' && action === 'decision'
  const isManual    = action === 'manual_fix' || action === 'fallback'
  const errRow      = isError(action)
  const okRow       = isSuccess(action)
  const pollRow     = isPoll(action)

  // HIL decision — very prominent
  if (hilDecision) {
    const approved = (entry.detail || '').toLowerCase().includes('approv')
    return (
      <div className={`rounded-lg border p-3 ${approved ? 'bg-green-950 border-green-700' : 'bg-red-950 border-red-700'}`}>
        <div className="flex items-center gap-2 mb-1">
          <span className={`text-sm font-bold ${approved ? 'text-green-300' : 'text-red-300'}`}>
            {approved ? '✅ Fix Approved' : '❌ Fix Rejected'}
          </span>
          <span className="text-gray-500 text-xs ml-auto font-mono">{fmtTime(entry.timestamp)}</span>
        </div>
        <p className="text-gray-300 text-xs">{entry.detail}</p>
      </div>
    )
  }

  // Manual fix / fallback
  if (isManual) {
    return (
      <div className="rounded-lg border border-purple-700 bg-purple-950 p-3">
        <div className="flex items-center gap-2 mb-1.5">
          <span className="text-purple-300 text-xs font-bold">⚠ Manual Fix Required</span>
          <span className="text-gray-500 text-xs ml-auto font-mono">{fmtTime(entry.timestamp)}</span>
        </div>
        <p className="text-purple-200 text-xs whitespace-pre-wrap">{entry.detail}</p>
      </div>
    )
  }

  // Error
  if (errRow) {
    return (
      <div className="rounded-lg border border-red-800 bg-red-950 p-3">
        <div className="flex items-center gap-2 mb-1">
          <span className={`px-1.5 rounded text-xs font-semibold ${meta.bg} ${meta.text}`}>{meta.label}</span>
          <span className="text-red-400 text-xs font-mono">[{entry.action}]</span>
          <span className="text-gray-500 text-xs ml-auto font-mono">{fmtTime(entry.timestamp)}</span>
        </div>
        <p className="text-red-300 text-xs whitespace-pre-wrap break-all">{entry.detail}</p>
      </div>
    )
  }

  // Poll — compact inline row
  if (pollRow) {
    const failed = (entry.detail || '').toLowerCase().includes('failed')
    return (
      <div className="flex items-center gap-2 py-0.5">
        <span className="text-gray-600 text-xs font-mono">{fmtTime(entry.timestamp)}</span>
        <span className={`px-1.5 rounded text-xs font-semibold ${meta.bg} ${meta.text}`}>{meta.label}</span>
        <span className="text-blue-400 text-xs font-mono">[{entry.action}]</span>
        <span className={`text-xs truncate ${failed ? 'text-red-400' : 'text-gray-400'}`}>{entry.detail}</span>
      </div>
    )
  }

  // Success
  if (okRow) {
    return (
      <div className="rounded-lg border border-green-800 bg-green-950 p-3">
        <div className="flex items-center gap-2 mb-1">
          <span className={`px-1.5 rounded text-xs font-semibold ${meta.bg} ${meta.text}`}>{meta.label}</span>
          <span className="text-green-400 text-xs font-mono">[{entry.action}]</span>
          <span className="text-gray-500 text-xs ml-auto font-mono">{fmtTime(entry.timestamp)}</span>
        </div>
        <p className="text-green-200 text-xs">{entry.detail}</p>
      </div>
    )
  }

  // Default
  return (
    <div className="rounded-lg border border-gray-700 bg-gray-800 p-3">
      <div className="flex items-center gap-2 mb-1">
        <span className={`px-1.5 rounded text-xs font-semibold ${meta.bg} ${meta.text}`}>{meta.label}</span>
        <span className="text-gray-500 text-xs font-mono">[{entry.action}]</span>
        <span className="text-gray-600 text-xs ml-auto font-mono">{fmtTime(entry.timestamp)}</span>
      </div>
      <p className="text-gray-300 text-xs whitespace-pre-wrap">{entry.detail}</p>
    </div>
  )
}

export default function AuditLog({ log }) {
  if (!log || log.length === 0) return null
  const sorted = [...log].sort((a, b) => new Date(a.timestamp) - new Date(b.timestamp))

  return (
    <div className="bg-gray-900 border border-gray-700 rounded-xl p-5">
      <h2 className="font-semibold text-white mb-4 flex items-center gap-2">
        Audit Trail
        <span className="text-gray-500 text-xs font-normal">— Full Decision Log</span>
        <span className="ml-auto text-gray-600 text-xs">{sorted.length} entries</span>
      </h2>
      <ol className="relative border-l-2 border-gray-700 ml-1 space-y-3 pl-5">
        {sorted.map((entry, i) => (
          <li key={i} className="relative">
            <TimelineDot action={entry.action} />
            <EntryCard entry={entry} />
          </li>
        ))}
      </ol>
    </div>
  )
}
