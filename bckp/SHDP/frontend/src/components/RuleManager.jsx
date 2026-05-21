import { useState, useEffect } from 'react'

async function api(path, opts = {}) {
  const res = await fetch(`http://localhost:8000${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  if (res.status === 204) return null
  return res.json()
}

function HealthBar({ rate }) {
  if (rate === null || rate === undefined) return <span className="text-gray-500 text-xs">No data</span>
  const pct = Math.round(rate * 100)
  return (
    <div className="flex items-center gap-2">
      <div className="w-20 h-2 bg-gray-700 rounded-full overflow-hidden">
        <div
          className={`h-full rounded-full ${pct >= 70 ? 'bg-green-500' : 'bg-red-500'}`}
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className={`text-xs font-semibold ${pct >= 70 ? 'text-green-400' : 'text-red-400'}`}>{pct}%</span>
    </div>
  )
}

export default function RuleManager() {
  const [rules,     setRules]     = useState([])
  const [showForm,  setShowForm]  = useState(false)
  const [form,      setForm]      = useState({
    pipeline_name: '*', error_category: '', fix_strategy: '',
    confidence_threshold: 0.7, auto_approve: false, created_by: '',
  })

  const load = () => api('/rules').then(setRules).catch(() => {})
  useEffect(() => { load() }, [])

  const toggleActive = async (rule) => {
    await api(`/rules/${rule.id}`, {
      method: 'PUT',
      body: JSON.stringify({ is_active: !rule.is_active }),
    })
    load()
  }

  const toggleAutoApprove = async (rule) => {
    await api(`/rules/${rule.id}`, {
      method: 'PUT',
      body: JSON.stringify({ auto_approve: !rule.auto_approve }),
    })
    load()
  }

  const createRule = async () => {
    await api('/rules', { method: 'POST', body: JSON.stringify(form) })
    setShowForm(false)
    setForm({ pipeline_name: '*', error_category: '', fix_strategy: '', confidence_threshold: 0.7, auto_approve: false, created_by: '' })
    load()
  }

  return (
    <div className="p-6">
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-2xl font-bold text-white">Fix Rules</h1>
        <button
          onClick={() => setShowForm(s => !s)}
          className="px-4 py-2 bg-blue-700 hover:bg-blue-600 text-white text-sm font-semibold rounded"
        >
          + New Rule
        </button>
      </div>

      {showForm && (
        <div className="bg-gray-800 border border-gray-700 rounded-lg p-4 mb-6 space-y-3">
          <h2 className="text-white font-semibold">New Fix Rule</h2>
          {[
            ['pipeline_name', 'Pipeline name (* = all)'],
            ['error_category', 'Error category (e.g. schema_mismatch)'],
            ['fix_strategy', 'Fix strategy (snake_case)'],
            ['created_by', 'Your email'],
          ].map(([field, label]) => (
            <div key={field}>
              <label className="text-gray-400 text-xs block mb-1">{label}</label>
              <input
                value={form[field]}
                onChange={e => setForm(p => ({ ...p, [field]: e.target.value }))}
                className="w-full bg-gray-700 border border-gray-600 text-gray-200 text-sm rounded px-3 py-2 focus:outline-none"
              />
            </div>
          ))}
          <div className="flex items-center gap-4">
            <label className="flex items-center gap-2 text-sm text-gray-300 cursor-pointer">
              <input
                type="checkbox"
                checked={form.auto_approve}
                onChange={e => setForm(p => ({ ...p, auto_approve: e.target.checked }))}
                className="rounded"
              />
              Auto-approve (skip HIL)
            </label>
          </div>
          <div className="flex gap-2">
            <button
              onClick={createRule}
              className="px-4 py-2 bg-green-700 hover:bg-green-600 text-white text-sm font-semibold rounded"
            >
              Save Rule
            </button>
            <button
              onClick={() => setShowForm(false)}
              className="px-4 py-2 bg-gray-700 hover:bg-gray-600 text-gray-300 text-sm rounded"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {rules.length === 0 ? (
        <p className="text-gray-400">No fix rules yet. Create one to auto-fix recurring patterns.</p>
      ) : (
        <div className="space-y-3">
          {rules.map(rule => (
            <div
              key={rule.id}
              className={`bg-gray-800 border rounded-lg p-4 space-y-2 ${rule.is_active ? 'border-gray-700' : 'border-gray-800 opacity-60'}`}
            >
              <div className="flex items-center gap-2 flex-wrap">
                <span className="font-mono text-blue-300 text-sm">{rule.fix_strategy}</span>
                <span className="text-gray-500 text-xs">·</span>
                <span className="text-gray-300 text-xs">{rule.pipeline_name}</span>
                <span className="text-gray-500 text-xs">·</span>
                <span className="text-gray-400 text-xs">{rule.error_category}</span>
                {rule.auto_approve && (
                  <span className="ml-1 px-2 py-0.5 bg-green-800 text-green-200 rounded text-xs font-semibold">AUTO</span>
                )}
                {!rule.is_active && (
                  <span className="ml-1 px-2 py-0.5 bg-gray-700 text-gray-400 rounded text-xs">Disabled</span>
                )}
                <span className="ml-auto text-gray-500 text-xs">by {rule.created_by}</span>
              </div>

              <div className="flex items-center gap-4 text-xs text-gray-400">
                <span>Applied: <span className="text-white">{rule.times_applied}</span></span>
                <span>Success: <span className="text-white">{rule.times_succeeded}</span></span>
                <HealthBar rate={rule.success_rate} />
              </div>

              <div className="flex gap-2">
                <button
                  onClick={() => toggleAutoApprove(rule)}
                  className={`px-3 py-1 text-xs rounded font-medium ${
                    rule.auto_approve
                      ? 'bg-green-800 text-green-200 hover:bg-green-700'
                      : 'bg-gray-700 text-gray-400 hover:text-white'
                  }`}
                >
                  {rule.auto_approve ? 'Auto: ON' : 'Auto: OFF'}
                </button>
                <button
                  onClick={() => toggleActive(rule)}
                  className="px-3 py-1 text-xs rounded bg-gray-700 text-gray-400 hover:text-white"
                >
                  {rule.is_active ? 'Disable' : 'Enable'}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
