"""
Human-in-the-Loop (HIL) approval endpoint.

No fix ever executes without a human approving it here.
This rule has no exceptions.

Change 5: HIL decision is written to incident.agent_log for full audit trail.
"""
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from pydantic import BaseModel
from sqlalchemy.orm import Session
from typing import Optional

from database import get_db
from models import Incident, Notification, ChatSession
from ws_manager import manager

router = APIRouter(prefix="/hil", tags=["hil"])


class HILDecision(BaseModel):
    incident_id:       str
    decision:          str              # "approve" | "reject"
    engineer_email:    str = "engineer" # optional — UI no longer requires it
    override_strategy: Optional[str] = None  # set to force a different fix strategy on retry
    comment:           Optional[str] = None  # reject-with-feedback triggers RCA rework


class HILChatMessage(BaseModel):
    incident_id:    str
    message:        str
    engineer_email: str


@router.post("/decision")
def submit_decision(
    body: HILDecision,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    incident = db.query(Incident).filter(Incident.id == body.incident_id).first()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    APPROVABLE = {"AWAITING_HIL", "AWAITING_MANUAL_FIX", "FIX_FAILED"}
    if incident.status not in APPROVABLE:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot approve incident with status '{incident.status}'. "
                   f"Must be one of: {', '.join(APPROVABLE)}",
        )

    if body.decision not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail='decision must be "approve" or "reject"')

    incident.engineer_email = body.engineer_email
    incident.decision       = body.decision
    incident.decided_at     = datetime.now(timezone.utc)

    # Audit trail — log the HIL decision
    hil_entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "agent": "HIL",
        "action": "decision",
        "detail": (
            f"Engineer {body.engineer_email} {'approved' if body.decision == 'approve' else 'rejected'} "
            f"the fix at {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC"
        ),
    }
    log = incident.agent_log or []
    log.append(hil_entry)
    incident.agent_log = log

    if body.decision == "reject":
        # Close chat session on reject
        session = (
            db.query(ChatSession)
            .filter(ChatSession.incident_id == body.incident_id, ChatSession.status == "active")
            .first()
        )
        if session:
            from chat_manager import ChatManager
            ChatManager.close_session(session, "rejected", db)

        comment = (body.comment or "").strip()

        if comment:
            # Reject with feedback → re-run RCA + Playbook with engineer's guidance
            hil_entry["detail"] += f" | Feedback: {comment}"
            incident.agent_log = list(incident.agent_log or []) + [hil_entry]
            incident.decision = None  # reset so the new cycle can record a fresh decision
            incident.status = "RCA_IN_PROGRESS"
            db.commit()
            _notify(db, incident, f"Fix rejected by {body.engineer_email} — reworking with feedback for {incident.pipeline_name}")
            _broadcast(incident, f"Engineer {body.engineer_email} rejected the fix and requested a rework: {comment}")
            background_tasks.add_task(_rerun_rca_and_playbook, body.incident_id, comment)
            return {"status": "rework_requested", "incident_id": incident.id}

        # Reject without feedback → permanently close the incident
        try:
            from experience_store import ExperienceStore
            ExperienceStore.save_experience(incident, session, "rejected", db)
        except Exception:
            pass
        incident.status = "REJECTED"
        db.commit()
        _notify(db, incident, f"Fix rejected by {body.engineer_email} for {incident.pipeline_name}")
        _broadcast(incident, f"Engineer {body.engineer_email} rejected the fix.")
        return {"status": "rejected", "incident_id": incident.id}

    # approve — use latest_proposal from chat session if it exists
    session = (
        db.query(ChatSession)
        .filter(ChatSession.incident_id == body.incident_id, ChatSession.status == "active")
        .first()
    )
    if session:
        latest = session.latest_proposal or {}
        if latest.get("fix_strategy"):
            incident.fix_strategy     = latest["fix_strategy"]
            incident.fix_steps        = latest.get("fix_steps", incident.fix_steps)
            incident.fix_instructions = latest.get("fix_instructions", incident.fix_instructions)

        from chat_manager import ChatManager
        ChatManager.close_session(session, "approved", db)

    # save experience on reject too
    try:
        from experience_store import ExperienceStore
        if body.decision == "reject":
            ExperienceStore.save_experience(incident, session, "rejected", db)
    except Exception:
        pass

    # ── GUARANTEE 2: Novel strategy → persist to Strategy Library and hot-register ──
    # If the approved fix_strategy isn't already in STRATEGY_HANDLERS (i.e. it was
    # coined during Chat HIL), save it to shdp_strategy_library, hot-register it,
    # and mark the incident as chat_negotiated so execute_fix() uses the right path.
    _strategy_key = (incident.fix_strategy or "").lower().strip().replace(" ", "_").replace("-", "_")
    if _strategy_key:
        try:
            from fix_executor import STRATEGY_HANDLERS, register_strategy
            from models import StrategyLibrary
            import logging as _log
            _logger = _log.getLogger(__name__)
            if _strategy_key not in STRATEGY_HANDLERS:
                existing = (
                    db.query(StrategyLibrary)
                    .filter(StrategyLibrary.strategy_name == _strategy_key)
                    .first()
                )
                if not existing:
                    db.add(StrategyLibrary(
                        strategy_name      = _strategy_key,
                        description        = (
                            f"Chat-negotiated fix for "
                            f"'{(incident.rca_hypothesis or incident.pipeline_name or '')[:120]}'"
                        ),
                        fix_steps          = incident.fix_steps or [],
                        fix_instructions   = incident.fix_instructions or "",
                        error_category     = incident.rca_error_category or "unknown",
                        pipeline_name      = incident.pipeline_name or "*",
                        source_incident_id = incident.id,
                        created_by         = body.engineer_email,
                    ))
                    db.commit()
                    _logger.info(
                        f"Strategy Library: saved novel strategy '{_strategy_key}' "
                        f"from incident {incident.id}"
                    )
                register_strategy(_strategy_key)
                incident.chat_negotiated = True
                db.commit()
                _logger.info(
                    f"Strategy Library: hot-registered '{_strategy_key}' — "
                    f"incident {incident.id} flagged chat_negotiated=True"
                )
        except Exception as _lib_exc:
            import logging as _log
            _log.getLogger(__name__).warning(
                f"Strategy Library save failed (non-fatal): {_lib_exc}"
            )

    # Override strategy if engineer explicitly selected a different one (retry path)
    if body.override_strategy:
        _override = body.override_strategy.lower().strip().replace(" ", "_").replace("-", "_")
        incident.fix_strategy    = _override
        incident.chat_negotiated = False  # clear so real handler runs, not chat fallback
        import logging as _log
        _log.getLogger(__name__).info(
            f"HIL retry: overriding strategy to '{_override}' for incident {incident.id}"
        )

    # approve — run Fix Executor in background (never inline)
    incident.status = "FIXING"
    db.commit()
    _notify(db, incident, f"Fix approved by {body.engineer_email} — executing for {incident.pipeline_name}")
    _broadcast(incident, f"Fix approved by {body.engineer_email}. Executing...")

    background_tasks.add_task(_run_fix_executor, body.incident_id)
    return {"status": "approved", "incident_id": incident.id}


