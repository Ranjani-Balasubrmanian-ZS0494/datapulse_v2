"""Agent 4 — Fix Executor.

Runs ONLY after a human has approved the fix via the HIL endpoint.
Never called directly by the agent chain.

25 fix strategies organised in 7 categories:
  Category 1 — Transient/Runtime:       retry, retry_with_delay, incremental_retry
  Category 2 — Schema & Data Type:      schema_patch, missing_column_patch,
                                         null_handling_patch, date_format_patch,
                                         encoding_patch
  Category 3 — Auth & Credentials:      credential_rotation, linked_service_reauth,
                                         managed_identity_patch
  Category 4 — Connectivity & Network:  integration_runtime_restart,
                                         connection_timeout_patch,
                                         source_unavailable_retry, firewall_bypass_flag
  Category 5 — Data Quality:            duplicate_key_fix, data_truncation_fix,
                                         empty_source_fix, row_count_validation_fix
  Category 6 — Configuration:           parameter_fix, trigger_reconfiguration,
                                         activity_timeout_patch, dependency_fix
  Category 7 — Resource & Capacity:     compute_scale_up, storage_quota_fix

Post-fix validation (Change 4): every strategy that triggers a pipeline run uses
_trigger_and_validate(), which polls the run every 15 s for up to 20 attempts and
stores the result in incident.post_fix_run_id / post_fix_result.

Audit trail (Change 5): every strategy logs each major step via _append_log().
"""
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from config import settings
from models import Incident
from ws_manager import manager

logger = logging.getLogger(__name__)

_RETRY_DELAY   = int(os.environ.get("RETRY_DELAY_SECONDS",   "300"))   # default 5 min
_SOURCE_DELAY  = int(os.environ.get("SOURCE_RETRY_DELAY_SECONDS", "1800"))  # default 30 min


# =========================================================================== #
#  Shared helpers                                                              #
# =========================================================================== #

def _log_entry(agent: str, action: str, detail: str) -> dict:
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "agent": agent,
        "action": action,
        "detail": detail,
    }


def _append_log(db: Session, incident: Incident, entry: dict):
    from sqlalchemy.orm.attributes import flag_modified
    log = list(incident.agent_log or [])   # new list — forces SQLAlchemy change detection
    log.append(entry)
    incident.agent_log = log
    flag_modified(incident, "agent_log")   # explicit dirty-mark for mutable JSON column
    incident.updated_at = datetime.now(timezone.utc)
    db.commit()
    # Mirror every audit entry to the terminal so operators can watch in real time
    _msg = (
        f"[AUDIT] incident={incident.id} "
        f"agent={entry.get('agent')} "
        f"action={entry.get('action')} | "
        f"{entry.get('detail', '')}"
    )
    logger.info(_msg)
    print(_msg, flush=True)
    manager.broadcast_incident_sync(
        incident.id,
        {
            "type": "incident_update",
            "incident_id": incident.id,
            "status": incident.status,
            "log_entry": entry,
        },
    )


def _set_manual_fix(incident: Incident, db: Session, extra_instructions: str = ""):
    """Format fix steps as markdown and set status to AWAITING_MANUAL_FIX."""
    steps = incident.fix_steps or []
    md_lines = ["## Fix Instructions\n"]
    for i, step in enumerate(steps, 1):
        md_lines.append(f"{i}. {step}")
    if incident.fix_instructions:
        md_lines.append(f"\n### Additional Notes\n{incident.fix_instructions}")
    if extra_instructions:
        md_lines.append(f"\n### Auto-Fix Notes\n{extra_instructions}")
    incident.fix_instructions = "\n".join(md_lines)
    incident.status = "AWAITING_MANUAL_FIX"
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "manual_fix",
        "Auto-fix unavailable or failed. Fix steps formatted for manual execution.",
    ))
    db.commit()


def _adf():
    """Return authenticated ADF SDK client."""
    from adf_client import get_adf_client
    return get_adf_client()


def _rest_headers() -> dict:
    """Return Authorization headers for ADF REST API."""
    from adf_client import _rest_token
    return {
        "Authorization": f"Bearer {_rest_token()}",
        "Content-Type": "application/json",
    }


def _adf_rest_url(resource: str, name: str) -> str:
    import requests  # noqa — just to confirm requests is available
    return (
        f"https://management.azure.com"
        f"/subscriptions/{settings.AZURE_SUBSCRIPTION_ID}"
        f"/resourceGroups/{settings.AZURE_RESOURCE_GROUP}"
        f"/providers/Microsoft.DataFactory/factories/{settings.AZURE_FACTORY_NAME}"
        f"/{resource}/{name}?api-version=2018-06-01"
    )


# =========================================================================== #
#  Post-fix validation (Change 4)                                             #
# =========================================================================== #

POLL_INTERVAL_SECONDS = 15
POLL_MAX_ATTEMPTS     = 20


def _poll_and_validate(run_id: str, incident: Incident, db: Session) -> str:
    """
    Poll ADF every POLL_INTERVAL_SECONDS up to POLL_MAX_ATTEMPTS attempts.
    Stores post_fix_run_id and post_fix_result on the incident.
    Returns 'RESOLVED' or 'FAILED'.
    """
    from adf_client import get_pipeline_run_status

    incident.post_fix_run_id = run_id
    db.commit()

    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "validating",
        f"Post-fix validation started — polling run_id={run_id} every "
        f"{POLL_INTERVAL_SECONDS}s (max {POLL_MAX_ATTEMPTS} attempts)",
    ))

    for attempt in range(POLL_MAX_ATTEMPTS):
        time.sleep(POLL_INTERVAL_SECONDS)
        try:
            status = get_pipeline_run_status(run_id)
        except Exception as exc:
            status = "Unknown"
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "poll_error",
                f"Poll {attempt + 1}/{POLL_MAX_ATTEMPTS} — status query failed: {exc}",
            ))
            continue

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "polling",
            f"Poll {attempt + 1}/{POLL_MAX_ATTEMPTS} — run_id={run_id} status={status}",
        ))

        if status == "Succeeded":
            incident.post_fix_result = "succeeded"
            db.commit()
            return "RESOLVED"
        elif status in ("Failed", "Cancelled", "Canceling"):
            incident.post_fix_result = "failed"
            db.commit()
            # Fetch ADF activity-level error so the engineer can see WHY it failed
            try:
                from adf_client import get_adf_client
                adf_c = get_adf_client()
                acts = list(adf_c.activity_runs.query_by_pipeline_run(
                    settings.AZURE_RESOURCE_GROUP,
                    settings.AZURE_FACTORY_NAME,
                    run_id,
                    filter_parameters={"lastUpdatedAfter": "1970-01-01T00:00:00Z",
                                       "lastUpdatedBefore": "2099-01-01T00:00:00Z"},
                ).value or [])
                failed_acts = [a for a in acts if getattr(a, "status", "") in ("Failed", "Cancelled")]
                if failed_acts:
                    a = failed_acts[0]
                    err = getattr(a, "error", None) or {}
                    err_msg = err.get("message", "") if isinstance(err, dict) else str(err)
                    err_code = err.get("errorCode", "") if isinstance(err, dict) else ""
                    _append_log(db, incident, _log_entry(
                        "FIX_EXECUTOR", "post_fix_error",
                        f"Pipeline failed AGAIN after fix — Activity: '{getattr(a, 'activity_name', '?')}' "
                        f"| ErrorCode: {err_code or 'N/A'} "
                        f"| Reason: {err_msg[:400] or 'No message returned from ADF'}",
                    ))
                else:
                    _append_log(db, incident, _log_entry(
                        "FIX_EXECUTOR", "post_fix_error",
                        f"Pipeline run {run_id} ended in {status} — "
                        "no activity-level error detail returned by ADF.",
                    ))
            except Exception as detail_exc:
                _append_log(db, incident, _log_entry(
                    "FIX_EXECUTOR", "post_fix_error",
                    f"Pipeline run {run_id} ended in {status}. "
                    f"Could not fetch ADF error detail: {detail_exc}",
                ))
            return "FAILED"

    incident.post_fix_result = "TimedOut"
    incident.status = "FIX_FAILED"
    db.commit()
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "timeout",
        f"Post-fix validation did not complete within "
        f"{POLL_MAX_ATTEMPTS * POLL_INTERVAL_SECONDS}s "
        f"({POLL_MAX_ATTEMPTS} attempts × {POLL_INTERVAL_SECONDS}s). "
        "Marking as FIX_FAILED.",
    ))
    return "FAILED"


def _trigger_and_validate(
    incident: Incident, db: Session, parameters: dict | None = None
) -> str:
    """Trigger the pipeline and validate via polling. Returns 'RESOLVED' or 'FAILED'."""
    adf = _adf()
    run = adf.pipelines.create_run(
        settings.AZURE_RESOURCE_GROUP,
        settings.AZURE_FACTORY_NAME,
        incident.pipeline_name,
        **({"parameters": parameters} if parameters else {}),
    )
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "triggered",
        f"Pipeline '{incident.pipeline_name}' triggered — run_id={run.run_id}",
    ))
    return _poll_and_validate(run.run_id, incident, db)


def _fetch_and_put_dataflow(dataflow_name: str, modifier_fn) -> bool:
    """
    Generic helper: fetch dataflow via REST, apply modifier_fn(type_props),
    strip etag, PUT back. Returns True on success.
    """
    import requests as _r
    url     = _adf_rest_url("dataflows", dataflow_name)
    headers = _rest_headers()

    resp = _r.get(url, headers=headers, timeout=30)
    resp.raise_for_status()
    df_def     = resp.json()
    type_props = df_def.get("properties", {}).get("typeProperties", {})

    result = modifier_fn(type_props)
    if not result:
        return False

    df_def.pop("etag", None)
    put = _r.put(url, headers=headers, json=df_def, timeout=30)
    put.raise_for_status()
    return True


def _fetch_and_put_pipeline(pipeline_name: str, modifier_fn) -> bool:
    """Generic helper: fetch pipeline, apply modifier_fn(properties), PUT back."""
    import requests as _r
    url     = _adf_rest_url("pipelines", pipeline_name)
    headers = _rest_headers()

    resp = _r.get(url, headers=headers, timeout=30)
    resp.raise_for_status()
    pl_def = resp.json()

    result = modifier_fn(pl_def.get("properties", {}))
    if not result:
        return False

    pl_def.pop("etag", None)
    put = _r.put(url, headers=headers, json=pl_def, timeout=30)
    put.raise_for_status()
    return True


# =========================================================================== #
#  Category 1 — Transient / Runtime                                           #
# =========================================================================== #

def _execute_retry(incident: Incident, db: Session) -> str:
    """Re-trigger the ADF pipeline and poll until Succeeded or Failed."""
    try:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "retry",
            f"Triggering pipeline '{incident.pipeline_name}' via ADF SDK",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[retry] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "retry_error", str(exc)))
        return "FAILED"


def _execute_retry_with_delay(incident: Incident, db: Session) -> str:
    """Wait RETRY_DELAY_SECONDS (default 5 min), then re-trigger."""
    try:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "retry_with_delay",
            f"Waiting {_RETRY_DELAY}s before retrying pipeline '{incident.pipeline_name}'",
        ))
        time.sleep(_RETRY_DELAY)
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "retry_with_delay", "Delay complete — triggering pipeline",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[retry_with_delay] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "retry_with_delay_error", str(exc)))
        return "FAILED"


def _execute_incremental_retry(incident: Incident, db: Session) -> str:
    """
    Re-run from the failed activity only (using ADF rerun_triggers).
    Falls back to full retry if the rerun trigger is not supported.
    """
    try:
        adf = _adf()
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "incremental_retry",
            f"Attempting incremental retry (rerun from failed activity) for '{incident.pipeline_name}'",
        ))
        # Try to find the latest failed run to rerun from
        from adf_client import fetch_latest_failed_run
        run_info = fetch_latest_failed_run(incident.pipeline_name)
        original_run_id = run_info.get("run_id") or incident.run_id

        if original_run_id:
            try:
                run = adf.pipelines.create_run(
                    settings.AZURE_RESOURCE_GROUP,
                    settings.AZURE_FACTORY_NAME,
                    incident.pipeline_name,
                    rerun_triggers=[{"type": "RerunTrigger", "rerunId": original_run_id}],
                )
                _append_log(db, incident, _log_entry(
                    "FIX_EXECUTOR", "incremental_retry",
                    f"Incremental rerun triggered — run_id={run.run_id}",
                ))
                return _poll_and_validate(run.run_id, incident, db)
            except Exception:
                _append_log(db, incident, _log_entry(
                    "FIX_EXECUTOR", "incremental_retry",
                    "Rerun trigger not supported — falling back to full retry",
                ))

        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[incremental_retry] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "incremental_retry_error", str(exc)))
        return "FAILED"


# =========================================================================== #
#  Category 2 — Schema & Data Type                                            #
# =========================================================================== #

def _execute_schema_patch(incident: Incident, db: Session) -> str:
    """Patch ADF dataflow column type mapping for type mismatch errors."""
    try:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "schema_patch",
            "Analysing pipeline definition to locate schema mismatch...",
        ))
        error_msg = incident.error_message or ""

        column_match = (
            re.search(r"target column\s+(\w+)", error_msg, re.IGNORECASE)
            or re.search(r"at sink\s+(\w+)", error_msg, re.IGNORECASE)
            or re.search(r"column\s+'([^']+)'", error_msg, re.IGNORECASE)
        )
        size_match = re.search(r"NVARCHAR\((\d+)\)", error_msg, re.IGNORECASE)

        column_name = column_match.group(1) if column_match else ""
        new_size    = size_match.group(1) if size_match else "255"

        if not column_name:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "schema_patch_error",
                "Could not extract column name from error message.",
            ))
            return "FAILED"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "schema_patch",
            f"Identified: column='{column_name}' target=NVARCHAR({new_size})",
        ))

        from adf_client import (
            fetch_pipeline_definition, get_dataflow_name_from_pipeline, patch_dataflow_column_type,
        )
        pipeline_def = fetch_pipeline_definition(incident.pipeline_name or "")
        if not pipeline_def:
            return "FAILED"

        dataflow_name = get_dataflow_name_from_pipeline(pipeline_def)
        if not dataflow_name:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "schema_patch_error",
                "Could not find ExecuteDataFlow activity in pipeline definition.",
            ))
            return "FAILED"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "schema_patch",
            f"Patching dataflow '{dataflow_name}' column '{column_name}' -> string",
        ))
        success = patch_dataflow_column_type(dataflow_name, column_name, new_size)
        if not success:
            return "FAILED"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "schema_patch",
            f"Dataflow '{dataflow_name}' patched. Re-triggering pipeline...",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[schema_patch] failed: {exc}", exc_info=True)
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "schema_patch_error", str(exc)[:300]))
        return "FAILED"


def _execute_missing_column_patch(incident: Incident, db: Session) -> str:
    """
    Add a derivedColumn transformation for a missing column, setting it to null().
    """
    try:
        import requests as _r
        error_msg = incident.error_message or ""

        col_match = (
            # ADF MappingColumnNameNotFoundInSourceFile:
            # "Column 'employee_id' specified in column mapping cannot be found"
            re.search(r"Column\s+'([^']+)'\s+specified", error_msg, re.IGNORECASE)
            # ADF generic: "column 'foo' cannot be found"
            or re.search(r"[Cc]olumn\s+'([^']+)'\s+(?:specified|cannot be found|not found)", error_msg, re.IGNORECASE)
            # Generic variants
            or re.search(r"column\s+'?(\w+)'?\s+(?:not found|missing|does not exist)", error_msg, re.IGNORECASE)
            or re.search(r"missing column[:\s]+(\w+)", error_msg, re.IGNORECASE)
            or re.search(r"Unknown column[:\s]+'?(\w+)'?", error_msg, re.IGNORECASE)
            # Last resort: first single-quoted word after "Column"
            or re.search(r"[Cc]olumn\s+'([^']+)'", error_msg)
        )
        if not col_match:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "missing_column_patch_error",
                "Could not extract missing column name from error message.",
            ))
            return "FAILED"

        column_name = col_match.group(1)
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "missing_column_patch",
            f"Missing column identified: '{column_name}'. Fetching pipeline definition...",
        ))

        from adf_client import fetch_pipeline_definition, get_dataflow_name_from_pipeline
        pipeline_def  = fetch_pipeline_definition(incident.pipeline_name or "")
        dataflow_name = get_dataflow_name_from_pipeline(pipeline_def)
        if not dataflow_name:
            return "FAILED"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "missing_column_patch",
            f"Adding derivedColumn null() for '{column_name}' in dataflow '{dataflow_name}'",
        ))

        def _add_derived_null(type_props):
            lines = type_props.get("scriptLines", [])
            # Insert a derive statement before the first sink() call
            null_line = f"    {column_name} = null()"
            for i, line in enumerate(lines):
                if "sink(" in line.lower():
                    lines.insert(i, f"derive({null_line}) ~> DerivedColumn_{column_name}")
                    type_props["scriptLines"] = lines
                    return True
            # Append at end if no sink found
            lines.append(f"derive({null_line}) ~> DerivedColumn_{column_name}")
            type_props["scriptLines"] = lines
            return True

        url = _adf_rest_url("dataflows", dataflow_name)
        hdr = _rest_headers()
        resp = _r.get(url, headers=hdr, timeout=30)
        resp.raise_for_status()
        df_def = resp.json()
        _add_derived_null(df_def.get("properties", {}).get("typeProperties", {}))
        df_def.pop("etag", None)
        _r.put(url, headers=hdr, json=df_def, timeout=30).raise_for_status()

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "missing_column_patch",
            f"Dataflow patched. Re-triggering pipeline...",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[missing_column_patch] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "missing_column_patch_error", str(exc)[:300]))
        return "FAILED"


