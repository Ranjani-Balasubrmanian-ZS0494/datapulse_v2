"""
Universal webhook receiver.

Accepts failure alerts in ANY format from ANY pipeline tool.
No client validation — single-tenant. Triggers the agent chain
in a background thread.
"""
import json
import logging
from fastapi import APIRouter, BackgroundTasks, Request

from services.incident_service import trigger_incident

logger = logging.getLogger(__name__)
router = APIRouter(tags=["ingest"])


def _pipeline_from_dimensions(data: dict) -> str | None:
    """
    Azure Monitor Common Alert Schema buries the pipeline name in:
      data.alertContext.condition.allOf[0].dimensions where name == "PipelineName"
    """
    try:
        all_of = (
            data.get("alertContext", {})
                .get("condition", {})
                .get("allOf", [])
        )
        dimensions_list = all_of[0].get("dimensions", []) if all_of else []
        return next(
            (d["value"] for d in dimensions_list if d.get("name") == "Name"),
            None,
        )
    except Exception:
        return None


def _extract_fields(body: dict) -> dict:
    """Best-effort field extraction from any webhook payload shape."""

    schema_id = body.get("schemaId", "")
    data = body.get("data", {})
    pipeline_from_dimensions = None

    if isinstance(data, dict) and (
        "properties" in data or "context" in data
        or "alertContext" in data or "essentials" in data
        or "azuremonitor" in schema_id.lower()
    ):
        props = data.get("properties", {}) or {}
        ctx   = data.get("context", {}) or {}

        resource_id = ctx.get("resourceId", "")
        pipeline_from_resource = None
        if "/pipelines/" in resource_id:
            pipeline_from_resource = resource_id.split("/pipelines/")[1].split("/")[0]

        pipeline_from_dimensions = _pipeline_from_dimensions(data)

        body = {
            **body,
            **ctx,
            **props,
            **({"pipeline_name": pipeline_from_resource}
               if pipeline_from_resource and not props.get("pipelineName") else {}),
        }

    def _first(*keys):
        for k in keys:
            v = body.get(k)
            if v is not None:
                return v
        for v in body.values():
            if isinstance(v, dict):
                for k in keys:
                    if v.get(k) is not None:
                        return v.get(k)
        return None

    pipeline_name = _first(
        "pipeline_name", "pipelineName", "pipeline", "dag_id", "dagId",
        "job_name", "jobName", "workflow_name", "workflowName", "name",
    ) or pipeline_from_dimensions

    return {
        "pipeline_name": pipeline_name,
        "error_message": _first(
            "error_message", "ErrorMessage", "errorMessage", "error", "message", "msg",
            "failure_message", "failureMessage", "exception", "detail",
        ),
        "error_code": _first(
            "error_code", "errorCode", "code", "status_code", "statusCode",
            "exit_code", "exitCode",
        ),
        "run_id": _first(
            "run_id", "runId", "pipelineRunId", "correlationId",
            "execution_id", "executionId", "dag_run_id", "dagRunId", "job_id", "jobId",
        ),
        "platform_hint": _first(
            "platform", "source", "tool", "integration", "pipeline_tool",
        ),
        "log_snippet": _first(
            "log", "logs", "log_snippet", "logSnippet", "stack_trace",
            "stackTrace", "traceback",
        ),
        "raw_payload": body,
    }


