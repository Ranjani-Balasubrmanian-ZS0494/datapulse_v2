import { useState, useEffect } from 'react'

async function api(path) {
  const res = await fetch(`http://localhost:8000${path}`)
  if (!res.ok) return null
  return res.json()
}

const STRATEGY_COLORS = {
  pipeline_fault_tolerance_patch: 'bg-teal-600',
  data_truncation_fix:            'bg-blue-600',
  missing_column_patch:           'bg-purple-600',
  schema_patch:                   'bg-indigo-600',
  duplicate_key_fix:              'bg-pink-600',
}

function StatCard({ label, value, sub, accent = 'blue', trend }) {
  const accents = {
    blue:   'border-blue-700 bg-blue-950',
    green:  'border-green-700 bg-green-950',
    orange: 'border-orange-700 bg-orange-950',
    purple: 'border-purple-700 bg-purple-950',
    red:    'border-red-700 bg-red-950',
  }
  const textAccents = {
    blue:   'text-blue-300',
    green:  'text-green-300',
    orange: 'text-orange-300',
    purple: 'text-purple-300',
    red:    'text-red-300',
  }
  return (
    <div className={`border rounded-xl p-5 ${accents[accent]}`}>
      <p className="text-gray-400 text-xs font-medium uppercase tracking-wider mb-2">{label}</p>
      <p className={`text-3xl font-bold ${textAccents[accent]}`}>{value ?? '—'}</p>
      {sub   && <p className="text-gray-500 text-xs mt-1.5">{sub}</p>}
      {trend != null && (
        <p className={`text-xs mt-1.5 font-medium ${trend >= 0 ? 'text-green-400' : 'text-red-400'}`}>
          {trend >= 0 ? '▲' : '▼'} {Math.abs(trend)}% vs last period
        </p>
      )}
    </div>
  )
}

function HorizontalBar({ label, value, max, color = 'bg-blue-600', suffix = '', sublabel }) {
  const pct = max ? Math.round((value / max) * 100) : 0
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between text-xs">
        <span className="text-gray-300 font-mono truncate max-w-xs">{label}</span>
        <div className="flex items-center gap-2">
          {sublabel && <span className="text-gray-600">{sublabel}</span>}
          <span className="text-white font-semibold">{value}{suffix}</span>
        </div>
      </div>
      <div className="h-2 bg-gray-700 rounded-full overflow-hidden">
        <div
          className={`h-full ${color} rounded-full transition-all duration-500`}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  )
}

function DonutSegment({ value, total, color, label }) {
  const pct = total ? Math.round((value / total) * 100) : 0
  return (
    <div className="flex items-center gap-2">
      <div className={`h-3 w-3 rounded-sm ${color}`} />
      <span className="text-gray-400 text-xs">{label}</span>
      <span className="text-white text-xs font-semibold ml-auto">{value}</span>
      <span className="text-gray-600 text-xs w-10 text-right">{pct}%</span>
    </div>
  )
}

function Section({ title, subtitle, children }) {
  return (
    <div className="bg-gray-800 border border-gray-700 rounded-xl p-5">
      <div className="mb-4">
        <h2 className="text-white font-semibold">{title}</h2>
        {subtitle && <p className="text-gray-500 text-xs mt-0.5">{subtitle}</p>}
      </div>
      {children}
    </div>
  )
}

