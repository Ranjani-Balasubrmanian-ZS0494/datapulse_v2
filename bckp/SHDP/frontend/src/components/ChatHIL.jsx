import { useState, useEffect, useRef } from 'react'
import { submitHILDecision, sendHILChat, getChatSession } from '../api'

const ENGINEER_EMAIL = 'engineer'

function ConfidenceBadge({ value, prev }) {
  const pct     = Math.round((value || 0) * 100)
  const prevPct = prev !== undefined ? Math.round((prev || 0) * 100) : null
  const delta   = prevPct !== null ? pct - prevPct : null
  return (
    <span className="inline-flex items-center gap-1 text-xs font-mono">
      <span className={`font-bold ${pct >= 70 ? 'text-green-400' : pct >= 50 ? 'text-yellow-400' : 'text-red-400'}`}>
        {pct}%
      </span>
      {delta !== null && delta !== 0 && (
        <span className={delta > 0 ? 'text-green-400' : 'text-red-400'}>
          {delta > 0 ? `↑${delta}` : `↓${Math.abs(delta)}`}
        </span>
      )}
    </span>
  )
}

function ProposalCard({ proposal, prevConfidence, onApprove, onReject, loading }) {
  const [expanded, setExpanded] = useState(false)
  if (!proposal) return null
  return (
    <div className="mt-3 bg-gray-800 border border-purple-700 rounded-lg p-3 space-y-2">
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-xs text-purple-300 font-semibold">Proposed Fix:</span>
        <span className="px-2 py-0.5 bg-blue-800 text-blue-200 rounded text-xs font-mono">
          {proposal.fix_strategy || '—'}
        </span>
        <ConfidenceBadge value={proposal.confidence} prev={prevConfidence} />
        {proposal.dry_run_result && (
          <span className={`px-2 py-0.5 rounded text-xs font-semibold ${
            proposal.dry_run_result === 'safe'
              ? 'bg-green-800 text-green-200'
              : proposal.dry_run_result === 'unsafe'
              ? 'bg-red-800 text-red-200'
              : 'bg-gray-700 text-gray-300'
          }`}>
            {proposal.dry_run_result}
          </span>
        )}
      </div>

      {proposal.what_changed && (
        <p className="text-xs text-yellow-300 italic">↪ {proposal.what_changed}</p>
      )}

      {(proposal.fix_steps || []).length > 0 && (
        <div>
          <button
            onClick={() => setExpanded(e => !e)}
            className="text-xs text-gray-400 hover:text-white underline"
          >
            {expanded ? 'Hide steps' : `Show ${proposal.fix_steps.length} steps`}
          </button>
          {expanded && (
            <ol className="mt-1 list-decimal list-inside text-xs text-gray-300 space-y-0.5">
              {proposal.fix_steps.map((s, i) => <li key={i}>{s}</li>)}
            </ol>
          )}
        </div>
      )}

      <div className="flex gap-2 pt-1">
        <button
          onClick={onApprove}
          disabled={loading}
          className="px-4 py-1.5 bg-green-700 hover:bg-green-600 text-white text-xs font-semibold rounded transition disabled:opacity-50"
        >
          {loading ? 'Processing…' : '✅ Approve Fix'}
        </button>
        <button
          onClick={onReject}
          disabled={loading}
          className="px-4 py-1.5 bg-red-700 hover:bg-red-600 text-white text-xs font-semibold rounded transition disabled:opacity-50"
        >
          ❌ Reject
        </button>
      </div>
    </div>
  )
}

function RuleSuggestion({ rule, onSave, onSkip }) {
  if (!rule) return null
  return (
    <div className="mt-2 border border-yellow-600 bg-yellow-950 rounded-lg p-3 text-sm">
      <p className="text-yellow-300 font-semibold mb-1">Save this as a fix rule?</p>
      <p className="text-yellow-200 text-xs mb-2">
        Future similar incidents will auto-fix without asking you.
      </p>
      <p className="text-xs text-gray-400 mb-2">
        Strategy: <span className="text-white font-mono">{rule.fix_strategy}</span>
        {' · '} Pipeline: <span className="text-white">{rule.pipeline_name || '*'}</span>
      </p>
      <div className="flex gap-2">
        <button onClick={onSave} className="px-3 py-1 bg-yellow-600 hover:bg-yellow-500 text-black text-xs font-bold rounded">
          Save Rule
        </button>
        <button onClick={onSkip} className="px-3 py-1 bg-gray-700 hover:bg-gray-600 text-gray-300 text-xs rounded">
          Skip
        </button>
      </div>
    </div>
  )
}

