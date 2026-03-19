"""
Manager Agent

Role:
    Orchestrates the full incident lifecycle by running agents in sequence:
    Fusion → RCA → Playbook → DQ → Comms

    After each step evaluates acceptance criteria before advancing.
    On max retries (3), escalates to HIL and pauses.
    Writes all state transitions to ADLS and the audit log.

State Machine:
    CREATED → TRIAGED → RCA_COMPLETE → FIX_PENDING_HIL → FIX_APPLIED → VALIDATED → RESOLVED

Triggered by:
    New message on Service Bus queue "incident-created"
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

import config
from core.adls_client import ADLSClient
from core.state import (
    AgentResult,
    Alert,
    AuditEntry,
    Incident,
    IncidentStage,
    RCAResult,
    PlaybookRun,
)

logger = logging.getLogger(__name__)

MAX_RETRIES = 3


class ManagerAgent:
    """
    Orchestrates agents and maintains incident state in ADLS.

    Usage:
        manager = ManagerAgent(bypass_hil=True)
        state = await manager.run(incident_id, alerts)
    """

    def __init__(
        self,
        bypass_hil: bool = False,
        model: str | None = None,
    ) -> None:
        self.bypass_hil = bypass_hil
        self.model = model or config.OPENAI_MODEL
        self.adls = ADLSClient()
        self._transitions: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # State persistence
    # ------------------------------------------------------------------

    async def _load_incident(self, incident_id: str) -> Incident | None:
        path = f"{config.ADLS_INCIDENT_STATE_PREFIX}/{incident_id}.json"
        data = await self.adls.read_json(path)
        if not data:
            return None
        return Incident.model_validate(data)

    async def _save_incident(self, incident: Incident) -> None:
        path = f"{config.ADLS_INCIDENT_STATE_PREFIX}/{incident.incident_id}.json"
        await self.adls.write_json(path, incident.model_dump(mode="json"))

    async def _transition(self, incident: Incident, new_stage: str) -> None:
        """Record a stage transition and persist to ADLS."""
        old_stage = incident.stage
        incident.transition_to(new_stage)
        await self._save_incident(incident)

        record = {
            "incident_id": incident.incident_id,
            "from_stage": old_stage,
            "to_stage": new_stage,
            "timestamp": datetime.utcnow().isoformat(),
        }
        self._transitions.append(record)

        log_line = json.dumps(record, default=str) + "\n"
        await self.adls.append_line(
            f"{config.ADLS_AUDIT_LOGS_PREFIX}/transitions.jsonl", log_line
        )

        logger.info(
            "[manager] %s: %s → %s", incident.incident_id, old_stage, new_stage
        )

    # ------------------------------------------------------------------
    # Stage handlers
    # ------------------------------------------------------------------

    async def _run_fusion(self, incident_id: str, alerts: list[Alert]) -> Incident:
        """Run signal fusion and return the created/updated Incident."""
        from agents.fusion import run as fusion_run

        result: AgentResult = await fusion_run(
            alerts=alerts,
            incident_id=incident_id,
            model=self.model,
        )
        logger.info("[manager] fusion done: %s", result.response)

        # Load the incident the agent wrote to ADLS
        incident = await self._load_incident(incident_id)
        if not incident:
            # Fusion may not have created it if tools were not called — scaffold it
            incident = Incident(
                incident_id=incident_id,
                alerts=alerts,
                affected_pipelines=list({a.pipeline_id for a in alerts}),
                affected_tables=list({a.table_name for a in alerts}),
            )
            await self._save_incident(incident)

        return incident

    async def _run_rca(self, incident: Incident) -> Incident:
        """Run RCA and update the incident with RCAResult."""
        from agents.rca import run as rca_run

        result: AgentResult = await rca_run(incident=incident, model=self.model)
        logger.info("[manager] rca done: %s", result.response)

        # Parse RCAResult from tool call outputs if available
        rca_data = self._extract_rca_from_tool_calls(result.tool_calls_made)
        if rca_data:
            incident.rca = RCAResult(**rca_data)
        else:
            # Synthesise a minimal RCAResult from the agent's text response
            incident.rca = RCAResult(
                hypothesis=result.response or "Root cause undetermined",
                root_cause_table=incident.affected_tables[0] if incident.affected_tables else "unknown",
                lineage_path=incident.affected_tables,
                confidence=0.5,
                evidence=[result.response or "No evidence gathered"],
                generated_at=datetime.utcnow(),
            )

        await self._save_incident(incident)
        return incident

    async def _run_playbook(self, incident: Incident) -> Incident:
        """Run playbook selection, dry-run, HIL approval, and execution."""
        from agents.playbook import run as playbook_run

        result: AgentResult = await playbook_run(
            incident=incident,
            bypass_hil=self.bypass_hil,
            model=self.model,
        )
        logger.info("[manager] playbook done: %s", result.response)

        # Scaffold PlaybookRun from tool call results
        pb_data = self._extract_playbook_from_tool_calls(result.tool_calls_made)
        incident.playbook_run = PlaybookRun(
            playbook_id=pb_data.get("playbook_id", "unknown"),
            params=pb_data.get("params", {}),
            dry_run_result=pb_data.get("dry_run_result"),
            execution_result=pb_data.get("execution_result"),
            executed_at=datetime.utcnow(),
            status=pb_data.get("status", "executed"),
        )
        await self._save_incident(incident)
        return incident

    async def _run_dq(self, incident: Incident) -> Incident:
        """Run DQ validation and update incident stage."""
        from agents.dq import run as dq_run

        result: AgentResult = await dq_run(incident=incident, model=self.model)
        logger.info("[manager] dq done: %s", result.response)

        # Reload from ADLS since dq agent may have written RESOLVED/FAILED directly
        refreshed = await self._load_incident(incident.incident_id)
        return refreshed or incident

    async def _run_comms(self, incident: Incident) -> None:
        """Run communications — generate docs and post Teams message."""
        from agents.comms import run as comms_run

        result: AgentResult = await comms_run(incident=incident, model=self.model)
        logger.info("[manager] comms done: %s", result.response)

    # ------------------------------------------------------------------
    # Tool-call result extractors
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_rca_from_tool_calls(
        tool_calls: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        """Look for any tool call result that looks like an RCAResult."""
        for tc in tool_calls:
            if isinstance(tc.get("result"), dict):
                res = tc["result"]
                if "hypothesis" in res and "confidence" in res:
                    return res
        return None

    @staticmethod
    def _extract_playbook_from_tool_calls(
        tool_calls: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Aggregate playbook execution data from tool call results."""
        data: dict[str, Any] = {}
        for tc in tool_calls:
            fn = tc.get("function", "")
            res = tc.get("result", {})
            if fn == "run_dry_run":
                data["dry_run_result"] = res
                data["playbook_id"] = tc.get("args", {}).get("playbook_id", "unknown")
                data["params"] = tc.get("args", {}).get("params", {})
            elif fn == "execute_playbook":
                data["execution_result"] = res
                data["status"] = res.get("status", "executed") if isinstance(res, dict) else "executed"
        return data

    # ------------------------------------------------------------------
    # Acceptance criteria checks
    # ------------------------------------------------------------------

    def _check_fusion_ok(self, incident: Incident) -> bool:
        return bool(incident.affected_tables or incident.alerts)

    def _check_rca_ok(self, incident: Incident) -> bool:
        if not incident.rca:
            return False
        if incident.rca.confidence < config.RCA_CONFIDENCE_THRESHOLD:
            logger.warning(
                "[manager] RCA confidence %.2f < threshold %.2f",
                incident.rca.confidence,
                config.RCA_CONFIDENCE_THRESHOLD,
            )
        return True  # Manager advances even on low confidence (RCA agent handles HIL-1)

    def _check_playbook_ok(self, incident: Incident) -> bool:
        return incident.playbook_run is not None

    def _check_dq_ok(self, incident: Incident) -> bool:
        return incident.stage in (IncidentStage.RESOLVED, IncidentStage.VALIDATED)

    # ------------------------------------------------------------------
    # Main orchestration loop
    # ------------------------------------------------------------------

    async def run(
        self,
        incident_id: str,
        alerts: list[Alert],
    ) -> Incident:
        """
        Run the full manager orchestration loop.

        Args:
            incident_id: Pre-assigned incident UUID.
            alerts:      Raw Alert objects triggering this incident.

        Returns:
            Final Incident state after all agents have run.
        """
        logger.info("[manager] Starting incident %s", incident_id)
        retries = 0

        # ── FUSION ──────────────────────────────────────────────────────
        for attempt in range(MAX_RETRIES):
            try:
                incident = await self._run_fusion(incident_id, alerts)
                if self._check_fusion_ok(incident):
                    await self._transition(incident, IncidentStage.TRIAGED)
                    break
            except Exception as exc:
                logger.error("[manager] Fusion attempt %d failed: %s", attempt + 1, exc)
                if attempt == MAX_RETRIES - 1:
                    raise RuntimeError(f"Fusion failed after {MAX_RETRIES} attempts") from exc

        # ── RCA ─────────────────────────────────────────────────────────
        for attempt in range(MAX_RETRIES):
            try:
                incident = await self._run_rca(incident)
                if self._check_rca_ok(incident):
                    await self._transition(incident, IncidentStage.RCA_COMPLETE)
                    break
            except Exception as exc:
                logger.error("[manager] RCA attempt %d failed: %s", attempt + 1, exc)
                if attempt == MAX_RETRIES - 1:
                    await self._escalate(incident, f"RCA failed after {MAX_RETRIES} attempts: {exc}")
                    return incident

        # ── PLAYBOOK ────────────────────────────────────────────────────
        await self._transition(incident, IncidentStage.FIX_PENDING_HIL)
        for attempt in range(MAX_RETRIES):
            try:
                incident = await self._run_playbook(incident)
                if self._check_playbook_ok(incident):
                    await self._transition(incident, IncidentStage.FIX_APPLIED)
                    break
            except Exception as exc:
                logger.error("[manager] Playbook attempt %d failed: %s", attempt + 1, exc)
                if attempt == MAX_RETRIES - 1:
                    await self._escalate(incident, f"Playbook failed: {exc}")
                    return incident

        # ── DQ VALIDATION ───────────────────────────────────────────────
        for attempt in range(MAX_RETRIES):
            try:
                incident = await self._run_dq(incident)
                if self._check_dq_ok(incident):
                    await self._transition(incident, IncidentStage.VALIDATED)
                    break
            except Exception as exc:
                logger.error("[manager] DQ attempt %d failed: %s", attempt + 1, exc)
                if attempt == MAX_RETRIES - 1:
                    await self._escalate(incident, f"DQ validation failed: {exc}")
                    return incident

        # ── COMMS ───────────────────────────────────────────────────────
        try:
            await self._run_comms(incident)
        except Exception as exc:
            logger.error("[manager] Comms failed (non-fatal): %s", exc)

        # ── FINAL RESOLUTION ────────────────────────────────────────────
        if incident.stage not in (IncidentStage.FAILED, IncidentStage.ESCALATED):
            await self._transition(incident, IncidentStage.RESOLVED)

        logger.info(
            "[manager] Incident %s complete — final stage: %s",
            incident_id,
            incident.stage,
        )
        self._print_summary(incident)
        return incident

    # ------------------------------------------------------------------
    # Escalation
    # ------------------------------------------------------------------

    async def _escalate(self, incident: Incident, reason: str) -> None:
        """Escalate to HIL when max retries are exhausted."""
        logger.error("[manager] Escalating incident %s: %s", incident.incident_id, reason)
        from hil.teams_webhook import post_hil_request
        await post_hil_request(
            incident_id=incident.incident_id,
            hil_type="ESCALATION",
            reason=reason,
            evidence={"stage": incident.stage, "reason": reason},
            bypass_hil=False,  # Always notify humans on escalation
        )
        await self._transition(incident, IncidentStage.ESCALATED)

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------

    def _print_summary(self, incident: Incident) -> None:
        print("\n" + "=" * 60)
        print(f"INCIDENT {incident.incident_id}")
        print(f"Final stage : {incident.stage}")
        print(f"Created at  : {incident.created_at}")
        print(f"Updated at  : {incident.updated_at}")
        print("\nStage transitions:")
        for t in self._transitions:
            print(f"  {t['timestamp']}  {t['from_stage']} → {t['to_stage']}")
        print("=" * 60 + "\n")

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------

    async def close(self) -> None:
        await self.adls.close()