def _notify(db: Session, incident: Incident, message: str):
    notif = Notification(
        incident_id=incident.id,
        message=message,
    )
    db.add(notif)
    db.commit()
    unread = db.query(Notification).filter(Notification.is_read == False).count()
    manager.broadcast_notification_sync({"type": "notification", "unread_count": unread})


def _broadcast(incident: Incident, detail: str):
    manager.broadcast_incident_sync(
        incident.id,
        {
            "type": "incident_update",
            "incident_id": incident.id,
            "status": incident.status,
            "log_entry": {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "agent": "HIL",
                "action": "decision",
                "detail": detail,
            },
        },
    )


def _run_fix_executor(incident_id: str):
    """Runs in a background thread via BackgroundTasks."""
    from database import SessionLocal
    if SessionLocal is None:
        return
    db = SessionLocal()
    try:
        from fix_executor import execute_fix
        execute_fix(incident_id, db)
    finally:
        db.close()


def _rerun_rca_and_playbook(incident_id: str, comment: str):
    """Re-runs RCA and Playbook agents with engineer feedback after a reject-with-comment."""
    import logging as _log
    _logger = _log.getLogger(__name__)
    from database import SessionLocal
    if SessionLocal is None:
        return
    db = SessionLocal()
    try:
        from agents import agent_rca, agent_playbook
        from sqlalchemy.orm.attributes import flag_modified

        incident = db.query(Incident).filter(Incident.id == incident_id).first()
        if not incident:
            return

        # Clear previous RCA and fix fields so agents start fresh
        incident.rca_hypothesis     = None
        incident.rca_confidence     = None
        incident.rca_evidence       = []
        incident.rca_error_category = None
        incident.fix_strategy       = None
        incident.fix_steps          = []
        incident.fix_instructions   = None
        incident.dry_run_result     = None
        incident.dry_run_reasoning  = None
        incident.decision           = None
        incident.status             = "RCA_IN_PROGRESS"
        flag_modified(incident, "rca_evidence")
        flag_modified(incident, "fix_steps")
        db.commit()

        incident = agent_rca(incident, db, hil_feedback=comment)
        incident = agent_playbook(incident, db, hil_feedback=comment)
    except Exception as exc:
        _logger.exception(f"_rerun_rca_and_playbook failed for {incident_id}: {exc}")
    finally:
        db.close()