const KNOWN_STRATEGIES = [
  'dataflow_truncate_patch',
  'check_constraint_drop',
  'encoding_patch',
  'retry',
  'schema_patch',
  'data_truncation_fix',
  'missing_column_patch',
  'duplicate_key_fix',
  'credential_rotation',
  'pipeline_fault_tolerance_patch',
  'manual_intervention',
]

function RetryFixPanel({ incident, onDecision }) {
  const [strategy, setStrategy] = useState(incident.fix_strategy || '')
  const [custom,   setCustom]   = useState('')
  const [loading,  setLoading]  = useState(false)
  const [error,    setError]    = useState('')

  const finalStrategy = custom.trim() || strategy

  const handleRetry = async () => {
    if (!finalStrategy) { setError('Select or type a strategy first.'); return }
    setLoading(true); setError('')
    try {
      await submitHILDecision(incident.id, 'approve', 'engineer', finalStrategy)
      onDecision()
    } catch (e) {
      setError(e.message || 'Retry failed.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="bg-gray-800 border border-red-700 rounded-lg overflow-hidden">
      <div className="px-4 py-3 border-b border-red-700 flex items-center gap-2">
        <span className="w-2 h-2 rounded-full bg-red-400" />
        <h2 className="font-semibold text-white text-sm">Retry Fix — Override Strategy</h2>
        <span className="ml-auto px-2 py-0.5 bg-red-900 text-red-300 text-xs rounded font-mono">
          {incident.status}
        </span>
      </div>

      <div className="p-4 space-y-3">
        <p className="text-xs text-gray-400">
          The previous fix attempt did not resolve the issue. Select the correct strategy below and
          click <strong className="text-white">Retry Fix</strong> — the fix executor will run it immediately.
        </p>

        <div>
          <label className="block text-xs text-gray-400 mb-1">Previous strategy</label>
          <span className="px-2 py-1 bg-gray-700 text-red-300 rounded text-xs font-mono line-through">
            {incident.fix_strategy || '—'}
          </span>
        </div>

        <div>
          <label className="block text-xs text-gray-400 mb-1">Select correct strategy</label>
          <select
            value={strategy}
            onChange={e => { setStrategy(e.target.value); setCustom('') }}
            className="w-full bg-gray-700 border border-gray-600 text-gray-200 text-sm rounded px-3 py-2 focus:outline-none focus:border-blue-500"
          >
            <option value="">— pick a strategy —</option>
            {KNOWN_STRATEGIES.map(s => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
        </div>

        <div>
          <label className="block text-xs text-gray-400 mb-1">Or type a custom strategy</label>
          <input
            type="text"
            value={custom}
            onChange={e => { setCustom(e.target.value); setStrategy('') }}
            placeholder="e.g. dataflow_truncate_patch"
            className="w-full bg-gray-700 border border-gray-600 text-gray-200 text-sm rounded px-3 py-2 focus:outline-none focus:border-blue-500"
          />
        </div>

        {finalStrategy && (
          <p className="text-xs text-blue-300">
            Will run: <span className="font-mono font-bold">{finalStrategy}</span>
          </p>
        )}

        {error && <p className="text-xs text-red-400">{error}</p>}

        <button
          onClick={handleRetry}
          disabled={loading || !finalStrategy}
          className="w-full py-2 bg-blue-700 hover:bg-blue-600 text-white text-sm font-semibold rounded transition disabled:opacity-50"
        >
          {loading ? 'Running fix…' : 'Retry Fix'}
        </button>
      </div>
    </div>
  )
}

export default function ChatHIL({ incident, onDecision }) {
  const [messages,       setMessages]       = useState([])
  const [input,          setInput]          = useState('')
  const [loading,        setLoading]        = useState(false)
  const [typing,         setTyping]         = useState(false)
  const [suggestedRule,  setSuggestedRule]  = useState(null)
  const bottomRef = useRef(null)

  useEffect(() => {
    getChatSession(incident.id)
      .then(session => {
        if (session?.messages?.length > 0) {
          setMessages(session.messages)
          setLatestProposal(session.latest_proposal)
        }
      })
      .catch(() => {})
  }, [incident.id])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, typing])

  const handleSend = async () => {
    const msg = input.trim()
    if (!msg) return
    setMessages(prev => [...prev, { role: 'engineer', message: msg, timestamp: new Date().toISOString() }])
    setInput('')
    setTyping(true)
    setLoading(true)
    try {
      const res = await sendHILChat(incident.id, msg, ENGINEER_EMAIL)
      setMessages(prev => [...prev, {
        role:      'agent',
        message:   res.agent_message || res.updated_proposal?.fix_instructions || '',
        proposal:  res.updated_proposal,
        timestamp: new Date().toISOString(),
      }])
      if (res.suggest_fix_rule && res.suggested_rule) setSuggestedRule(res.suggested_rule)
    } catch (err) {
      setMessages(prev => [...prev, { role: 'agent', message: `Error: ${err.message}`, timestamp: new Date().toISOString() }])
    } finally {
      setTyping(false)
      setLoading(false)
    }
  }

  const handleApprove = async () => {
    setLoading(true)
    try { await submitHILDecision(incident.id, 'approve', ENGINEER_EMAIL); onDecision() }
    finally { setLoading(false) }
  }

  const handleReject = async () => {
    setLoading(true)
    try { await submitHILDecision(incident.id, 'reject', ENGINEER_EMAIL); onDecision() }
    finally { setLoading(false) }
  }

  const handleSaveRule = async () => {
    if (!suggestedRule) return
    try {
      await fetch('http://localhost:8000/rules', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...suggestedRule, created_by: ENGINEER_EMAIL }),
      })
      setSuggestedRule(null)
      alert('Fix rule saved! Future similar incidents will be auto-fixed.')
    } catch { alert('Failed to save rule. Try again.') }
  }

  // ── Retry Fix panel for AWAITING_MANUAL_FIX / FIX_FAILED ───────────────────
  if (incident.status === 'AWAITING_MANUAL_FIX' || incident.status === 'FIX_FAILED') {
    return <RetryFixPanel incident={incident} onDecision={onDecision} />
  }

  if (incident.status !== 'AWAITING_HIL') return null

  return (
    <div className="bg-gray-800 border border-gray-700 rounded-lg overflow-hidden">
      <div className="px-4 py-3 border-b border-gray-700 flex items-center gap-2">
        <span className="w-2 h-2 rounded-full bg-orange-400 animate-pulse" />
        <h2 className="font-semibold text-white text-sm">Human-in-the-Loop — Chat with Agent</h2>
      </div>

      <div className="h-80 overflow-y-auto p-4 space-y-4 bg-gray-900">
        {messages.length === 0 && (
          <p className="text-gray-500 text-xs text-center mt-8">Loading agent's diagnosis…</p>
        )}
        {messages.map((msg, i) => {
          const isAgent  = msg.role === 'agent'
          const prevConf = messages[i - 1]?.proposal?.confidence ?? null
          return (
            <div key={i} className={`flex ${isAgent ? 'justify-start' : 'justify-end'}`}>
              <div className={`max-w-[85%] rounded-lg border p-3 text-sm ${
                isAgent ? 'bg-purple-900 border-purple-700 text-purple-100' : 'bg-gray-700 border-gray-600 text-gray-100'
              }`}>
                {isAgent && <p className="text-xs text-purple-400 font-semibold mb-1">Agent</p>}
                <p className="whitespace-pre-wrap leading-relaxed">{msg.message}</p>
                {isAgent && msg.proposal && (
                  <ProposalCard proposal={msg.proposal} prevConfidence={prevConf}
                    onApprove={handleApprove} onReject={handleReject} loading={loading} />
                )}
              </div>
            </div>
          )
        })}
        {typing && (
          <div className="flex justify-start">
            <div className="bg-purple-900 border border-purple-700 rounded-lg px-4 py-2 text-purple-300 text-sm animate-pulse">
              Agent is thinking…
            </div>
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      {suggestedRule && (
        <div className="px-4 pt-2">
          <RuleSuggestion rule={suggestedRule} onSave={handleSaveRule} onSkip={() => setSuggestedRule(null)} />
        </div>
      )}

      <div className="p-4 border-t border-gray-700">
        <div className="flex gap-2">
          <input
            type="text"
            value={input}
            onChange={e => setInput(e.target.value)}
            onKeyDown={e => e.key === 'Enter' && !e.shiftKey && handleSend()}
            placeholder="Ask a question or provide context…"
            disabled={loading}
            className="flex-1 bg-gray-700 border border-gray-600 text-gray-200 text-sm rounded px-3 py-2 focus:outline-none focus:border-purple-500 disabled:opacity-50"
          />
          <button
            onClick={handleSend}
            disabled={loading || !input.trim()}
            className="px-4 py-2 bg-purple-700 hover:bg-purple-600 text-white text-sm font-semibold rounded transition disabled:opacity-50"
          >
            Send
          </button>
        </div>
      </div>
    </div>
  )
}