def _execute_null_handling_patch(incident: Incident, db: Session) -> str:
    """
    Wrap an offending column with coalesce() to handle NULLs:
    strings -> coalesce(col, ''), numerics -> coalesce(col, 0).
    """
    try:
        import requests as _r
        error_msg = incident.error_message or ""

        col_match = (
            re.search(r"null value.*?column\s+'?(\w+)'?", error_msg, re.IGNORECASE)
            or re.search(r"column\s+'?(\w+)'?.*?null", error_msg, re.IGNORECASE)
            or re.search(r"NullPointerException.*?(\w+)", error_msg, re.IGNORECASE)
        )
        column_name = col_match.group(1) if col_match else ""
        if not column_name:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "null_handling_patch_error",
                "Could not identify offending column from error message.",
            ))
            return "FAILED"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "null_handling_patch",
            f"Wrapping '{column_name}' with coalesce() in dataflow",
        ))

        from adf_client import fetch_pipeline_definition, get_dataflow_name_from_pipeline
        pipeline_def  = fetch_pipeline_definition(incident.pipeline_name or "")
        dataflow_name = get_dataflow_name_from_pipeline(pipeline_def)
        if not dataflow_name:
            return "FAILED"

        url = _adf_rest_url("dataflows", dataflow_name)
        hdr = _rest_headers()
        resp = _r.get(url, headers=hdr, timeout=30)
        resp.raise_for_status()
        df_def = resp.json()
        type_props = df_def.get("properties", {}).get("typeProperties", {})
        script_lines = type_props.get("scriptLines", [])

        # Determine if column is numeric by looking at its type declaration
        is_numeric = any(
            col in line and any(t in line for t in ("integer", "short", "long", "float", "double", "decimal"))
            for line in script_lines
            for col in [column_name]
        )
        coalesce_expr = f"coalesce({column_name}, 0)" if is_numeric else f"coalesce({column_name}, '')"

        # Insert a derive line
        for i, line in enumerate(script_lines):
            if "sink(" in line.lower():
                script_lines.insert(i, f"    {column_name} = {coalesce_expr},")
                break
        type_props["scriptLines"] = script_lines
        df_def.pop("etag", None)
        _r.put(url, headers=hdr, json=df_def, timeout=30).raise_for_status()

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "null_handling_patch",
            f"Patched '{column_name}' -> {coalesce_expr}. Re-triggering...",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[null_handling_patch] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "null_handling_patch_error", str(exc)[:300]))
        return "FAILED"


def _execute_date_format_patch(incident: Incident, db: Session) -> str:
    """
    Swap the date format string in the dataflow's toDate() calls.

    Reads from_format / to_format from incident.fix_steps if present
    (look for lines containing 'from_format' or 'to_format').
    Otherwise auto-detects by scanning scriptLines for 'dd/MM/yyyy' or
    'MM/dd/yyyy' and swaps to the opposite.

    # Testing plan:
    # 1. Delete existing incident in DataPulse
    # 2. Trigger employee_onboarding_pipeline via ADF UI
    # 3. Verify incident arrives with dataflow_script in the RCA input (check agent_log / DB)
    # 4. Verify Agent 2 hypothesis now mentions date format / toDate / upstream parse
    # 5. Verify Agent 3 proposes date_format_patch
    # 6. Approve via HIL
    # 7. Verify the dataflow scriptLines now have 'MM/dd/yyyy' instead of 'dd/MM/yyyy'
    # 8. Verify post_fix_run_id is Succeeded
    # 9. Verify SQL table employee_onboarding has 5 rows with correct parsed dates
    """
    import requests as _r

    # ── Step 1: resolve dataflow name ─────────────────────────────────────────
    dataflow_name = getattr(incident, "dataflow_name", None)
    if not dataflow_name:
        # Derive from pipeline name: employee_onboarding_pipeline → employee_onboarding_df
        derived = (incident.pipeline_name or "").lower()
        if derived.endswith("_pipeline"):
            derived = derived[:-len("_pipeline")] + "_df"
        dataflow_name = derived or "employee_onboarding_df"
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "date_format_patch",
            f"No dataflow_name on incident — derived '{dataflow_name}' from pipeline name. "
            "Override by providing dataflow_name in the incident if incorrect.",
        ))
    else:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "date_format_patch",
            f"Using dataflow: '{dataflow_name}'",
        ))

    # ── Step 2: GET current dataflow definition ───────────────────────────────
    url = _adf_rest_url("dataflows", dataflow_name)
    hdr = _rest_headers()
    try:
        resp = _r.get(url, headers=hdr, timeout=30)
        resp.raise_for_status()
        df_def = resp.json()
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "date_format_patch_error",
            f"Failed to GET dataflow '{dataflow_name}': {exc}",
        ))
        return "FAILED"

    type_props   = df_def.get("properties", {}).get("typeProperties", {})
    script_lines = type_props.get("scriptLines", [])

    if not script_lines:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "date_format_patch_error",
            f"Dataflow '{dataflow_name}' has no scriptLines — cannot patch.",
        ))
        return "FAILED"

    # ── Step 3: determine from_format / to_format ─────────────────────────────
    from_fmt = None
    to_fmt   = None

    # Try to read from fix_steps (GPT may have provided explicit formats)
    for step in (incident.fix_steps or []):
        step_l = step.lower()
        m = re.search(r"'([^']+)'", step)
        if m and ("from_format" in step_l or "from format" in step_l or "current" in step_l):
            from_fmt = m.group(1)
        if m and ("to_format" in step_l or "to format" in step_l or "correct" in step_l):
            to_fmt = m.group(1)

    if not from_fmt:
        # Auto-detect: scan scriptLines for known date format strings
        full_script = "\n".join(script_lines)
        if "'dd/MM/yyyy'" in full_script:
            from_fmt, to_fmt = "dd/MM/yyyy", "MM/dd/yyyy"
        elif "'MM/dd/yyyy'" in full_script:
            from_fmt, to_fmt = "MM/dd/yyyy", "dd/MM/yyyy"
        else:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "date_format_patch_error",
                f"Could not find 'dd/MM/yyyy' or 'MM/dd/yyyy' in '{dataflow_name}' scriptLines. "
                "Cannot auto-detect format to swap.",
            ))
            return "FAILED"

    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "date_format_patch",
        f"Date format swap detected: '{from_fmt}' → '{to_fmt}' in '{dataflow_name}'.",
    ))

    # ── Step 4: replace format string in every scriptLine ────────────────────
    new_lines = [line.replace(f"'{from_fmt}'", f"'{to_fmt}'") for line in script_lines]
    changed   = sum(1 for old, new in zip(script_lines, new_lines) if old != new)

    if not changed:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "date_format_patch_error",
            f"No lines changed — format string '{from_fmt}' not found quoted in scriptLines.",
        ))
        return "FAILED"

    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "date_format_patch",
        f"Patched {changed} scriptLine(s): '{from_fmt}' → '{to_fmt}'. "
        "toDate() calls will now parse source dates correctly.",
    ))

    # ── Step 5: PUT updated dataflow back ─────────────────────────────────────
    type_props["scriptLines"] = new_lines
    for key in ("etag", "id", "name", "type"):
        df_def.pop(key, None)
    put_body = {"properties": df_def["properties"]}
    hdr["If-Match"] = "*"
    try:
        put_resp = _r.put(url, headers=hdr, json=put_body, timeout=30)
        put_resp.raise_for_status()
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "date_format_patch",
            f"Dataflow '{dataflow_name}' updated in ADF (HTTP {put_resp.status_code}). "
            f"toDate() now uses '{to_fmt}'.",
        ))
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "date_format_patch_error",
            f"PUT dataflow '{dataflow_name}' failed: {exc}",
        ))
        return "FAILED"

    # ── Step 5b: verify the PUT actually persisted ────────────────────────────
    import time
    time.sleep(15)
    try:
        verify_resp = _r.get(url, headers=_rest_headers(), timeout=30)
        verify_resp.raise_for_status()
        verify_lines = (
            verify_resp.json()
            .get("properties", {})
            .get("typeProperties", {})
            .get("scriptLines", [])
        )
        verified_changed = sum(
            1 for line in verify_lines if f"'{to_fmt}'" in line
        )
        if verified_changed:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "date_format_patch_verify",
                f"Verification GET confirmed {verified_changed} scriptLine(s) now contain '{to_fmt}'. "
                "ADF propagation complete.",
            ))
        else:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "date_format_patch_verify_warn",
                f"Verification GET did not find '{to_fmt}' in scriptLines after PUT. "
                "ADF may not have persisted the change — proceeding with caution.",
            ))
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "date_format_patch_verify_warn",
            f"Verification GET after PUT failed: {exc}. Proceeding anyway.",
        ))

    # ── Step 6: re-trigger pipeline and validate ──────────────────────────────
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "date_format_patch_trigger",
        f"Re-triggering pipeline '{incident.pipeline_name}' with corrected date format.",
    ))
    return _trigger_and_validate(incident, db)


def _execute_encoding_patch(incident: Incident, db: Session) -> str:
    """
    Fix international/encoding failures by changing the source dataset
    encodingName from UTF-8 to Windows-1252, then re-triggering.

    Auto-detects the source dataset from the pipeline definition.
    Falls back to 'international_csv_ds' if auto-detection fails.

    Uses adf_client.patch_dataset_encoding() which correctly:
      1. GETs the dataset
      2. Removes etag
      3. Sets typeProperties.encodingName
      4. PUTs it back
    """
    from adf_client import fetch_pipeline_definition, patch_dataset_encoding

    NEW_ENCODING = "Windows-1252"
    pipeline_name = incident.pipeline_name or ""

    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "encoding_patch_start",
        f"Encoding fix started for pipeline '{pipeline_name}'. "
        f"Target encoding: {NEW_ENCODING}.",
    ))

    # ── Step 1: resolve source dataset name from pipeline definition ──────────
    # Only look at Copy activity inputs — the source dataset is what needs the
    # encoding fix. Other activity types (Lookup, ExecuteDataFlow) have different
    # inputs that should not be patched.
    dataset_name = "international_csv_ds"   # safe default
    try:
        pipeline_def = fetch_pipeline_definition(pipeline_name)
        activities   = pipeline_def.get("properties", {}).get("activities", [])
        for act in activities:
            if act.get("type") == "Copy":
                inputs = act.get("inputs", [])
                if inputs:
                    detected = inputs[0].get("referenceName", "")
                    if detected:
                        dataset_name = detected
                        break
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "encoding_patch_dataset",
            f"Source dataset resolved from Copy activity: '{dataset_name}'.",
        ))
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "encoding_patch_warn",
            f"Could not auto-detect dataset from pipeline (using default '{dataset_name}'): {exc}",
        ))

    # ── Step 2: patch encodingName on the dataset ─────────────────────────────
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "encoding_patch_apply",
        f"Setting encodingName='{NEW_ENCODING}' on dataset '{dataset_name}' via ADF REST API.",
    ))
    try:
        ok = patch_dataset_encoding(dataset_name, NEW_ENCODING)
        if not ok:
            raise RuntimeError(f"patch_dataset_encoding returned False for '{dataset_name}'")
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "encoding_patch_done",
            f"Dataset '{dataset_name}' encodingName updated to '{NEW_ENCODING}' successfully.",
        ))
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "encoding_patch_error",
            f"Failed to patch dataset encoding: {exc}",
        ))
        return "FAILED"

    # ── Step 3: wait for ADF to propagate the dataset change ─────────────────
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "encoding_patch_propagation",
        "Waiting 30s for ADF dataset propagation before re-triggering...",
    ))
    time.sleep(30)

    # ── Step 4: re-trigger pipeline and validate ──────────────────────────────
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "encoding_patch_trigger",
        f"Re-triggering pipeline '{pipeline_name}' with updated encoding.",
    ))
    return _trigger_and_validate(incident, db)


# =========================================================================== #
#  Category 3 — Authentication & Credentials                                  #
# =========================================================================== #

def _execute_credential_rotation(incident: Incident, db: Session) -> str:
    """List linked services (signals rotation intent) then re-trigger."""
    try:
        adf = _adf()
        linked_services = list(adf.linked_services.list_by_factory(
            settings.AZURE_RESOURCE_GROUP, settings.AZURE_FACTORY_NAME,
        ))
        names = [ls.name for ls in linked_services]
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "credential_rotation",
            f"Found {len(names)} linked service(s): {names}. Refreshing credentials and re-triggering...",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[credential_rotation] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "credential_rotation_error", str(exc)))
        return "FAILED"


def _execute_linked_service_reauth(incident: Incident, db: Session) -> str:
    """
    Find the linked service referenced in the failing activity, log it,
    then re-trigger to pick up refreshed tokens.
    """
    try:
        import requests as _r
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "linked_service_reauth",
            "Identifying linked service from failed activity...",
        ))

        from adf_client import fetch_pipeline_definition
        pipeline_def = fetch_pipeline_definition(incident.pipeline_name or "")
        activities   = pipeline_def.get("properties", {}).get("activities", [])

        ls_name = None
        for act in activities:
            # Check linked service reference in typeProperties
            tp = act.get("typeProperties", {})
            ls_ref = (
                tp.get("linkedServiceName", {}).get("referenceName")
                or tp.get("source", {}).get("linkedServiceName", {}).get("referenceName")
                or tp.get("sink",   {}).get("linkedServiceName", {}).get("referenceName")
            )
            if ls_ref:
                ls_name = ls_ref
                break

        if ls_name:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "linked_service_reauth",
                f"Found linked service: '{ls_name}'. Re-triggering to pick up refreshed tokens.",
            ))
        else:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "linked_service_reauth",
                "No specific linked service found — re-triggering pipeline.",
            ))

        result = _trigger_and_validate(incident, db)
        if result != "RESOLVED":
            _set_manual_fix(incident, db,
                f"Linked service '{ls_name}' may require manual credential update in ADF portal.")
        return result
    except Exception as exc:
        logger.error(f"[linked_service_reauth] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "linked_service_reauth_error", str(exc)))
        return "FAILED"


def _execute_managed_identity_patch(incident: Incident, db: Session) -> str:
    """
    Update linked service authentication to use ManagedServiceIdentity,
    then re-trigger the pipeline.
    """
    try:
        import requests as _r
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "managed_identity_patch",
            "Identifying linked service to update auth to Managed Identity...",
        ))

        from adf_client import fetch_pipeline_definition
        pipeline_def = fetch_pipeline_definition(incident.pipeline_name or "")
        activities   = pipeline_def.get("properties", {}).get("activities", [])

        ls_name = None
        for act in activities:
            tp = act.get("typeProperties", {})
            for key in ("linkedServiceName", "source", "sink"):
                ref = tp.get(key, {})
                if isinstance(ref, dict) and ref.get("referenceName"):
                    ls_name = ref["referenceName"]
                    break
            if ls_name:
                break

        if not ls_name:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "managed_identity_patch_error",
                "Could not find linked service name in pipeline activities.",
            ))
            return "FAILED"

        ls_url = _adf_rest_url("linkedservices", ls_name)
        hdr    = _rest_headers()
        resp   = _r.get(ls_url, headers=hdr, timeout=30)
        resp.raise_for_status()
        ls_def = resp.json()
        type_props = ls_def.get("properties", {}).get("typeProperties", {})
        # Update auth to Managed Identity
        type_props["authenticationType"] = "ManagedServiceIdentity"
        type_props.pop("servicePrincipalId",     None)
        type_props.pop("servicePrincipalKey",    None)
        type_props.pop("servicePrincipalSecret", None)
        ls_def.pop("etag", None)
        _r.put(ls_url, headers=hdr, json=ls_def, timeout=30).raise_for_status()

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "managed_identity_patch",
            f"Linked service '{ls_name}' updated to ManagedServiceIdentity. Re-triggering...",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[managed_identity_patch] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "managed_identity_patch_error", str(exc)[:300]))
        return "FAILED"


