"""
Pydantic v2 data models for the self-healing pipeline state machine.
All agent inputs/outputs conform to these models.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel, Field
import uuid


# ---------------------------------------------------------------------------
# Enums / Literal types
# ---------------------------------------------------------------------------

class IncidentStage:
    CREATED = "CREATED"
    TRIAGED = "TRIAGED"
    RCA_COMPLETE = "RCA_COMPLETE"
    FIX_PENDING_HIL = "FIX_PENDING_HIL"
    FIX_APPLIED = "FIX_APPLIED"
    VALIDATED = "VALIDATED"
    RESOLVED = "RESOLVED"
    FAILED = "FAILED"
    ESCALATED = "ESCALATED"


# ---------------------------------------------------------------------------
# Core alert model
# ---------------------------------------------------------------------------

class Alert(BaseModel):
    alert_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    pipeline_id: str
    table_name: str
    alert_type: str          # null_spike | schema_change | row_count_drop | latency
    severity: str            # P1 | P2 | P3
    timestamp: datetime
    raw_value: float
    threshold_value: float
    metadata: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# RCA result
# ---------------------------------------------------------------------------

class RCAResult(BaseModel):
    hypothesis: str
    root_cause_table: str
    lineage_path: list[str]
    schema_diff: Optional[dict[str, Any]] = None
    confidence: float        # 0.0 – 1.0
    evidence: list[str]
    generated_at: datetime = Field(default_factory=datetime.utcnow)


# ---------------------------------------------------------------------------
# Playbook execution result
# ---------------------------------------------------------------------------

class PlaybookRun(BaseModel):
    playbook_id: str
    params: dict[str, Any]
    dry_run_result: Optional[dict[str, Any]] = None
    execution_result: Optional[dict[str, Any]] = None
    executed_at: Optional[datetime] = None
    status: str = "pending"   # pending | dry_run | approved | executed | failed


# ---------------------------------------------------------------------------
# DQ validation result
# ---------------------------------------------------------------------------

class DQResult(BaseModel):
    suite_name: str
    table_name: str
    passed: bool
    checks: list[dict[str, Any]]
    null_rate: float
    duplicate_rate: float
    row_count: int
    expected_row_count: int
    schema_match: bool
    pipeline_lag_hours: float
    validated_at: datetime = Field(default_factory=datetime.utcnow)


# ---------------------------------------------------------------------------
# Human-in-the-loop decision
# ---------------------------------------------------------------------------

class HILDecision(BaseModel):
    hil_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    hil_type: str            # HIL-1 | HIL-2
    decision: str            # approve | reject | edit
    decided_by: str
    decided_at: datetime
    notes: Optional[str] = None


# ---------------------------------------------------------------------------
# Single audit entry
# ---------------------------------------------------------------------------

class AuditEntry(BaseModel):
    entry_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    incident_id: str
    agent_name: str
    tool_name: str
    tool_args: dict[str, Any]
    tool_result: Any
    timestamp: datetime = Field(default_factory=datetime.utcnow)
    success: bool = True
    error: Optional[str] = None


# ---------------------------------------------------------------------------
# Top-level incident model
# ---------------------------------------------------------------------------

class Incident(BaseModel):
    incident_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    stage: str = IncidentStage.CREATED
    alerts: list[Alert] = Field(default_factory=list)
    affected_pipelines: list[str] = Field(default_factory=list)
    affected_tables: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    rca: Optional[RCAResult] = None
    playbook_run: Optional[PlaybookRun] = None
    dq_result: Optional[DQResult] = None
    resolution: Optional[str] = None
    hil_decisions: list[HILDecision] = Field(default_factory=list)
    audit_log: list[AuditEntry] = Field(default_factory=list)

    def transition_to(self, stage: str) -> None:
        """Advance the incident state machine stage."""
        self.stage = stage
        self.updated_at = datetime.utcnow()

    def add_audit_entry(self, entry: AuditEntry) -> None:
        """Append an audit entry (in-memory; caller must persist to ADLS)."""
        self.audit_log.append(entry)


# ---------------------------------------------------------------------------
# Agent result wrapper
# ---------------------------------------------------------------------------

class AgentResult(BaseModel):
    response: Optional[str]
    tool_calls_made: list[dict[str, Any]] = Field(default_factory=list)
    error: Optional[str] = None
