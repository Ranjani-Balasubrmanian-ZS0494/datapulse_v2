"""
chat_manager.py
---------------
Manages Chat HIL sessions — the conversational interface where
engineers ask questions and the agent reproposess fixes.

Session lifecycle:
  created  → incident reaches AWAITING_HIL
  active   → engineer is chatting
  approved → engineer approved a proposal
  rejected → engineer rejected all proposals
"""
import json
import logging
from datetime import datetime, timezone

import httpx
import urllib3
from openai import AzureOpenAI
from sqlalchemy.orm import Session

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

from config import settings
from models import ChatSession, Incident
from ws_manager import manager

logger = logging.getLogger(__name__)


def _gpt(system: str, user: str) -> dict:
    oai = AzureOpenAI(
        api_key=settings.AZURE_OPENAI_API_KEY,
        azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
        api_version=settings.AZURE_OPENAI_API_VERSION,
        http_client=httpx.Client(verify=False),
    )
    resp = oai.chat.completions.create(
        model=settings.AZURE_OPENAI_DEPLOYMENT,
        temperature=0.2,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
    )
    return json.loads(resp.choices[0].message.content)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ChatManager:

    @staticmethod
    def create_session(incident: Incident, db: Session) -> ChatSession:
        """Create a new chat session for the incident. Return session."""
        initial_proposal = {
            "fix_strategy":       incident.fix_strategy,
            "fix_steps":          incident.fix_steps or [],
            "fix_instructions":   incident.fix_instructions or "",
            "dry_run_result":     incident.dry_run_result,
            "dry_run_reasoning":  incident.dry_run_reasoning or "",
            "confidence":         incident.rca_confidence or 0.5,
        }

        # Opening agent message
        opening_message = (
            f"I've analysed the failure in **{incident.pipeline_name}** and here's what I found:\n\n"
            f"**Root Cause:** {incident.rca_hypothesis}\n\n"
            f"**Confidence:** {int((incident.rca_confidence or 0.5) * 100)}%\n\n"
            f"**Proposed Fix:** `{incident.fix_strategy}`\n\n"
            f"**Steps:**\n" +
            "\n".join(f"{i+1}. {s}" for i, s in enumerate(incident.fix_steps or [])) +
            f"\n\n**Dry Run Assessment:** {incident.dry_run_result} — {incident.dry_run_reasoning}\n\n"
            "You can ask me any questions about this diagnosis, or provide additional context "
            "about your data or business rules. I'll update my recommendation accordingly.\n\n"
            "When you're ready, you can approve or reject the fix above."
        )

        messages = [{
            "role":      "agent",
            "message":   opening_message,
            "proposal":  initial_proposal,
            "timestamp": _now_iso(),
        }]

        session = ChatSession(
            incident_id=incident.id,
            messages=messages,
            initial_proposal=initial_proposal,
            latest_proposal=initial_proposal,
            approval_round=0,
            status="active",
        )
        db.add(session)
        db.commit()
        db.refresh(session)

        # Broadcast opening message
        manager.broadcast_incident_sync(
            incident.id,
            {
                "type":       "chat_update",
                "incident_id": incident.id,
                "role":       "agent",
                "message":    opening_message,
                "proposal":   initial_proposal,
                "confidence": initial_proposal["confidence"],
            },
        )

        return session

    @staticmethod
    def get_session(incident_id: str, db: Session) -> ChatSession | None:
        return (
            db.query(ChatSession)
            .filter(ChatSession.incident_id == incident_id, ChatSession.status == "active")
            .first()
        )

    @staticmethod
    def get_or_create_session(incident: Incident, db: Session) -> ChatSession:
        existing = ChatManager.get_session(incident.id, db)
        if existing:
            return existing
        return ChatManager.create_session(incident, db)

    @staticmethod
    def add_engineer_message(session: ChatSession, message: str, db: Session):
        msgs = session.messages or []
        msgs.append({
            "role":      "engineer",
            "message":   message,
            "timestamp": _now_iso(),
        })
        session.messages = msgs
        db.commit()

    @staticmethod
    def repropose(session: ChatSession, incident: Incident, engineer_message: str, db: Session) -> dict:
        """
        Build GPT-4o prompt with full context and get an updated proposal.
        Saves reproposal to session and broadcasts via WebSocket.
        """
        messages = session.messages or []
        latest   = session.latest_proposal or {}

        # Build conversation history for the prompt
        history_lines = []
        for msg in messages:
            role = "Engineer" if msg["role"] == "engineer" else "Agent"
            history_lines.append(f"{role}: {msg['message']}")
        history_text = "\n\n".join(history_lines)

        system_prompt = (
            "You are an expert data pipeline reliability engineer. "
            "An engineer is discussing a pipeline failure with you. "
            "Based on the original error, your initial diagnosis, the full conversation so far, "
            "and the engineer's latest message, update your understanding and repropose the best fix.\n\n"
            "Be conversational in your updated_understanding field — explain what changed and why.\n\n"
            "Return JSON with exactly these keys:\n"
            "- updated_understanding (string): What the engineer's input changed in your diagnosis\n"
            "- revised_fix_strategy (string): snake_case strategy name\n"
            "- revised_fix_steps (list of strings): ordered remediation steps\n"
            "- revised_fix_instructions (string): markdown remediation guide\n"
            "- updated_confidence (float 0.0-1.0): your new confidence level\n"
            "- what_changed (string): one sentence on what changed vs previous proposal\n"
            "- suggest_fix_rule (bool): true if this situation should be saved as an auto-fix rule\n"
            "- suggested_rule (object or null): {pipeline_name, error_category, error_pattern, "
            "  fix_strategy, auto_approve, reasoning} — only if suggest_fix_rule is true\n"
            "- agent_message (string): Your conversational reply to show in the chat bubble"
        )

        user_content = json.dumps({
            "incident": {
                "pipeline_name":      incident.pipeline_name,
                "error_message":      incident.error_message,
                "error_code":         incident.error_code,
                "rca_hypothesis":     incident.rca_hypothesis,
                "rca_error_category": incident.rca_error_category,
                "rca_confidence":     incident.rca_confidence,
            },
            "initial_proposal":    session.initial_proposal,
            "current_proposal":    latest,
            "conversation_history": history_text,
            "engineer_latest_message": engineer_message,
        })

        try:
            result = _gpt(system_prompt, user_content)
        except Exception as exc:
            logger.exception(f"ChatManager.repropose GPT call failed: {exc}")
            result = {
                "updated_understanding":    "I encountered an error processing your message.",
                "revised_fix_strategy":     latest.get("fix_strategy", "manual_intervention"),
                "revised_fix_steps":        latest.get("fix_steps", []),
                "revised_fix_instructions": latest.get("fix_instructions", ""),
                "updated_confidence":       latest.get("confidence", 0.5),
                "what_changed":             "No change due to processing error.",
                "suggest_fix_rule":         False,
                "suggested_rule":           None,
                "agent_message":            "I had trouble processing your message. Please try again.",
            }

        new_proposal = {
            "fix_strategy":      result.get("revised_fix_strategy", latest.get("fix_strategy")),
            "fix_steps":         result.get("revised_fix_steps", latest.get("fix_steps", [])),
            "fix_instructions":  result.get("revised_fix_instructions", latest.get("fix_instructions", "")),
            "confidence":        result.get("updated_confidence", latest.get("confidence", 0.5)),
            "what_changed":      result.get("what_changed", ""),
            "dry_run_result":    latest.get("dry_run_result", "unknown"),
            "dry_run_reasoning": latest.get("dry_run_reasoning", ""),
        }

        # Auto-populate suggested_rule when GPT sets suggest_fix_rule=True but returns null rule.
        # Ensures the Strategy Library always gets a well-formed entry to persist.
        if result.get("suggest_fix_rule") and not result.get("suggested_rule"):
            result["suggested_rule"] = {
                "pipeline_name":  incident.pipeline_name or "*",
                "error_category": incident.rca_error_category or "unknown",
                "fix_strategy":   new_proposal["fix_strategy"],
                "fix_steps":      new_proposal["fix_steps"],
                "auto_approve":   False,
                "reasoning": (
                    f"Chat-negotiated fix for: "
                    f"{(incident.rca_hypothesis or 'unknown hypothesis')[:200]}"
                ),
            }

        agent_message = result.get("agent_message", result.get("updated_understanding", ""))
        prev_confidence = latest.get("confidence", 0.5)
        new_confidence  = new_proposal["confidence"]

        # Save engineer message + agent reproposal to session
        msgs = session.messages or []
        msgs.append({
            "role":      "agent",
            "message":   agent_message,
            "proposal":  new_proposal,
            "timestamp": _now_iso(),
        })
        session.messages        = msgs
        session.latest_proposal = new_proposal
        db.commit()

        # Broadcast
        manager.broadcast_incident_sync(
            incident.id,
            {
                "type":              "chat_update",
                "incident_id":       incident.id,
                "role":              "agent",
                "message":           agent_message,
                "proposal":          new_proposal,
                "confidence":        new_confidence,
                "prev_confidence":   prev_confidence,
                "what_changed":      result.get("what_changed", ""),
                "suggest_fix_rule":  result.get("suggest_fix_rule", False),
                "suggested_rule":    result.get("suggested_rule"),
            },
        )

        return {
            "updated_proposal":  new_proposal,
            "updated_confidence": new_confidence,
            "prev_confidence":   prev_confidence,
            "what_changed":      result.get("what_changed", ""),
            "suggest_fix_rule":  result.get("suggest_fix_rule", False),
            "suggested_rule":    result.get("suggested_rule"),
            "agent_message":     agent_message,
        }

    @staticmethod
    def close_session(session: ChatSession, decision: str, db: Session):
        """Close the session and record which proposal was ultimately approved."""
        # approval_round = number of engineer messages before decision
        engineer_msgs = [m for m in (session.messages or []) if m["role"] == "engineer"]
        session.approval_round = len(engineer_msgs)
        session.status    = decision  # "approved" or "rejected"
        session.closed_at = datetime.now(timezone.utc)
        db.commit()

    @staticmethod
    def get_latest_proposal(session: ChatSession) -> dict:
        """Return the most recent proposal — what gets executed on Approve."""
        return session.latest_proposal or session.initial_proposal or {}