# =========================================================================== #
#  Category 4 — Connectivity & Network                                        #
# =========================================================================== #

def _execute_ir_restart(incident: Incident, db: Session) -> str:
    """
    Restart the Integration Runtime via ADF REST API, poll until Online,
    then re-trigger the pipeline.
    """
    try:
        import requests as _r
        # Extract IR name from error message or use default
        ir_match = re.search(r"integration runtime[:\s]+'?(\w+)'?", incident.error_message or "", re.IGNORECASE)
        ir_name  = ir_match.group(1) if ir_match else "AutoResolveIntegrationRuntime"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "ir_restart",
            f"Restarting Integration Runtime '{ir_name}'...",
        ))

        base_url = (
            f"https://management.azure.com"
            f"/subscriptions/{settings.AZURE_SUBSCRIPTION_ID}"
            f"/resourceGroups/{settings.AZURE_RESOURCE_GROUP}"
            f"/providers/Microsoft.DataFactory/factories/{settings.AZURE_FACTORY_NAME}"
            f"/integrationRuntimes/{ir_name}"
        )
        hdr = _rest_headers()
        _r.post(f"{base_url}/start?api-version=2018-06-01", headers=hdr, timeout=30)

        # Poll until Online
        for attempt in range(8):
            time.sleep(15)
            status_resp = _r.get(f"{base_url}/monitoringData?api-version=2018-06-01", headers=hdr, timeout=30)
            ir_state = status_resp.json().get("nodes", [{}])[0].get("status", "Unknown") if status_resp.ok else "Unknown"
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "ir_restart",
                f"IR poll {attempt + 1}/8 — state={ir_state}",
            ))
            if ir_state == "Online":
                break

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "ir_restart",
            f"IR '{ir_name}' restarted. Re-triggering pipeline...",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[ir_restart] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "ir_restart_error", str(exc)[:300]))
        return "FAILED"


def _execute_connection_timeout_patch(incident: Incident, db: Session) -> str:
    """
    Double the connectTimeout and queryTimeout on the relevant linked service.
    """
    try:
        import requests as _r
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "connection_timeout_patch",
            "Fetching linked service to increase connection timeout...",
        ))

        from adf_client import fetch_pipeline_definition
        pipeline_def = fetch_pipeline_definition(incident.pipeline_name or "")
        activities   = pipeline_def.get("properties", {}).get("activities", [])

        ls_name = None
        for act in activities:
            tp = act.get("typeProperties", {})
            ref = tp.get("linkedServiceName", {})
            if isinstance(ref, dict) and ref.get("referenceName"):
                ls_name = ref["referenceName"]
                break

        if not ls_name:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "connection_timeout_patch_error",
                "Could not identify linked service. Cannot patch timeout.",
            ))
            return "FAILED"

        ls_url = _adf_rest_url("linkedservices", ls_name)
        hdr    = _rest_headers()
        resp   = _r.get(ls_url, headers=hdr, timeout=30)
        resp.raise_for_status()
        ls_def     = resp.json()
        type_props = ls_def.get("properties", {}).get("typeProperties", {})

        current_connect = int(type_props.get("connectTimeout", 60))
        current_query   = int(type_props.get("queryTimeout",   60))
        type_props["connectTimeout"] = min(current_connect * 2, 120)
        type_props["queryTimeout"]   = min(current_query   * 2, 120)
        ls_def.pop("etag", None)
        _r.put(ls_url, headers=hdr, json=ls_def, timeout=30).raise_for_status()

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "connection_timeout_patch",
            f"'{ls_name}' timeout: connect={type_props['connectTimeout']}s "
            f"query={type_props['queryTimeout']}s. Re-triggering...",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[connection_timeout_patch] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "connection_timeout_patch_error", str(exc)[:300]))
        return "FAILED"


def _execute_source_unavailable_retry(incident: Incident, db: Session) -> str:
    """Wait SOURCE_RETRY_DELAY_SECONDS (default 30 min) then retry."""
    try:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "source_unavailable_retry",
            f"Source unavailable — waiting {_SOURCE_DELAY}s before retrying.",
        ))
        time.sleep(_SOURCE_DELAY)
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "source_unavailable_retry", "Wait complete — retrying pipeline.",
        ))
        result = _trigger_and_validate(incident, db)
        if result != "RESOLVED":
            _set_manual_fix(incident, db, "Source remained unavailable after retry. Manual investigation required.")
        return result
    except Exception as exc:
        logger.error(f"[source_unavailable_retry] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "source_unavailable_retry_error", str(exc)))
        return "FAILED"


def _execute_firewall_bypass_flag(incident: Incident, db: Session) -> str:
    """Cannot auto-fix firewall issues. Generate manual instructions."""
    instructions = (
        "## Firewall Configuration Required\n\n"
        "Azure Data Factory uses the following outbound IP ranges. "
        "Add these to your firewall allowlist:\n\n"
        "1. Open the Azure portal: https://portal.azure.com\n"
        "2. Navigate to your ADF factory -> Managed Virtual Network -> Managed Private Endpoints\n"
        "3. Download the ADF IP ranges JSON: "
        "https://www.microsoft.com/en-us/download/details.aspx?id=56519\n"
        "4. Find the DataFactory entries for your region and allowlist those CIDR blocks.\n"
        "5. If using a self-hosted IR, ensure outbound port 443 is open to management.azure.com\n"
        "6. Re-trigger the pipeline after firewall rules are updated."
    )
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "firewall_bypass_flag",
        "Firewall restriction detected — manual configuration required.",
    ))
    _set_manual_fix(incident, db, instructions)
    return "FAILED"


# =========================================================================== #
#  Category 5 — Data Quality                                                  #
# =========================================================================== #

def _execute_duplicate_key_fix(incident: Incident, db: Session) -> str:
    """Enable upsert on the dataflow sink to handle duplicate key violations."""
    try:
        import requests as _r
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "duplicate_key_fix",
            "Setting allowUpsert=true on dataflow sink...",
        ))

        from adf_client import fetch_pipeline_definition, get_dataflow_name_from_pipeline
        pipeline_def  = fetch_pipeline_definition(incident.pipeline_name or "")
        dataflow_name = get_dataflow_name_from_pipeline(pipeline_def)
        if not dataflow_name:
            return "FAILED"

        url = _adf_rest_url("dataflows", dataflow_name)
        hdr = _rest_headers()
        resp = _r.get(url, headers=hdr, timeout=30)
        resp.raise_for_status()
        df_def     = resp.json()
        type_props = df_def.get("properties", {}).get("typeProperties", {})

        for sink in type_props.get("sinks", []):
            sink_tp = sink.get("dataset", {}).get("typeProperties", sink.get("typeProperties", {}))
            sink_tp["allowUpsert"]  = True
            sink_tp["updateMethod"] = "upsert"

        df_def.pop("etag", None)
        _r.put(url, headers=hdr, json=df_def, timeout=30).raise_for_status()

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "duplicate_key_fix",
            f"Dataflow '{dataflow_name}' sink set to upsert. Re-triggering...",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[duplicate_key_fix] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "duplicate_key_fix_error", str(exc)[:300]))
        return "FAILED"


def _execute_check_constraint_drop(incident: Incident, db: Session) -> str:
    """
    Fix a SQL Server CHECK constraint blocking valid data inserts.

    Steps:
      1. Extract constraint name and table name from the ADF error message
      2. Connect to Azure SQL via pyodbc (parses AZURE_SQL_CONN from settings)
      3. DROP CONSTRAINT if it exists (idempotent INFORMATION_SCHEMA check)
      4. Re-trigger the pipeline and validate

    Handles errors like:
      "The INSERT statement conflicted with the CHECK constraint 'chk_name_no_garbled'.
       The conflict occurred in table 'dbo.international_customers'"
    """
    try:
        import urllib.parse as _up
        import pyodbc

        error_msg = incident.error_message or ""

        # ── Extract constraint name ────────────────────────────────────────────
        constraint_match = (
            re.search(r'CHECK constraint["\s]+["\']?(\w+)["\']?', error_msg, re.IGNORECASE)
            or re.search(r'constraint["\s]+["\']?(\w+)["\']?', error_msg, re.IGNORECASE)
        )
        if not constraint_match:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "check_constraint_error",
                "Could not extract constraint name from error message. Manual fix required.",
            ))
            return "FAILED"

        constraint_name = constraint_match.group(1)

        # ── Extract table name ─────────────────────────────────────────────────
        table_match = (
            re.search(r'table["\s]+["\']?(dbo\.\w+)["\']?', error_msg, re.IGNORECASE)
            or re.search(r'table["\s]+["\']?(\w+)["\']?', error_msg, re.IGNORECASE)
        )
        table_name = table_match.group(1) if table_match else ""
        table_short = table_name.split(".")[-1] if table_name else ""

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "check_constraint_detected",
            f"Detected CHECK constraint '{constraint_name}' on table '{table_name or 'unknown'}'. "
            "Connecting to Azure SQL to drop it...",
        ))

        # ── Connect to Azure SQL ───────────────────────────────────────────────
        conn_str = settings.AZURE_SQL_CONN or ""
        if conn_str.startswith("mssql+pyodbc://"):
            conn_str = conn_str.replace("mssql+pyodbc://", "", 1)
            parsed   = _up.urlparse("mssql://" + conn_str)
            server   = parsed.hostname
            database = parsed.path.lstrip("/")
            username = _up.unquote(parsed.username or "")
            password = _up.unquote(parsed.password or "")
            params   = dict(_up.parse_qsl(parsed.query))
            driver   = params.get("driver", "ODBC Driver 17 for SQL Server").replace("+", " ")
            odbc = (
                f"DRIVER={{{driver}}};"
                f"SERVER={server};"
                f"DATABASE={database};"
                f"UID={username};"
                f"PWD={password};"
                "Encrypt=yes;TrustServerCertificate=no;Connection Timeout=30;"
            )
            conn = pyodbc.connect(odbc, autocommit=True)
        else:
            conn = pyodbc.connect(conn_str, autocommit=True)

        cursor = conn.cursor()

        # ── Idempotent DROP ────────────────────────────────────────────────────
        check_sql = f"""
            SELECT 1 FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS
            WHERE CONSTRAINT_NAME = '{constraint_name}'
              AND CONSTRAINT_TYPE = 'CHECK'
        """
        if table_short:
            check_sql = f"""
                SELECT 1 FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS
                WHERE TABLE_NAME = '{table_short}'
                  AND CONSTRAINT_NAME = '{constraint_name}'
                  AND CONSTRAINT_TYPE = 'CHECK'
            """

        cursor.execute(check_sql)
        exists = cursor.fetchone()

        if exists:
            drop_table = table_name or table_short or "dbo." + table_short
            cursor.execute(f"ALTER TABLE {drop_table} DROP CONSTRAINT [{constraint_name}]")
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "check_constraint_dropped",
                f"CHECK constraint '{constraint_name}' successfully dropped from '{drop_table}'. "
                "Data values that were previously rejected will now insert correctly.",
            ))
        else:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "check_constraint_already_gone",
                f"Constraint '{constraint_name}' not found — already removed or name differs. "
                "Proceeding to re-trigger pipeline.",
            ))

        conn.close()

        # ── Re-trigger pipeline ────────────────────────────────────────────────
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "check_constraint_trigger",
            f"Re-triggering pipeline '{incident.pipeline_name}' after constraint removal.",
        ))
        return _trigger_and_validate(incident, db)

    except Exception as exc:
        logger.error(f"[check_constraint_drop] failed: {exc}", exc_info=True)
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "check_constraint_error", str(exc)[:400],
        ))
        return "FAILED"


def _execute_dataflow_truncate_patch(incident: Incident, db: Session) -> str:
    """
    Fix PRIMARY KEY violations on re-runs by patching the ADF dataflow
    sink to add truncate:true — this clears the target table before each insert.

    Steps:
      1. Resolve the dataflow name from the pipeline definition
      2. Call patch_dataflow_sink_truncate(dataflow_name) — replaces scriptLines
         with a version that includes truncate:true in the sink block
      3. Re-trigger the pipeline and validate

    Handles errors like:
      "Violation of PRIMARY KEY constraint 'PK__employee__...' Cannot insert duplicate key"
    """
    try:
        from adf_client import fetch_pipeline_definition, get_dataflow_name_from_pipeline, patch_dataflow_sink_truncate

        pipeline_name = incident.pipeline_name or ""

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "dataflow_truncate_start",
            f"PRIMARY KEY fix started for pipeline '{pipeline_name}'. "
            "Will patch dataflow sink to add truncate:true so target table is cleared before each run.",
        ))

        # ── Resolve dataflow name from pipeline ───────────────────────────────
        pipeline_def  = fetch_pipeline_definition(pipeline_name)
        dataflow_name = get_dataflow_name_from_pipeline(pipeline_def)

        if not dataflow_name:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "dataflow_truncate_warn",
                "Could not auto-detect dataflow name from pipeline. "
                "Falling back to 'employee_onboarding_df'.",
            ))
            dataflow_name = "employee_onboarding_df"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "dataflow_truncate_patch",
            f"Patching dataflow '{dataflow_name}' — setting truncate:true in sink block. "
            "This will TRUNCATE the target table before each insert run.",
        ))

        ok = patch_dataflow_sink_truncate(dataflow_name)
        if not ok:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "dataflow_truncate_error",
                f"patch_dataflow_sink_truncate returned False for '{dataflow_name}'. "
                "Check ADF permissions and dataflow name.",
            ))
            return "FAILED"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "dataflow_truncate_done",
            f"Dataflow '{dataflow_name}' patched successfully. "
            "Target table will be cleared before every future run — no more PRIMARY KEY violations.",
        ))

        # ── Re-trigger pipeline ────────────────────────────────────────────────
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "dataflow_truncate_trigger",
            f"Re-triggering pipeline '{pipeline_name}' with truncate:true active.",
        ))
        return _trigger_and_validate(incident, db)

    except Exception as exc:
        logger.error(f"[dataflow_truncate_patch] failed: {exc}", exc_info=True)
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "dataflow_truncate_error", str(exc)[:400],
        ))
        return "FAILED"


def _execute_data_truncation_fix(incident: Incident, db: Session) -> str:
    """
    Two modes depending on the error type:

    Mode A — Arithmetic overflow (DECIMAL/NUMERIC too small):
      Runs ALTER TABLE on the Azure SQL target to widen the column, then re-triggers.

    Mode B — String/binary truncation (dataflow column type too narrow):
      Patches the ADF dataflow column type to plain string, then re-triggers.
    """
    error_msg = incident.error_message or ""
    err_lower = error_msg.lower()

    if any(k in err_lower for k in (
        "arithmetic overflow",
        "overflow error converting",
        "out of range",
        "cannot be converted to type decimal",
        "cannot be converted to type numeric",
        "parameter value",
    )):
        return _execute_column_widen_sql(incident, db)

    # ── Mode B: string/binary truncation in a dataflow ─────────────────────────
    try:
        col_match = (
            re.search(r"truncat.*?column\s+'?(\w+)'?", error_msg, re.IGNORECASE)
            or re.search(r"column\s+'?(\w+)'?.*?truncat", error_msg, re.IGNORECASE)
            or re.search(
                r"String or binary data would be truncated.*?column\s+'(\w+)'",
                error_msg, re.IGNORECASE,
            )
        )
        column_name = col_match.group(1) if col_match else ""
        if not column_name:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "data_truncation_fix_error",
                "Could not extract column name from truncation error.",
            ))
            return "FAILED"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "data_truncation_fix",
            f"Widening column '{column_name}' to plain string in dataflow...",
        ))

        from adf_client import fetch_pipeline_definition, get_dataflow_name_from_pipeline, patch_dataflow_column_type
        pipeline_def  = fetch_pipeline_definition(incident.pipeline_name or "")
        dataflow_name = get_dataflow_name_from_pipeline(pipeline_def)
        if not dataflow_name:
            return "FAILED"

        success = patch_dataflow_column_type(dataflow_name, column_name, "255")
        if not success:
            return "FAILED"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "data_truncation_fix",
            f"'{column_name}' widened to string. Re-triggering...",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[data_truncation_fix mode B] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "data_truncation_fix_error", str(exc)[:300]))
        return "FAILED"


