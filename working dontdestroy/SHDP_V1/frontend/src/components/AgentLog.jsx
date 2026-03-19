import { useEffect, useRef, useState, useMemo } from 'react'
import { useWebSocket } from '../hooks/useWebSocket.js'

const AGENT_CONFIG = {
  SignalFusion: { cls: 'bg-purple-500/20 text-purple-400 border-purple-500/30', label: 'Signal Fusion' },
  RCA:          { cls: 'bg-blue-500/20 text-blue-400 border-blue-500/30',       label: 'RCA' },
  Playbook:     { cls: 'bg-orange-500/20 text-orange-400 border-orange-500/30', label: 'Playbook' },
  Manager:      { cls: 'bg-gray-500/20 text-gray-400 border-gray-500/30',       label: 'Manager' },
  FixExecutor:  { cls: 'bg-green-500/20 text-green-400 border-green-500/30',    label: 'Fix Executor' },
}

const ACTIVE_AGENT = {
  DETECTING:            'SignalFusion',
  RCA_IN_PROGRESS:      'RCA',
  PLAYBOOK_IN_PROGRESS: 'Playbook',
  FIXING:               'FixExecutor',
}

function formatLogTime(iso) {
  if (!iso) return ''
  return new Date(iso).toLocaleTimeString([], {
    hour: '2-digit', minute: '2-digit', second: '2-digit',
  })
}

function AgentChip({ agent }) {
  const cfg = AGENT_CONFIG[agent] ?? { cls: 'bg-gray-500/20 text-gray-400 border-gray-500/30', label: agent }
  return (
    <span className={`inline-flex items-center text-xs font-medium px-2 py-0.5 rounded-full border ${cfg.cls}`}>
      {cfg.label}
    </span>
  )
}

export default function AgentLog({ incident }) {
  const bottomRef = useRef(null)

  // Base entries from polling (authoritative, page-refresh safe)
  const baseEntries = incident?.agent_log ?? []

  // Live entries streamed in real-time via WebSocket
  const [liveEntries, setLiveEntries] = useState([])

  // Reset live entries when the selected incident changes
  useEffect(() => {
    setLiveEntries([])
  }, [incident?.id])

  // Subscribe to WebSocket updates for the current incident
  const { connected } = useWebSocket(incident?.id, {
    enabled: !!incident?.id,
    onMessage: (msg) => {
      if (msg.type === 'incident_update' && msg.log_entry) {
        setLiveEntries((prev) => [...prev, msg.log_entry])
      }
    },
  })

  // Merge base (polling) + live (WS), deduplicating by timestamp:agent composite key
  const allEntries = useMemo(() => {
    const seen = new Set(baseEntries.map((e) => `${e.timestamp}:${e.agent}`))
    const fresh = liveEntries.filter((e) => !seen.has(`${e.timestamp}:${e.agent}`))
    return [...baseEntries, ...fresh]
  }, [baseEntries, liveEntries])

  const activeAgent = ACTIVE_AGENT[incident?.status]

  // Auto-scroll to bottom when new entries arrive
  useEffect(() => {
    if (bottomRef.current) {
      bottomRef.current.scrollIntoView({ behavior: 'smooth' })
    }
  }, [allEntries.length])

  return (
    <div className="rounded-xl border border-gray-800 bg-gray-900/50 flex flex-col" style={{ minHeight: '260px' }}>
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-3 border-b border-gray-800/60 shrink-0">
        <h3 className="text-sm font-semibold text-gray-200">Agent Log</h3>
        <div className="flex items-center gap-3">
          {/* WebSocket live indicator */}
          {connected && (
            <span className="flex items-center gap-1 text-xs text-green-400">
              <span className="w-1.5 h-1.5 rounded-full bg-green-400 animate-pulse" />
              Live
            </span>
          )}
          <span className="text-xs text-gray-600">
            {allEntries.length} {allEntries.length === 1 ? 'entry' : 'entries'}
          </span>
        </div>
      </div>

      {/* Entries */}
      <div className="flex-1 overflow-y-auto px-3 py-2">
        {allEntries.length === 0 && !activeAgent ? (
          <div className="flex items-center justify-center h-16">
            <p className="text-xs text-gray-700">No log entries yet</p>
          </div>
        ) : (
          <div className="space-y-0">
            {allEntries.map((entry, idx) => (
              <div key={idx} className="relative pl-5 py-2">
                {idx < allEntries.length - 1 && (
                  <div className="absolute left-[7px] top-5 bottom-0 w-px bg-gray-800/80" />
                )}
                <div className="absolute left-[3px] top-3.5 w-2 h-2 rounded-full bg-gray-700 border border-gray-600" />

                <div className="flex items-center gap-2 mb-1 flex-wrap">
                  <AgentChip agent={entry.agent} />
                  {entry.action && (
                    <span className="text-xs text-gray-600 font-mono">{entry.action}</span>
                  )}
                  <span className="text-xs text-gray-700 ml-auto shrink-0">
                    {formatLogTime(entry.timestamp)}
                  </span>
                </div>
                <p className="text-xs text-gray-400 leading-relaxed">
                  {entry.detail || entry.message || ''}
                </p>
              </div>
            ))}

            {/* Active agent pulse */}
            {activeAgent && (
              <div className="relative pl-5 py-2">
                <div className="absolute left-[3px] top-3.5 w-2 h-2 rounded-full bg-blue-500 animate-pulse" />
                <div className="flex items-center gap-2 mb-1">
                  <AgentChip agent={activeAgent} />
                  <span className="text-xs text-blue-400">Processing...</span>
                </div>
                <div className="flex gap-1 mt-1 pl-0.5">
                  {[0, 1, 2].map((i) => (
                    <span
                      key={i}
                      className="w-1.5 h-1.5 rounded-full bg-blue-500 animate-pulse-dot"
                      style={{ animationDelay: `${i * 0.2}s` }}
                    />
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
        <div ref={bottomRef} />
      </div>
    </div>
  )
}
