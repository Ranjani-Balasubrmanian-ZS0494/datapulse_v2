"""
fix_rules.py
------------
Fix Rules Engine — checks if a matching auto-fix rule exists for an incident.
If found with auto_approve=True, the fix executes without HIL.
Rules can be created by engineers from the ChatHIL UI or manually via /rules.
"""
import json
import logging
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from models import FixRule

logger = logging.getLogger(__name__)


class FixRulesEngine:

    @staticmethod
    def check_rules(incident, db: Session) -> FixRule | None:
        """
        Query shdp_fix_rules for a matching rule.
        Match on: pipeline_name (exact or '*') + error_category + error_pattern conditions.
        Returns the first matching active rule, or None.
        """
        try:
            rules = (
                db.query(FixRule)
                .filter(
                    FixRule.is_active == True,
                    FixRule.error_category == (incident.rca_error_category or "unknown"),
                )
                .order_by(FixRule.created_at.desc())
                .all()
            )

            for rule in rules:
                # pipeline_name match: '*' matches all, else exact
                if rule.pipeline_name != "*" and rule.pipeline_name != incident.pipeline_name:
                    continue

                # Check error_pattern conditions if defined
                if rule.error_pattern:
                    conditions = rule.error_pattern
                    if isinstance(conditions, list):
                        matched = FixRulesEngine._check_conditions(incident, conditions)
                        if not matched:
                            continue

                # Check confidence threshold
                if rule.confidence_threshold and (incident.rca_confidence or 0) < rule.confidence_threshold:
                    continue

                logger.info(f"FixRulesEngine: matched rule {rule.id} for incident {incident.id}")
                return rule

            return None
        except Exception as exc:
            logger.warning(f"FixRulesEngine.check_rules failed: {exc}")
            return None

    @staticmethod
    def _check_conditions(incident, conditions: list) -> bool:
        """Evaluate JSON conditions against incident fields."""
        field_map = {
            "error_message":   incident.error_message or "",
            "error_code":      incident.error_code or "",
            "pipeline_name":   incident.pipeline_name or "",
            "error_category":  incident.rca_error_category or "",
        }

        for condition in conditions:
            field    = condition.get("field", "")
            operator = condition.get("operator", "contains")
            value    = condition.get("value", "")
            actual   = field_map.get(field, "")

            if operator == "contains":
                if value.lower() not in actual.lower():
                    return False
            elif operator == "equals":
                if actual.lower() != value.lower():
                    return False
            elif operator == "starts_with":
                if not actual.lower().startswith(value.lower()):
                    return False

        return True

    @staticmethod
    def apply_rule(incident, rule: FixRule, db: Session):
        """
        Apply a matching rule: set the fix strategy from the rule and
        update the incident. The caller (fix_executor) will then execute.
        """
        try:
            incident.fix_strategy     = rule.fix_strategy
            incident.fix_instructions = (
                f"Auto-applied by fix rule '{rule.id}' "
                f"(created by {rule.created_by})."
            )
            if rule.fix_parameters:
                params = rule.fix_parameters
                if isinstance(params, dict):
                    incident.fix_steps = [f"{k}: {v}" for k, v in params.items()]

            rule.times_applied = (rule.times_applied or 0) + 1
            rule.updated_at    = datetime.now(timezone.utc)
            db.commit()
            logger.info(f"FixRulesEngine: applied rule {rule.id} to incident {incident.id}")
        except Exception as exc:
            logger.warning(f"FixRulesEngine.apply_rule failed: {exc}")

    @staticmethod
    def record_outcome(rule: FixRule, succeeded: bool, db: Session):
        """Increment success/failure counters on the rule."""
        try:
            if succeeded:
                rule.times_succeeded = (rule.times_succeeded or 0) + 1
            rule.updated_at = datetime.now(timezone.utc)
            db.commit()
        except Exception as exc:
            logger.warning(f"FixRulesEngine.record_outcome failed: {exc}")

    @staticmethod
    def create_rule(rule_data: dict, engineer_email: str, db: Session) -> FixRule:
        """Create a new fix rule."""
        rule = FixRule(
            pipeline_name=rule_data.get("pipeline_name", "*"),
            error_category=rule_data.get("error_category", "unknown"),
            error_pattern=rule_data.get("error_pattern"),
            fix_strategy=rule_data.get("fix_strategy", "manual_intervention"),
            fix_parameters=rule_data.get("fix_parameters"),
            confidence_threshold=rule_data.get("confidence_threshold", 0.7),
            auto_approve=rule_data.get("auto_approve", False),
            created_by=engineer_email,
            times_applied=0,
            times_succeeded=0,
            is_active=True,
        )
        db.add(rule)
        db.commit()
        db.refresh(rule)
        logger.info(f"FixRulesEngine: created rule {rule.id} by {engineer_email}")
        return rule

    @staticmethod
    def evaluate_rule_health(rule_id: str, db: Session) -> dict:
        """Calculate success rate and flag unreliable rules."""
        rule = db.query(FixRule).filter(FixRule.id == rule_id).first()
        if not rule:
            return {"error": "Rule not found"}

        applied   = rule.times_applied or 0
        succeeded = rule.times_succeeded or 0
        rate      = (succeeded / applied) if applied > 0 else None
        reliable  = rate is None or rate >= 0.70

        if not reliable and rule.is_active:
            logger.warning(
                f"FixRule {rule.id} has low success rate ({rate:.0%}) — flagging as unreliable."
            )

        return {
            "rule_id":       rule.id,
            "times_applied": applied,
            "times_succeeded": succeeded,
            "success_rate":  rate,
            "is_reliable":   reliable,
            "is_active":     rule.is_active,
        }
