"""

main.py

-------

FastAPI application entry point for the ADF Self-Healing Pipeline Monitor.

Start with:

    uvicorn main:app --reload --port 8000

On startup:

  - AdfClient is initialised (requires valid .env credentials)

  - All ADF pipelines are auto-discovered

  - APScheduler polls for failures every POLL_INTERVAL_MINUTES

"""

from __future__ import annotations

from contextlib import asynccontextmanager

from datetime import datetime, timezone

from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler

from fastapi import BackgroundTasks, FastAPI, HTTPException, WebSocket, WebSocketDisconnect

from fastapi.middleware.cors import CORSMiddleware

from pydantic import BaseModel

from config import settings

from adf_monitor import PollingEngine, WebhookHandler

from pipeline_client import get_pipeline_clients

from agents import manager_agent

from fix_executor import execute_fix

import incident_store

from ws_manager import ws_manager, set_event_loop

from event_normalizer import normalize

import adapter_registry

import factory_store

from services.incident_service import trigger_incident

# ---------------------------------------------------------------------------

# Globals initialised at startup

# ---------------------------------------------------------------------------

_clients: list = []

_polling_engine: PollingEngine | None = None

_webhook_handler: WebhookHandler = WebhookHandler()

_scheduler = BackgroundScheduler()

_pipeline_registry: list[dict[str, Any]] = []

def _init_platforms() -> None:

    """Initialise all configured pipeline platform clients and discover pipelines."""

    global _clients, _polling_engine, _pipeline_registry

    try:

        _clients = get_pipeline_clients()

    except Exception as exc:

        print(f"[Startup] WARNING: Could not load platform clients: {exc}")

        _clients = []

    if not _clients:

        print("[Startup] Running in degraded mode -- no platform clients configured.")

        return

    _polling_engine = PollingEngine(_clients)

    for client in _clients:

        try:

            pipelines = client.list_pipelines()

            for p in pipelines:

                p["platform"] = client.platform

            _pipeline_registry.extend(pipelines)

            names = [p["name"] for p in pipelines]

            _polling_engine.set_pipelines(client.platform, names)

            print(f"[Startup] [{client.platform.upper()}] Discovered {len(names)} pipeline(s): {names}")

        except Exception as exc:

            print(f"[Startup] WARNING: Could not discover pipelines on {client.platform}: {exc}")

def _run_poll() -> None:

    if _polling_engine:

        _polling_engine.poll()

@asynccontextmanager

async def lifespan(app: FastAPI):

    import asyncio
    set_event_loop(asyncio.get_event_loop())

    _init_platforms()

    _scheduler.add_job(

        _run_poll,

        "interval",

        minutes=settings.POLL_INTERVAL_MINUTES,

        id="pipeline_poll",

    )

    _scheduler.start()

    yield

    _scheduler.shutdown(wait=False)

# ---------------------------------------------------------------------------

# App

# ---------------------------------------------------------------------------

app = FastAPI(

    title="Self-Healing Pipeline Monitor",

    version="2.0.0",

    description="Monitors ADF, Synapse, and other pipeline platforms. LLM-driven self-healing with mandatory HIL approval.",

    lifespan=lifespan,

)

