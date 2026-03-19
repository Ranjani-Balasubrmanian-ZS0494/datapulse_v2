import React, { useEffect, useRef } from 'react'

const AGENT_COLORS = {
  SignalFusion: 'SignalFusion',
  RCA: 'RCA',
  Playbook: 'Playbook',
  Manager: 'Manager',
}

function formatLogTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

const PROCESSING_STATUSES = new Set(['DETECTING', 'RCA', 'PLAYBOOK', 'APPLYING'])

export default function AgentLog({ incident }) {
  const bottomRef = useRef(null)
  const entries = incident?.agent_log ?? []
  const isProcessing = PROCESSING_STATUSES.has(incident?.status)

  // Auto-scroll to bottom whenever entries change
  useEffect(() => {
    if (bottomRef.current) {
      bottomRef.current.scrollIntoView({ behavior: 'smooth' })
    }
  }, [entries.length])

  return (
    <div className="agent-log glass">
      <div className="agent-log-inner">
        {/* Header */}
        <div className="detail-card-header" style={{ marginBottom: '12px', flexShrink: 0 }}>
          <span className="detail-card-title">Agent Log</span>
          <span style={{ fontSize: '11px', color: 'var(--muted)' }}>
            {entries.length} {entries.length === 1 ? 'entry' : 'entries'}
          </span>
        </div>

        {/* Entries */}
        <div className="agent-log-entries">
          {entries.length === 0 ? (
            <div className="log-empty">No log entries yet</div>
          ) : (
            entries.map((entry, idx) => (
              <div key={idx} className="log-entry">
                <div className="log-entry-header">
                  <span className="log-timestamp">
                    {formatLogTime(entry.timestamp)}
                  </span>
                  <span className={`agent-chip ${AGENT_COLORS[entry.agent] ?? ''}`}>
                    {entry.agent}
                  </span>
                </div>
                <div className="log-message">{entry.message}</div>
              </div>
            ))
          )}

          {/* Processing indicator */}
          {isProcessing && (
            <div className="processing-indicator">
              <span>Agent processing</span>
              <div className="dots">
                <span />
                <span />
                <span />
              </div>
            </div>
          )}

          {/* Scroll anchor */}
          <div ref={bottomRef} />
        </div>
      </div>
    </div>
  )
}