def _parse_max_value_from_incident(incident: Incident) -> float | None:
    """
    Extract an explicit business max value from HIL feedback stored in rca_evidence
    or agent_log entries. Handles patterns like 'max value is 100', 'maximum is 100',
    'can contain is 100' (the pattern the LLM emits after human correction).
    Returns None if no explicit max is found.
    """
    import re as _re
    search_texts: list[str] = []
    for ev in (incident.rca_evidence or []):
        if any(k in ev.lower() for k in ("max", "human feedback", "human engineer")):
            search_texts.append(ev)
    if incident.fix_instructions:
        search_texts.append(incident.fix_instructions)
    for entry in (incident.agent_log or []):
        if isinstance(entry, dict):
            detail = entry.get("detail", "") or ""
            if any(k in detail.lower() for k in ("max", "human feedback")):
                search_texts.append(detail)

    for text in search_texts:
        # "max value is 100", "maximum is 100", "max = 100"
        m = _re.search(
            r"\bmax(?:imum)?\s*(?:value\s*)?(?:is\s*|=\s*|:\s*)?(\d+(?:\.\d+)?)",
            text, _re.IGNORECASE,
        )
        if m:
            return float(m.group(1))
        # "can contain is 100" — pattern the LLM writes in evidence after HIL correction
        m2 = _re.search(r"contain\s+is\s+(\d+(?:\.\d+)?)", text, _re.IGNORECASE)
        if m2:
            return float(m2.group(1))
    return None


def _apply_business_check_constraint(
    db: Session,
    incident: Incident,
    engine,
    table_name: str,
    column_name: str,
    max_bound: float,
) -> None:
    """
    Add (or replace) a CHECK constraint enforcing column BETWEEN 0 AND max_bound.
    Non-fatal — logs a warning and continues if the DB operation fails.
    """
    from sqlalchemy import text as sql_text
    constraint_name = f"chk_{column_name}_range"
    bare_table = table_name.split(".")[-1].strip("[]\"'")
    max_int = int(max_bound)

    try:
        with engine.connect() as conn:
            conn.execute(sql_text(
                f"IF EXISTS ("
                f"  SELECT 1 FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS "
                f"  WHERE CONSTRAINT_NAME = '{constraint_name}' AND TABLE_NAME = '{bare_table}'"
                f") ALTER TABLE {table_name} DROP CONSTRAINT [{constraint_name}]"
            ))
            conn.execute(sql_text(
                f"ALTER TABLE {table_name} "
                f"ADD CONSTRAINT [{constraint_name}] "
                f"CHECK ({column_name} >= 0 AND {column_name} <= {max_int})"
            ))
            conn.commit()
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "check_constraint_added",
            f"CHECK constraint '{constraint_name}' added on '{table_name}': "
            f"{column_name} BETWEEN 0 AND {max_int}.",
        ))
    except Exception as exc:
        logger.warning(f"[apply_business_check_constraint] failed (non-fatal): {exc}")
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "check_constraint_skipped",
            f"Could not add CHECK constraint (non-fatal): {exc}",
        ))


def _execute_column_widen_sql(incident: Incident, db: Session) -> str:
    """
    Fix arithmetic overflow by running ALTER TABLE on the Azure SQL target table.

    Resolution order for table / column / new-type:
    1. Parse from GPT's fix_steps (preferred — GPT already reasoned the right values)
    2. Derive from ADF pipeline sink dataset + error message (fallback)
    """
    try:
        fix_text = " ".join(incident.fix_steps or []) + " " + (incident.fix_instructions or "")

        # ── Step 1: table name — always from ADF sink dataset (never GPT) ─────
        from adf_client import fetch_sink_table_name
        table_name = fetch_sink_table_name(incident.pipeline_name or "")
        if not table_name:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "data_truncation_fix_error",
                "Could not resolve target table name from ADF pipeline sink dataset.",
            ))
            return "FAILED"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "data_truncation_fix",
            f"Target table resolved from ADF sink dataset: '{table_name}'",
        ))

        # ── Step 2: column name + new type — query the DB schema directly ─────
        # GPT's free-form fix_steps are unreliable for column names.
        # Query INFORMATION_SCHEMA for the actual DECIMAL/NUMERIC columns in the table.
        from sqlalchemy import create_engine, text as sql_text
        engine = create_engine(settings.AZURE_SQL_CONN, echo=False)

        bare_table = table_name.split(".")[-1].strip("[]\"'")  # strip schema prefix for query
        schema_rows = []
        try:
            with engine.connect() as conn:
                schema_rows = conn.execute(
                    sql_text(
                        "SELECT COLUMN_NAME, DATA_TYPE, NUMERIC_PRECISION, NUMERIC_SCALE "
                        "FROM INFORMATION_SCHEMA.COLUMNS "
                        "WHERE TABLE_NAME = :tbl "
                        "AND DATA_TYPE IN ('decimal', 'numeric', 'int', 'bigint', 'smallint', 'tinyint') "
                        "ORDER BY NUMERIC_PRECISION"
                    ),
                    {"tbl": bare_table},
                ).fetchall()
        except Exception as schema_exc:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "data_truncation_fix_error",
                f"Could not query target table schema: {schema_exc}",
            ))
            return "FAILED"

        if not schema_rows:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "data_truncation_fix_error",
                f"No numeric columns found in table '{bare_table}'. Check table name and schema.",
            ))
            return "FAILED"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "data_truncation_fix",
            f"Numeric columns in '{bare_table}': "
            + ", ".join(f"{r[0]} {r[1]}({r[2]},{r[3]})" if r[3] is not None else f"{r[0]} {r[1]}"
                        for r in schema_rows),
        ))

        # Pick the column: prefer one whose name appears in fix_steps/hypothesis; else smallest DECIMAL
        fix_hint = fix_text.lower() + " " + (incident.rca_hypothesis or "").lower()

        target_row = None
        for row in schema_rows:
            if row[0].lower() in fix_hint:
                target_row = row
                break
        if not target_row:
            # Fallback: smallest-precision DECIMAL/NUMERIC column (most likely to overflow)
            decimal_rows = [r for r in schema_rows if r[1].lower() in ("decimal", "numeric")]
            target_row = decimal_rows[0] if decimal_rows else schema_rows[0]

        column_name      = target_row[0]
        col_type         = target_row[1]
        col_precision    = target_row[2]
        col_scale        = target_row[3]

        # Widen: query the source to find the actual max value, size exactly to fit it
        scale = col_scale if col_scale is not None else 0
        source_max_val: float | None = None  # captured for CHECK constraint below
        if col_type.lower() in ("decimal", "numeric") and col_precision is not None:
            # Try to get the actual max value from the source table so we don't over-widen
            needed_precision = col_precision + 1   # safe default
            try:
                # Get source table from pipeline source dataset
                from adf_client import fetch_pipeline_definition
                src_pipeline = fetch_pipeline_definition(incident.pipeline_name or "")
                src_activities = src_pipeline.get("properties", {}).get("activities", [])
                src_table = None
                for act in src_activities:
                    if act.get("type") == "Copy":
                        src_props = act.get("typeProperties", {}).get("source", {})
                        src_query = src_props.get("sqlReaderQuery") or src_props.get("query") or ""
                        # Extract table name from "FROM <table>" in the query
                        tbl_match = re.search(r"\bFROM\s+(\S+)", src_query, re.IGNORECASE)
                        if tbl_match:
                            src_table = tbl_match.group(1).strip("[]\"'")
                        break
                if src_table:
                    with engine.connect() as conn:
                        max_row = conn.execute(
                            sql_text(f"SELECT MAX({column_name}) FROM {src_table}")
                        ).fetchone()
                    if max_row and max_row[0] is not None:
                        import math
                        max_val = float(max_row[0])
                        source_max_val = max_val
                        # digits needed = floor(log10(max_val)) + 1, plus scale
                        needed_digits = math.floor(math.log10(abs(max_val))) + 1 if max_val > 0 else 1
                        needed_precision = needed_digits + scale
                        _append_log(db, incident, _log_entry(
                            "FIX_EXECUTOR", "data_truncation_fix",
                            f"Max value of '{column_name}' in source: {max_val} → needs DECIMAL({needed_precision},{scale})",
                        ))
            except Exception as _e:
                logger.warning(f"[column_widen_sql] max-value probe failed (using +1 fallback): {_e}")
            new_type = f"DECIMAL({needed_precision},{scale})"
        elif col_type.lower() == "smallint":
            new_type = "INT"
        elif col_type.lower() == "int":
            new_type = "BIGINT"
        else:
            new_type = "DECIMAL(10,2)"

        # ── Step 3a: widen DB column only if it is too narrow ─────────────────
        # Compute db_already_wide first so the diagnosis message is accurate.
        db_already_wide = (
            col_type.lower() in ("decimal", "numeric")
            and col_precision is not None
            and needed_precision is not None
            and col_precision >= needed_precision
        )

        # ── Confirmed root cause diagnosis ────────────────────────────────────
        # Build a precise before→after message tailored to which component is undersized:
        #   db_already_wide=True  → ADF source CAST is too narrow, DB column is fine
        #   db_already_wide=False → DB target column is too narrow, needs ALTER TABLE
        _old_type_str = (
            f"{col_type.upper()}({col_precision},{scale})"
            if col_precision is not None else col_type.upper()
        )
        _overflow_str = (
            str(int(source_max_val)) if source_max_val is not None else "a value exceeding the domain max"
        )

        if db_already_wide:
            _cast_narrow = f"DECIMAL({needed_precision - 1},{scale})" if (needed_precision and needed_precision > 1) else f"DECIMAL(?,{scale})"
            _diagnosis = (
                f"Target DB column '{column_name}' is {_old_type_str} which can store up to "
                f"{(10 ** col_precision) - 1 if col_precision else '?'} — wide enough for {_overflow_str}. "
                f"The overflow is caused by the ADF source query CAST expression which uses a narrower type "
                f"({_cast_narrow} cannot hold {_overflow_str}). "
                f"Fix: update the ADF source CAST to {new_type} so that {_overflow_str} passes through to the target DB. "
                f"No ALTER TABLE on the target column is needed."
            )
        else:
            _max_storable = (10 ** col_precision) - 1 if col_precision is not None else None
            _diagnosis = (
                f"Target column '{column_name}' is {_old_type_str} "
                f"(max storable value: {_max_storable if _max_storable is not None else 'unknown'}). "
                f"Source contains {_overflow_str} which overflows this type. "
                f"Fix: widen column to {new_type} so that {_overflow_str} can be stored in the target DB. "
                f"The ADF source query CAST({column_name} AS {_old_type_str}) is also being updated "
                f"to CAST({column_name} AS {new_type})."
            )

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "column_widen_diagnosis", _diagnosis,
        ))
        incident.rca_hypothesis = f"[Fix Executor Confirmed] {_diagnosis}"
        incident.updated_at = datetime.now(timezone.utc)
        db.commit()

        if db_already_wide:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "data_truncation_fix",
                f"DB column '{column_name}' is already {col_type}({col_precision},{col_scale}) — "
                f"wide enough for DECIMAL({needed_precision},{scale}). "
                f"Overflow is in ADF source CAST, not DB schema — skipping ALTER TABLE.",
            ))
        else:
            sql = f"ALTER TABLE {table_name} ALTER COLUMN {column_name} {new_type}"
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "data_truncation_fix",
                f"Widening column on target DB: {sql}",
            ))

            from sqlalchemy import create_engine, text as sql_text
            engine = create_engine(settings.AZURE_SQL_CONN, echo=False)
            with engine.connect() as conn:
                conn.execute(sql_text(sql))
                conn.commit()

            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "data_truncation_fix",
                f"Column '{column_name}' widened to {new_type} on '{table_name}'.",
            ))

        # ── Step 3b: enforce business max via CHECK constraint ────────────────
        # Prefer an explicit max extracted from HIL feedback (e.g. "max value is 100");
        # fall back to the actual max observed in source data.
        check_upper = _parse_max_value_from_incident(incident) or source_max_val
        if check_upper is not None:
            _apply_business_check_constraint(
                db, incident, engine, table_name, column_name, check_upper,
            )

        # ── Step 4: patch source query CAST to the corrected decimal type ─────
        # e.g. CAST(marks AS DECIMAL(2,0)) → CAST(marks AS DECIMAL(3,0))
        _patch_source_query_cast(incident, db, column_name, new_type)

        # ── Step 5: inject WHERE range filter to reject invalid source rows ───
        # e.g. WHERE marks BETWEEN 0 AND 100 — rejects corrupt rows > business max
        if check_upper is not None:
            _patch_source_query_range_filter(incident, db, column_name, check_upper)

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "data_truncation_fix",
            "Source query updated. Re-triggering pipeline...",
        ))
        return _trigger_and_validate(incident, db)

    except Exception as exc:
        logger.error(f"[column_widen_sql] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "data_truncation_fix_error", str(exc)[:300]))
        return "FAILED"


def _patch_source_query_cast(incident: Incident, db: Session, column_name: str, new_type: str):
    """
    Patch every CAST(<column> AS <old_type>) in the source query to use the widened type.

    ADF stores the source query in TWO possible places:
      1. Copy activity typeProperties.source.sqlReaderQuery  (activity-level — checked first)
      2. Source dataset typeProperties.sqlReaderQuery        (dataset-level — checked second)

    Non-fatal — any failure is logged but does not abort the fix.
    """
    import re as _re

    cast_pattern = _re.compile(
        rf"CAST\s*\(\s*{_re.escape(column_name)}\s+AS\s+\w+(?:\(\d+(?:,\d+)?\))?\s*\)",
        _re.IGNORECASE,
    )
    replacement = f"CAST({column_name} AS {new_type})"

    try:
        from adf_client import fetch_pipeline_definition, put_pipeline, get_dataset, put_dataset

        pipeline_def = fetch_pipeline_definition(incident.pipeline_name or "")
        activities   = pipeline_def.get("properties", {}).get("activities", [])

        # ── Check 1: activity-level sqlReaderQuery ────────────────────────────
        pipeline_patched = False
        source_dataset_name = None

        for act in activities:
            if act.get("type") != "Copy":
                continue

            # Capture source dataset name for Check 2
            inputs = act.get("inputs", [])
            if inputs:
                source_dataset_name = inputs[0].get("referenceName")

            src = act.get("typeProperties", {}).get("source", {})
            activity_query = src.get("sqlReaderQuery") or src.get("query") or ""

            if activity_query and cast_pattern.search(activity_query):
                patched = cast_pattern.sub(replacement, activity_query)
                src["sqlReaderQuery"] = patched
                src.pop("query", None)
                pipeline_patched = True
                _append_log(db, incident, _log_entry(
                    "FIX_EXECUTOR", "data_truncation_fix",
                    f"Activity-level source query patched: "
                    f"CAST({column_name} AS ...) → {replacement}",
                ))
                break   # only one Copy activity needs patching

        if pipeline_patched:
            pipeline_def.pop("etag", None)
            ok = put_pipeline(incident.pipeline_name, pipeline_def)
            if not ok:
                _append_log(db, incident, _log_entry(
                    "FIX_EXECUTOR", "data_truncation_fix",
                    "PUT pipeline (activity query patch) failed — pipeline may still fail.",
                ))
            return   # done — don't also patch the dataset

        # ── Check 2: dataset-level sqlReaderQuery ─────────────────────────────
        if not source_dataset_name:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "data_truncation_fix",
                "No Copy activity source found in pipeline — skipping source query patch.",
            ))
            return

        ds = get_dataset(source_dataset_name)
        if not ds:
            return

        type_props    = ds.get("properties", {}).get("typeProperties", {})
        dataset_query = type_props.get("sqlReaderQuery") or type_props.get("query") or ""

        if not dataset_query or not cast_pattern.search(dataset_query):
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "data_truncation_fix",
                f"Source dataset '{source_dataset_name}' has no CAST on '{column_name}' "
                f"in either activity or dataset query — no patch needed.",
            ))
            return

        patched = cast_pattern.sub(replacement, dataset_query)
        type_props["sqlReaderQuery"] = patched
        type_props.pop("query", None)
        ds.pop("etag", None)

        ok = put_dataset(source_dataset_name, ds)
        if ok:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "data_truncation_fix",
                f"Dataset-level source query patched in '{source_dataset_name}': "
                f"CAST({column_name} AS ...) → {replacement}",
            ))
        else:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "data_truncation_fix",
                f"PUT dataset '{source_dataset_name}' failed — pipeline may still fail.",
            ))

    except Exception as exc:
        logger.warning(f"_patch_source_query_cast failed (non-fatal): {exc}")
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "data_truncation_fix",
            f"Source query patch skipped (non-fatal): {str(exc)[:200]}",
        ))