# ── Chat HIL endpoints ────────────────────────────────────────────────────────

@router.post("/chat")
def hil_chat(body: HILChatMessage, db: Session = Depends(get_db)):
    """
    Engineer sends a message in the Chat HIL interface.
    Agent reproposees updated fix and broadcasts via WebSocket.
    """
    incident = db.query(Incident).filter(Incident.id == body.incident_id).first()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    if incident.status != "AWAITING_HIL":
        raise HTTPException(
            status_code=400,
            detail=f"Incident is not in AWAITING_HIL state (current: {incident.status})",
        )

    from chat_manager import ChatManager
    session = ChatManager.get_or_create_session(incident, db)

    # Add engineer message then get reproposal
    ChatManager.add_engineer_message(session, body.message, db)
    result = ChatManager.repropose(session, incident, body.message, db)

    # Log to audit trail
    from agents import log_agent, _log_entry
    log_agent(db, incident, _log_entry(
        "HIL_CHAT", "engineer_message",
        f"{body.engineer_email}: {body.message[:200]}",
    ))
    log_agent(db, incident, _log_entry(
        "HIL_CHAT", "agent_reproposal",
        f"Revised strategy: {result['updated_proposal'].get('fix_strategy')} | "
        f"Confidence: {result['updated_confidence']:.0%} | {result['what_changed']}",
    ))

    return result


@router.get("/session/{incident_id}")
def get_chat_session(incident_id: str, db: Session = Depends(get_db)):
    """Return the active chat session for an incident (for frontend to hydrate)."""
    session = (
        db.query(ChatSession)
        .filter(ChatSession.incident_id == incident_id)
        .order_by(ChatSession.created_at.desc())
        .first()
    )
    if not session:
        return {"messages": [], "latest_proposal": None, "status": "none"}
    return {
        "session_id":       session.id,
        "messages":         session.messages or [],
        "initial_proposal": session.initial_proposal,
        "latest_proposal":  session.latest_proposal,
        "approval_round":   session.approval_round,
        "status":           session.status,
    }
