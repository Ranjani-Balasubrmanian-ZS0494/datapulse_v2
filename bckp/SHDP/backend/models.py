import json
import uuid
from datetime import datetime, timezone
from sqlalchemy import Column, Float, Boolean, DateTime, Text, Integer
from sqlalchemy.types import TypeDecorator, NVARCHAR
from sqlalchemy.orm import relationship
from database import Base


# ── JSON stored as NVARCHAR(MAX) (Azure SQL has no native JSON column) ──────
class JSONColumn(TypeDecorator):
    impl = NVARCHAR(length=None)   # NVARCHAR(MAX)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return json.dumps(value)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        try:
            return json.loads(value)
        except Exception:
            return value


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── incidents ─────────────────────────────────────────────────────────────────
class Incident(Base):
    __tablename__ = "shdp_incidents"

    id              = Column(NVARCHAR(36), primary_key=True, default=_uuid)

    # ingest payload
    platform_hint   = Column(NVARCHAR(100))
    pipeline_name   = Column(NVARCHAR(255))
    run_id          = Column(NVARCHAR(255))
    error_message   = Column(Text)
    error_code      = Column(NVARCHAR(100))

    # lifecycle
    status          = Column(NVARCHAR(50), default="DETECTING", nullable=False)
    priority        = Column(NVARCHAR(10))
    summary         = Column(Text)

    # RCA
    rca_hypothesis      = Column(Text)
    rca_confidence      = Column(Float)
    rca_evidence        = Column(JSONColumn)
    rca_error_category  = Column(NVARCHAR(50))

    # Playbook — fix_strategy is free-form (agent reasons freely)
    fix_strategy        = Column(NVARCHAR(100))
    fix_steps           = Column(JSONColumn)
    fix_instructions    = Column(Text)
    dry_run_result      = Column(NVARCHAR(10))
    dry_run_reasoning   = Column(Text)

    # HIL
    engineer_email  = Column(NVARCHAR(255))
    decision        = Column(NVARCHAR(20))
    decided_at      = Column(DateTime)

    # agent log — full audit trail
    agent_log       = Column(JSONColumn)

    # post-fix validation (populated after fix execution)
    post_fix_run_id = Column(NVARCHAR(255), nullable=True)
    post_fix_result = Column(NVARCHAR(20),  nullable=True)

    # V3 — data quality + cross-pipeline correlation
    affected_row_count       = Column(Integer, nullable=True)
    quarantine_ids           = Column(JSONColumn, nullable=True)   # list of Quarantine.id
    source_level_issue       = Column(Boolean, default=False, nullable=True)
    correlated_incident_ids  = Column(JSONColumn, nullable=True)   # list of Incident.id

    # Strategy Library — True when fix was negotiated via Chat HIL and strategy is library-backed
    chat_negotiated  = Column(Boolean, default=False, nullable=True)

    created_at      = Column(DateTime, default=_now, nullable=False)
    updated_at      = Column(DateTime, default=_now, onupdate=_now, nullable=False)

    notifications = relationship(
        "Notification", back_populates="incident",
        primaryjoin="Incident.id == Notification.incident_id",
        foreign_keys="[Notification.incident_id]",
        cascade="all, delete-orphan",
    )


# ── quarantine ────────────────────────────────────────────────────────────────
class Quarantine(Base):
    __tablename__ = "shdp_quarantine"

    id              = Column(NVARCHAR(36), primary_key=True, default=_uuid)
    incident_id     = Column(NVARCHAR(36), nullable=True)
    pipeline_name   = Column(NVARCHAR(255), nullable=True)
    row_index       = Column(Integer, nullable=True)
    raw_value       = Column(NVARCHAR(length=None), nullable=True)   # original bad row as JSON string
    issue_type      = Column(NVARCHAR(100), nullable=True)           # delimiter_conflict | bit_ambiguous | bit_invalid
    field_name      = Column(NVARCHAR(255), nullable=True)
    suggested_fix   = Column(NVARCHAR(length=None), nullable=True)
    corrected_value = Column(NVARCHAR(length=None), nullable=True)   # engineer's correction
    status          = Column(NVARCHAR(50), default="pending", nullable=False)  # pending|corrected|rejected|released
    created_at      = Column(DateTime, default=_now, nullable=False)
    updated_at      = Column(DateTime, default=_now, onupdate=_now, nullable=False)


# ── chat sessions ──────────────────────────────────────────────────────────────
class ChatSession(Base):
    __tablename__ = "shdp_chat_sessions"

    id               = Column(NVARCHAR(36), primary_key=True, default=_uuid)
    incident_id      = Column(NVARCHAR(36), nullable=False)
    messages         = Column(JSONColumn, nullable=True)       # list of {role, message, proposal, timestamp}
    initial_proposal = Column(JSONColumn, nullable=True)       # Agent 3's first proposal
    latest_proposal  = Column(JSONColumn, nullable=True)       # most recent reproposal
    approval_round   = Column(Integer, default=0, nullable=True)  # 0=immediate, 1=after 1 msg, etc.
    status           = Column(NVARCHAR(50), default="active", nullable=False)  # active|approved|rejected
    created_at       = Column(DateTime, default=_now, nullable=False)
    closed_at        = Column(DateTime, nullable=True)