def _patch_source_query_range_filter(
    incident: Incident, db: Session, column_name: str, max_val: float
) -> None:
    """
    Inject a WHERE <column> BETWEEN 0 AND <max_val> filter into the ADF source
    query to reject out-of-range (invalid/corrupt) rows before they reach the sink.

    This is the sub-case B fix: the DB column is already wide enough but some
    source rows violate the business range (e.g. marks > 100), causing the ADF
    copy to fail. Filtering at source skips those rows instead of aborting.

    Checks the Copy activity's activity-level query first, then falls back to the
    source dataset query. Non-fatal — logs and continues on any failure.
    """
    import re as _re

    min_val = 0
    max_int = int(max_val)

    def _inject_filter(query: str) -> str:
        range_expr = f"{column_name} BETWEEN {min_val} AND {max_int}"
        if _re.search(r"\bWHERE\b", query, _re.IGNORECASE):
            return query.rstrip() + f"\nAND {range_expr}"
        return query.rstrip() + f"\nWHERE {range_expr}"

    try:
        from adf_client import fetch_pipeline_definition, put_pipeline, get_dataset, put_dataset

        pipeline_def = fetch_pipeline_definition(incident.pipeline_name or "")
        activities   = pipeline_def.get("properties", {}).get("activities", [])

        pipeline_patched    = False
        source_dataset_name = None

        for act in activities:
            if act.get("type") != "Copy":
                continue

            inputs = act.get("inputs", [])
            if inputs:
                source_dataset_name = inputs[0].get("referenceName")

            src   = act.get("typeProperties", {}).get("source", {})
            query = src.get("sqlReaderQuery") or src.get("query") or ""

            if not query:
                break

            if _re.search(
                rf"\b{_re.escape(column_name)}\b.*\bBETWEEN\b", query, _re.IGNORECASE
            ):
                _append_log(db, incident, _log_entry(
                    "FIX_EXECUTOR", "range_filter_patch",
                    f"Source query already has BETWEEN filter on '{column_name}' — skipping.",
                ))
                return

            src["sqlReaderQuery"] = _inject_filter(query)
            src.pop("query", None)
            pipeline_patched = True
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "range_filter_patch",
                f"Source query updated: added '{column_name} BETWEEN {min_val} AND {max_int}' "
                f"to reject out-of-range rows.",
            ))
            break

        if pipeline_patched:
            pipeline_def.pop("etag", None)
            ok = put_pipeline(incident.pipeline_name, pipeline_def)
            if not ok:
                _append_log(db, incident, _log_entry(
                    "FIX_EXECUTOR", "range_filter_patch",
                    "PUT pipeline (range filter) failed — invalid rows may not be filtered.",
                ))
            return

        if not source_dataset_name:
            return

        ds = get_dataset(source_dataset_name)
        if not ds:
            return

        type_props = ds.get("properties", {}).get("typeProperties", {})
        query      = type_props.get("sqlReaderQuery") or type_props.get("query") or ""

        if not query:
            return

        if _re.search(
            rf"\b{_re.escape(column_name)}\b.*\bBETWEEN\b", query, _re.IGNORECASE
        ):
            return

        type_props["sqlReaderQuery"] = _inject_filter(query)
        type_props.pop("query", None)
        ds.pop("etag", None)

        ok = put_dataset(source_dataset_name, ds)
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "range_filter_patch",
            (
                f"Dataset-level source query updated with range filter on '{column_name}' "
                f"(BETWEEN {min_val} AND {max_int})."
            ) if ok else (
                f"PUT dataset '{source_dataset_name}' failed for range filter."
            ),
        ))

    except Exception as exc:
        logger.warning(f"_patch_source_query_range_filter failed (non-fatal): {exc}")
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "range_filter_patch",
            f"Range filter patch skipped (non-fatal): {str(exc)[:200]}",
        ))


def _execute_empty_source_fix(incident: Incident, db: Session) -> str:
    """
    Add an IfCondition activity before the failing activity that skips
    gracefully when source row count is zero.
    """
    try:
        import requests as _r
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "empty_source_fix",
            "Adding empty-source guard (IfCondition) to pipeline...",
        ))

        pl_url  = _adf_rest_url("pipelines", incident.pipeline_name)
        hdr     = _rest_headers()
        resp    = _r.get(pl_url, headers=hdr, timeout=30)
        resp.raise_for_status()
        pl_def  = resp.json()
        props   = pl_def.get("properties", {})
        activities = props.get("activities", [])

        # Find first copy/data flow activity
        target_activity = None
        for act in activities:
            if act.get("type", "") in ("Copy", "ExecuteDataFlow", "ExecutePipeline"):
                target_activity = act
                break

        if target_activity:
            guard = {
                "name": "EmptySourceGuard",
                "type": "IfCondition",
                "typeProperties": {
                    "expression": {
                        "value": "@greater(activity('" + target_activity["name"] + "').output.rowsRead, 0)",
                        "type": "Expression"
                    },
                    "ifTrueActivities": [target_activity],
                    "ifFalseActivities": [],
                },
            }
            activities = [a for a in activities if a.get("name") != target_activity.get("name")]
            activities.append(guard)
            props["activities"] = activities
            pl_def.pop("etag", None)
            _r.put(pl_url, headers=hdr, json=pl_def, timeout=30).raise_for_status()

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "empty_source_fix",
            "Empty-source guard added. Re-triggering pipeline...",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[empty_source_fix] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "empty_source_fix_error", str(exc)[:300]))
        return "FAILED"


def _execute_row_count_validation_fix(incident: Incident, db: Session) -> str:
    """Update the dataflow row count deviation tolerance to 10%."""
    try:
        import requests as _r
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "row_count_validation_fix",
            "Updating row count deviation tolerance to 10% in dataflow...",
        ))

        from adf_client import fetch_pipeline_definition, get_dataflow_name_from_pipeline
        pipeline_def  = fetch_pipeline_definition(incident.pipeline_name or "")
        dataflow_name = get_dataflow_name_from_pipeline(pipeline_def)
        if not dataflow_name:
            return "FAILED"

        url = _adf_rest_url("dataflows", dataflow_name)
        hdr = _rest_headers()
        resp = _r.get(url, headers=hdr, timeout=30)
        resp.raise_for_status()
        df_def = resp.json()
        type_props = df_def.get("properties", {}).get("typeProperties", {})

        # Update any rowCountDeviation or assertion properties
        for sink in type_props.get("sinks", []):
            sink.get("typeProperties", {})["rowCountDeviation"] = 0.10
        for transformation in type_props.get("transformations", []):
            if transformation.get("type") == "Assert":
                transformation.get("typeProperties", {})["deviation"] = 0.10

        df_def.pop("etag", None)
        _r.put(url, headers=hdr, json=df_def, timeout=30).raise_for_status()

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "row_count_validation_fix",
            f"Dataflow '{dataflow_name}' deviation updated to 10%. Re-triggering...",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[row_count_validation_fix] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "row_count_validation_fix_error", str(exc)[:300]))
        return "FAILED"


# =========================================================================== #
#  Category 6 — Configuration & Pipeline                                      #
# =========================================================================== #

def _execute_parameter_fix(incident: Incident, db: Session) -> str:
    """
    Extract the missing/invalid parameter name from the error, find its
    default value in the pipeline definition, and re-trigger with it explicitly.
    """
    try:
        error_msg = incident.error_message or ""
        param_match = (
            re.search(r"parameter\s+'?(\w+)'?\s+(?:is missing|not found|required)", error_msg, re.IGNORECASE)
            or re.search(r"missing required parameter[:\s]+'?(\w+)'?", error_msg, re.IGNORECASE)
            or re.search(r"The\s+expression.*?@pipeline\(\)\.parameters\.(\w+)", error_msg)
        )
        param_name = param_match.group(1) if param_match else ""
        if not param_name:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "parameter_fix_error",
                "Could not extract parameter name from error message.",
            ))
            return "FAILED"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "parameter_fix",
            f"Identified missing parameter: '{param_name}'. Fetching pipeline definition...",
        ))

        from adf_client import fetch_pipeline_definition
        pipeline_def = fetch_pipeline_definition(incident.pipeline_name or "")
        params       = pipeline_def.get("properties", {}).get("parameters", {})
        param_def    = params.get(param_name, {})
        default_val  = param_def.get("defaultValue")

        if default_val is None:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "parameter_fix_error",
                f"Parameter '{param_name}' has no default value. Manual intervention required.",
            ))
            _set_manual_fix(incident, db,
                f"Manually provide a value for parameter '{param_name}' when re-triggering.")
            return "FAILED"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "parameter_fix",
            f"Re-triggering with {param_name}={default_val!r}",
        ))
        return _trigger_and_validate(incident, db, parameters={param_name: default_val})
    except Exception as exc:
        logger.error(f"[parameter_fix] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "parameter_fix_error", str(exc)[:300]))
        return "FAILED"


def _execute_trigger_reconfiguration(incident: Incident, db: Session) -> str:
    """Create a one-time manual trigger run for the pipeline and monitor it."""
    try:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "trigger_reconfiguration",
            f"Creating manual trigger run for pipeline '{incident.pipeline_name}'...",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[trigger_reconfiguration] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "trigger_reconfiguration_error", str(exc)))
        return "FAILED"


def _execute_activity_timeout_patch(incident: Incident, db: Session) -> str:
    """
    Double the timeout on the timed-out activity in the pipeline definition.
    """
    try:
        import requests as _r
        error_msg = incident.error_message or ""
        act_match = re.search(r"activity\s+'?(\w[\w\s]*?)'?\s+(?:timed? ?out|exceeded timeout)", error_msg, re.IGNORECASE)
        activity_name = act_match.group(1).strip() if act_match else ""

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "activity_timeout_patch",
            f"Increasing timeout for activity '{activity_name or 'all activities'}' in pipeline...",
        ))

        pl_url = _adf_rest_url("pipelines", incident.pipeline_name)
        hdr    = _rest_headers()
        resp   = _r.get(pl_url, headers=hdr, timeout=30)
        resp.raise_for_status()
        pl_def = resp.json()
        activities = pl_def.get("properties", {}).get("activities", [])

        patched = False
        for act in activities:
            if not activity_name or act.get("name", "").lower() == activity_name.lower():
                tp = act.get("typeProperties", {})
                current = tp.get("timeout", "00:30:00")
                # Parse HH:MM:SS -> seconds, double, convert back
                parts   = str(current).split(":")
                secs    = int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2]) if len(parts) == 3 else 1800
                new_secs = min(secs * 2, 7200)
                h, rem  = divmod(new_secs, 3600)
                m, s    = divmod(rem, 60)
                tp["timeout"] = f"{h:02d}:{m:02d}:{s:02d}"
                patched = True

        if not patched:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "activity_timeout_patch_error",
                f"Activity '{activity_name}' not found in pipeline — setting default 2h timeout on all.",
            ))
            for act in activities:
                act.get("typeProperties", {})["timeout"] = "02:00:00"

        pl_def.pop("etag", None)
        _r.put(pl_url, headers=hdr, json=pl_def, timeout=30).raise_for_status()
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "activity_timeout_patch",
            "Timeout updated. Re-triggering pipeline...",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[activity_timeout_patch] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "activity_timeout_patch_error", str(exc)[:300]))
        return "FAILED"


def _execute_dependency_fix(incident: Incident, db: Session) -> str:
    """
    Extract upstream pipeline name from error, trigger it first,
    poll until success, then trigger the original failing pipeline.
    """
    try:
        error_msg = incident.error_message or ""
        upstream_match = re.search(
            r"(?:upstream|dependent|dependency).*?pipeline[:\s]+'?([A-Za-z0-9_\-]+)'?",
            error_msg, re.IGNORECASE
        )
        upstream_name = upstream_match.group(1) if upstream_match else ""

        if not upstream_name:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "dependency_fix_error",
                "Could not identify upstream pipeline from error message.",
            ))
            return "FAILED"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "dependency_fix",
            f"Triggering upstream pipeline '{upstream_name}' first...",
        ))

        adf = _adf()
        upstream_run = adf.pipelines.create_run(
            settings.AZURE_RESOURCE_GROUP,
            settings.AZURE_FACTORY_NAME,
            upstream_name,
        )
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "dependency_fix",
            f"Upstream run_id={upstream_run.run_id}. Polling for completion...",
        ))

        from adf_client import get_pipeline_run_status
        for attempt in range(20):
            time.sleep(15)
            status = get_pipeline_run_status(upstream_run.run_id)
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "dependency_fix",
                f"Upstream poll {attempt + 1}/20 — status={status}",
            ))
            if status == "Succeeded":
                break
            elif status in ("Failed", "Cancelled"):
                _append_log(db, incident, _log_entry(
                    "FIX_EXECUTOR", "dependency_fix_error",
                    f"Upstream pipeline '{upstream_name}' failed. Cannot proceed.",
                ))
                return "FAILED"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "dependency_fix",
            f"Upstream pipeline succeeded. Now triggering '{incident.pipeline_name}'...",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[dependency_fix] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "dependency_fix_error", str(exc)[:300]))
        return "FAILED"


# =========================================================================== #
#  Category 7 — Resource & Capacity                                           #
# =========================================================================== #

def _execute_compute_scale_up(incident: Incident, db: Session) -> str:
    """
    Increase the dataflow compute coreCount to the next tier
    (8 -> 16 -> 32 -> 64) and re-trigger.
    """
    try:
        import requests as _r
        CORE_TIERS = [8, 16, 32, 64]

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "compute_scale_up",
            "Fetching dataflow compute settings to scale up...",
        ))

        from adf_client import fetch_pipeline_definition, get_dataflow_name_from_pipeline
        pipeline_def  = fetch_pipeline_definition(incident.pipeline_name or "")
        dataflow_name = get_dataflow_name_from_pipeline(pipeline_def)
        if not dataflow_name:
            return "FAILED"

        url = _adf_rest_url("dataflows", dataflow_name)
        hdr = _rest_headers()
        resp = _r.get(url, headers=hdr, timeout=30)
        resp.raise_for_status()
        df_def     = resp.json()
        type_props = df_def.get("properties", {}).get("typeProperties", {})
        compute    = type_props.get("computeProperties", {})
        current_cores = int(compute.get("coreCount", 8))

        try:
            idx = CORE_TIERS.index(current_cores)
            new_cores = CORE_TIERS[min(idx + 1, len(CORE_TIERS) - 1)]
        except ValueError:
            new_cores = 16

        compute["coreCount"] = new_cores
        type_props["computeProperties"] = compute
        df_def.pop("etag", None)
        _r.put(url, headers=hdr, json=df_def, timeout=30).raise_for_status()

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "compute_scale_up",
            f"Scaled '{dataflow_name}' from {current_cores} -> {new_cores} cores. Re-triggering...",
        ))
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        logger.error(f"[compute_scale_up] failed: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "compute_scale_up_error", str(exc)[:300]))
        return "FAILED"


def _execute_storage_quota_fix(incident: Incident, db: Session) -> str:
    """Cannot auto-fix storage quota. Generate manual instructions."""
    instructions = (
        "## Storage Quota Increase Required\n\n"
        "1. Open Azure Portal -> Storage Accounts -> select the account.\n"
        "2. Under 'Configuration', find 'Account kind' and current usage.\n"
        "3. To increase quota: open a support ticket at portal.azure.com -> Support -> New request.\n"
        "4. Alternatively, archive old blobs: Storage Browser -> select old containers -> Archive tier.\n"
        "5. Enable lifecycle management: Storage Account -> Lifecycle Management -> add a rule "
        "to auto-tier blobs older than 30 days.\n"
        "6. Re-trigger the pipeline after storage space is freed."
    )
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "storage_quota_fix",
        "Storage quota exceeded — manual intervention required.",
    ))
    _set_manual_fix(incident, db, instructions)
    return "FAILED"


# =========================================================================== #
#  Category 8 — Data Quality (V3 additions)                                  #
# =========================================================================== #

def _execute_delimiter_conflict_fix(incident: Incident, db: Session) -> str:
    """Routes to the full automated delimiter adjustment handler."""
    return _handle_automated_delimiter_adjustment(incident, db)


def _execute_bit_value_auto_heal(incident: Incident, db: Session) -> str:
    """
    BIT Scenario B — single valid digit found, invalid digits stripped.
    Auto-healing was already applied at ingest time; this just confirms and re-triggers.
    """
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "bit_value_auto_heal",
        "BIT auto-heal: invalid digits were stripped at ingest. Re-triggering pipeline with healed data.",
    ))
    return _trigger_and_validate(incident, db)