export default function AnalyticsDashboard() {
  const [summary,    setSummary]    = useState(null)
  const [categories, setCategories] = useState([])
  const [strategies, setStrategies] = useState([])
  const [chatRounds, setChatRounds] = useState([])
  const [pipelines,  setPipelines]  = useState([])
  const [loading,    setLoading]    = useState(true)

  useEffect(() => {
    Promise.all([
      api('/analytics/summary').then(d => d && setSummary(d)),
      api('/analytics/error-categories').then(d => d && setCategories(d || [])),
      api('/analytics/fix-strategies').then(d => d && setStrategies(d || [])),
      api('/analytics/chat-rounds').then(d => d && setChatRounds(d || [])),
      api('/analytics/top-pipelines').then(d => d && setPipelines(d || [])),
    ]).finally(() => setLoading(false))
  }, [])

  if (loading) {
    return (
      <div className="p-6 flex items-center justify-center h-64">
        <p className="text-gray-500 animate-pulse">Loading analytics…</p>
      </div>
    )
  }

  const total         = summary?.total_incidents || 0
  const resolved      = summary?.resolved        || 0
  const rejected      = summary?.rejected        || 0
  const autoFixRatio  = Math.round((summary?.auto_fix_ratio || 0) * 100)
  const autoFixCount  = summary?.auto_fix_count  || 0
  const maxCat        = Math.max(...categories.map(c => c.count), 1)
  const maxPipe       = Math.max(...pipelines.map(p => p.count), 1)
  const maxRound      = Math.max(...chatRounds.map(r => r.count), 1)

  return (
    <div className="p-6 space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">Analytics</h1>
          <p className="text-gray-500 text-sm mt-0.5">Pipeline health & self-healing performance</p>
        </div>
        <div className="flex items-center gap-2 bg-gray-800 border border-gray-700 rounded-lg px-4 py-2">
          <span className="h-2 w-2 rounded-full bg-green-400 animate-pulse" />
          <span className="text-gray-300 text-sm">Live</span>
        </div>
      </div>

      {/* KPI cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <StatCard
          label="Total Incidents"
          value={total}
          sub={`all time`}
          accent="blue"
        />
        <StatCard
          label="Auto-Resolved"
          value={`${autoFixRatio}%`}
          sub={`${autoFixCount} fixed without human chat`}
          accent="green"
        />
        <StatCard
          label="Resolved"
          value={resolved}
          sub={`${total ? Math.round((resolved / total) * 100) : 0}% of all incidents`}
          accent="purple"
        />
        <StatCard
          label="Rejected / Failed"
          value={rejected}
          sub={`${total ? Math.round((rejected / total) * 100) : 0}% rejection rate`}
          accent={rejected > 5 ? 'red' : 'orange'}
        />
      </div>

      {/* Status breakdown + Top pipelines */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        <Section title="Error Categories" subtitle="What types of errors are failing your pipelines">
          {categories.length === 0 ? (
            <p className="text-gray-600 text-sm">No data yet</p>
          ) : (
            <div className="space-y-3">
              {categories.map((c, i) => (
                <HorizontalBar
                  key={i}
                  label={c.category}
                  value={c.count}
                  max={maxCat}
                  color={['bg-orange-500', 'bg-blue-500', 'bg-purple-500', 'bg-red-500', 'bg-teal-500'][i % 5]}
                  suffix=" incidents"
                  sublabel={`${Math.round((c.count / total) * 100)}%`}
                />
              ))}
            </div>
          )}
        </Section>

        <Section title="Most Affected Pipelines" subtitle="Pipelines with the highest incident count">
          {pipelines.length === 0 ? (
            <p className="text-gray-600 text-sm">No data yet</p>
          ) : (
            <div className="space-y-3">
              {pipelines.map((p, i) => (
                <HorizontalBar
                  key={i}
                  label={p.pipeline}
                  value={p.count}
                  max={maxPipe}
                  color={['bg-blue-500', 'bg-teal-500', 'bg-indigo-500', 'bg-cyan-500'][i % 4]}
                  suffix=" incidents"
                />
              ))}
            </div>
          )}
        </Section>
      </div>

      {/* Fix strategies */}
      <Section
        title="Fix Strategy Success Rate"
        subtitle="How often each automated fix strategy succeeds end-to-end"
      >
        {strategies.length === 0 ? (
          <p className="text-gray-600 text-sm">No strategies used yet</p>
        ) : (
          <div className="space-y-4">
            {strategies.map((s, i) => {
              const pct = Math.round(s.success_rate * 100)
              const color = pct >= 80 ? 'bg-green-500' : pct >= 60 ? 'bg-yellow-500' : 'bg-red-500'
              const textColor = pct >= 80 ? 'text-green-400' : pct >= 60 ? 'text-yellow-400' : 'text-red-400'
              return (
                <div key={i}>
                  <div className="flex items-center justify-between mb-1.5">
                    <div className="flex items-center gap-2">
                      <div className={`h-2 w-2 rounded-sm ${STRATEGY_COLORS[s.strategy] || 'bg-gray-500'}`} />
                      <span className="text-gray-300 text-xs font-mono">{s.strategy}</span>
                    </div>
                    <div className="flex items-center gap-3">
                      <span className="text-gray-500 text-xs">{s.total} runs</span>
                      <span className={`text-xs font-bold ${textColor}`}>{pct}%</span>
                    </div>
                  </div>
                  <div className="h-2.5 bg-gray-700 rounded-full overflow-hidden">
                    <div
                      className={`h-full ${color} rounded-full transition-all duration-700`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </Section>

      {/* Approval rounds + Resolution outcome */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        <Section
          title="Human-in-the-Loop Rounds"
          subtitle="Messages exchanged before engineer approved fix"
        >
          {chatRounds.length === 0 ? (
            <p className="text-gray-600 text-sm">No HIL sessions yet</p>
          ) : (
            <div className="space-y-3">
              {chatRounds.map((r, i) => (
                <HorizontalBar
                  key={i}
                  label={`${r.rounds} round${r.rounds !== 1 ? 's' : ''}`}
                  value={r.count}
                  max={maxRound}
                  color="bg-purple-500"
                  suffix=" approvals"
                />
              ))}
              <p className="text-gray-600 text-xs pt-1">
                Lower rounds = higher agent clarity
              </p>
            </div>
          )}
        </Section>

        <Section
          title="Resolution Breakdown"
          subtitle="How incidents were ultimately resolved"
        >
          <div className="space-y-3">
            <DonutSegment value={resolved}   total={total} color="bg-green-500"  label="Auto-resolved by DataPulse" />
            <DonutSegment value={autoFixCount} total={total} color="bg-teal-500" label="Resolved without chat" />
            <DonutSegment value={summary?.manual_fix_count || 0} total={total} color="bg-purple-500" label="Manual fix required" />
            <DonutSegment value={rejected}   total={total} color="bg-red-500"   label="Rejected by engineer" />
          </div>

          <div className="mt-4 pt-4 border-t border-gray-700 flex items-center gap-3">
            <div className="flex-1 h-3 bg-gray-700 rounded-full overflow-hidden flex">
              {total > 0 && (
                <>
                  <div className="h-full bg-green-500"  style={{ width: `${Math.round(resolved / total * 100)}%` }} />
                  <div className="h-full bg-purple-500" style={{ width: `${Math.round((summary?.manual_fix_count || 0) / total * 100)}%` }} />
                  <div className="h-full bg-red-500"    style={{ width: `${Math.round(rejected / total * 100)}%` }} />
                </>
              )}
            </div>
            <span className="text-gray-500 text-xs">{total} total</span>
          </div>
        </Section>
      </div>
    </div>
  )
}
