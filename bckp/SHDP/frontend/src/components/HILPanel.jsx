import { useState } from 'react'
import { submitHILDecision } from '../api.js'

export default function HILPanel({ incident, onDecisionComplete }) {
  const [email, setEmail] = useState('oncall@company.com')
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState(null)  // { ok: bool, message: str }

  if (!incident) return null

  const isManual = incident.status === 'AWAITING_MANUAL_FIX'
  const isAuto   = incident.status === 'AWAITING_HIL'
  if (!isManual && !isAuto) return null

  const fixStrategy  = incident.fix_strategy ?? '—'
  const fixSteps     = Array.isArray(incident.fix_steps) ? incident.fix_steps : []
  const fixMode      = incident.fix_mode ?? 'auto'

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
            ? 'Fix approved. Executing now...'
            : 'Fix rejected. Incident marked REJECTED.',
      })
      if (onDecisionComplete) onDecisionComplete()
    } catch (err) {
      setResult({ ok: false, message: `Error: ${err.message}` })
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="rounded-xl border border-yellow-600/30 bg-yellow-500/5 overflow-hidden">
      {/* Header */}
      <div className="flex items-center gap-2 px-5 py-3 border-b border-yellow-600/20 bg-yellow-500/10">
        <span className="text-yellow-400 text-base">⚠</span>
        <h3 className="text-sm font-semibold text-yellow-300">Human Approval Required</h3>
        <span className="ml-auto text-xs text-yellow-600">
          {isManual ? 'Manual Fix' : `Auto-Execute · ${fixMode} mode`}
        </span>
      </div>

      <div className="p-5 grid grid-cols-1 md:grid-cols-2 gap-6">
        {/* Left: Fix details */}
        <div className="space-y-4">
          {/* Strategy badge */}
          <div>
            <p className="text-xs text-gray-500 mb-1.5">Proposed Fix Strategy</p>
            <span className="inline-flex items-center text-sm font-semibold px-3 py-1 rounded-md bg-orange-500/15 text-orange-400 border border-orange-500/25">
              {fixStrategy}
            </span>
          </div>

          {/* Fix steps or manual instructions */}
          {isManual && incident.fix_instructions ? (
            <div>
              <p className="text-xs text-gray-500 mb-1.5">Manual Instructions</p>
              <div className="bg-gray-950/80 border border-gray-800 rounded-lg p-3 max-h-48 overflow-y-auto">
                <pre className="text-xs text-gray-300 whitespace-pre-wrap font-mono leading-relaxed">
                  {incident.fix_instructions}
                </pre>
              </div>
            </div>
          ) : fixSteps.length > 0 ? (
            <div>
              <p className="text-xs text-gray-500 mb-1.5">Steps to Apply</p>
              <ol className="space-y-1.5">
                {fixSteps.map((step, i) => (
                  <li key={i} className="flex gap-3 text-xs text-gray-400">
                    <span className="shrink-0 w-4 h-4 rounded-full bg-gray-800 flex items-center justify-center text-gray-500 font-mono text-xs">
                      {i + 1}
                    </span>
                    <span className="leading-relaxed">{step}</span>
                  </li>
                ))}
              </ol>
            </div>
          ) : null}
        </div>

        {/* Right: Action panel */}
        <div className="space-y-4">
          {/* RCA confidence reminder */}
          {incident.rca_confidence != null && (
            <div className="text-xs text-gray-500">
              RCA confidence:{' '}
              <span className={incident.rca_confidence >= 0.6 ? 'text-green-400' : 'text-orange-400'}>
                {Math.round(incident.rca_confidence * 100)}%
              </span>
              {incident.rca_confidence < 0.6 && (
                <span className="text-orange-400"> — review carefully</span>
              )}
            </div>
          )}

          {/* Email input */}
          <div>
            <label className="block text-xs text-gray-500 mb-1.5" htmlFor="hil-email">
              Engineer Email
            </label>
            <input
              id="hil-email"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              disabled={loading}
              placeholder="oncall@company.com"
              className="
                w-full text-sm bg-gray-900 border border-gray-700 rounded-lg
                px-3 py-2 text-gray-200 placeholder-gray-600
                focus:outline-none focus:border-blue-500 focus:ring-1 focus:ring-blue-500/30
                disabled:opacity-50
              "
            />
          </div>

          {/* Decision buttons */}
          <div className="flex gap-3">
            <button
              onClick={() => handleDecision('approve')}
              disabled={loading || !email.trim()}
              className="
                flex-1 flex items-center justify-center gap-2 px-4 py-2.5 rounded-lg
                bg-green-600 hover:bg-green-500 active:bg-green-700
                text-white text-sm font-semibold
                disabled:opacity-50 disabled:cursor-not-allowed
                transition-colors
              "
            >
              {loading ? (
                <span className="animate-pulse">Processing...</span>
              ) : isManual ? (
                "✓ I've Applied the Fix"
              ) : (
                '✓ Approve & Auto-Execute'
              )}
            </button>

            <button
              onClick={() => handleDecision('reject')}
              disabled={loading}
              className="
                px-4 py-2.5 rounded-lg
                bg-gray-800 hover:bg-gray-700 active:bg-gray-900
                text-gray-300 text-sm font-semibold border border-gray-700
                disabled:opacity-50 disabled:cursor-not-allowed
                transition-colors
              "
            >
              ✕ Reject
            </button>
          </div>

          {/* Result message */}
          {result && (
            <div
              className={`
                text-sm px-4 py-2.5 rounded-lg border font-medium
                ${result.ok
                  ? 'bg-green-500/10 border-green-500/30 text-green-400'
                  : 'bg-red-500/10 border-red-500/30 text-red-400'}
              `}
            >
              {result.message}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