app.add_middleware(

    CORSMiddleware,

    allow_origins=["http://localhost:5173", "http://localhost:5174", "http://localhost:3000"],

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


class RegisterFactoryRequest(BaseModel):

    subscription_id: str

    resource_group: str

    factory_name: str

# ---------------------------------------------------------------------------

# Routes

# ---------------------------------------------------------------------------

@app.get("/health")

def health():

    """Health check --confirms the API is up and reports ADF connection state."""

    return {

        "status": "ok",

        "platforms_connected": [c.platform for c in _clients],

        "pipelines_discovered": len(_pipeline_registry),

        "fix_mode": settings.FIX_MODE,

        "timestamp": datetime.now(timezone.utc).isoformat(),

    }

@app.post("/ingest/alert")

def ingest_alert(payload: dict, background_tasks: BackgroundTasks):

    """

    Accept a raw ADF Monitor alert or Azure Event Grid webhook.

    Normalises the payload and starts the agent healing loop in the background.

    """

    try:

        event = _webhook_handler.parse(payload)

    except Exception as exc:

        raise HTTPException(status_code=400, detail=f"Could not parse alert payload: {exc}")

    background_tasks.add_task(manager_agent, event)

    return {

        "status": "accepted",

        "platform": event.platform,

        "pipeline_name": event.pipeline_name,

        "run_id": event.run_id,

        "timestamp": datetime.now(timezone.utc).isoformat(),

    }

@app.get("/pipelines")

def get_pipelines():

    """

    Return all auto-discovered ADF pipelines with their current health status

    and latest run metadata.

    """

    if not _clients:

        return {

            "pipelines": [],

            "message": "No platform clients connected --check .env credentials.",

            "timestamp": datetime.now(timezone.utc).isoformat(),

        }

    result: list[dict[str, Any]] = []

    client_by_platform: dict[str, Any] = {c.platform: c for c in _clients}

    for pipeline in _pipeline_registry:

        name: str = pipeline["name"]

        platform: str = pipeline.get("platform", "unknown")

        client = client_by_platform.get(platform)

        latest_run: dict | None = None

        if client:

            try:

                runs = client.get_recent_runs(name, hours=2)

                latest_run = runs[0] if runs else None

            except Exception as exc:

                print(f"[API] Could not fetch runs for '{name}' on {platform}: {exc}")

        # Determine composite health status

        active_incidents = [

            i

            for i in incident_store.list_incidents(pipeline_name=name)

            if i.get("status") not in ("RESOLVED", "REJECTED", "FIX_FAILED")

        ]

        active_statuses = {i["status"] for i in active_incidents}

        if active_incidents:

            if active_statuses & {"AWAITING_HIL", "AWAITING_MANUAL_FIX"}:

                health = "AWAITING_APPROVAL"

            elif active_statuses & {

                "DETECTING", "RCA_IN_PROGRESS", "PLAYBOOK_IN_PROGRESS", "FIXING"

            }:

                health = "HEALING"

            else:

                health = "FAILED"

        elif latest_run and latest_run.get("status") == "InProgress":

            health = "RUNNING"

        elif latest_run and latest_run.get("status") == "Failed":

            health = "FAILED"

        else:

            health = "HEALTHY"

        result.append(

            {

                "name": name,

                "platform": platform,

                "id": pipeline.get("id"),

                "status": health,

                "latest_run": latest_run,

                "active_incident_count": len(active_incidents),

            }

        )

    return {

        "pipelines": result,

        "timestamp": datetime.now(timezone.utc).isoformat(),

    }

@app.get("/incidents")

def get_incidents(pipeline_name: str | None = None, status: str | None = None):

    """List all incidents. Optionally filter by ?pipeline_name= and/or ?status="""

    try:

        incidents = incident_store.list_incidents(

            pipeline_name=pipeline_name, status=status

        )

    except Exception as exc:

        raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}")

    return {

        "incidents": incidents,

        "count": len(incidents),

        "timestamp": datetime.now(timezone.utc).isoformat(),

    }

@app.get("/incidents/{incident_id}")

def get_incident(incident_id: str):

    """Return full details for a single incident."""

    try:

        inc = incident_store.get_incident(incident_id)

    except KeyError:

        raise HTTPException(

            status_code=404, detail=f"Incident '{incident_id}' not found"

        )

    return {**inc, "timestamp": datetime.now(timezone.utc).isoformat()}

@app.post("/hil/decision")

def hil_decision(body: HILDecisionRequest, background_tasks: BackgroundTasks):

    """

    Process a human-in-the-loop approve/reject decision.

    approve -> execute_fix() runs in background, incident transitions FIXING -> RESOLVED

    reject  -> incident immediately set to REJECTED

    """

    if body.decision not in ("approve", "reject"):

        raise HTTPException(

            status_code=400, detail="decision must be 'approve' or 'reject'"

        )

    try:

        incident = incident_store.get_incident(body.incident_id)

    except KeyError:

        raise HTTPException(

            status_code=404, detail=f"Incident '{body.incident_id}' not found"

        )

    if incident.get("status") not in ("AWAITING_HIL", "AWAITING_MANUAL_FIX"):

        raise HTTPException(

            status_code=400,

            detail=(

                f"Incident is not awaiting a decision. "

                f"Current status: {incident.get('status')}"

            ),

        )

    now = datetime.now(timezone.utc).isoformat()

    if body.decision == "reject":

        updated = incident_store.update_incident(

            body.incident_id,

            status="REJECTED",

            decision="reject",

            engineer_email=body.engineer_email,

            decided_at=now,

        )

        return {"incident": updated, "timestamp": now}

    # Approve: record decision then kick off fix in background

    incident_store.update_incident(

        body.incident_id,

        decision="approve",

        engineer_email=body.engineer_email,

        decided_at=now,

    )

    refreshed = incident_store.get_incident(body.incident_id)

    background_tasks.add_task(execute_fix, refreshed)

    return {

        "incident": refreshed,

        "message": "Fix approved and queued for execution.",

        "timestamp": now,

    }

@app.post("/pipeline/trigger/{pipeline_name}")

def trigger_pipeline(pipeline_name: str, platform: str | None = None):

    """Manually trigger a pipeline run. Use ?platform=adf or ?platform=synapse."""

    if not _clients:

        raise HTTPException(

            status_code=503,

            detail="No platform clients initialised -- check .env credentials.",

        )

    client = None

    if platform:

        client = next((c for c in _clients if c.platform == platform), None)

    else:

        for p in _pipeline_registry:

            if p["name"] == pipeline_name:

                plat = p.get("platform")

                client = next((c for c in _clients if c.platform == plat), None)

                break

        if client is None:

            client = _clients[0]

    try:

        run_id = client.trigger_pipeline(pipeline_name)

    except Exception as exc:

        raise HTTPException(

            status_code=500,

            detail=f"Failed to trigger pipeline on {client.platform}: {exc}",

        )

    return {

        "pipeline_name": pipeline_name,

        "platform": client.platform,

        "run_id": run_id,

        "timestamp": datetime.now(timezone.utc).isoformat(),

    }


