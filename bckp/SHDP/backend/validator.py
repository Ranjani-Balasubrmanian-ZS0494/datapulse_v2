"""
validator.py
------------
Pre-validation layer for incoming data rows.
Detects delimiter conflicts and BIT datatype issues before
they reach the pipeline.
"""
import logging
from typing import Any

logger = logging.getLogger(__name__)


class DataValidator:

    @staticmethod
    def validate_row(row: list, schema: list) -> dict:
        """
        Check if column count matches schema.
        Returns: {valid, issue_type, affected_columns, raw_row}
        """
        if len(row) != len(schema):
            return {
                "valid": False,
                "issue_type": "delimiter_conflict",
                "affected_columns": schema,
                "raw_row": row,
                "detail": (
                    f"Expected {len(schema)} columns, got {len(row)}. "
                    "Likely a delimiter inside a data value."
                ),
            }
        return {"valid": True, "issue_type": None, "affected_columns": [], "raw_row": row}

    @staticmethod
    def validate_bit_field(value: Any, field_name: str) -> dict:
        """
        Validate a BIT field value (only 0, 1, NULL allowed).

        Scenario A: multiple valid digits (e.g. '10') → AMBIGUOUS → escalate HIL
        Scenario B: exactly 1 valid digit, some invalid (e.g. '20') → AUTO_HEAL
        Scenario C: no valid digits (e.g. '25') → REJECT → quarantine

        Returns: {action: AUTO_HEAL|AMBIGUOUS|REJECT, corrected_value, reasoning}
        """
        if value is None or str(value).strip() == "":
            return {
                "action": "PASS",
                "corrected_value": None,
                "reasoning": "NULL is a valid BIT value.",
            }

        s = str(value).strip()
        valid_digits   = [c for c in s if c in ("0", "1")]
        invalid_digits = [c for c in s if c not in ("0", "1")]

        if not invalid_digits:
            # All digits are valid — but check for ambiguity
            if len(valid_digits) > 1:
                return {
                    "action": "AMBIGUOUS",
                    "corrected_value": None,
                    "reasoning": (
                        f"Field '{field_name}': value '{value}' contains multiple valid BIT digits "
                        f"({valid_digits}). Business rule required to resolve ambiguity."
                    ),
                }
            return {
                "action": "PASS",
                "corrected_value": valid_digits[0] if valid_digits else None,
                "reasoning": "Single valid BIT digit — no change needed.",
            }

        if len(valid_digits) == 1:
            return {
                "action": "AUTO_HEAL",
                "corrected_value": valid_digits[0],
                "reasoning": (
                    f"Field '{field_name}': value '{value}' — stripped invalid digits "
                    f"{invalid_digits}, retained valid digit '{valid_digits[0]}'."
                ),
            }

        if len(valid_digits) > 1:
            return {
                "action": "AMBIGUOUS",
                "corrected_value": None,
                "reasoning": (
                    f"Field '{field_name}': value '{value}' — multiple valid digits found "
                    f"({valid_digits}) alongside invalid digits ({invalid_digits}). "
                    "Escalating to engineer for business rule."
                ),
            }

        # No valid digits at all
        return {
            "action": "REJECT",
            "corrected_value": None,
            "reasoning": (
                f"Field '{field_name}': value '{value}' — no valid BIT digits (0 or 1) found. "
                "Row will be quarantined and NULL stored."
            ),
        }

    @staticmethod
    def validate_batch(
        rows: list[list],
        schema: list[str],
        bit_fields: list[str] | None = None,
    ) -> dict:
        """
        Run validate_row and validate_bit_field on all rows.
        Auto-heals BIT Scenario B in-place (no quarantine created).
        Groups errors by issue_type.

        Returns: {good_rows, bad_rows, auto_healed_rows, error_summary}
        """
        bit_fields = bit_fields or []
        good_rows        = []
        bad_rows         = []
        auto_healed_rows = []
        error_summary    = {}

        for idx, row in enumerate(rows):
            row_result = DataValidator.validate_row(row, schema)

            if not row_result["valid"]:
                issue = row_result["issue_type"]
                error_summary[issue] = error_summary.get(issue, 0) + 1
                bad_rows.append({
                    "row_index":    idx,
                    "issue_type":   issue,
                    "field_name":   None,
                    "raw_row":      row,
                    "detail":       row_result.get("detail", ""),
                    "action":       "QUARANTINE",
                })
                continue

            # Row structure is valid — check BIT fields
            bit_issues = []
            healed_row = list(row)
            row_quarantined = False

            for field_name in bit_fields:
                if field_name not in schema:
                    continue
                col_idx = schema.index(field_name)
                if col_idx >= len(row):
                    continue

                bit_result = DataValidator.validate_bit_field(row[col_idx], field_name)

                if bit_result["action"] == "PASS":
                    continue

                if bit_result["action"] == "AUTO_HEAL":
                    # Scenario B — fix silently, no quarantine
                    healed_row[col_idx] = bit_result["corrected_value"]
                    bit_issues.append(bit_result)

                elif bit_result["action"] in ("AMBIGUOUS", "REJECT"):
                    issue_key = f"bit_{bit_result['action'].lower()}"
                    error_summary[issue_key] = error_summary.get(issue_key, 0) + 1
                    bad_rows.append({
                        "row_index":  idx,
                        "issue_type": issue_key,
                        "field_name": field_name,
                        "raw_row":    row,
                        "detail":     bit_result["reasoning"],
                        "action":     bit_result["action"],
                    })
                    row_quarantined = True
                    break

            if row_quarantined:
                continue

            if bit_issues:
                auto_healed_rows.append({
                    "row_index":  idx,
                    "healed_row": healed_row,
                    "healings":   bit_issues,
                })
                good_rows.append(healed_row)
            else:
                good_rows.append(row)

        return {
            "good_rows":        good_rows,
            "bad_rows":         bad_rows,
            "auto_healed_rows": auto_healed_rows,
            "error_summary":    error_summary,
        }