@router.post("/ingest", status_code=202)
async def ingest_webhook(request: Request, background_tasks: BackgroundTasks):
    # Parse body — accept any JSON
    try:
        body = await request.json()
        if not isinstance(body, dict):
            body = {"raw": body}
    except Exception:
        body = {}

    logger.info(f"Raw webhook body: {json.dumps(body, default=str)}")

    # Ignore "Resolved" Azure Monitor alerts — only process "Fired" alerts
    monitor_condition = body.get("data", {}).get("essentials", {}).get("monitorCondition", "")
    if monitor_condition == "Resolved":
        logger.info("Ignoring Resolved alert — no incident created")
        return {"status": "ignored"}

    fields = _extract_fields(body)
    logger.info(
        f"Webhook received — pipeline={fields.get('pipeline_name')} run_id={fields.get('run_id')}"
    )

    # ADF enrichment — fetch real run details before agents run
    schema_id = body.get("schemaId", "")
    is_azure_monitor = (
        "azuremonitor" in schema_id.lower()
        or (isinstance(body.get("data"), dict)
            and any(k in body["data"] for k in ("context", "properties", "alertContext", "essentials")))
    )

    # Log the fields snapshot before enrichment so we can compare before/after
    logger.info(
        f"[ingest] PRE-ENRICHMENT fields: pipeline={fields.get('pipeline_name')!r} "
        f"run_id={fields.get('run_id')!r} "
        f"error_message={str(fields.get('error_message') or '')[:120]!r} "
        f"is_azure_monitor={is_azure_monitor}"
    )

    if is_azure_monitor:
        run_id      = fields.get("run_id")
        pipeline_nm = fields.get("pipeline_name")

        # ── Step (b): fetch run error details — MUST succeed for RCA to work ────
        enriched = {}
        try:
            from adf_client import fetch_run_details, fetch_latest_failed_run
            if run_id:
                logger.info(f"[ingest] ADF enrichment: fetching run details for run_id={run_id}")
                enriched = fetch_run_details(run_id)
            elif pipeline_nm:
                logger.info(f"[ingest] ADF enrichment: fetching latest failed run for pipeline='{pipeline_nm}'")
                enriched = fetch_latest_failed_run(pipeline_nm)
            else:
                logger.warning("[ingest] ADF enrichment: no run_id and no pipeline_name — skipping")

            if enriched:
                fields = {**fields, **{k: v for k, v in enriched.items() if v is not None}}
                logger.info(
                    f"[ingest] ADF enrichment applied — "
                    f"pipeline={fields.get('pipeline_name')!r} "
                    f"run_id={fields.get('run_id')!r} "
                    f"error_message={str(fields.get('error_message') or '')[:120]!r} "
                    f"failed_activities={len(enriched.get('adf_failed_activities') or [])}"
                )
            else:
                logger.warning(
                    f"[ingest] ADF enrichment returned empty result — "
                    f"pipeline={pipeline_nm!r} run_id={run_id!r}. "
                    "error_message will not be populated from ADF."
                )
        except Exception as exc:
            logger.error(
                f"[ingest] ADF enrichment FAILED — error_message will be empty. "
                f"pipeline={pipeline_nm!r} run_id={run_id!r} | {exc}",
                exc_info=True,
            )

        # ── Step (c): dataflow script enrichment — additive, must not affect (b) ─
        # Only runs if step (b) found an ExecuteDataFlow failed activity.
        # A failure here must NEVER prevent error_message from reaching the RCA agent.
        try:
            from adf_client import fetch_activity_dataflow_name, fetch_dataflow_script
            failed_acts = enriched.get("adf_failed_activities", [])
            exe_act = next(
                (a for a in failed_acts
                 if "executedataflow" in (a.get("activity_type") or "").lower()),
                None,
            )
            if exe_act:
                enriched_run_id = enriched.get("run_id") or fields.get("run_id")
                logger.info(
                    f"[ingest] Dataflow enrichment: ExecuteDataFlow activity "
                    f"'{exe_act.get('activity_name')}' found — fetching dataflow name "
                    f"from run_id={enriched_run_id}"
                )
                df_name = fetch_activity_dataflow_name(
                    enriched_run_id, exe_act.get("activity_name")
                )
                if df_name:
                    logger.info(f"[ingest] Dataflow enrichment: fetching script for '{df_name}'")
                    script = fetch_dataflow_script(df_name)
                    if script:
                        fields["dataflow_name"]   = df_name
                        fields["dataflow_script"] = script
                        logger.info(
                            f"[ingest] Dataflow enrichment applied: '{df_name}' "
                            f"({len(script)} lines added to RCA payload)"
                        )
                    else:
                        logger.warning(
                            f"[ingest] Dataflow enrichment: fetch_dataflow_script('{df_name}') "
                            "returned empty — script not added to payload"
                        )
                else:
                    logger.warning(
                        f"[ingest] Dataflow enrichment: fetch_activity_dataflow_name returned None "
                        f"for run_id={enriched_run_id} activity='{exe_act.get('activity_name')}'"
                    )
            else:
                logger.info(
                    f"[ingest] Dataflow enrichment: no ExecuteDataFlow activity in failed_activities "
                    f"({len(failed_acts)} activities) — skipping dataflow script fetch"
                )
        except Exception as df_exc:
            logger.error(
                f"[ingest] Dataflow script enrichment FAILED (non-fatal — error_message unaffected): "
                f"{df_exc}",
                exc_info=True,
            )

    # Log the final fields snapshot so we can verify what reaches the RCA agent
    logger.info(
        f"[ingest] POST-ENRICHMENT fields: pipeline={fields.get('pipeline_name')!r} "
        f"run_id={fields.get('run_id')!r} "
        f"error_message={str(fields.get('error_message') or '')[:120]!r} "
        f"dataflow_name={fields.get('dataflow_name')!r} "
        f"dataflow_script_lines={len(fields.get('dataflow_script') or [])}"
    )

    # V3 — Pre-validation: if payload contains data rows, run DataValidator
    rows   = body.get("rows") or body.get("data_rows") or []
    schema = body.get("schema") or body.get("columns") or []
    bit_fields = body.get("bit_fields") or []

    if rows and schema:
        try:
            from validator import DataValidator
            validation = DataValidator.validate_batch(rows, schema, bit_fields)
            good_rows  = validation["good_rows"]
            bad_rows   = validation["bad_rows"]
            healed     = validation["auto_healed_rows"]

            if healed:
                logger.info(f"Pre-validation: auto-healed {len(healed)} BIT rows for '{fields.get('pipeline_name')}'")

            if bad_rows:
                logger.warning(
                    f"Pre-validation: {len(bad_rows)} bad rows for '{fields.get('pipeline_name')}' "
                    f"— errors: {validation['error_summary']}"
                )
                # Store bad rows in quarantine + build incident payload
                fields["error_category"]    = "data_quality"
                fields["error_message"]     = (
                    f"Pre-validation found {len(bad_rows)} bad rows: "
                    + ", ".join(f"{k}={v}" for k, v in validation["error_summary"].items())
                )
                fields["affected_row_count"] = len(bad_rows)
                fields["validation_summary"] = validation

                # Quarantine records are created inside trigger_incident via incident_service
                fields["bad_rows"] = bad_rows

            # Pass only good rows forward in the payload
            fields["rows"] = good_rows
        except Exception as val_exc:
            logger.warning(f"Pre-validation failed (continuing without it): {val_exc}")

    background_tasks.add_task(trigger_incident, fields)
    return {"status": "accepted"}
