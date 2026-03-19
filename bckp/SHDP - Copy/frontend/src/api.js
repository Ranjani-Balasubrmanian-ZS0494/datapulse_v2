/**
 * api.js
 * ------
 * All communication with the FastAPI backend goes through these functions.
 * Base URL is hard-coded for local development; swap to an env var for prod.
 */

const BASE_URL = 'http://localhost:8001'

async function _fetch(path, options = {}) {
  const res = await fetch(`${BASE_URL}${path}`, options)
  if (!res.ok) {
    let detail = `HTTP ${res.status}`
    try {
      const body = await res.json()
      detail = body.detail || detail
    } catch (_) {}
    throw new Error(detail)
  }
  return res.json()
}

export function getPipelineStatus() {
  return _fetch('/pipeline/status')
}

export function getIncidents() {
  return _fetch('/incidents')
}

export function getIncident(id) {
  return _fetch(`/incidents/${encodeURIComponent(id)}`)
}

export function submitHILDecision(incident_id, decision, engineer_email) {
  return _fetch('/hil/decision', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ incident_id, decision, engineer_email }),
  })
}

export function triggerPipeline() {
  return _fetch('/pipeline/trigger', { method: 'POST' })
}
