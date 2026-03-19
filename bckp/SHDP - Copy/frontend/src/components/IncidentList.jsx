import React from 'react'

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

function PriorityBadge({ priority }) {
  return <span className={`priority-badge ${priority}`}>{priority}</span>
}

function StatusChip({ status }) {
  return <span className={`status-badge ${status}`} style={{ fontSize: '10px', padding: '2px 8px' }}>{status}</span>
}

export default function IncidentList({ incidents, selectedId, loading, onSelect }) {
  if (loading) {
    return (
      <div className="incident-list">
        <div className="no-incidents" style={{ color: 'var(--muted)' }}>
          Loading…
        </div>
      </div>
    )
  }

  if (!incidents || incidents.length === 0) {
    return (
      <div className="incident-list">
        <div className="no-incidents">
          <div style={{ fontSize: '28px', marginBottom: '8px' }}>✓</div>
          <div>No incidents found</div>
          <div style={{ marginTop: '4px', fontSize: '11px' }}>
            Trigger the pipeline to start the demo
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="incident-list">
      {incidents.map((incident) => (
        <div
          key={incident.id}
          className={`incident-item ${incident.id === selectedId ? 'selected' : ''}`}
          onClick={() => onSelect(incident.id)}
        >
          <div className="incident-item-header">
            <span className="incident-id">{incident.id}</span>
            <PriorityBadge priority={incident.priority ?? 'P2'} />
          </div>

          {incident.summary && (
            <div className="incident-summary">{incident.summary}</div>
          )}

          <div className="incident-footer">
            <StatusChip status={incident.status} />
            <span className="incident-time">{timeAgo(incident.created_at)}</span>
          </div>
        </div>
      ))}
    </div>
  )
}
