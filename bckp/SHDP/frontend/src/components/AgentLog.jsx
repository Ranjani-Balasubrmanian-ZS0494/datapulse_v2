import { useEffect, useRef } from 'react'

const AGENT_META = {
  SIGNAL_FUSION:  { bg: 'bg-blue-600',   label: 'SIGNAL' },
  PRE_VALIDATION: { bg: 'bg-sky-600',    label: 'PRE-VAL' },
  RCA:            { bg: 'bg-purple-600', label: 'RCA' },
  PLAYBOOK:       { bg: 'bg-orange-600', label: 'PLAYBOOK' },
  FIX_EXECUTOR:   { bg: 'bg-green-600',  label: 'EXECUTOR' },
  HIL:            { bg: 'bg-yellow-600', label: 'HIL' },
  HIL_CHAT:       { bg: 'bg-teal-600',   label: 'HIL-CHAT' },
}

const ACTIVE_STATUSES = ['DETECTING', 'RCA_IN_PROGRESS', 'PLAYBOOK_IN_PROGRESS', 'FIXING']

function currentAgent(status) {
  if (status === 'DETECTING')            return 'SIGNAL_FUSION'
  if (status === 'RCA_IN_PROGRESS')      return 'RCA'
  if (status === 'PLAYBOOK_IN_PROGRESS') return 'PLAYBOOK'
  if (status === 'FIXING')               return 'FIX_EXECUTOR'
  return null
}

function agentMeta(agent) {
  const key = (agent || '').toUpperCase().replace(/[\s-]/g, '_')
  return AGENT_META[key] || { bg: 'bg-gray-600', label: agent || '?' }
}

function actionColor(action) {
  const a = (action || '').toLowerCase()
  if (a.includes('error') || a === 'fallback' || a === 'manual_fix' || a === 'timeout') return 'text-red-400'
  if (['resolved', 'completed', 'triggered'].includes(a)) return 'text-green-400'
  if (['polling', 'validating'].includes(a)) return 'text-blue-400'
  return 'text-yellow-400'
}

export default function AgentLog({ incident }) {
  const bottomRef  = useRef(null)
  const log        = incident?.agent_log || []
  const active     = currentAgent(incident?.status)
  const isRunning  = ACTIVE_STATUSES.includes(incident?.status)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [log.length])

  return (
    <div className="bg-gray-900 rounded-xl border border-gray-700 overflow-hidden">
      <div className="flex items-center gap-2 px-4 py-3 border-b border-gray-700 bg-gray-800">
        <span className="font-semibold text-sm text-gray-200">Agent Log</span>
        {isRunning && (
          <span className="flex items-center gap-1.5 text-xs text-green-400 ml-1">
            <span className="w-1.5 h-1.5 rounded-full bg-green-400 animate-pulse" />
            Live
          </span>
        )}
        <span className="ml-auto text-gray-600 text-xs">{log.length} entries</span>
      </div>

      <div className="max-h-96 overflow-y-auto p-3 space-y-1 font-mono text-xs bg-gray-950">
        {log.length === 0 && (
          <p className="text-gray-600 py-4 text-center">Waiting for agent activity…</p>
        )}
        {log.map((entry, i) => {
          const meta    = agentMeta(entry.agent)
          const isLast  = i === log.length - 1
          const isCur   = entry.agent === active && isLast && isRunning
          const actClr  = actionColor(entry.action)
          const ts      = entry.timestamp
            ? new Date(entry.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
            : ''

          return (
            <div key={i} className={`flex gap-2 items-start py-0.5 rounded px-1 ${isCur ? 'bg-gray-800' : ''}`}>
              <span className="text-gray-600 shrink-0 w-20">{ts}</span>
              <span className={`shrink-0 px-1.5 py-0 rounded text-white text-xs font-bold ${meta.bg}`}>
                {meta.label}
              </span>
              {isCur && <span className="w-1.5 h-1.5 rounded-full bg-green-400 animate-pulse mt-1 shrink-0" />}
              <span className={`shrink-0 ${actClr}`}>[{entry.action}]</span>
              <span className="text-gray-300 break-words min-w-0">{entry.detail}</span>
            </div>
          )
        })}
        <div ref={bottomRef} />
      </div>
    </div>
  )
}
