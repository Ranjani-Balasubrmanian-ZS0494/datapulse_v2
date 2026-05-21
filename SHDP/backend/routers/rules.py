"""
routers/rules.py
----------------
CRUD endpoints for Fix Rules — auto-fix rules that bypass HIL for known patterns.
"""
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from typing import Optional

from database import get_db
from models import FixRule
from fix_rules import FixRulesEngine

router = APIRouter(prefix="/rules", tags=["rules"])


class RuleCreate(BaseModel):
    pipeline_name:        str = "*"
    error_category:       str
    error_pattern:        Optional[list] = None   # JSON conditions
    fix_strategy:         str
    fix_parameters:       Optional[dict] = None
    confidence_threshold: float = 0.7
    auto_approve:         bool  = False
    created_by:           str


class RuleUpdate(BaseModel):
    pipeline_name:        Optional[str]   = None
    error_pattern:        Optional[list]  = None
    fix_strategy:         Optional[str]   = None
    fix_parameters:       Optional[dict]  = None
    confidence_threshold: Optional[float] = None
    auto_approve:         Optional[bool]  = None
    is_active:            Optional[bool]  = None


def _serialize(rule: FixRule) -> dict:
    applied   = rule.times_applied or 0
    succeeded = rule.times_succeeded or 0
    return {
        "id":                   rule.id,
        "pipeline_name":        rule.pipeline_name,
        "error_category":       rule.error_category,
        "error_pattern":        rule.error_pattern,
        "fix_strategy":         rule.fix_strategy,
        "fix_parameters":       rule.fix_parameters,
        "confidence_threshold": rule.confidence_threshold,
        "auto_approve":         rule.auto_approve,
        "created_by":           rule.created_by,
        "times_applied":        applied,
        "times_succeeded":      succeeded,
        "success_rate":         round(succeeded / applied, 2) if applied > 0 else None,
        "is_active":            rule.is_active,
        "created_at":           rule.created_at.isoformat() if rule.created_at else None,
        "updated_at":           rule.updated_at.isoformat() if rule.updated_at else None,
    }


@router.get("")
def list_rules(db: Session = Depends(get_db)):
    rules = db.query(FixRule).order_by(FixRule.created_at.desc()).all()
    return [_serialize(r) for r in rules]


@router.post("", status_code=201)
def create_rule(body: RuleCreate, db: Session = Depends(get_db)):
    rule = FixRulesEngine.create_rule(body.model_dump(), body.created_by, db)
    return _serialize(rule)


@router.put("/{rule_id}")
def update_rule(rule_id: str, body: RuleUpdate, db: Session = Depends(get_db)):
    rule = db.query(FixRule).filter(FixRule.id == rule_id).first()
    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found")

    updates = body.model_dump(exclude_none=True)
    for key, val in updates.items():
        setattr(rule, key, val)
    rule.updated_at = datetime.now(timezone.utc)
    db.commit()
    return _serialize(rule)


@router.delete("/{rule_id}", status_code=204)
def delete_rule(rule_id: str, db: Session = Depends(get_db)):
    rule = db.query(FixRule).filter(FixRule.id == rule_id).first()
    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found")
    rule.is_active  = False
    rule.updated_at = datetime.now(timezone.utc)
    db.commit()


@router.get("/{rule_id}/health")
def rule_health(rule_id: str, db: Session = Depends(get_db)):
    return FixRulesEngine.evaluate_rule_health(rule_id, db)
