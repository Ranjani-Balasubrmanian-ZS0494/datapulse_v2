import { useState } from 'react'

const AGENT_META = {
  SIGNAL_FUSION:  { badge: 'bg-blue-50 text-blue-700 border border-blue-100',         label: 'Signal Fusion' },
  PRE_VALIDATION: { badge: 'bg-sky-50 text-sky-700 border border-sky-100',             label: 'Pre-Validation' },
  RCA:            { badge: 'bg-violet-50 text-violet-700 border border-violet-100',    label: 'RCA' },
  PLAYBOOK:       { badge: 'bg-amber-50 text-amber-700 border border-amber-100',       label: 'Playbook' },
  FIX_EXECUTOR:   { badge: 'bg-emerald-50 text-emerald-700 border border-emerald-100', label: 'Fix Executor' },
  HIL:            { badge: 'bg-slate-100 text-slate-700 border border-slate-200',      label: 'HIL' },
  HIL_CHAT:       { badge: 'bg-teal-50 text-teal-700 border border-teal-100',          label: 'HIL Chat' },
}

function toKey(agent) {
  return (agent || '').toUpperCase().replace(/[\s-]/g, '_')
}

function agentMeta(key) {
  return AGENT_META[key] || { badge: 'bg-slate-100 text-slate-600 border border-slate-200', label: key || '?' }
}

function fmtTime(ts) {
  if (!ts) return ''
  try { return new Date(ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) }
  catch (_) { return ts }
}

function isErrorAction(action) {
  const a = (action || '').toLowerCase()
  return a.includes('error') || ['fallback', 'manual_fix', 'timeout'].includes(a)
}

function isSuccessAction(action) {
  return ['resolved', 'completed', 'triggered'].includes((action || '').toLowerCase())
}

function actionColor(action) {
  if (isErrorAction(action))   return 'text-rose-600'
  if (isSuccessAction(action)) return 'text-emerald-600'
  if (['polling', 'validating', 'poll_error'].includes((action || '').toLowerCase())) return 'text-blue-600'
  return 'text-amber-600'
}

function isHilDecision(entry) {
  return toKey(entry.agent) === 'HIL' && (entry.action || '').toLowerCase() === 'decision'
}

function isManualFix(entry) {
  return ['manual_fix', 'fallback'].includes((entry.action || '').toLowerCase())
}

function groupByAgent(entries) {
  const groups = []
  const idx    = {}
  for (const e of entries) {
    const key = toKey(e.agent)
    if (!(key in idx)) { idx[key] = groups.length; groups.push({ key, entries: [] }) }
    groups[idx[key]].entries.push(e)
  }
  return groups
}

function collapseRuns(entries) {
  const out = []
  let i = 0
  while (i < entries.length) {
    const e = entries[i]
    if (isHilDecision(e) || isManualFix(e)) {
      out.push({ ...e, _count: 1, _lastDetail: e.detail })
      i++
      continue
    }
    let j = i + 1
    while (
      j < entries.length &&
      !isHilDecision(entries[j]) && !isManualFix(entries[j]) &&
      entries[j].action === e.action
    ) j++
    out.push({ ...e, _count: j - i, _lastDetail: entries[j - 1]?.detail ?? e.detail })
    i = j
  }
  return out
}

function HilDecisionRow({ entry }) {
  const approved = (entry.detail || '').toLowerCase().includes('approv')
  return (
    <div className={`rounded-lg border p-2.5 my-1 ${approved ? 'bg-emerald-50 border-emerald-200' : 'bg-rose-50 border-rose-200'}`}>
      <div className="flex items-center gap-2 mb-1">
        <span className={`text-xs font-bold ${approved ? 'text-emerald-700' : 'text-rose-700'}`}>
          {approved ? '✓ Fix Approved' : '✗ Fix Rejected'}
        </span>
        <span className="text-slate-400 text-xs ml-auto font-mono">{fmtTime(entry.timestamp)}</span>
      </div>
      <p className="text-slate-700 text-xs">{entry.detail}</p>
    </div>
  )
}

function ManualFixRow({ entry }) {
  return (
    <div className="rounded-lg border border-violet-200 bg-violet-50 p-2.5 my-1">
      <div className="flex items-center gap-2 mb-1">
        <span className="text-violet-700 text-xs font-bold">⚠ Manual Fix Required</span>
        <span className="text-slate-400 text-xs ml-auto font-mono">{fmtTime(entry.timestamp)}</span>
      </div>
      <p className="text-violet-700 text-xs whitespace-pre-wrap">{entry.detail}</p>
    </div>
  )
}

