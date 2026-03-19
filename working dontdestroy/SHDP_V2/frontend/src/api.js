/**
 * api.js
 * ------
 * All HTTP calls to the FastAPI backend.
 */

const BASE_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000'

async function request(path, options = {}) {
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

// ---------------------------------------------------------------------------
// Pipelines
// ---------------------------------------------------------------------------

export async function getPipelines() {
  const data = await request('/pipelines')
  return data.pipelines ?? []
}

export async function triggerPipeline(pipelineName) {
  return request(`/pipeline/trigger/${encodeURIComponent(pipelineName)}`, {
    method: 'POST',
  })
}

// ---------------------------------------------------------------------------
// Incidents
// ---------------------------------------------------------------------------

export async function getIncidents(pipelineName = null, status = null) {
  const params = new URLSearchParams()
  if (pipelineName) params.set('pipeline_name', pipelineName)
  if (status) params.set('status', status)
  const qs = params.toString() ? `?${params}` : ''
  const data = await request(`/incidents${qs}`)
  return data.incidents ?? []
}

export async function getIncident(id) {
  return request(`/incidents/${id}`)
}

// ---------------------------------------------------------------------------
// HIL decisions
// ---------------------------------------------------------------------------

export async function submitHILDecision(incidentId, decision, engineerEmail) {
  return request('/hil/decision', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      incident_id: incidentId,
      decision,
      engineer_email: engineerEmail,
    }),
  })
}

// ---------------------------------------------------------------------------
// Webhook ingestion (for testing)
// ---------------------------------------------------------------------------

export async function ingestAlert(payload) {
  return request('/ingest/alert', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

// ---------------------------------------------------------------------------
// Integrations — platform adapter registry
// ---------------------------------------------------------------------------

export async function getIntegrations() {
  const data = await request('/integrations')
  return data.platforms ?? []
}
