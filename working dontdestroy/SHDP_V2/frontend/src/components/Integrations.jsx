import { useState, useEffect, useCallback } from 'react'
import { getIntegrations } from '../api.js'

const API_BASE = import.meta.env.VITE_API_URL || 'http://localhost:8000'

const PLATFORM_ICONS = {
  adf:        '🔷',
  synapse:    '🔵',
  airflow:    '🌀',
  databricks: '🔶',
  generic:    '🔌',
}

const PLATFORM_COLORS = {
  adf:        'border-blue-700/40 bg-blue-900/20',
  synapse:    'border-cyan-700/40 bg-cyan-900/20',
  airflow:    'border-green-700/40 bg-green-900/20',
  databricks: 'border-orange-700/40 bg-orange-900/20',
  generic:    'border-gray-700/40 bg-gray-900/20',
}

// ---------------------------------------------------------------------------
// ADF Factory registration form + factory list
// ---------------------------------------------------------------------------

function AdfFactoriesPanel() {
  const [factories, setFactories] = useState([])
  const [loading, setLoading] = useState(true)
  const [form, setForm] = useState({ subscription_id: '', resource_group: '', factory_name: '' })
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState(null)
  const [success, setSuccess] = useState(null)

  const fetchFactories = useCallback(() => {
    fetch(`${API_BASE}/integrations/adf`)
      .then((r) => r.json())
      .then((data) => setFactories(data.factories || []))
      .catch(() => {})
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => { fetchFactories() }, [fetchFactories])

  function handleChange(e) {
    setForm((prev) => ({ ...prev, [e.target.name]: e.target.value }))
  }

  async function handleSubmit(e) {
    e.preventDefault()
    setError(null)
    setSuccess(null)
    if (!form.subscription_id || !form.resource_group || !form.factory_name) {
      setError('All fields are required.')
      return
    }
    setSubmitting(true)
    try {
      const res = await fetch(`${API_BASE}/integrations/adf`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(form),
      })
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.detail || `HTTP ${res.status}`)
      }
      setForm({ subscription_id: '', resource_group: '', factory_name: '' })
      setSuccess(`Factory '${form.factory_name}' registered.`)
      fetchFactories()
    } catch (err) {
      setError(err.message)
    } finally {
      setSubmitting(false)
    }
  }

  async function handleDelete(factory) {
    if (!window.confirm(`Remove factory '${factory.factory_name}'?`)) return
    try {
      await fetch(`${API_BASE}/integrations/adf/${factory.id}`, { method: 'DELETE' })
      fetchFactories()
    } catch (_) {}
  }

  return (
    <div className="rounded-xl border border-blue-700/30 bg-blue-900/10 p-5 flex flex-col gap-4">
      <div className="flex items-center gap-3">
        <span className="text-2xl leading-none">🔷</span>
        <div>
          <h3 className="text-sm font-semibold text-gray-100">Azure Data Factory</h3>
          <p className="text-xs text-gray-500 font-mono">adf</p>
        </div>
        <span className={`ml-auto inline-flex items-center gap-1 text-xs font-medium px-2 py-0.5 rounded-full ${
          factories.length > 0
            ? 'bg-green-900/40 text-green-400 border border-green-700/40'
            : 'bg-yellow-900/40 text-yellow-400 border border-yellow-700/40'
        }`}>
          <span className={`w-1.5 h-1.5 rounded-full ${factories.length > 0 ? 'bg-green-400' : 'bg-yellow-400'}`} />
          {factories.length > 0 ? `${factories.length} factory registered` : 'No factories'}
        </span>
      </div>

      <p className="text-xs text-gray-400 leading-relaxed">
        Register your ADF factories to receive webhook events. Once registered, the factory name
        in incoming <code className="text-gray-300">POST /events/adf</code> payloads will be validated
        against this list before creating an incident.
      </p>

      {/* Registered factories list */}
      {!loading && factories.length > 0 && (
        <div className="flex flex-col gap-1.5">
          {factories.map((f) => (
            <div key={f.id} className="flex items-center justify-between gap-2 rounded-lg bg-gray-900/60 px-3 py-2 border border-gray-800/60">
              <div className="min-w-0">
                <p className="text-xs font-medium text-gray-200 truncate">{f.factory_name}</p>
                <p className="text-xs text-gray-600 font-mono truncate">{f.resource_group} · {f.subscription_id.slice(0, 8)}…</p>
              </div>
              <button
                onClick={() => handleDelete(f)}
                className="shrink-0 text-xs text-red-500/70 hover:text-red-400 transition-colors"
              >
                Remove
              </button>
            </div>
          ))}
        </div>
      )}

      {/* Registration form */}
      <form onSubmit={handleSubmit} className="flex flex-col gap-2">
        <p className="text-xs font-semibold text-gray-400 uppercase tracking-wider">Register a factory</p>
        <input
          name="subscription_id"
          value={form.subscription_id}
          onChange={handleChange}
          placeholder="Subscription ID"
          className="rounded-lg bg-gray-900 border border-gray-700/60 px-3 py-2 text-xs text-gray-200 placeholder-gray-600 focus:outline-none focus:border-blue-500/60"
        />
        <input
          name="resource_group"
          value={form.resource_group}
          onChange={handleChange}
          placeholder="Resource Group"
          className="rounded-lg bg-gray-900 border border-gray-700/60 px-3 py-2 text-xs text-gray-200 placeholder-gray-600 focus:outline-none focus:border-blue-500/60"
        />
        <input
          name="factory_name"
          value={form.factory_name}
          onChange={handleChange}
          placeholder="Factory Name"
          className="rounded-lg bg-gray-900 border border-gray-700/60 px-3 py-2 text-xs text-gray-200 placeholder-gray-600 focus:outline-none focus:border-blue-500/60"
        />
        {error && <p className="text-xs text-red-400">{error}</p>}
        {success && <p className="text-xs text-green-400">{success}</p>}
        <button
          type="submit"
          disabled={submitting}
          className="rounded-lg bg-blue-600 hover:bg-blue-500 disabled:opacity-50 px-4 py-2 text-xs font-semibold text-white transition-colors"
        >
          {submitting ? 'Registering…' : 'Register Factory'}
        </button>
      </form>
    </div>
  )
}