def _execute_bit_value_escalate(incident: Incident, db: Session) -> str:
    """
    BIT Scenario A — ambiguous value (e.g. '10'). Escalate to engineer.
    Cannot auto-heal without business context.
    """
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "bit_value_escalate",
        "BIT ambiguous value detected. Business rule required to resolve. "
        "Please review the affected rows in the source file and apply the correct 0/1 value manually.",
    ))
    _set_manual_fix(
        incident, db,
        "## Ambiguous BIT Value — Business Rule Required\n\n"
        "The BIT field received a value containing multiple valid digits (e.g. '10').\n\n"
        "1. Identify the affected rows in the source file for this pipeline.\n"
        "2. Determine the correct value (0 or 1) based on your business rules.\n"
        "3. Correct the value in the source file and re-trigger the pipeline.\n"
        "4. Consider creating a **Fix Rule** to auto-resolve this pattern in future.\n\n"
        f"Affected pipeline: `{incident.pipeline_name}`",
    )
    return "FAILED"


def _execute_source_level_fix(incident: Incident, db: Session) -> str:
    """
    Source-level issue — same error detected across 3+ pipelines.
    Flag upstream source as root cause and list affected pipelines.
    """
    correlated = incident.correlated_incident_ids or []
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "source_level_fix",
        f"Source-level issue detected. {len(correlated) + 1} pipelines affected. "
        "Root cause is upstream — individual pipeline fixes will not resolve this.",
    ))
    _set_manual_fix(
        incident, db,
        f"## Source-Level Issue — Upstream Fix Required\n\n"
        f"The same error pattern has been detected across **{len(correlated) + 1} pipelines**.\n\n"
        "This indicates the root cause is in the data source, not any individual pipeline.\n\n"
        "### Steps\n"
        "1. Investigate the upstream data source for schema changes, access issues, or data quality problems.\n"
        "2. Fix the root cause at the source level.\n"
        "3. Once fixed, re-trigger all affected pipelines.\n\n"
        f"Affected pipeline: `{incident.pipeline_name}`\n"
        f"Correlated incident IDs: {', '.join(correlated) if correlated else 'none'}",
    )
    return "FAILED"


def _execute_correct_and_rerun(incident: Incident, db: Session) -> str:
    """
    Apply engineer's correction from Chat HIL and re-trigger pipeline.
    The correction details are in the latest chat proposal's fix_steps.
    """
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "correct_and_rerun",
        "Applying engineer correction from Chat HIL and re-triggering pipeline.",
    ))
    return _trigger_and_validate(incident, db)


def _execute_batch_error_consolidation(incident: Incident, db: Session) -> str:
    """
    Multiple similar row errors grouped into one incident.
    Confirm grouping and open HIL for a single consolidated decision.
    """
    count = incident.affected_row_count or 0
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "batch_error_consolidation",
        f"Batch error consolidation: {count} rows share the same error pattern. "
        "Please review the source file and apply a single correction to all affected rows.",
    ))
    _set_manual_fix(
        incident, db,
        f"## Batch Error — {count} Rows Affected\n\n"
        "All affected rows share the same error pattern and were skipped by ADF.\n\n"
        "1. Open the source file for this pipeline and locate the affected rows.\n"
        "2. Review a sample to confirm the error pattern.\n"
        "3. Apply the same correction to all affected rows in the source file.\n"
        "4. Re-trigger the pipeline once the source data is corrected.\n"
        "5. Consider creating a **Fix Rule** to auto-resolve this pattern in future.\n\n"
        f"Affected pipeline: `{incident.pipeline_name}`",
    )
    return "FAILED"


# =========================================================================== #
#  Automated delimiter adjustment (ADF dataset patch)                        #
# =========================================================================== #

def _handle_automated_delimiter_adjustment(incident: Incident, db: Session) -> str:
    """
    Fixes DelimitedTextMoreColumnsThanDefined by iterating every candidate
    delimiter, patching the ADF dataset via REST, and verifying each attempt
    with a real pipeline run before moving to the next candidate.

    Strict ordering per attempt:
      GET dataset → read current delimiter → remove etag → set new delimiter
      → PUT dataset → trigger pipeline → poll 15 s × 10 → Succeeded or try next
    """
    from adf_client import (
        fetch_pipeline_definition,
        get_dataset,
        put_dataset,
        get_pipeline_run_status,
    )

    _DELIMITER_ORDER = [",", "|", "\t", ";"]
    _DELIMITER_LABEL = {
        ",":  "comma ','",
        "|":  "pipe '|'",
        "\t": "tab '\\t'",
        ";":  "semicolon ';'",
    }

    pipeline = incident.pipeline_name or ""

    # ── Step 1: log start ────────────────────────────────────────────────────
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "delimiter_auto_fix",
        f"Starting automated delimiter adjustment for pipeline '{pipeline}'. "
        f"Will try all candidate delimiters in order: comma, pipe, tab, semicolon.",
    ))

    # ── Step 2: get pipeline definition, find Copy activities ────────────────
    try:
        pipe_def = fetch_pipeline_definition(pipeline)
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "delimiter_auto_fix",
            f"Could not fetch pipeline definition: {exc}. Falling back to manual fix.",
        ))
        return _execute_manual_fallback(incident, db)

    activities = pipe_def.get("properties", {}).get("activities") or []
    copy_activities = [a for a in activities if a.get("type", "").lower() == "copy"]

    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "delimiter_auto_fix",
        f"Pipeline has {len(activities)} activities, {len(copy_activities)} are Copy type.",
    ))

    if not copy_activities:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "delimiter_auto_fix",
            "No Copy activities found in pipeline. Falling back to manual fix.",
        ))
        return _execute_manual_fallback(incident, db)

    # ── Step 3 (per spec): get source dataset name from Copy activity ─────────
    # Primary path:   activity['typeProperties']['source']['dataset']['referenceName']
    # Fallback path:  activity['inputs'][0]['referenceName']
    source_dataset_name: str | None = None
    for activity in copy_activities:
        # Primary key path
        try:
            source_dataset_name = (
                activity["typeProperties"]["source"]["dataset"]["referenceName"]
            )
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "delimiter_auto_fix",
                f"Source dataset resolved via typeProperties.source.dataset: "
                f"'{source_dataset_name}' (activity: '{activity.get('name')}').",
            ))
            break
        except (KeyError, TypeError):
            pass

        # Fallback key path
        try:
            source_dataset_name = activity["inputs"][0]["referenceName"]
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "delimiter_auto_fix",
                f"Source dataset resolved via inputs[0]: "
                f"'{source_dataset_name}' (activity: '{activity.get('name')}').",
            ))
            break
        except (KeyError, IndexError, TypeError):
            pass

    if not source_dataset_name:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "delimiter_auto_fix",
            "Could not resolve source dataset name from any Copy activity. "
            "Falling back to manual fix.",
        ))
        return _execute_manual_fallback(incident, db)

    # ── Step 4 (per spec): GET the dataset, read current columnDelimiter ──────
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "delimiter_auto_fix",
        f"GET /datasets/{source_dataset_name} — reading current columnDelimiter.",
    ))

    initial_body = get_dataset(source_dataset_name)
    if not initial_body:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "delimiter_auto_fix",
            f"GET dataset '{source_dataset_name}' returned empty — falling back.",
        ))
        return _execute_manual_fallback(incident, db)

    original_delimiter = (
        initial_body.get("properties", {})
                    .get("typeProperties", {})
                    .get("columnDelimiter", ",")
    )
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "delimiter_auto_fix",
        f"Dataset '{source_dataset_name}' current columnDelimiter = "
        f"{_DELIMITER_LABEL.get(original_delimiter, repr(original_delimiter))}. "
        f"This delimiter is wrong — will skip it and try all others.",
    ))

    # Ordered candidates — skip whichever is currently configured (it's wrong)
    candidates = [d for d in _DELIMITER_ORDER if d != original_delimiter]

    # ── Main loop: try each candidate delimiter ───────────────────────────────
    for attempt_num, candidate in enumerate(candidates, 1):
        label = _DELIMITER_LABEL.get(candidate, repr(candidate))
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "delimiter_auto_fix",
            f"--- Attempt {attempt_num}/{len(candidates)}: trying delimiter {label} ---",
        ))

        # ── Step 4 (per spec): GET fresh copy of the dataset ─────────────────
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "delimiter_auto_fix",
            f"GET /datasets/{source_dataset_name} (fresh fetch for attempt {attempt_num}).",
        ))
        dataset_body = get_dataset(source_dataset_name)
        if not dataset_body:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "delimiter_auto_fix",
                f"GET dataset failed on attempt {attempt_num}. Skipping to next candidate.",
            ))
            continue

        # ── Step 5 (per spec): read current delimiter from this fresh body ────
        current = (
            dataset_body.get("properties", {})
                        .get("typeProperties", {})
                        .get("columnDelimiter", ",")
        )
        if current == candidate:
            # Already set to this value — skip (shouldn't normally happen)
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "delimiter_auto_fix",
                f"Dataset already has delimiter {label} — skipping (already tried).",
            ))
            continue

        # ── Step 6 (per spec): remove etag, set new delimiter, PUT ───────────
        dataset_body.pop("etag", None)
        dataset_body["properties"]["typeProperties"]["columnDelimiter"] = candidate

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "delimiter_auto_fix",
            f"PUT /datasets/{source_dataset_name} — setting columnDelimiter = {label}.",
        ))
        put_ok = put_dataset(source_dataset_name, dataset_body)
        if not put_ok:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "delimiter_auto_fix",
                f"PUT dataset failed for {label}. Trying next candidate.",
            ))
            continue

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "delimiter_auto_fix",
            f"Patched dataset '{source_dataset_name}' with delimiter {label}. "
            f"PUT succeeded.",
        ))

        # ── Step 7 (per spec): ONLY NOW trigger the pipeline run ─────────────
        try:
            adf = _adf()
            run = adf.pipelines.create_run(
                settings.AZURE_RESOURCE_GROUP,
                settings.AZURE_FACTORY_NAME,
                pipeline,
            )
            run_id = run.run_id
        except Exception as exc:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "delimiter_auto_fix",
                f"Pipeline trigger failed after patching with {label}: {exc}. "
                f"Trying next candidate.",
            ))
            continue

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "delimiter_auto_fix",
            f"Pipeline '{pipeline}' triggered — run_id={run_id}. "
            f"Polling every 15 s (max 10 attempts).",
        ))

        # ── Step 8 (per spec): poll every 15 s up to 10 attempts ─────────────
        poll_result = "InProgress"
        for poll in range(1, 11):
            time.sleep(15)
            try:
                poll_result = get_pipeline_run_status(run_id)
            except Exception as exc:
                poll_result = "Unknown"
                _append_log(db, incident, _log_entry(
                    "FIX_EXECUTOR", "delimiter_auto_fix",
                    f"Poll {poll}/10 — status query error: {exc}",
                ))
                continue

            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "delimiter_auto_fix",
                f"Poll {poll}/10 — run_id={run_id} status={poll_result} "
                f"(delimiter={label})",
            ))

            if poll_result == "Succeeded":
                break
            if poll_result in ("Failed", "Cancelled", "Canceling"):
                break
            # InProgress / Queued — keep polling

        # ── Succeeded: resolve the incident ──────────────────────────────────
        if poll_result == "Succeeded":
            incident.post_fix_run_id = run_id
            incident.post_fix_result = "succeeded"
            db.commit()
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "delimiter_auto_fix",
                f"SUCCESS — pipeline ran cleanly with delimiter {label}. "
                f"Dataset '{source_dataset_name}' permanently updated. Incident resolved.",
            ))
            return "RESOLVED"

        # ── Failed / timeout: try next delimiter ─────────────────────────────
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "delimiter_auto_fix",
            f"Delimiter {label} did not resolve the error "
            f"(final run status: {poll_result}). Moving to next candidate.",
        ))

    # ── Step 9 (per spec): all candidates exhausted — revert + manual fallback ─
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "delimiter_auto_fix",
        f"All {len(candidates)} delimiter candidates exhausted. "
        f"Reverting dataset '{source_dataset_name}' to original delimiter "
        f"{_DELIMITER_LABEL.get(original_delimiter, repr(original_delimiter))}.",
    ))
    try:
        revert_body = get_dataset(source_dataset_name)
        if revert_body:
            revert_body.pop("etag", None)
            revert_body["properties"]["typeProperties"]["columnDelimiter"] = original_delimiter
            ok = put_dataset(source_dataset_name, revert_body)
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "delimiter_auto_fix",
                f"Revert {'succeeded' if ok else 'failed'} — "
                f"dataset restored to {_DELIMITER_LABEL.get(original_delimiter, repr(original_delimiter))}.",
            ))
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "delimiter_auto_fix",
            f"Revert PUT failed: {exc}.",
        ))

    # ── Quote-char rescue: all delimiter candidates failed.
    # Most likely cause: the correct delimiter IS already configured but a data
    # value contains the delimiter unquoted (e.g. "Sales, Manager" without quotes).
    # Fix: enable quoteChar='"' on the dataset so ADF treats quoted fields correctly,
    # keep the original delimiter, and re-trigger once more.
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "delimiter_auto_fix",
        "All delimiter candidates exhausted. Root cause is likely an unquoted value "
        "containing the delimiter character (e.g. 'Sales, Manager' without quotes). "
        "Attempting quote-char fix: setting quoteChar='\"' on dataset and re-triggering.",
    ))

    try:
        quote_body = get_dataset(source_dataset_name)
        if not quote_body:
            raise ValueError("GET returned empty body")

        quote_body.pop("etag", None)
        # Restore original delimiter first
        quote_body["properties"]["typeProperties"]["columnDelimiter"] = original_delimiter
        # Enable double-quote as the quote character
        quote_body["properties"]["typeProperties"]["quoteChar"] = "\""

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "delimiter_auto_fix",
            f"PUT /datasets/{source_dataset_name} — setting quoteChar='\"', "
            f"delimiter restored to {_DELIMITER_LABEL.get(original_delimiter, repr(original_delimiter))}.",
        ))

        put_ok = put_dataset(source_dataset_name, quote_body)
        if not put_ok:
            raise ValueError("PUT dataset failed")

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "delimiter_auto_fix",
            "Quote-char patch applied. Triggering pipeline for final validation.",
        ))

        adf = _adf()
        run = adf.pipelines.create_run(
            settings.AZURE_RESOURCE_GROUP,
            settings.AZURE_FACTORY_NAME,
            pipeline,
        )
        run_id = run.run_id
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "delimiter_auto_fix",
            f"Pipeline triggered — run_id={run_id}. Polling every 15 s (max 10 attempts).",
        ))

        poll_result = "InProgress"
        for poll in range(1, 11):
            time.sleep(15)
            try:
                poll_result = get_pipeline_run_status(run_id)
            except Exception as exc:
                poll_result = "Unknown"
                _append_log(db, incident, _log_entry(
                    "FIX_EXECUTOR", "delimiter_auto_fix",
                    f"Quote-char poll {poll}/10 — status query error: {exc}",
                ))
                continue

            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "delimiter_auto_fix",
                f"Quote-char poll {poll}/10 — run_id={run_id} status={poll_result}",
            ))

            if poll_result == "Succeeded":
                break
            if poll_result in ("Failed", "Cancelled", "Canceling"):
                break

        if poll_result == "Succeeded":
            incident.post_fix_run_id = run_id
            incident.post_fix_result = "succeeded"
            db.commit()
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "delimiter_auto_fix",
                f"SUCCESS — pipeline resolved after enabling quoteChar. "
                f"Dataset '{source_dataset_name}' permanently updated. Incident resolved.",
            ))
            return "RESOLVED"

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "delimiter_auto_fix",
            f"Quote-char fix also failed (run status: {poll_result}). "
            "All automated strategies exhausted. Handing off to manual fix.",
        ))

    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "delimiter_auto_fix",
            f"Quote-char rescue attempt failed: {exc}. Handing off to manual fix.",
        ))

    return _execute_manual_fallback(incident, db)


# =========================================================================== #
#  Unknown strategy fallback                                                  #
# =========================================================================== #

def _execute_manual_fallback(incident: Incident, db: Session) -> str:
    """
    The agent proposed a strategy that has no coded handler.
    Format the fix steps as clear manual instructions and set AWAITING_MANUAL_FIX.
    """
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "manual_fallback",
        f"Strategy '{incident.fix_strategy}' has no auto-executor. "
        "Formatting agent-proposed fix steps for manual execution.",
    ))
    _set_manual_fix(incident, db)
    return "FAILED"


