import React, { useState } from 'react'
import { submitHILDecision } from '../api.js'

export default function HILPanel({ incident, onDecisionComplete }) {
  const [email, setEmail] = useState('oncall@company.com')
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState(null)   // { ok: bool, message: str }

  if (!incident || incident.status !== 'AWAITING_HIL') return null

  const playbook = incident.playbook ?? {}
  const steps = Array.isArray(playbook.steps) ? playbook.steps : []
  const dryRun = playbook.dry_run_result ?? '—'
  const rollback = playbook.rollback_ref ?? '—'
  const fixType = playbook.selected_fix ?? '—'

  async function handleDecision(decision) {
    if (!email.trim()) return
    setLoading(true)
    setResult(null)
    try {
      await submitHILDecision(incident.id, decision, email.trim())
      setResult({
        ok: true,
        message:
          decision === 'approve'
            ? '✓ Fix approved and applied. Incident resolving…'
            : '✕ Fix rejected. Incident marked REJECTED.',
      })
      if (onDecisionComplete) onDecisionComplete()
    } catch (err) {
      setResult({ ok: false, message: `Error: ${err.message}` })
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="hil-panel glass">
      <div className="hil-inner">
        <div className="hil-title">
          <span>⚠</span>
          <span>Human Approval Required</span>
        </div>

        <div className="hil-body">
          {/* Info section */}
          <div className="hil-info">
            <div className="hil-field">
              <div className="hil-field-label">Proposed Fix</div>
              <div className="hil-field-value" style={{ fontWeight: 600, color: 'var(--text)' }}>
                {fixType}
              </div>
            </div>

            <div className="hil-field">
              <div className="hil-field-label">Dry Run Result</div>
              <span className={`dry-run-badge ${dryRun}`} style={{ fontSize: '11px' }}>
                {dryRun === 'PASS' ? '✓ ' : dryRun === 'FAIL' ? '✗ ' : ''}
                {dryRun}
              </span>
            </div>

            <div className="hil-field">
              <div className="hil-field-label">Rollback Reference</div>
              <div className="hil-field-value">
                <code style={{ fontSize: '11px', color: 'var(--text-secondary)' }}>{rollback}</code>
              </div>
            </div>

            <div className="hil-field">
              <div className="hil-field-label">Steps to Apply</div>
              <div className="hil-steps-preview">
                {steps.map((s, i) => (
                  <div key={i}>{i + 1}. {s}</div>
                ))}
                {steps.length === 0 && <span style={{ color: 'var(--muted)' }}>No steps defined</span>}
              </div>
            </div>
          </div>

          {/* Action section */}
          <div className="hil-actions">
            <div className="hil-email-group">
              <label className="hil-email-label" htmlFor="hil-email">
                Engineer Email
              </label>
              <input
                id="hil-email"
                type="email"
                className="hil-email-input"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                disabled={loading}
                placeholder="oncall@company.com"
              />
            </div>

            <div className="hil-btn-row">
              <button
                className="approve-btn"
                disabled={loading || !email.trim()}
                onClick={() => handleDecision('approve')}
              >
                {loading ? (
                  <>
                    <div className="dots">
                      <span /><span /><span />
                    </div>
                  </>
                ) : (
                  <>✓ Approve &amp; Apply</>
                )}
              </button>

              <button
                className="reject-btn"
                disabled={loading}
                onClick={() => handleDecision('reject')}
              >
                ✕ Reject
              </button>
            </div>

            {result && (
              <div className={`hil-result ${result.ok ? 'success' : 'error'}`}>
                {result.message}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