# ── experiences ────────────────────────────────────────────────────────────────
class Experience(Base):
    __tablename__ = "shdp_experiences"

    id                   = Column(NVARCHAR(36), primary_key=True, default=_uuid)
    incident_id          = Column(NVARCHAR(36), nullable=True)
    error_code           = Column(NVARCHAR(100), nullable=True)
    error_category       = Column(NVARCHAR(50), nullable=True)
    pipeline_name        = Column(NVARCHAR(255), nullable=True)
    error_keywords       = Column(JSONColumn, nullable=True)        # list of keywords
    initial_proposal     = Column(NVARCHAR(100), nullable=True)     # first suggested fix strategy
    initial_confidence   = Column(Float, nullable=True)
    conversation_summary = Column(Text, nullable=True)
    final_proposal       = Column(NVARCHAR(100), nullable=True)     # fix that was approved
    final_confidence     = Column(Float, nullable=True)
    engineer_decision    = Column(NVARCHAR(20), nullable=True)      # approve | reject
    approval_round       = Column(Integer, nullable=True)           # 0 = immediate approval
    outcome              = Column(NVARCHAR(20), nullable=True)      # succeeded | failed | unknown
    fix_rule_created     = Column(Boolean, default=False, nullable=True)
    lessons_learned      = Column(Text, nullable=True)
    created_at           = Column(DateTime, default=_now, nullable=False)


# ── fix rules ──────────────────────────────────────────────────────────────────
class FixRule(Base):
    __tablename__ = "shdp_fix_rules"

    id                   = Column(NVARCHAR(36), primary_key=True, default=_uuid)
    pipeline_name        = Column(NVARCHAR(255), default="*", nullable=False)  # '*' = all pipelines
    error_category       = Column(NVARCHAR(50), nullable=False)
    error_pattern        = Column(JSONColumn, nullable=True)         # list of {field, operator, value}
    fix_strategy         = Column(NVARCHAR(100), nullable=False)
    fix_parameters       = Column(JSONColumn, nullable=True)         # dict of parameters for the fix
    confidence_threshold = Column(Float, default=0.7, nullable=True)
    auto_approve         = Column(Boolean, default=False, nullable=False)
    created_by           = Column(NVARCHAR(255), nullable=True)
    times_applied        = Column(Integer, default=0, nullable=False)
    times_succeeded      = Column(Integer, default=0, nullable=False)
    is_active            = Column(Boolean, default=True, nullable=False)
    created_at           = Column(DateTime, default=_now, nullable=False)
    updated_at           = Column(DateTime, default=_now, onupdate=_now, nullable=False)


# ── strategy library ──────────────────────────────────────────────────────────
class StrategyLibrary(Base):
    """
    Persists novel fix strategies negotiated via Chat HIL so they can be
    hot-registered into STRATEGY_HANDLERS at startup and reused for future incidents.
    Guarantee 2: once a strategy is approved it is never lost.
    """
    __tablename__ = "shdp_strategy_library"

    id                = Column(NVARCHAR(36), primary_key=True, default=_uuid)
    strategy_name     = Column(NVARCHAR(100), nullable=False)        # snake_case key
    description       = Column(Text, nullable=True)
    fix_steps         = Column(JSONColumn, nullable=True)            # ordered list of steps
    fix_instructions  = Column(Text, nullable=True)
    error_category    = Column(NVARCHAR(50), nullable=True)
    pipeline_name     = Column(NVARCHAR(255), nullable=True)         # '*' = any pipeline
    source_incident_id = Column(NVARCHAR(36), nullable=True)         # incident that coined it
    created_by        = Column(NVARCHAR(255), nullable=True)
    times_applied     = Column(Integer, default=0, nullable=False)
    times_succeeded   = Column(Integer, default=0, nullable=False)
    is_active         = Column(Boolean, default=True, nullable=False)
    created_at        = Column(DateTime, default=_now, nullable=False)
    updated_at        = Column(DateTime, default=_now, onupdate=_now, nullable=False)


# ── notifications ─────────────────────────────────────────────────────────────
class Notification(Base):
    __tablename__ = "shdp_notifications"

    id          = Column(NVARCHAR(36), primary_key=True, default=_uuid)
    incident_id = Column(NVARCHAR(36), nullable=False)
    message     = Column(NVARCHAR(500), nullable=False)
    is_read     = Column(Boolean, default=False, nullable=False)
    created_at  = Column(DateTime, default=_now, nullable=False)

    incident = relationship(
        "Incident", back_populates="notifications",
        primaryjoin="Notification.incident_id == Incident.id",
        foreign_keys="[Notification.incident_id]",
    )
