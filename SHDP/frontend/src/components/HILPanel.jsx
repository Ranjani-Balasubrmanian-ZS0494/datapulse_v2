import { useState } from 'react'
import { submitHILDecision } from '../api'

export default function HILPanel({ incident, onDecision }) {
  const [email,   setEmail]   = useState('')
  const [comment, setComment] = useState('')
  const [loading, setLoading] = useState(null) // 'approve' | 'reject' | 'rework'
  const [error,   setError]   = useState('')

  const canDecide = incident?.status === 'AWAITING_HIL'
  const decided   = incident?.decision === 'approve' || incident?.decision === 'reject'
  const hasComment = comment.trim().length > 0

  const submit = async (action) => {
    setLoading(action)
    setError('')
    const resolvedEmail = email.trim() || 'engineer'
    try {
      if (action === 'approve') {
        await submitHILDecision(incident.id, 'approve', resolvedEmail, null, null)
      } else if (action === 'reject') {
        await submitHILDecision(incident.id, 'reject', resolvedEmail, null, null)
      } else if (action === 'rework') {
        if (!hasComment) { setError('Please add feedback before requesting a rework.'); setLoading(null); return }
        await submitHILDecision(incident.id, 'reject', resolvedEmail, null, comment.trim())
      }
      onDecision?.(action)
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(null)
    }
  }

  return (
    <div className={`p-4 rounded-lg border ${
      canDecide
        ? 'border-blue-100 bg-blue-50'
        : decided && incident.decision === 'approve'
          ? 'border-emerald-200 bg-emerald-50'
          : decided && incident.decision === 'reject'
            ? 'border-rose-200 bg-rose-50'
            : 'border-slate-200 bg-slate-50'
    }`}>
      <h3 className="font-semibold text-blue-900 mb-3">Human Approval Required</h3>

      {!canDecide && (
        <p className="text-sm text-slate-600">
          {incident?.decision === 'approve'
            ? 'Fix was approved.'
            : incident?.decision === 'reject'
            ? 'Fix was rejected.'
            : `Approval not available — current status: ${incident?.status}`}
        </p>
      )}

      {canDecide && (
        <>
          <p className="text-sm text-slate-700 mb-4">
            Review the proposed fix above. No changes will be made until you approve.
          </p>

          {/* Email — optional */}
          <div className="mb-3">
            <label className="block text-xs text-slate-600 mb-1">
              Your email <span className="text-slate-400">(optional)</span>
            </label>
            <input
              type="email"
              value={email}
              onChange={e => setEmail(e.target.value)}
              placeholder="engineer@company.com"
              className="w-full bg-white border border-slate-300 rounded px-3 py-2 text-slate-800 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent"
            />
          </div>

          {/* Feedback — required only for Reject & Rework */}
          <div className="mb-4">
            <label className="block text-xs text-slate-600 mb-1">
              Feedback <span className="text-slate-400">(required for Reject &amp; Rework)</span>
            </label>
            <textarea
              value={comment}
              onChange={e => setComment(e.target.value)}
              placeholder="e.g. The fix strategy doesn't address the encoding issue. Try targeting the source dataset instead…"
              rows={3}
              className="w-full bg-white border border-slate-300 rounded px-3 py-2 text-slate-800 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent resize-none"
            />
            {hasComment && (
              <p className="text-xs text-amber-600 mt-1">
                Rejecting with feedback will re-run RCA and propose a new fix for your approval.
              </p>
            )}
          </div>

          {error && <p className="text-rose-600 text-sm mb-3">{error}</p>}

          {/* Three explicit action buttons */}
          <div className="flex gap-2">
            {/* 1. Approve */}
            <button
              onClick={() => submit('approve')}
              disabled={!!loading}
              className="flex-1 bg-blue-600 hover:bg-blue-700 text-white py-2 rounded font-medium text-sm disabled:opacity-50 transition-colors"
            >
              {loading === 'approve' ? 'Approving…' : 'Approve'}
            </button>

            {/* 2. Reject (permanent — no feedback) */}
            <button
              onClick={() => submit('reject')}
              disabled={!!loading}
              className="flex-1 bg-white hover:bg-rose-50 text-rose-600 border border-rose-300 py-2 rounded font-medium text-sm disabled:opacity-50 transition-colors"
            >
              {loading === 'reject' ? 'Rejecting…' : 'Reject'}
            </button>

            {/* 3. Reject with feedback → RCA rework */}
            <button
              onClick={() => submit('rework')}
              disabled={!!loading || !hasComment}
              title={!hasComment ? 'Add feedback above to enable rework' : ''}
              className="flex-1 bg-amber-50 hover:bg-amber-100 text-amber-700 border border-amber-300 py-2 rounded font-medium text-sm disabled:opacity-40 transition-colors"
            >
              {loading === 'rework' ? 'Requesting rework…' : 'Reject & Rework'}
            </button>
          </div>

          {/* Helper text under the buttons */}
          <div className="mt-2 grid grid-cols-3 gap-2 text-center">
            <p className="text-xs text-slate-400">Runs the fix immediately</p>
            <p className="text-xs text-slate-400">Permanently closes incident</p>
            <p className="text-xs text-slate-400">Re-runs RCA with your feedback</p>
          </div>
        </>
      )}
    </div>
  )
}
