import React from 'react'

function formatDateTime(iso) {
  if (!iso) return '—'
  return new Date(iso).toLocaleString([], {
    month: 'short', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit',
  })
}

/* ── Schema Diff ─────────────────────────────────────────────────────────── */
function SchemaDiff({ diff }) {
  if (!diff) return <p style={{ color: 'var(--muted)', fontSize: '12px' }}>No schema diff available.</p>

  const { source_columns = [], target_columns = [], missing_in_source = [], new_in_source = [] } = diff

  // Build a merged set of all column names for the table rows
  const allCols = Array.from(new Set([...source_columns, ...target_columns]))

  return (
    <table className="schema-diff-table">
      <thead>
        <tr>
          <th>Column</th>
          <th>Source DB</th>
          <th>Target DB</th>
        </tr>
      </thead>
      <tbody>
        {allCols.map((col) => {
          const inSource = source_columns.includes(col)
          const inTarget = target_columns.includes(col)
          const isMissing = missing_in_source.includes(col)   // target wants it, source lacks it
          const isNew = new_in_source.includes(col)            // source has it, target doesn't know it

          return (
            <tr key={col}>
              <td style={{ color: 'var(--text)', fontWeight: 500 }}>{col}</td>
              <td>
                {inSource ? (
                  <span className={isNew ? 'col-new' : 'col-match'}>
                    {isNew ? '⚡ ' : '✓ '}{col}
                  </span>
                ) : (
                  <span className="col-mismatch">✗ missing</span>
                )}
              </td>
              <td>
                {inTarget ? (
                  <span className={isMissing ? 'col-mismatch' : 'col-match'}>
                    {isMissing ? '✗ ' : '✓ '}{col}
                  </span>
                ) : (
                  <span style={{ color: 'var(--muted)', fontSize: '11px' }}>— not defined</span>
                )}
              </td>
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}

/* ── RCA Card ────────────────────────────────────────────────────────────── */
function RCACard({ rca }) {
  if (!rca) return <p style={{ color: 'var(--muted)', fontSize: '12px' }}>RCA in progress…</p>

  const confidence = typeof rca.confidence === 'number' ? rca.confidence : 0
  const pct = Math.round(confidence * 100)
  const level = confidence >= 0.8 ? 'high' : confidence >= 0.5 ? 'medium' : 'low'
  const levelColor = level === 'high' ? 'var(--green)' : level === 'medium' ? 'var(--orange)' : 'var(--red)'

  return (
    <>
      <p className="rca-hypothesis">{rca.hypothesis}</p>
      <div className="confidence-label">
        <span>Confidence</span>
        <span style={{ color: levelColor, fontWeight: 700 }}>{pct}%</span>
      </div>
      <div className="confidence-track">
        <div
          className={`confidence-fill ${level}`}
          style={{ width: `${pct}%` }}
        />
      </div>
      {rca.evidence && (
        <div className="rca-evidence">{rca.evidence}</div>
      )}
    </>
  )
}

/* ── Playbook Card ───────────────────────────────────────────────────────── */
function PlaybookCard({ playbook }) {
  if (!playbook) return <p style={{ color: 'var(--muted)', fontSize: '12px' }}>Playbook selection in progress…</p>

  const steps = Array.isArray(playbook.steps) ? playbook.steps : []
  const dryRun = playbook.dry_run_result ?? 'UNKNOWN'

  return (
    <>
      <ul className="playbook-steps">
        {steps.map((step, idx) => (
          <li key={idx} className="playbook-step">
            <span className="step-num">{idx + 1}</span>
            <span>{step}</span>
          </li>
        ))}
      </ul>
      <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
        <span className={`dry-run-badge ${dryRun}`}>
          {dryRun === 'PASS' ? '✓ ' : '✗ '}Dry Run {dryRun}
        </span>
        {playbook.rollback_ref && (
          <span style={{ fontSize: '11px', color: 'var(--muted)' }}>
            Rollback: <code style={{ color: 'var(--text-secondary)' }}>{playbook.rollback_ref}</code>
          </span>
        )}
      </div>
    </>
  )
}

/* ── Lineage Flow ────────────────────────────────────────────────────────── */
function LineageFlow({ incident }) {
  // Connection 1 (Source → ETL) is ok unless pipeline is in an error state
  // Connection 2 (ETL → Target) is broken when schema mismatch exists and not resolved
  const isBroken = !['RESOLVED', 'REJECTED'].includes(incident.status)
  const schemaIssue = incident.schema_diff &&
    (incident.schema_diff.missing_in_source?.length > 0 ||
     incident.schema_diff.new_in_source?.length > 0)

  const conn1Status = isBroken && schemaIssue ? 'broken' : 'ok'
  const conn2Status = 'ok' // target is fine; breakage is at source read

  return (
    <div className="lineage-flow">
      {/* Source */}
      <div className="lineage-node">
        <div className="lineage-node-icon">🗄️</div>
        <div className={`lineage-node-box ${conn1Status === 'broken' ? 'broken' : 'active'}`}>
          Source SQL DB
        </div>
      </div>

      {/* Source → ETL connector */}
      <div className="lineage-connector">
        <div className={`lineage-line ${conn1Status}`} />
        <div className={`lineage-arrow-head ${conn1Status}`} />
        <span className="lineage-status-icon">
          {conn1Status === 'broken' ? '💥' : '→'}
        </span>
      </div>

      {/* ETL */}
      <div className="lineage-node">
        <div className="lineage-node-icon">⚙️</div>
        <div className={`lineage-node-box ${isBroken ? 'broken' : 'active'}`}>
          ETL Pipeline
        </div>
      </div>

      {/* ETL → Target connector */}
      <div className="lineage-connector">
        <div className={`lineage-line ${conn2Status}`} />
        <div className={`lineage-arrow-head ${conn2Status}`} />
        <span className="lineage-status-icon">→</span>
      </div>

      {/* Target */}
      <div className="lineage-node">
        <div className="lineage-node-icon">🗄️</div>
        <div className="lineage-node-box active">
          Target SQL DB
        </div>
      </div>
    </div>
  )
}

/* ── Main Component ──────────────────────────────────────────────────────── */
export default function IncidentDetail({ incident }) {
  if (!incident) return null

  return (
    <div className="incident-detail">
      {/* ── Header card ─────────────────────────────────────────────── */}
      <div className="detail-card glass">
        <div className="detail-card-header">
          <span className="detail-card-title">Incident</span>
          <span className={`status-badge ${incident.status}`}>{incident.status}</span>
        </div>
        <div className="incident-meta">
          <span className="incident-meta-id">{incident.id}</span>
          <span className={`priority-badge ${incident.priority ?? 'P2'}`}>
            {incident.priority ?? 'P2'}
          </span>
          <span className="incident-created">
            {formatDateTime(incident.created_at)}
          </span>
        </div>
        {incident.summary && (
          <p style={{ marginTop: '8px', fontSize: '12px', color: 'var(--text-secondary)' }}>
            {incident.summary}
          </p>
        )}
        <LineageFlow incident={incident} />
      </div>

      {/* ── Schema diff ─────────────────────────────────────────────── */}
      <div className="detail-card glass">
        <div className="detail-card-header">
          <span className="detail-card-title">Schema Diff</span>
        </div>
        <SchemaDiff diff={incident.schema_diff} />
      </div>

      {/* ── RCA ─────────────────────────────────────────────────────── */}
      <div className="detail-card glass">
        <div className="detail-card-header">
          <span className="detail-card-title">Root Cause Analysis</span>
          {incident.rca?.confidence != null && (
            <span style={{ fontSize: '11px', color: 'var(--muted)' }}>
              Agent: RCA
            </span>
          )}
        </div>
        <RCACard rca={incident.rca} />
      </div>

      {/* ── Playbook ─────────────────────────────────────────────────── */}
      <div className="detail-card glass">
        <div className="detail-card-header">
          <span className="detail-card-title">Remediation Playbook</span>
          {incident.playbook?.selected_fix && (
            <span style={{
              fontSize: '11px',
              padding: '2px 8px',
              background: 'var(--orange-dim)',
              color: 'var(--orange)',
              borderRadius: '4px',
              fontWeight: 600,
            }}>
              {incident.playbook.selected_fix}
            </span>
          )}
        </div>
        <PlaybookCard playbook={incident.playbook} />
      </div>
    </div>
  )
}
