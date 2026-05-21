"""
experience_store.py
-------------------
Stores and retrieves past incident resolution experiences.
Used by Agent 2 (RCA) and Agent 3 (Playbook) to learn from history.
"""
import json
import logging
import re
from datetime import datetime, timezone

import httpx
import urllib3
from openai import AzureOpenAI
from sqlalchemy.orm import Session

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

from config import settings
from models import Experience

logger = logging.getLogger(__name__)


def _gpt_summarise(incident_summary: str, conversation: str) -> str:
    """Summarise a chat conversation in 2-3 sentences."""
    try:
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
                {
                    "role": "system",
                    "content": (
                        "Summarise what the engineer told the agent and what was learned "
                        "in 2-3 sentences. Also extract the top 5 most important keywords "
                        "from the error context. "
                        'Return JSON: {"summary": "...", "keywords": ["k1", "k2", ...]}'
                    ),
                },
                {"role": "user", "content": f"Incident: {incident_summary}\n\nConversation:\n{conversation}"},
            ],
        )
        data = json.loads(resp.choices[0].message.content)
        return data.get("summary", ""), data.get("keywords", [])
    except Exception as exc:
        logger.warning(f"ExperienceStore: GPT summarise failed: {exc}")
        return "", []


def _extract_keywords(text: str) -> list[str]:
    """Simple keyword extraction — top nouns by frequency."""
    if not text:
        return []
    words = re.findall(r"\b[a-zA-Z]{4,}\b", text.lower())
    stop = {"with", "that", "this", "from", "have", "been", "will", "more", "into"}
    freq: dict[str, int] = {}
    for w in words:
        if w not in stop:
            freq[w] = freq.get(w, 0) + 1
    return sorted(freq, key=lambda k: -freq[k])[:5]


class ExperienceStore:

    @staticmethod
    def save_experience(incident, chat_session, outcome: str, db: Session):
        """
        Save a resolved incident as an experience record.
        Called after every HIL decision (approve or reject).
        """
        try:
            # Build conversation text
            messages  = chat_session.messages or [] if chat_session else []
            conv_text = "\n".join(
                f"{'Engineer' if m['role'] == 'engineer' else 'Agent'}: {m['message']}"
                for m in messages
            )

            incident_summary = (
                f"Pipeline: {incident.pipeline_name} | "
                f"Error: {incident.error_message or ''} | "
                f"Category: {incident.rca_error_category or ''}"
            )

            summary, gpt_keywords = _gpt_summarise(incident_summary, conv_text)
            keywords = gpt_keywords or _extract_keywords(
                f"{incident.error_message or ''} {incident.rca_hypothesis or ''}"
            )

            latest = chat_session.latest_proposal if chat_session else {}
            initial = chat_session.initial_proposal if chat_session else {}
            approval_round = chat_session.approval_round if chat_session else 0

            exp = Experience(
                incident_id=incident.id,
                error_code=incident.error_code,
                error_category=incident.rca_error_category,
                pipeline_name=incident.pipeline_name,
                error_keywords=keywords,
                initial_proposal=initial.get("fix_strategy") if initial else incident.fix_strategy,
                initial_confidence=initial.get("confidence") if initial else incident.rca_confidence,
                conversation_summary=summary,
                final_proposal=latest.get("fix_strategy") if latest else incident.fix_strategy,
                final_confidence=latest.get("confidence") if latest else incident.rca_confidence,
                engineer_decision=incident.decision,
                approval_round=approval_round,
                outcome=outcome,
                fix_rule_created=False,
                lessons_learned=summary,
            )
            db.add(exp)
            db.commit()
            logger.info(f"ExperienceStore: saved experience {exp.id} for incident {incident.id}")
            return exp
        except Exception as exc:
            logger.exception(f"ExperienceStore.save_experience failed: {exc}")
            return None

    @staticmethod
    def search_similar(
        error_category: str,
        pipeline_name: str,
        error_keywords: list[str],
        db: Session,
        limit: int = 5,
    ) -> list[Experience]:
        """
        Find similar past experiences.
        Match on error_category (exact) + pipeline_name (exact or wildcard).
        Rank by keyword overlap.
        """
        try:
            query = db.query(Experience).filter(
                Experience.error_category == error_category,
                Experience.engineer_decision == "approve",
            )
            candidates = query.order_by(Experience.created_at.desc()).limit(50).all()

            # Score by keyword overlap
            def score(exp: Experience) -> int:
                exp_kw = exp.error_keywords or []
                return sum(1 for k in error_keywords if k in exp_kw)

            scored = sorted(candidates, key=score, reverse=True)
            return scored[:limit]
        except Exception as exc:
            logger.warning(f"ExperienceStore.search_similar failed: {exc}")
            return []

    @staticmethod
    def get_lessons_for_agent(incident, db: Session) -> str:
        """
        Format past experiences as a concise context string for injection
        into Agent 2 and Agent 3 prompts.
        """
        keywords = _extract_keywords(
            f"{incident.error_message or ''} {incident.rca_hypothesis or ''}"
        )
        experiences = ExperienceStore.search_similar(
            error_category=incident.rca_error_category or "unknown",
            pipeline_name=incident.pipeline_name or "",
            error_keywords=keywords,
            db=db,
        )
        if not experiences:
            return ""

        lines = []
        for i, exp in enumerate(experiences, 1):
            lines.append(
                f"Past experience {i}: {exp.conversation_summary or 'No summary'} "
                f"→ fix used: {exp.final_proposal} → outcome: {exp.outcome}"
            )
        return "\n".join(lines)
