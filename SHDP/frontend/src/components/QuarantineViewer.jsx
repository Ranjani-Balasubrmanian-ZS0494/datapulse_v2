import { useState, useEffect } from 'react'

const ISSUE_COLORS = {
  embedded_delimiter: 'bg-orange-700 text-orange-100',
  delimiter_conflict: 'bg-orange-700 text-orange-100',
  bit_ambiguous:      'bg-yellow-700 text-yellow-100',
  bit_reject:         'bg-red-700 text-red-100',
  bit_invalid:        'bg-red-800 text-red-100',
}

const STATUS_COLORS = {
  pending:   'bg-gray-600 text-white',
  corrected: 'bg-blue-700 text-white',
  released:  'bg-green-700 text-white',
  rejected:  'bg-red-700 text-white',
}

async function api(path, opts = {}) {
  const res = await fetch(`http://localhost:8000${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!res.ok) {
    const text = await res.text().catch(() => '')
    throw new Error(text || `HTTP ${res.status}`)
  }
  if (res.status === 204) return null
  return res.json()
}

export default function QuarantineViewer() {
  const [rows,        setRows]        = useState([])
  const [filter,      setFilter]      = useState('')
  const [corrections, setCorrections] = useState({})   // id → corrected text
  const [sourceData,  setSourceData]  = useState({})   // id → { raw_row, header, ... }
  const [fetching,    setFetching]    = useState({})   // id → bool
  const [applying,    setApplying]    = useState({})   // id → bool
  const [errors,      setErrors]      = useState({})   // id → error string

  const load = () =>
    api(`/quarantine${filter ? `?status=${filter}` : ''}`)
      .then(setRows)
      .catch(() => {})

  useEffect(() => { load() }, [filter])

  const setError = (id, msg) => setErrors(p => ({ ...p, [id]: msg }))
  const clearError = (id)   => setErrors(p => { const n = {...p}; delete n[id]; return n })

  const correct = async (id) => {
    const val = corrections[id]?.trim()
    if (!val) return
    clearError(id)
    try {
      await api(`/quarantine/${id}`, {
        method: 'PUT',
        body: JSON.stringify({ corrected_value: val, engineer_email: 'engineer' }),
      })
      load()
    } catch (e) { setError(id, e.message) }
  }

  const release = async (id) => {
    clearError(id)
    try {
      await api(`/quarantine/${id}/release`, { method: 'POST' })
      load()
    } catch (e) { setError(id, e.message) }
  }

  const reject = async (id) => {
    clearError(id)
    try {
      await api(`/quarantine/${id}/reject`, { method: 'POST' })
      load()
    } catch (e) { setError(id, e.message) }
  }

  const fetchFromSource = async (id) => {
    clearError(id)
    setFetching(p => ({ ...p, [id]: true }))
    try {
      const data = await api(`/quarantine/${id}/fetch-source`)
      setSourceData(p => ({ ...p, [id]: data }))
      // Pre-fill the correction box with the raw row so engineer can edit in place
      if (data.raw_row && !corrections[id]) {
        setCorrections(p => ({ ...p, [id]: data.raw_row }))
      }
    } catch (e) {
      setError(id, `Read from source failed: ${e.message}`)
    } finally {
      setFetching(p => ({ ...p, [id]: false }))
    }
  }

  const applyToSource = async (id) => {
    clearError(id)
    setApplying(p => ({ ...p, [id]: true }))
    try {
      const result = await api(`/quarantine/${id}/apply-correction`, { method: 'POST' })
      alert(`✅ ${result.message}`)
      load()
    } catch (e) {
      setError(id, `Apply to source failed: ${e.message}`)
    } finally {
      setApplying(p => ({ ...p, [id]: false }))
    }
  }

  return (
    <div className="p-6">
      <h1 className="text-2xl font-bold text-white mb-6">Quarantine</h1>

      <div className="flex gap-4 mb-6">
        {['', 'pending', 'corrected', 'released', 'rejected'].map(s => (
          <button
            key={s}
            onClick={() => setFilter(s)}
            className={`px-3 py-1.5 rounded text-sm font-medium transition ${
              filter === s
                ? 'bg-gray-700 text-white'
                : 'bg-gray-800 text-gray-400 hover:text-white'
            }`}
          >
            {s || 'All'}
          </button>
        ))}
      </div>

      {rows.length === 0 ? (
        <p className="text-gray-400">No quarantined rows.</p>
      ) : (
        <div className="space-y-3">
          {rows.map(row => {
            const src = sourceData[row.id]
            return (
              <div key={row.id} className="bg-gray-800 border border-gray-700 rounded-lg p-4 space-y-2">
                {/* Header row */}
                <div className="flex items-center gap-2 flex-wrap">
                  <span className={`px-2 py-0.5 rounded text-xs font-semibold ${ISSUE_COLORS[row.issue_type] || 'bg-gray-600 text-white'}`}>
                    {row.issue_type}
                  </span>
                  <span className={`px-2 py-0.5 rounded text-xs font-semibold ${STATUS_COLORS[row.status] || 'bg-gray-600 text-white'}`}>
                    {row.status}
                  </span>
                  <span className="text-gray-400 text-xs">{row.pipeline_name}</span>
                  {row.field_name && (
                    <span className="text-gray-500 text-xs">field: <span className="text-gray-300 font-mono">{row.field_name}</span></span>
                  )}
                  <span className="text-gray-500 text-xs ml-auto">row #{row.row_index}</span>
                </div>

                <p className="text-gray-400 text-xs">{row.suggested_fix}</p>

                {/* ADF metadata */}
                <div className="bg-gray-900 rounded p-2 font-mono text-xs text-gray-300 break-all">
                  {row.raw_value}
                </div>

                {/* Source blob data (shown after Read from Source) */}
                {src && (
                  <div className="bg-gray-900 border border-gray-600 rounded p-3 space-y-1 text-xs">
                    <p className="text-gray-500">
                      Blob: <span className="text-gray-300 font-mono">{src.container}/{src.file}</span>
                      <span className="ml-2 text-gray-500">({src.total_lines} lines)</span>
                    </p>
                    {src.header && (
                      <p className="text-gray-500">Header: <span className="text-gray-400 font-mono">{src.header}</span></p>
                    )}
                    {src.prev_row && (
                      <p className="text-gray-600 font-mono">↑ {src.prev_row}</p>
                    )}
                    <p className="text-yellow-300 font-mono font-semibold">
                      ▶ [{src.row_number}] {src.raw_row}
                    </p>
                    {src.next_row && (
                      <p className="text-gray-600 font-mono">↓ {src.next_row}</p>
                    )}
                  </div>
                )}

                {row.corrected_value && (
                  <p className="text-green-400 text-xs">Corrected to: <span className="font-mono">{row.corrected_value}</span></p>
                )}

                {errors[row.id] && (
                  <p className="text-red-400 text-xs">{errors[row.id]}</p>
                )}

                {/* Actions for pending rows */}
                {row.status === 'pending' && (
                  <div className="space-y-2">
                    <div className="flex gap-2">
                      <button
                        onClick={() => fetchFromSource(row.id)}
                        disabled={fetching[row.id]}
                        className="px-3 py-1.5 bg-indigo-700 hover:bg-indigo-600 disabled:opacity-50 text-white text-xs rounded"
                      >
                        {fetching[row.id] ? 'Reading…' : '📂 Read from Source'}
                      </button>
                    </div>
                    <div className="flex gap-2 items-center">
                      <input
                        type="text"
                        value={corrections[row.id] || ''}
                        onChange={e => setCorrections(p => ({ ...p, [row.id]: e.target.value }))}
                        placeholder="Enter corrected CSV row…"
                        className="flex-1 bg-gray-700 border border-gray-600 text-gray-200 text-xs rounded px-2 py-1.5 focus:outline-none font-mono"
                      />
                      <button
                        onClick={() => correct(row.id)}
                        className="px-3 py-1.5 bg-blue-700 hover:bg-blue-600 text-white text-xs rounded"
                      >
                        Save Correction
                      </button>
                      <button
                        onClick={() => reject(row.id)}
                        className="px-3 py-1.5 bg-red-700 hover:bg-red-600 text-white text-xs rounded"
                      >
                        Reject
                      </button>
                    </div>
                  </div>
                )}

                {/* Actions for corrected rows */}
                {row.status === 'corrected' && (
                  <div className="flex gap-2">
                    <button
                      onClick={() => applyToSource(row.id)}
                      disabled={applying[row.id]}
                      className="px-3 py-1.5 bg-green-700 hover:bg-green-600 disabled:opacity-50 text-white text-xs rounded"
                    >
                      {applying[row.id] ? 'Applying…' : '☁️ Apply to Source & Release'}
                    </button>
                    <button
                      onClick={() => release(row.id)}
                      className="px-3 py-1.5 bg-gray-600 hover:bg-gray-500 text-white text-xs rounded"
                    >
                      Release (no source fix)
                    </button>
                  </div>
                )}

                {row.incident_id && (
                  <a
                    href={`/incidents/${row.incident_id}`}
                    className="text-blue-400 hover:underline text-xs"
                  >
                    → View incident
                  </a>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