function CollapsedEntry({ entry }) {
  const statusMatch = (entry._lastDetail || '').match(/status=(\w+)/)
  const finalStatus = statusMatch?.[1] ?? ''
  const succeeded   = finalStatus === 'Succeeded'
  const failed      = ['Failed', 'Cancelled'].includes(finalStatus)
  return (
    <div className="flex gap-2 items-center py-1 border-b border-slate-100 last:border-0">
      <span className="text-xs text-slate-400 font-mono shrink-0 w-20">{fmtTime(entry.timestamp)}</span>
      <span className="bg-slate-50 px-2 py-0.5 rounded text-xs font-medium text-blue-600 border border-slate-200 shrink-0">{entry.action}</span>
      <span className="text-xs text-slate-500 min-w-0">
        {entry._count} attempt{entry._count !== 1 ? 's' : ''}
        {finalStatus && (
          <> →{' '}
            <span className={succeeded ? 'text-emerald-600' : failed ? 'text-rose-600' : 'text-slate-500'}>
              {finalStatus}
            </span>
          </>
        )}
      </span>
    </div>
  )
}

function AuditEntry({ entry }) {
  if (isHilDecision(entry)) return <HilDecisionRow entry={entry} />
  if (isManualFix(entry))   return <ManualFixRow entry={entry} />
  return (
    <div className="flex gap-2 items-start py-1 border-b border-slate-100 last:border-0">
      <span className="text-xs text-slate-400 font-mono shrink-0 w-20">{fmtTime(entry.timestamp)}</span>
      <span className={`bg-slate-50 px-2 py-0.5 rounded text-xs font-medium border border-slate-200 shrink-0 ${actionColor(entry.action)}`}>{entry.action}</span>
      <span className={`text-sm break-words min-w-0 ${isErrorAction(entry.action) ? 'text-rose-600' : 'text-slate-700'}`}>
        {entry.detail}
      </span>
    </div>
  )
}

export default function AuditLog({ log }) {
  const sorted  = (log && log.length > 0)
    ? [...log].sort((a, b) => new Date(a.timestamp) - new Date(b.timestamp))
    : []
  const groups  = groupByAgent(sorted)
  const lastKey = groups[groups.length - 1]?.key

  const [manualOpen, setManualOpen] = useState({})

  if (!log || log.length === 0) return null

  const isOpen = (key) => key in manualOpen ? manualOpen[key] : key === lastKey
  const toggle = (key) => setManualOpen(prev => ({ ...prev, [key]: !isOpen(key) }))

  return (
    <div className="bg-white border border-slate-200 rounded-xl overflow-hidden">
      {/* Header */}
      <div className="flex items-center gap-2 px-5 py-3 border-b border-slate-200 bg-slate-50">
        <span className="font-semibold text-sm text-slate-700">Audit Trail</span>
        <span className="text-slate-400 text-xs">— Full Decision Log</span>
        <span className="ml-auto text-slate-400 text-xs">{sorted.length} entries</span>
      </div>

      {/* Scrollable body */}
      <div className="relative">
        <div className="max-h-[60vh] overflow-y-auto bg-white">
          {groups.map(({ key, entries }) => {
            const meta     = agentMeta(key)
            const hasErr   = entries.some(e => isErrorAction(e.action))
            const glyph    = hasErr ? '✗' : '✓'
            const glyphCls = hasErr ? 'text-rose-500' : 'text-emerald-500'
            const open     = isOpen(key)
            const rows     = collapseRuns(entries)

            return (
              <div key={key} className="border-b border-slate-100 last:border-0">
                <button
                  onClick={() => toggle(key)}
                  className="w-full flex items-center gap-2 px-3 py-2 hover:bg-slate-50 transition-colors text-left"
                >
                  <span className="text-slate-400 text-xs w-3 shrink-0">{open ? '▼' : '▶'}</span>
                  <span className={`shrink-0 px-1.5 py-0.5 rounded text-xs font-semibold border ${meta.badge}`}>
                    {meta.label}
                  </span>
                  <span className={`text-sm font-medium ${glyphCls}`}>{glyph}</span>
                  <span className="text-xs text-slate-400 ml-auto">
                    {entries.length} entr{entries.length === 1 ? 'y' : 'ies'}
                  </span>
                </button>

                {open && (
                  <div className="px-3 pb-2">
                    {rows.map((e, i) =>
                      e._count > 1
                        ? <CollapsedEntry key={i} entry={e} />
                        : <AuditEntry key={i} entry={e} />
                    )}
                  </div>
                )}
              </div>
            )
          })}
        </div>
        <div className="pointer-events-none absolute bottom-0 left-0 right-0 h-8 bg-gradient-to-t from-white to-transparent" />
      </div>
    </div>
  )
}