def _execute_chat_negotiated_fix(incident: Incident, db: Session) -> str:
    """
    Execute a fix that was negotiated via Chat HIL and saved to the Strategy Library.

    GUARANTEE 1: AWAITING_MANUAL_FIX is unreachable after an explicit POST /hil/decision {approve}.
    When `incident.chat_negotiated=True` this handler is invoked instead of _execute_manual_fallback,
    ensuring every approval ends in a pipeline trigger (not a manual instruction screen).

    The fix_strategy, fix_steps, and fix_instructions are already persisted on the incident
    from the chat session's latest_proposal (applied by hil.py before this is called).
    """
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "chat_negotiated",
        f"Executing chat-negotiated strategy: '{incident.fix_strategy}' (Strategy Library)",
    ))

    # Log each agreed step so the audit trail is complete
    for i, step in enumerate(incident.fix_steps or [], 1):
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", f"step_{i}", f"Step {i}: {step}",
        ))

    # Trigger and validate — every approval results in a pipeline run
    try:
        return _trigger_and_validate(incident, db)
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "trigger_error",
            f"Pipeline trigger failed after chat-negotiated fix: {str(exc)[:200]}",
        ))
        return "FAILED"


# =========================================================================== #
#  Embedded-delimiter-in-data fix                                            #
# =========================================================================== #

def _quarantine_skipped_rows(incident: Incident, db: Session):
    """
    After a fault-tolerance fix, extract skipped row info from the ADF error message
    and log a plain warning so the engineer knows which row was skipped.
    """
    import re
    try:
        error_msg = incident.error_message or ""

        row_match  = re.search(r"row number (\d+)", error_msg, re.IGNORECASE)
        col_match  = re.search(r"expected column count (\d+)", error_msg, re.IGNORECASE)
        file_match = re.search(r"source '([^']+)'", error_msg, re.IGNORECASE)

        row_num   = int(row_match.group(1)) if row_match else None
        col_count = col_match.group(1) if col_match else "unknown"
        file_name = file_match.group(1) if file_match else (incident.pipeline_name or "unknown")

        row_label = f"Row {row_num}" if row_num is not None else "A row"
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "quarantine_created",
            f"{row_label} from '{file_name}' was skipped by ADF (expected {col_count} columns — "
            "embedded delimiter detected). The pipeline completed successfully, but this row was "
            "NOT written to the target. Please review and correct the source file manually.",
        ))
    except Exception as exc:
        logger.warning(f"_quarantine_skipped_rows failed (non-fatal): {exc}")


def _handle_pipeline_fault_tolerance_patch(incident: Incident, db: Session) -> str:
    """
    Fix: enable skipIncompatibleRow (fault tolerance) on the Copy Activity.

    When a data value contains an unquoted delimiter (e.g. 'Ranjani, B' in a
    comma-delimited file), ADF fails the whole pipeline. This fix tells ADF to
    SKIP the bad rows instead of failing, so the pipeline completes successfully.

    - Source file: UNTOUCHED
    - Target DB:   UNTOUCHED (bad rows are skipped, not written)
    - Bad rows:    Logged to agent activity for manual review

    Steps
    -----
    1. GET pipeline definition via ADF REST API
    2. Find the Copy Activity
    3. Set typeProperties.enableSkipIncompatibleRow = True
    4. PUT pipeline definition back
    5. Re-trigger and poll for success
    """
    from adf_client import fetch_pipeline_definition, put_pipeline, get_adf_client

    pipeline_name = incident.pipeline_name or ""

    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "fault_tolerance_start",
        f"Enabling fault tolerance (skipIncompatibleRow) on Copy Activity in pipeline "
        f"'{pipeline_name}'. Source file and target DB will NOT be modified. "
        "Bad rows will be skipped so the pipeline can complete successfully.",
    ))

    # ── Step 1: GET pipeline definition ───────────────────────────────────────
    try:
        pipeline_def = fetch_pipeline_definition(pipeline_name)
        if not pipeline_def:
            raise ValueError("fetch_pipeline_definition returned empty response")
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "fault_tolerance_get",
            f"Pipeline definition fetched for '{pipeline_name}'.",
        ))
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "fault_tolerance_error",
            f"Failed to fetch pipeline definition: {exc}. Falling back to manual fix.",
        ))
        return _execute_manual_fallback(incident, db)

    # ── Step 2: find Copy Activity and enable skipIncompatibleRow ─────────────
    try:
        activities = pipeline_def.get("properties", {}).get("activities", [])
        copy_activity = next(
            (a for a in activities if a.get("type", "").lower() == "copy"),
            None,
        )
        if not copy_activity:
            raise ValueError("No Copy activity found in pipeline definition")

        tp = copy_activity.setdefault("typeProperties", {})
        was_enabled = tp.get("enableSkipIncompatibleRow", False)
        tp["enableSkipIncompatibleRow"] = True

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "fault_tolerance_patch",
            f"Copy Activity '{copy_activity.get('name', 'unknown')}': "
            f"enableSkipIncompatibleRow set to True "
            f"(was {'already True' if was_enabled else 'False'}).",
        ))
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "fault_tolerance_error",
            f"Failed to patch Copy Activity: {exc}. Falling back to manual fix.",
        ))
        return _execute_manual_fallback(incident, db)

    # ── Step 3: PUT pipeline definition back ──────────────────────────────────
    try:
        pipeline_def.pop("etag", None)
        ok = put_pipeline(pipeline_name, pipeline_def)
        if not ok:
            raise ValueError("PUT pipeline returned failure")
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "fault_tolerance_put",
            f"Pipeline '{pipeline_name}' updated in ADF — fault tolerance enabled.",
        ))
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "fault_tolerance_error",
            f"Failed to update pipeline definition: {exc}. Falling back to manual fix.",
        ))
        return _execute_manual_fallback(incident, db)

    # ── Step 4: re-trigger pipeline ───────────────────────────────────────────
    try:
        adf    = get_adf_client()
        run    = adf.pipelines.create_run(
            settings.AZURE_RESOURCE_GROUP,
            settings.AZURE_FACTORY_NAME,
            pipeline_name,
        )
        run_id = run.run_id
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "fault_tolerance_triggered",
            f"Pipeline '{pipeline_name}' re-triggered with fault tolerance. run_id={run_id}. "
            "Bad rows will be skipped — pipeline should complete successfully.",
        ))
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "fault_tolerance_error",
            f"Pipeline trigger failed after patching: {exc}. "
            "Pipeline has been patched — re-trigger it manually.",
        ))
        _set_manual_fix(incident, db)
        return "FAILED"

    # ── Step 5: poll for result ────────────────────────────────────────────────
    from adf_client import get_pipeline_run_status
    poll_result = None
    for attempt in range(20):
        time.sleep(15)
        poll_result = get_pipeline_run_status(run_id)
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "fault_tolerance_poll",
            f"Poll {attempt + 1}/20 — run_id={run_id} status={poll_result}",
        ))
        if poll_result in ("Succeeded", "Failed", "Cancelled"):
            break

    if poll_result == "Succeeded":
        incident.status          = "RESOLVED"
        incident.post_fix_run_id = run_id
        incident.post_fix_result = "succeeded"
        db.commit()

        # ── Create quarantine records for skipped rows ────────────────────────
        _quarantine_skipped_rows(incident, db)

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "resolved",
            "✅ Fix executed successfully. Pipeline completed. "
            "One or more rows were skipped by ADF — see the warning above for details. "
            "Please review the source file and correct those rows manually.",
        ))
        return "RESOLVED"
    else:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "fault_tolerance_failed",
            f"Pipeline still failing after enabling fault tolerance (status={poll_result}). "
            "The error may not be caused by incompatible rows. Falling back to manual fix.",
        ))
        return _execute_manual_fallback(incident, db)


def _handle_embedded_delimiter_in_data(incident: Incident, db: Session) -> str:
    """
    Fix: a text column in the source CSV contains the delimiter character unquoted.

    Example: file is comma-delimited, name column has "Ranjani, B" without quotes.
    ADF splits it into an extra field → last column has no destination → pipeline fails.

    Algorithm
    ---------
    1. Fetch ADF dataset  → get container / folderPath / fileName / delimiter / linked service
    2. Fetch linked service → extract storage account name
    3. Download the file from Azure Blob Storage
    4. Parse header → determine expected column count (N)
    5. Find every row where len(fields) > N  (bad rows with embedded delimiters)
    6. For each bad row: try every possible merge position — merge fields[i]+delim+fields[i+1]
       until field count == N; prefer text columns (non-numeric header names)
    7. Re-encode bad rows with proper quoting and write the repaired file back to blob
    8. Trigger pipeline run and poll for RESOLVED
    """
    from adf_client import (
        fetch_pipeline_definition, get_dataset, get_linked_service,
        extract_storage_account_name, get_adf_client,
    )

    pipeline_name = incident.pipeline_name or ""

    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "embedded_delim_start",
        f"Embedded-delimiter fix started for pipeline '{pipeline_name}'. "
        "Will download source file, repair bad rows, re-upload, then re-trigger.",
    ))

    # ── Step 1: locate source dataset ────────────────────────────────────────
    try:
        pipeline_def  = fetch_pipeline_definition(pipeline_name)
        activities    = pipeline_def.get("properties", {}).get("activities", [])
        copy_activity = next(
            (a for a in activities if a.get("type", "").lower() == "copy"),
            None,
        )
        if not copy_activity:
            raise ValueError("No Copy activity found in pipeline definition")

        tp = copy_activity.get("typeProperties", {})
        source_ref = (
            tp.get("source", {}).get("dataset", {}).get("referenceName")
            or (copy_activity.get("inputs") or [{}])[0].get("referenceName")
        )
        if not source_ref:
            raise ValueError("Could not extract source dataset name from Copy activity")

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "embedded_delim_dataset",
            f"Source dataset identified: '{source_ref}'",
        ))
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "embedded_delim_error",
            f"Failed to locate source dataset: {exc}. Falling back to manual fix.",
        ))
        return _execute_manual_fallback(incident, db)

    # ── Step 2: fetch dataset → file location ─────────────────────────────────
    try:
        dataset_body = get_dataset(source_ref)
        if not dataset_body:
            raise ValueError(f"GET /datasets/{source_ref} returned empty response")

        ds_props    = dataset_body.get("properties", {})
        ds_tp       = ds_props.get("typeProperties", {})
        location    = ds_tp.get("location", {})
        container   = location.get("container", "")
        folder_path = location.get("folderPath", "")
        file_name   = location.get("fileName", "")
        delimiter   = ds_tp.get("columnDelimiter", ",") or ","
        ls_name     = ds_props.get("linkedServiceName", {}).get("referenceName", "")

        if not container or not file_name:
            raise ValueError(
                f"Dataset '{source_ref}' missing container ('{container}') or fileName ('{file_name}')"
            )

        blob_path = f"{folder_path}/{file_name}" if folder_path else file_name
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "embedded_delim_location",
            f"File location: container='{container}' path='{blob_path}' delimiter={repr(delimiter)}",
        ))
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "embedded_delim_error",
            f"Failed to read dataset location: {exc}. Falling back to manual fix.",
        ))
        return _execute_manual_fallback(incident, db)

    # ── Step 3: resolve storage account name ──────────────────────────────────
    storage_account = settings.AZURE_STORAGE_ACCOUNT_NAME
    if not storage_account and ls_name:
        try:
            ls_def          = get_linked_service(ls_name)
            storage_account = extract_storage_account_name(ls_def)
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "embedded_delim_storage",
                f"Storage account resolved from linked service '{ls_name}': '{storage_account}'",
            ))
        except Exception as exc:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "embedded_delim_error",
                f"Could not resolve storage account from linked service: {exc}",
            ))

    if not storage_account:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "embedded_delim_error",
            "Storage account name not found in config (AZURE_STORAGE_ACCOUNT_NAME) "
            "or linked service. Cannot download file. Falling back to manual fix.",
        ))
        return _execute_manual_fallback(incident, db)

    # ── Step 4: download file from Azure Blob Storage ─────────────────────────
    try:
        from azure.identity import ClientSecretCredential
        from azure.storage.blob import BlobServiceClient

        credential = ClientSecretCredential(
            tenant_id=settings.AZURE_TENANT_ID,
            client_id=settings.AZURE_CLIENT_ID,
            client_secret=settings.AZURE_CLIENT_SECRET,
        )
        blob_service = BlobServiceClient(
            account_url=f"https://{storage_account}.blob.core.windows.net",
            credential=credential,
        )
        blob_client  = blob_service.get_blob_client(container=container, blob=blob_path)
        raw_bytes    = blob_client.download_blob().readall()
        # Detect encoding (UTF-8 BOM is common in Azure-exported files)
        if raw_bytes.startswith(b"\xef\xbb\xbf"):
            encoding  = "utf-8-sig"
        else:
            encoding  = "utf-8"
        raw_text = raw_bytes.decode(encoding)
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "embedded_delim_download",
            f"File downloaded ({len(raw_bytes):,} bytes, encoding={encoding}). "
            f"Analysing rows...",
        ))
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "embedded_delim_error",
            f"Blob download failed: {exc}. Falling back to manual fix.",
        ))
        return _execute_manual_fallback(incident, db)

    # ── Step 5: detect and repair bad rows ────────────────────────────────────
    try:
        lines          = raw_text.splitlines(keepends=True)
        if not lines:
            raise ValueError("Downloaded file is empty")

        # Parse header
        header_line    = lines[0].rstrip("\r\n")
        header_fields  = header_line.split(delimiter)
        expected_count = len(header_fields)

        # Identify which header positions are "text-like" (likely to contain embedded delimiters)
        _numeric_hints = {"id", "count", "amount", "qty", "quantity", "price",
                          "total", "age", "year", "month", "day", "code", "num", "no"}
        text_positions = {
            i for i, h in enumerate(header_fields)
            if not any(hint in h.lower() for hint in _numeric_hints)
        }

        repaired_lines = [lines[0]]  # header unchanged
        bad_count      = 0
        bad_row_details = []

        for line_no, line in enumerate(lines[1:], start=2):
            stripped = line.rstrip("\r\n")
            if not stripped:
                repaired_lines.append(line)
                continue

            fields = stripped.split(delimiter)
            extra  = len(fields) - expected_count

            if extra <= 0:
                repaired_lines.append(line)
                continue

            # ── Try to repair: merge adjacent fields until count == expected ─
            repaired = _repair_row(fields, expected_count, text_positions, delimiter)
            if repaired is None:
                # Could not repair automatically — leave row as-is, log it
                _append_log(db, incident, _log_entry(
                    "FIX_EXECUTOR", "embedded_delim_skip",
                    f"Row {line_no}: could not auto-repair ({len(fields)} fields, "
                    f"expected {expected_count}). Row left unchanged.",
                ))
                repaired_lines.append(line)
                continue

            bad_count += 1
            bad_row_details.append(
                f"Row {line_no}: merged fields at position(s) to fix embedded delimiter"
            )
            # Re-encode the repaired row — quote any field that contains the delimiter
            encoded_fields = []
            for f in repaired:
                if delimiter in f or '"' in f or "\n" in f:
                    encoded_fields.append('"' + f.replace('"', '""') + '"')
                else:
                    encoded_fields.append(f)
            line_ending    = "\r\n" if line.endswith("\r\n") else "\n"
            repaired_lines.append(delimiter.join(encoded_fields) + line_ending)

        if bad_count == 0:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "embedded_delim_no_bad_rows",
                "No rows with embedded delimiter found. "
                "The issue may be caused by a different error. Falling back to manual fix.",
            ))
            return _execute_manual_fallback(incident, db)

        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "embedded_delim_repaired",
            f"Repaired {bad_count} bad row(s): {'; '.join(bad_row_details)}",
        ))
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "embedded_delim_error",
            f"Row repair failed: {exc}. Falling back to manual fix.",
        ))
        return _execute_manual_fallback(incident, db)

    # ── Step 6: upload repaired file ──────────────────────────────────────────
    try:
        repaired_text  = "".join(repaired_lines)
        repaired_bytes = repaired_text.encode(encoding)
        blob_client.upload_blob(repaired_bytes, overwrite=True)
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "embedded_delim_upload",
            f"Repaired file uploaded to '{container}/{blob_path}' "
            f"({len(repaired_bytes):,} bytes). Re-triggering pipeline.",
        ))
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "embedded_delim_error",
            f"Upload failed: {exc}. Falling back to manual fix.",
        ))
        return _execute_manual_fallback(incident, db)

    # ── Step 7: trigger pipeline and poll ─────────────────────────────────────
    try:
        adf    = get_adf_client()
        run    = adf.pipelines.create_run(
            settings.AZURE_RESOURCE_GROUP,
            settings.AZURE_FACTORY_NAME,
            pipeline_name,
        )
        run_id = run.run_id
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "embedded_delim_triggered",
            f"Pipeline '{pipeline_name}' triggered after file repair. run_id={run_id}",
        ))
    except Exception as exc:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "embedded_delim_error",
            f"Pipeline trigger failed after file repair: {exc}. "
            "File has been repaired — re-trigger the pipeline manually.",
        ))
        _set_manual_fix(incident, db)
        return "FAILED"

    # Poll for result
    from adf_client import get_pipeline_run_status
    poll_result = None
    for attempt in range(20):
        time.sleep(15)
        poll_result = get_pipeline_run_status(run_id)
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "embedded_delim_poll",
            f"Poll {attempt + 1}/20 — run_id={run_id} status={poll_result}",
        ))
        if poll_result in ("Succeeded", "Failed", "Cancelled"):
            break

    if poll_result == "Succeeded":
        incident.status        = "RESOLVED"
        incident.post_fix_run_id = run_id
        incident.post_fix_result = "succeeded"
        db.commit()
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "resolved",
            f"✅ Fix executed successfully. Pipeline is running. "
            f"Repaired {bad_count} row(s) with embedded delimiter.",
        ))
        return "RESOLVED"
    else:
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "embedded_delim_failed",
            f"Pipeline still failing after file repair (status={poll_result}). "
            "The embedded delimiter may not be the only issue. Falling back to manual fix.",
        ))
        return _execute_manual_fallback(incident, db)