# ---------------------------------------------------------------------------

# WebSocket — real-time agent log streaming per incident

# ---------------------------------------------------------------------------

@app.websocket("/ws/incidents/{incident_id}")

async def ws_incident(incident_id: str, websocket: WebSocket):

    """Real-time agent log stream for a specific incident."""

    await ws_manager.connect(incident_id, websocket)

    try:

        while True:

            # Drain any keep-alive pings the client sends; we don't act on them

            await websocket.receive_text()

    except WebSocketDisconnect:

        ws_manager.disconnect(incident_id, websocket)


# ---------------------------------------------------------------------------

# Webhook ingestion — per-platform normalised ingest endpoint

# ---------------------------------------------------------------------------

@app.post("/ingest/webhook/{platform}")

def ingest_webhook(platform: str, payload: dict, background_tasks: BackgroundTasks):

    """
    Accept a raw webhook payload from any supported platform and start the
    agent healing loop.  The platform path parameter selects the normaliser.
    Supported: adf, synapse, airflow, databricks, generic
    """

    try:

        event = normalize(platform, payload)

    except Exception as exc:

        raise HTTPException(status_code=400, detail=f"Could not normalise payload: {exc}")

    background_tasks.add_task(manager_agent, event)

    return {

        "status": "accepted",

        "platform": event.platform,

        "pipeline_name": event.pipeline_name,

        "run_id": event.run_id,

        "timestamp": datetime.now(timezone.utc).isoformat(),

    }


# ---------------------------------------------------------------------------

# Integrations — list all registered platform adapters and their config status

# ---------------------------------------------------------------------------

@app.get("/integrations")

def get_integrations():

    """
    Return all registered platform adapters with configuration status.
    Used by the frontend Integrations page.
    """

    return {

        "platforms": adapter_registry.list_registered_platforms(),

        "timestamp": datetime.now(timezone.utc).isoformat(),

    }


# ---------------------------------------------------------------------------

# ADF factory registration — no .env required

# ---------------------------------------------------------------------------

@app.post("/integrations/adf", status_code=201)

def register_adf_factory(body: RegisterFactoryRequest):

    """Register an ADF factory so its webhook events are accepted and processed."""

    record = factory_store.register_factory(

        platform="adf",

        subscription_id=body.subscription_id,

        resource_group=body.resource_group,

        factory_name=body.factory_name,

    )

    return {"factory": record, "timestamp": datetime.now(timezone.utc).isoformat()}


@app.get("/integrations/adf")

def list_adf_factories():

    """Return all registered ADF factories."""

    try:

        factories = factory_store.list_factories(platform="adf")

    except Exception as exc:

        print(f"[integrations/adf] DB unavailable: {exc}")

        factories = []

    return {

        "factories": factories,

        "timestamp": datetime.now(timezone.utc).isoformat(),

    }


@app.delete("/integrations/adf/{factory_id}", status_code=204)

def delete_adf_factory(factory_id: str):

    """Remove an ADF factory registration."""

    deleted = factory_store.delete_factory(factory_id)

    if not deleted:

        raise HTTPException(status_code=404, detail=f"Factory '{factory_id}' not found")


# ---------------------------------------------------------------------------

# ADF event webhook — validates factory registration, then triggers healing

# ---------------------------------------------------------------------------

@app.post("/events/adf")

def ingest_adf_event(payload: dict, background_tasks: BackgroundTasks):

    """
    Receive an Azure Monitor alert or Event Grid event from an ADF factory.
    The factory_name in the payload must match a registered factory.
    """

    try:

        from event_normalizer import normalize as _normalize

        event = _normalize("adf", payload)

    except Exception as exc:

        raise HTTPException(status_code=400, detail=f"Could not parse ADF event: {exc}")

    # Validate factory is registered
    factory_name = event.factory_name

    if factory_name:

        registered = factory_store.find_factory_by_name(factory_name, platform="adf")

        if registered is None:

            raise HTTPException(

                status_code=403,

                detail=(

                    f"Factory '{factory_name}' is not registered. "

                    "Add it via POST /integrations/adf first."

                ),

            )

    else:

        print(

            "[events/adf] WARNING: could not extract factory_name from payload — "

            "skipping factory validation"

        )

    background_tasks.add_task(trigger_incident, event)

    return {

        "status": "accepted",

        "platform": "adf",

        "pipeline_name": event.pipeline_name,

        "factory_name": factory_name,

        "run_id": event.run_id,

        "timestamp": datetime.now(timezone.utc).isoformat(),

    }

