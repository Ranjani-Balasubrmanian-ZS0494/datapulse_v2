import { triggerPipeline } from '../api.js'
import { useState } from 'react'

const STATUS_CONFIG = {
  HEALTHY:           { label: 'Healthy',          cls: 'bg-green-500/15 text-green-400 border-green-500/30',   dot: 'bg-green-500' },
  RUNNING:           { label: 'Running',           cls: 'bg-blue-500/15 text-blue-400 border-blue-500/30',      dot: 'bg-blue-400 animate-pulse' },
  FAILED:            { label: 'Failed',            cls: 'bg-red-500/15 text-red-400 border-red-500/30',         dot: 'bg-red-500' },
  HEALING:           { label: 'Healing',           cls: 'bg-orange-500/15 text-orange-400 border-orange-500/30', dot: 'bg-orange-400 animate-pulse' },
  AWAITING_APPROVAL: { label: 'Awaiting Approval', cls: 'bg-yellow-500/15 text-yellow-400 border-yellow-500/30', dot: 'bg-yellow-400' },
}


const PLATFORM_CONFIG = {
  adf:        { label: 'ADF',        cls: 'bg-blue-900/40 text-blue-300 border-blue-700/40' },
  synapse:    { label: 'Synapse',    cls: 'bg-purple-900/40 text-purple-300 border-purple-700/40' },
  airflow:    { label: 'Airflow',    cls: 'bg-green-900/40 text-green-300 border-green-700/40' },
  databricks: { label: 'Databricks', cls: 'bg-orange-900/40 text-orange-300 border-orange-700/40' },
  generic:    { label: 'Generic',    cls: 'bg-gray-800/40 text-gray-400 border-gray-700/40' },
}

function PlatformBadge({ platform }) {
  const cfg = PLATFORM_CONFIG[platform?.toLowerCase()] ?? { label: platform ?? 'Unknown', cls: 'bg-gray-800/40 text-gray-400 border-gray-700/40' }
  return (
    <span className={"inline-flex items-center text-xs px-1.5 py-0.5 rounded border font-medium " + cfg.cls}>
      {cfg.label}
    </span>
  )
}

function StatusBadge({ status }) {
  const cfg = STATUS_CONFIG[status] ?? { label: status, cls: 'bg-gray-500/15 text-gray-400 border-gray-500/30', dot: 'bg-gray-400' }
  return (
    <span className={`inline-flex items-center gap-1 text-xs font-medium px-2 py-0.5 rounded-full border ${cfg.cls}`}>
      <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${cfg.dot}`} />
      {cfg.label}
    </span>
  )
}

function formatDuration(seconds) {
  if (seconds == null) return null
  if (seconds < 60) return `${Math.round(seconds)}s`
  return `${Math.round(seconds / 60)}m`
}

function formatTime(iso) {
  if (!iso) return null
  const d = new Date(iso)
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

export default function PipelineDashboard({ pipelines, selectedPipelineName, onSelect }) {
  const [triggering, setTriggering] = useState(null)

  if (pipelines.length === 0) {
    return (
      <div className="text-xs text-gray-600 px-1 py-2">
        No pipelines discovered. Check platform credentials in .env.
      </div>
    )
  }

  async function handleTrigger(e, name) {
    e.stopPropagation()
    setTriggering(name)
    try {
      await triggerPipeline(name)
    } catch (err) {
      console.error('Trigger failed:', err)
    } finally {
      setTriggering(null)
    }
  }

  return (
    <div className="space-y-1.5">
      {pipelines.map((p) => {
        const isSelected = p.name === selectedPipelineName
        const run = p.latest_run
        return (
          <div
            key={p.name}
            onClick={() => onSelect(p.name)}
            className={`
              group relative rounded-lg border px-3 py-2.5 cursor-pointer transition-all
              ${isSelected
                ? 'bg-blue-600/10 border-blue-500/40'
                : 'bg-gray-900/60 border-gray-800 hover:border-gray-700 hover:bg-gray-900'}
            `}
          >
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0 flex-1">
                <p className="text-xs font-medium text-gray-200 truncate leading-tight">
                  {p.name}
                </p>
                {p.platform && <PlatformBadge platform={p.platform} />}
                {run && (
                  <p className="text-xs text-gray-600 mt-0.5">
                    {formatTime(run.start_time)}
                    {formatDuration(run.duration) && (
                      <span className="ml-1">· {formatDuration(run.duration)}</span>
                    )}
                  </p>
                )}
              </div>
              <StatusBadge status={p.status} />
            </div>

            {/* Active incident count */}
            {p.active_incident_count > 0 && (
              <div className="mt-1.5 flex items-center gap-1">
                <span className="text-xs text-orange-400">
                  {p.active_incident_count} active incident{p.active_incident_count !== 1 ? 's' : ''}
                </span>
              </div>
            )}

            {/* Trigger button — shows on hover */}
            <button
              onClick={(e) => handleTrigger(e, p.name)}
              disabled={triggering === p.name}
              className="
                absolute right-2 bottom-2 opacity-0 group-hover:opacity-100 transition-opacity
                text-xs text-gray-500 hover:text-gray-300 px-1.5 py-0.5 rounded
                hover:bg-gray-700/50 disabled:opacity-50
              "
            >
              {triggering === p.name ? '...' : 'Run'}
            </button>
          </div>
        )
      })}
    </div>
  )
}
