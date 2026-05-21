"""
main.py
-------
DataPulse — FastAPI application entry point.
Registers all routers, CORS middleware, WebSocket endpoints, and
initialises the database on startup.
"""
import asyncio
import logging

import httpx
import urllib3
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

from config import settings
from database import init_db
from ws_manager import manager, set_event_loop
from routers import incidents, ingest, hil, notifications, rules, quarantine, analytics

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s | %(message)s",
    datefmt="%H:%M:%S",
    force=True,   # override uvicorn's logging setup
)
# Force INFO on every DataPulse module so uvicorn can't suppress them
for _mod in (
    "agents", "fix_executor", "chat_manager", "experience_store",
    "services.incident_service", "routers.ingest", "routers.hil",
    "adf_client", "fix_rules", "validator",
):
    _mod_logger = logging.getLogger(_mod)
    _mod_logger.setLevel(logging.INFO)
    if not _mod_logger.handlers:
        _mod_logger.addHandler(logging.StreamHandler())

logger = logging.getLogger(__name__)

app = FastAPI(
    title="DataPulse — Self-Healing Data Pipeline",
    version="3.0.0",
    description="AI-powered pipeline failure diagnosis with mandatory human-in-the-loop approval.",
)

# ── CORS ─────────────────────────────────────────────────────────────────────
_cors_origins = [
    "http://localhost:3000",
    "http://localhost:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:5174",
]
if settings.DASHBOARD_URL and settings.DASHBOARD_URL not in _cors_origins:
    _cors_origins.append(settings.DASHBOARD_URL)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=["*"],
)

# ── Routers ───────────────────────────────────────────────────────────────────
app.include_router(incidents.router)
app.include_router(ingest.router)
app.include_router(hil.router)
app.include_router(notifications.router)
app.include_router(rules.router)
app.include_router(quarantine.router)
app.include_router(analytics.router)


# ── ADF background poller ─────────────────────────────────────────────────────
async def _adf_poll_loop():
    """
    Every 60 s, query ADF for recently failed pipeline runs.
    For any run_id not already in the incidents table, synthesise a webhook
    payload and fire trigger_incident() — the same path a real webhook takes.

    This catches pipelines (like student_marks2026) that have no Azure Monitor
    alert rule configured to send webhooks to DataPulse.
    """
    POLL_INTERVAL = 60  # seconds between each ADF query

    # Give the app a moment to finish startup before the first poll
    await asyncio.sleep(30)

    while True:
        if settings.has_adf_credentials:
            try:
                from adf_client import poll_recent_failures, fetch_run_details
                from database import SessionLocal
                from models import Incident
                from services.incident_service import trigger_incident

                failed_runs = poll_recent_failures(lookback_minutes=2)
                if failed_runs:
                    db = SessionLocal()
                    try:
                        for run in failed_runs:
                            run_id        = run["run_id"]
                            pipeline_name = run["pipeline_name"]

                            # Skip if DataPulse already has an incident for this run
                            already_tracked = (
                                db.query(Incident)
                                  .filter(Incident.run_id == run_id)
                                  .first()
                            )
                            if already_tracked:
                                continue

                            logger.info(
                                f"[adf_poller] Untracked failure → "
                                f"pipeline='{pipeline_name}' run_id={run_id} — creating incident"
                            )
                            enriched = fetch_run_details(run_id)
                            payload  = {
                                "pipeline_name": pipeline_name,
                                "run_id":        run_id,
                                "platform_hint": "ADF",
                                **{k: v for k, v in enriched.items() if v is not None},
                            }
                            # Run in a thread so we don't block the event loop
                            loop = asyncio.get_event_loop()
                            await loop.run_in_executor(None, trigger_incident, payload)
                    finally:
                        db.close()
            except Exception as exc:
                logger.warning(f"[adf_poller] poll cycle error (non-fatal): {exc}")

        await asyncio.sleep(POLL_INTERVAL)


# ── Startup ───────────────────────────────────────────────────────────────────
@app.on_event("startup")
async def startup():
    set_event_loop(asyncio.get_event_loop())
    init_db()

    # Load Strategy Library — hot-register any strategies saved from previous Chat HIL sessions
    try:
        from database import SessionLocal
        from fix_executor import load_library_strategies
        _db = SessionLocal()
        load_library_strategies(_db)
        _db.close()
    except Exception as _lib_exc:
        logger.warning(f"Strategy Library startup load failed (non-fatal): {_lib_exc}")

    if settings.is_degraded:
        logger.warning(
            "DataPulse starting in DEGRADED MODE — one or more required config values are missing. "
            "Check AZURE_OPENAI_API_KEY and AZURE_SQL_CONN in your .env file."
        )
    else:
        logger.info("DataPulse started successfully.")
    logger.info(
        f"ADF config — client_id={bool(settings.AZURE_CLIENT_ID)} "
        f"secret={bool(settings.AZURE_CLIENT_SECRET)} "
        f"tenant={bool(settings.AZURE_TENANT_ID)}"
    )

    # Start the ADF background poller — catches failures with no alert rule configured
    asyncio.create_task(_adf_poll_loop())
    logger.info("[adf_poller] Background ADF failure poller started (60s interval)")


# ── Health check ──────────────────────────────────────────────────────────────
@app.get("/health")
def health():
    from database import SessionLocal
    from openai import AzureOpenAI

    results: dict = {
        "api":      "ok",
        "database": "unknown",
        "openai":   "unknown",
    }

    # Test database
    try:
        db = SessionLocal()
        db.execute(text("SELECT 1"))
        db.close()
        results["database"] = "ok"
    except Exception as exc:
        results["database"] = f"error: {str(exc)[:120]}"

    # Test OpenAI (SSL bypass)
    try:
        test_client = AzureOpenAI(
            api_key=settings.AZURE_OPENAI_API_KEY,
            azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
            api_version=settings.AZURE_OPENAI_API_VERSION,
            http_client=httpx.Client(verify=False),
        )
        test_client.chat.completions.create(
            model=settings.AZURE_OPENAI_DEPLOYMENT,
            messages=[{"role": "user", "content": "ping"}],
            max_tokens=5,
        )
        results["openai"] = "ok"
    except Exception as exc:
        results["openai"] = f"error: {str(exc)[:120]}"

    results["status"] = (
        "ok" if results["database"] == "ok" and results["openai"] == "ok"
        else "degraded"
    )
    return results


# ── WebSocket: incident live updates ─────────────────────────────────────────
@app.websocket("/ws/incidents/{incident_id}")
async def ws_incident(websocket: WebSocket, incident_id: str):
    await manager.connect_incident(websocket, incident_id)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect_incident(websocket, incident_id)


# ── WebSocket: global notification bell ──────────────────────────────────────
@app.websocket("/ws/notifications")
async def ws_notifications(websocket: WebSocket):
    await manager.connect_notifications(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect_notifications(websocket)