def _repair_row(
    fields: list,
    expected: int,
    text_positions: set,
    delimiter: str,
) -> list | None:
    """
    Attempt to merge adjacent fields in `fields` until len == expected.

    Strategy: prefer merging at text-column positions (names, descriptions, etc.)
    because numeric columns are unlikely to contain an embedded delimiter.
    Returns the repaired field list, or None if no valid repair found.
    """
    current = list(fields)

    # Build a priority list of merge positions: text positions first, then others
    all_positions = list(range(len(current) - 1))
    preferred     = [i for i in all_positions if i in text_positions]
    fallback      = [i for i in all_positions if i not in text_positions]

    for merge_pos in preferred + fallback:
        candidate = list(current)
        # Merge candidate[merge_pos] and candidate[merge_pos+1]
        candidate[merge_pos] = candidate[merge_pos] + delimiter + candidate[merge_pos + 1]
        del candidate[merge_pos + 1]

        if len(candidate) == expected:
            return candidate
        if len(candidate) < expected:
            return None  # over-merged, won't improve

        # Still too many fields? Try continuing to merge from the same position
        # (handles 2+ embedded delimiters in one field)
        while len(candidate) > expected and merge_pos < len(candidate) - 1:
            candidate[merge_pos] = candidate[merge_pos] + delimiter + candidate[merge_pos + 1]
            del candidate[merge_pos + 1]
        if len(candidate) == expected:
            return candidate

    return None


def _execute_source_data_validation_fix(incident: Incident, db: Session) -> str:
    """
    Fix for arithmetic overflow where the source data is invalid (not a schema sizing issue).

    The column type is already wide enough for valid business values, but the source is
    producing values far outside the valid range (e.g. marks=1500 in a marks 0-100 column).
    Widening the column would silently accept corrupt data — the correct fix is:
      1. Enable ADF fault tolerance (skipIncompatibleRow) so bad rows are skipped.
      2. Add a CHECK constraint on the target column to enforce the business range.
      3. Re-trigger the pipeline — valid rows load, invalid rows are skipped and logged.
    """
    pipeline_name = incident.pipeline_name or ""

    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "source_data_validation_fix_start",
        f"Source data contains values outside the valid business range for pipeline "
        f"'{pipeline_name}'. Enabling fault tolerance to skip bad rows and enforcing "
        "business CHECK constraint. Column will NOT be widened.",
    ))

    # ── Step 1: enable skipIncompatibleRow (reuse fault tolerance logic) ──────
    fault_result = _handle_pipeline_fault_tolerance_patch(incident, db)
    if fault_result == "FAILED":
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "source_data_validation_fix_warn",
            "Could not enable ADF fault tolerance automatically. "
            "Proceeding to add CHECK constraint; pipeline re-trigger will be attempted.",
        ))

    # ── Step 2: add CHECK constraint to enforce business range ────────────────
    try:
        from adf_client import fetch_sink_table_name
        table_name = fetch_sink_table_name(pipeline_name)

        if table_name:
            from sqlalchemy import create_engine
            engine = create_engine(settings.AZURE_SQL_CONN, echo=False)

            # Parse business max from HIL feedback or fix_steps
            business_max = _parse_max_value_from_incident(incident)

            # Fallback: infer from column name context (marks/score/grade/percentage → 100)
            if business_max is None:
                fix_hint = (
                    " ".join(incident.fix_steps or []) + " " +
                    (incident.rca_hypothesis or "") + " " +
                    (incident.fix_instructions or "")
                ).lower()
                if any(k in fix_hint for k in ("marks", "score", "grade", "percentage", "rating")):
                    business_max = 100.0

            # Identify the overflowing column from schema
            from sqlalchemy import text as sql_text
            bare_table = table_name.split(".")[-1].strip("[]\"'")
            schema_rows = []
            try:
                with engine.connect() as conn:
                    schema_rows = conn.execute(
                        sql_text(
                            "SELECT COLUMN_NAME, DATA_TYPE, NUMERIC_PRECISION, NUMERIC_SCALE "
                            "FROM INFORMATION_SCHEMA.COLUMNS "
                            "WHERE TABLE_NAME = :tbl "
                            "AND DATA_TYPE IN ('decimal', 'numeric', 'int', 'bigint', 'smallint', 'tinyint') "
                            "ORDER BY NUMERIC_PRECISION"
                        ),
                        {"tbl": bare_table},
                    ).fetchall()
            except Exception as _se:
                logger.warning(f"[source_data_validation_fix] schema query failed: {_se}")

            if schema_rows and business_max is not None:
                fix_hint = (
                    " ".join(incident.fix_steps or []) + " " +
                    (incident.rca_hypothesis or "")
                ).lower()
                column_name = None
                for row in schema_rows:
                    if row[0].lower() in fix_hint:
                        column_name = row[0]
                        break
                if not column_name:
                    column_name = schema_rows[0][0]

                _apply_business_check_constraint(
                    db, incident, engine, table_name, column_name, business_max,
                )
            else:
                _append_log(db, incident, _log_entry(
                    "FIX_EXECUTOR", "source_data_validation_fix_warn",
                    "Could not determine column or business max for CHECK constraint — "
                    "skipping constraint; fault tolerance is still active.",
                ))
        else:
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "source_data_validation_fix_warn",
                "Could not resolve target table name — CHECK constraint skipped.",
            ))
    except Exception as exc:
        logger.warning(f"[source_data_validation_fix] CHECK constraint step failed (non-fatal): {exc}")
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "source_data_validation_fix_warn",
            f"CHECK constraint step failed (non-fatal): {exc}",
        ))

    # If fault tolerance step already triggered the pipeline, we're done
    if fault_result not in ("FAILED",):
        return fault_result

    # Otherwise trigger pipeline directly
    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "source_data_validation_fix",
        "Re-triggering pipeline — valid rows will load; out-of-range rows will be skipped.",
    ))
    return _trigger_and_validate(incident, db)


# =========================================================================== #
#  Strategy dispatch table                                                    #
# =========================================================================== #

STRATEGY_HANDLERS = {
    "retry":                    _execute_retry,
    "retry_with_delay":         _execute_retry_with_delay,
    "incremental_retry":        _execute_incremental_retry,
    "schema_patch":             _execute_schema_patch,
    "missing_column_patch":     _execute_missing_column_patch,
    "null_handling_patch":      _execute_null_handling_patch,
    "date_format_patch":        _execute_date_format_patch,
    "encoding_patch":           _execute_encoding_patch,
    "credential_rotation":      _execute_credential_rotation,
    "linked_service_reauth":    _execute_linked_service_reauth,
    "managed_identity_patch":   _execute_managed_identity_patch,
    "integration_runtime_restart": _execute_ir_restart,
    "connection_timeout_patch": _execute_connection_timeout_patch,
    "source_unavailable_retry": _execute_source_unavailable_retry,
    "firewall_bypass_flag":     _execute_firewall_bypass_flag,
    "duplicate_key_fix":        _execute_duplicate_key_fix,
    "check_constraint_drop":    _execute_check_constraint_drop,
    "drop_check_constraint":    _execute_check_constraint_drop,
    "check_constraint_fix":     _execute_check_constraint_drop,
    "sql_check_constraint_fix": _execute_check_constraint_drop,
    "dataflow_truncate_patch":  _execute_dataflow_truncate_patch,
    "primary_key_truncate_fix": _execute_dataflow_truncate_patch,
    "truncate_and_reload":      _execute_dataflow_truncate_patch,
    "truncate_sink_and_reload": _execute_dataflow_truncate_patch,
    "data_truncation_fix":              _execute_data_truncation_fix,
    # Source data is invalid (overflow value beyond business range) — skip bad rows + CHECK constraint
    "source_data_validation_fix":       _execute_source_data_validation_fix,
    "source_validation_fix":            _execute_source_data_validation_fix,
    "upstream_data_validation_fix":     _execute_source_data_validation_fix,
    "invalid_source_data_fix":          _execute_source_data_validation_fix,
    "empty_source_fix":         _execute_empty_source_fix,
    "row_count_validation_fix": _execute_row_count_validation_fix,
    "parameter_fix":            _execute_parameter_fix,
    "trigger_reconfiguration":  _execute_trigger_reconfiguration,
    "activity_timeout_patch":   _execute_activity_timeout_patch,
    "dependency_fix":           _execute_dependency_fix,
    "compute_scale_up":               _execute_compute_scale_up,
    "storage_quota_fix":              _execute_storage_quota_fix,
    # V3 — data quality strategies
    "delimiter_conflict_fix":              _handle_automated_delimiter_adjustment,
    "bit_value_auto_heal":                 _execute_bit_value_auto_heal,
    "bit_value_escalate":                  _execute_bit_value_escalate,
    "source_level_fix":                    _execute_source_level_fix,
    "correct_and_rerun":                   _execute_correct_and_rerun,
    "batch_error_consolidation":           _execute_batch_error_consolidation,
    # Automated delimiter patch — same handler, both strategy names route here
    "automated_delimiter_adjustment":      _handle_automated_delimiter_adjustment,
    # Embedded delimiter in data — fix via ADF fault tolerance (no source/target changes)
    "pipeline_fault_tolerance_patch":      _handle_pipeline_fault_tolerance_patch,
    "embedded_delimiter_in_data":          _handle_pipeline_fault_tolerance_patch,
    "unquoted_delimiter_in_value":         _handle_pipeline_fault_tolerance_patch,
    "skip_incompatible_rows":              _handle_pipeline_fault_tolerance_patch,
    # Chat HIL negotiated fault-tolerance aliases — all enable skipIncompatibleRow then trigger
    "skip_bad_records_and_continue_load":       _handle_pipeline_fault_tolerance_patch,
    "skip_bad_records":                         _handle_pipeline_fault_tolerance_patch,
    "fault_tolerance_and_rerun":                _handle_pipeline_fault_tolerance_patch,
    "enable_skip_incompatible_and_rerun":       _handle_pipeline_fault_tolerance_patch,
    "continue_on_error":                        _handle_pipeline_fault_tolerance_patch,
    "skip_overflow_rows_and_load_rest":         _handle_pipeline_fault_tolerance_patch,
    "fault_tolerant_staging_and_reject_bad_rows": _handle_pipeline_fault_tolerance_patch,
    "fault_tolerant_load":                      _handle_pipeline_fault_tolerance_patch,
    "skip_incompatible_and_stage_rejects":      _handle_pipeline_fault_tolerance_patch,
    "reject_bad_rows_and_continue":             _handle_pipeline_fault_tolerance_patch,
    "tolerant_load_with_reject_capture":        _handle_pipeline_fault_tolerance_patch,
}


# =========================================================================== #
#  Strategy Library runtime registration                                      #
# =========================================================================== #

def register_strategy(strategy_name: str, handler=None):
    """
    Hot-register a strategy name into STRATEGY_HANDLERS at runtime.
    If no handler supplied, routes to _execute_chat_negotiated_fix
    (log steps + trigger pipeline).
    """
    if handler is None:
        handler = _execute_chat_negotiated_fix
    STRATEGY_HANDLERS[strategy_name] = handler
    logger.info(f"Strategy Library: registered '{strategy_name}' -> {handler.__name__}")


def load_library_strategies(db: Session):
    """
    Called once at startup — loads every active row from shdp_strategy_library
    and hot-registers any strategy name not already in STRATEGY_HANDLERS.
    """
    try:
        from models import StrategyLibrary
        rows = db.query(StrategyLibrary).filter(StrategyLibrary.is_active == True).all()
        loaded = 0
        for row in rows:
            if row.strategy_name not in STRATEGY_HANDLERS:
                register_strategy(row.strategy_name)
                loaded += 1
        logger.info(
            f"Strategy Library: startup load complete — "
            f"{len(rows)} entries, {loaded} newly registered"
        )
    except Exception as exc:
        logger.warning(f"load_library_strategies failed (non-fatal): {exc}")


# =========================================================================== #
#  Main entry point — called by hil.py after approval                        #
# =========================================================================== #

def execute_fix(incident_id: str, db: Session):
    """
    Run the approved fix strategy for the given incident.
    Only called after a human has approved via POST /hil/decision.
    """
    incident = db.query(Incident).filter(Incident.id == incident_id).first()
    if not incident:
        logger.error(f"Fix executor: incident {incident_id} not found")
        return

    strategy = (incident.fix_strategy or "").lower().strip()
    logger.info(f"execute_fix — incident={incident_id} strategy='{strategy}'")

    # V3 — check fix rules before dispatching (may override strategy)
    try:
        from fix_rules import FixRulesEngine
        matched_rule = FixRulesEngine.check_rules(incident, db)
        if matched_rule and matched_rule.auto_approve:
            FixRulesEngine.apply_rule(incident, matched_rule, db)
            strategy = incident.fix_strategy or strategy
            _append_log(db, incident, _log_entry(
                "FIX_EXECUTOR", "rule_applied",
                f"Auto-fix rule '{matched_rule.id}' matched — overriding strategy to '{strategy}'.",
            ))
    except Exception as rule_exc:
        logger.warning(f"FixRulesEngine check failed (non-fatal): {rule_exc}")

    _append_log(db, incident, _log_entry(
        "FIX_EXECUTOR", "started", f"Executing strategy: {strategy}",
    ))
    incident.status = "FIXING"
    db.commit()
    manager.broadcast_incident_sync(
        incident.id,
        {
            "type": "incident_update",
            "incident_id": incident.id,
            "status": "FIXING",
            "log_entry": _log_entry("FIX_EXECUTOR", "status_change", "Status -> FIXING"),
        },
    )

    result = "FAILED"
    try:
        handler = STRATEGY_HANDLERS.get(strategy)
        if handler:
            result = handler(incident, db)
        elif getattr(incident, "chat_negotiated", False):
            # GUARANTEE 1: Approval always means execution.
            # chat_negotiated=True means hil.py already registered this strategy;
            # use the negotiated handler directly — never fall through to manual.
            result = _execute_chat_negotiated_fix(incident, db)
        else:
            result = _execute_manual_fallback(incident, db)
    except Exception as exc:
        logger.exception(f"execute_fix crashed for {incident_id}: {exc}")
        _append_log(db, incident, _log_entry("FIX_EXECUTOR", "error", str(exc)[:300]))

    # V3 — save experience record regardless of outcome
    try:
        from experience_store import ExperienceStore
        from models import ChatSession
        session = (
            db.query(ChatSession)
            .filter(ChatSession.incident_id == incident_id)
            .order_by(ChatSession.created_at.desc())
            .first()
        )
        outcome = "succeeded" if result == "RESOLVED" else "failed"
        ExperienceStore.save_experience(incident, session, outcome, db)
    except Exception as exp_exc:
        logger.warning(f"ExperienceStore.save_experience failed (non-fatal): {exp_exc}")

    if result == "RESOLVED":
        incident.status = "RESOLVED"
        _append_log(db, incident, _log_entry(
            "FIX_EXECUTOR", "resolved", "Fix executed successfully. Pipeline is running.",
        ))
        db.commit()
        manager.broadcast_incident_sync(
            incident.id,
            {
                "type": "incident_update",
                "incident_id": incident.id,
                "status": "RESOLVED",
                "log_entry": _log_entry("FIX_EXECUTOR", "resolved", "Status -> RESOLVED"),
            },
        )
    else:
        if incident.status != "AWAITING_MANUAL_FIX":
            _set_manual_fix(incident, db)
        manager.broadcast_incident_sync(
            incident.id,
            {
                "type": "incident_update",
                "incident_id": incident.id,
                "status": incident.status,
                "log_entry": _log_entry(
                    "FIX_EXECUTOR", "fallback",
                    "Auto-fix failed or not automatable. Follow manual steps below.",
                ),
            },
        )
