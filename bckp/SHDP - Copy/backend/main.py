"""
main.py
-------
FastAPI application entry point.

Start with:
    uvicorn main:app --reload --port 8000

APScheduler runs run_pipeline() every 10 minutes automatically.
All healing and HIL endpoints are defined here.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import pipeline as pipe
from cosmos_client import get_incident, list_incidents, update_incident
from pipeline import apply_fix, run_pipeline

# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------
_scheduler = BackgroundScheduler()


@asynccontextmanager
async def lifespan(app: FastAPI):
    _scheduler.add_job(run_pipeline, "interval", minutes=10, id="sales_etl")
    _scheduler.start()
    yield
    _scheduler.shutdown(wait=False)


# ---------------------------------------------------------------------------
# App & CORS
# ---------------------------------------------------------------------------
app = FastAPI(
    title="Self-Healing Pipeline API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------

class HILDecisionRequest(BaseModel):
    incident_id: str
    decision: str          # "approve" | "reject"
    engineer_email: str


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/pipeline/status")
def get_pipeline_status():
    """Overall pipeline health, last/next run info, and active incident count."""
    incidents = list_incidents()
    active = [
        i for i in incidents if i.get("status") not in ("RESOLVED", "REJECTED", "FAILED")
    ]

    # Derive overall health from active incident statuses
    active_statuses = {i.get("status") for i in active}
    if not active:
        health = "HEALTHY"
    elif "AWAITING_HIL" in active_statuses:
        health = "AWAITING_APPROVAL"
    elif active_statuses & {"DETECTING", "RCA", "PLAYBOOK", "APPLYING"}:
        health = "HEALING"
    else:
        health = "BROKEN"

    # Next run from scheduler
    next_run: str | None = None
    job = _scheduler.get_job("sales_etl")
    if job and job.next_run_time:
        next_run = job.next_run_time.isoformat()

    system_health_pct = max(0, 100 - len(active) * 20)

    return {
        "pipeline_name": "Sales ETL Pipeline",
        "status": health,
        "last_run": pipe._last_run_time,
        "last_run_result": pipe._last_run_result,
        "next_run": next_run,
        "system_health_pct": system_health_pct,
        "active_incidents": len(active),
        "total_incidents": len(incidents),
    }


@app.get("/incidents")
def get_incidents():
    """Return all incidents, newest first."""
    return list_incidents()


@app.get("/incidents/{incident_id}")
def get_incident_detail(incident_id: str):
    """Return a single incident document."""
    try:
        return get_incident(incident_id)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/hil/decision")
def hil_decision(body: HILDecisionRequest):
    """
    Process a human-in-the-loop decision.

    - decision == "approve"  →  apply_fix() is called, incident → RESOLVED
    - decision == "reject"   →  incident → REJECTED, no fix applied
    """
    try:
        incident = get_incident(body.incident_id)
    except Exception:
        raise HTTPException(
            status_code=404, detail=f"Incident {body.incident_id} not found"
        )

    if incident.get("status") != "AWAITING_HIL":
        raise HTTPException(
            status_code=400,
            detail=(
                f"Incident is not awaiting HIL approval. "
                f"Current status: {incident.get('status')}"
            ),
        )

    now = datetime.now(timezone.utc).isoformat()
    hil_record = {
        "decision": body.decision,
        "decided_by": body.engineer_email,
        "decided_at": now,
    }

    if body.decision == "approve":
        # Record HIL decision first, then apply the fix
        update_incident(body.incident_id, {"hil": hil_record})
        fix_result = apply_fix(body.incident_id)
        updated_incident = get_incident(body.incident_id)
        return {"incident": updated_incident, "fix_result": fix_result}

    if body.decision == "reject":
        updated = update_incident(
            body.incident_id,
            {"status": "REJECTED", "hil": hil_record},
        )
        return {"incident": updated, "fix_result": None}

    raise HTTPException(
        status_code=400, detail="decision must be 'approve' or 'reject'"
    )


@app.post("/pipeline/trigger")
def trigger_pipeline():
    """Manually trigger the ETL pipeline — useful for demos and testing."""
    return run_pipeline()