// ---------------------------------------------------------------------------
// Generic platform card (for non-ADF platforms)
// ---------------------------------------------------------------------------

function ConfigBadge({ configured }) {
  return configured ? (
    <span className="inline-flex items-center gap-1 text-xs font-medium px-2 py-0.5 rounded-full
                     bg-green-900/40 text-green-400 border border-green-700/40">
      <span className="w-1.5 h-1.5 rounded-full bg-green-400" />
      Connected
    </span>
  ) : (
    <span className="inline-flex items-center gap-1 text-xs font-medium px-2 py-0.5 rounded-full
                     bg-yellow-900/40 text-yellow-400 border border-yellow-700/40">
      <span className="w-1.5 h-1.5 rounded-full bg-yellow-400" />
      Not configured
    </span>
  )
}

function PlatformCard({ platform }) {
  const icon = PLATFORM_ICONS[platform.platform] ?? '🔌'
  const colorCls = PLATFORM_COLORS[platform.platform] ?? 'border-gray-700/40 bg-gray-900/20'

  return (
    <div className={`rounded-xl border p-5 flex flex-col gap-3 ${colorCls}`}>
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-3">
          <span className="text-2xl leading-none">{icon}</span>
          <div>
            <h3 className="text-sm font-semibold text-gray-100">
              {platform.display_name}
            </h3>
            <p className="text-xs text-gray-500 font-mono mt-0.5">{platform.platform}</p>
          </div>
        </div>
        <ConfigBadge configured={platform.configured} />
      </div>

      <p className="text-xs text-gray-400 leading-relaxed">{platform.description}</p>

      {!platform.configured && (
        <p className="text-xs text-yellow-500/80">
          Add credentials to <code className="text-yellow-400">.env</code> to enable polling and webhook ingestion.
        </p>
      )}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Main Integrations page
// ---------------------------------------------------------------------------

export default function Integrations() {
  const [platforms, setPlatforms] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  useEffect(() => {
    getIntegrations()
      .then(setPlatforms)
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false))
  }, [])

  // ADF is handled separately with its own registration UI
  const nonAdfPlatforms = platforms.filter((p) => p.platform !== 'adf')

  return (
    <div className="p-6 max-w-4xl mx-auto">
      {/* Header */}
      <div className="mb-6">
        <h2 className="text-lg font-semibold text-white">Integrations</h2>
        <p className="text-sm text-gray-500 mt-1">
          Platform adapters registered with the self-healing system.
        </p>
      </div>

      {/* ADF registration panel — always shown */}
      <div className="mb-6">
        <AdfFactoriesPanel />
      </div>

      {/* How to add other platforms */}
      <div className="mb-6 rounded-xl border border-gray-800 bg-gray-900/40 p-4">
        <h4 className="text-xs font-semibold text-gray-400 uppercase tracking-wider mb-2">
          Adding a new platform
        </h4>
        <ol className="text-xs text-gray-500 space-y-1 list-decimal list-inside">
          <li>Create <code className="text-gray-300">backend/&#123;platform&#125;_client.py</code> implementing <code className="text-gray-300">PipelineClient</code> ABC</li>
          <li>Add credentials to <code className="text-gray-300">.env</code> and <code className="text-gray-300">config.py</code></li>
          <li>Register in <code className="text-gray-300">pipeline_client.py</code> factory — everything else is automatic</li>
        </ol>
      </div>

      {/* Non-ADF platform cards */}
      {loading ? (
        <div className="text-sm text-gray-600 py-8 text-center">Loading integrations...</div>
      ) : error ? (
        <div className="text-sm text-red-400 bg-red-950/40 border border-red-800/40 rounded-xl p-4">
          Could not load integrations: {error}
        </div>
      ) : nonAdfPlatforms.length > 0 ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-4">
          {nonAdfPlatforms.map((p) => (
            <PlatformCard key={p.platform} platform={p} />
          ))}
        </div>
      ) : null}
    </div>
  )
}
