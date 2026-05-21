"""
Four AI agents that run in sequence after a webhook is received.

Every agent is wrapped in try/except so one failure never crashes the chain.
All GPT-4o calls use temperature=0.2 and response_format=json_object.

Audit trail: every significant step appends a structured log entry to
incident.agent_log and broadcasts it via WebSocket immediately.
"""
import json
import logging
from datetime import datetime, timezone

import httpx
import urllib3
from openai import AzureOpenAI
from sqlalchemy.orm import Session

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def _make_oai() -> AzureOpenAI:
    from config import settings
    return AzureOpenAI(
        api_key=settings.AZURE_OPENAI_API_KEY,
        azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
        api_version=settings.AZURE_OPENAI_API_VERSION,
        http_client=httpx.Client(verify=False),
    )

from config import settings
from models import Incident, Notification
from ws_manager import manager

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
#  Shared helpers — also used by fix_executor via log_agent()                  #
# --------------------------------------------------------------------------- #

def _gpt(client: AzureOpenAI, system: str, user: str) -> dict:
    from config import settings
    resp = client.chat.completions.create(
        model=settings.AZURE_OPENAI_DEPLOYMENT,
        temperature=0.2,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
    )
    return json.loads(resp.choices[0].message.content)


def _log_entry(agent: str, action: str, detail: str) -> dict:
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "agent": agent,
        "action": action,
        "detail": detail,
    }


def _append_log(db: Session, incident: Incident, entry: dict):
    """Append an entry to agent_log, commit, and broadcast over WebSocket."""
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


# Public alias used by fix_executor and hil router
log_agent = _append_log


def _create_notification(db: Session, incident: Incident, message: str):
    notif = Notification(
        incident_id=incident.id,
        message=message,
    )
    db.add(notif)
    db.commit()
    db.refresh(notif)
    unread = db.query(Notification).filter(Notification.is_read == False).count()
    manager.broadcast_notification_sync({"type": "notification", "unread_count": unread})
    return notif


# --------------------------------------------------------------------------- #
#  Agent 1 — Signal Fusion                                                      #
# --------------------------------------------------------------------------- #

def agent_signal_fusion(payload: dict, db: Session):
    """Deduplicates incidents and assigns priority P0-P3."""
    try:
        pipeline_name = payload.get("pipeline_name") or "unknown"

        active_statuses = [
            "DETECTING", "RCA_IN_PROGRESS", "PLAYBOOK_IN_PROGRESS", "AWAITING_HIL"
        ]
        existing = (
            db.query(Incident)
            .filter(
                Incident.pipeline_name == pipeline_name,
                Incident.status.in_(active_statuses),
            )
            .first()
        )
        if existing:
            logger.info(f"Signal Fusion: dedup — returning existing incident {existing.id}")
            return existing

        oai = _make_oai()
        result = _gpt(
            oai,
            system=(
                "You are a pipeline incident triage system. "
                "Given failure details, assign a priority (P0=critical, P1=high, P2=medium, P3=low) "
                "and write a one-line summary. "
                'Return JSON: {"priority": "P0|P1|P2|P3", "summary": "..."}'
            ),
            user=json.dumps({
                "pipeline_name": pipeline_name,
                "error_message": payload.get("error_message"),
                "error_code":    payload.get("error_code"),
                "platform_hint": payload.get("platform_hint"),
            }),
        )

        incident = Incident(
            platform_hint = payload.get("platform_hint"),
            pipeline_name = pipeline_name,
            run_id        = payload.get("run_id"),
            error_message = payload.get("error_message"),
            error_code    = payload.get("error_code"),
            status        = "DETECTING",
            priority      = result.get("priority", "P2"),
            summary       = result.get("summary", ""),
            agent_log     = [],
        )
        db.add(incident)
        db.commit()
        db.refresh(incident)

        entry = _log_entry("SIGNAL_FUSION", "created",
                           f"Incident created — {incident.priority}: {incident.summary}")
        _append_log(db, incident, entry)
        _create_notification(db, incident,
                             f"[{incident.priority}] New incident: {pipeline_name} — {incident.summary}")
        return incident

    except Exception as exc:
        logger.exception(f"Agent 1 (SignalFusion) failed: {exc}")
        try:
            incident = Incident(
                pipeline_name = payload.get("pipeline_name", "unknown"),
                error_message = payload.get("error_message"),
                status        = "DETECTING",
                priority      = "P2",
                summary       = "Signal Fusion failed — manual triage required",
                agent_log     = [_log_entry("SIGNAL_FUSION", "error", str(exc))],
            )
            db.add(incident)
            db.commit()
            db.refresh(incident)
            return incident
        except Exception:
            return None


# --------------------------------------------------------------------------- #
#  Agent 0 — Pre-Validation Agent (data_quality incidents only)                 #
# --------------------------------------------------------------------------- #

def agent_pre_validation(incident: Incident, db: Session, validation_summary: dict) -> Incident:
    """
    Runs before Signal Fusion for data_quality incidents.
    Classifies validation failures, groups similar errors, assesses severity.
    """
    try:
        _append_log(db, incident, _log_entry(
            "PRE_VALIDATION", "started",
            f"Classifying {len(validation_summary.get('bad_rows', []))} validation failures."
        ))

        oai = _make_oai()
        result = _gpt(
            oai,
            system=(
                "You are a data quality engineer. "
                "Given validation failures from a data pipeline, classify the root cause, "
                "group similar errors, assess severity, and recommend an approach. "
                "Return JSON with keys: "
                "error_classification (string), "
                "grouping_summary (string), "
                "severity (one of: critical, high, medium, low), "
                "recommended_approach (string): 'auto_heal' | 'hil_review' | 'quarantine_all'"
            ),
            user=json.dumps({
                "pipeline_name":   incident.pipeline_name,
                "error_summary":   validation_summary.get("error_summary", {}),
                "bad_row_count":   len(validation_summary.get("bad_rows", [])),
                "bad_rows_sample": validation_summary.get("bad_rows", [])[:5],
            }),
        )

        summary = (
            f"[PRE-VALIDATION] {result.get('grouping_summary', '')} | "
            f"Severity: {result.get('severity', 'unknown')} | "
            f"Approach: {result.get('recommended_approach', 'hil_review')}"
        )
        _append_log(db, incident, _log_entry("PRE_VALIDATION", "completed", summary))
        return incident

    except Exception as exc:
        logger.exception(f"Agent 0 (PreValidation) failed for incident {incident.id}: {exc}")
        _append_log(db, incident, _log_entry("PRE_VALIDATION", "error", str(exc)))
        return incident


# --------------------------------------------------------------------------- #
#  Generic pipeline structure enrichment (used by Agent 2)                     #
# --------------------------------------------------------------------------- #

def _enrich_rca_with_pipeline_structure(pipeline_name: str) -> str:
    """
    Generic enrichment for any ADF pipeline: fetches the pipeline definition,
    then for every Copy activity resolves the sink dataset and queries
    INFORMATION_SCHEMA.COLUMNS; for every ExecuteDataFlow activity fetches
    the dataflow scriptLines.

    Returns a formatted context string to inject into the RCA prompt.
    Returns "" on any failure so the caller always degrades gracefully.
    """
    try:
        from adf_client import fetch_pipeline_definition, get_dataset, fetch_dataflow_definition
        from sqlalchemy import create_engine, text as sa_text

        pipeline_def = fetch_pipeline_definition(pipeline_name)
        if not pipeline_def:
            return ""

        activities = pipeline_def.get("properties", {}).get("activities", [])
        sections: list[str] = []

        for act in activities:
            act_type   = act.get("type", "")
            act_name   = act.get("name", "unknown")
            type_props = act.get("typeProperties", {})

            # ── Copy activity ──────────────────────────────────────────────────
            if act_type == "Copy":
                # Source dataset
                source_ds = ""
                inputs = act.get("inputs", [])
                if inputs:
                    source_ds = inputs[0].get("referenceName", "")

                # Sink dataset — try typeProperties.sink.dataset first, then outputs
                sink_ds = ""
                sink_cfg = type_props.get("sink", {})
                if isinstance(sink_cfg, dict):
                    sink_ref = sink_cfg.get("dataset", {})
                    if isinstance(sink_ref, dict):
                        sink_ds = sink_ref.get("referenceName", "")
                if not sink_ds:
                    outputs = act.get("outputs", [])
                    if outputs:
                        sink_ds = outputs[0].get("referenceName", "")

                # Extract source query — critical for detecting CAST precision mismatches
                src_cfg   = type_props.get("source", {})
                src_query = src_cfg.get("sqlReaderQuery") or src_cfg.get("query") or ""

                struct_block = (
                    f"=== Pipeline Structure ===\n"
                    f"Activity: {act_name} (Copy)\n"
                    f"Source dataset: {source_ds or 'unknown'}\n"
                    f"Sink dataset: {sink_ds or 'unknown'}"
                    + (
                        f"\nSource query:\n{src_query}"
                        if src_query else ""
                    )
                )

                schema_block = ""
                if sink_ds:
                    try:
                        ds_def    = get_dataset(sink_ds)
                        ds_type   = ds_def.get("properties", {}).get("type", "")
                        ds_tp     = ds_def.get("properties", {}).get("typeProperties", {})
                        is_sql_ds = "sql" in ds_type.lower()

                        if is_sql_ds:
                            # Resolve table name — handles string, expression dict, schema+table
                            raw_table = ds_tp.get("tableName") or ds_tp.get("table")
                            if not raw_table:
                                schema_part = ds_tp.get("schema", "dbo")
                                table_part  = ds_tp.get("table", "")
                                if table_part:
                                    raw_table = f"{schema_part}.{table_part}"
                            if isinstance(raw_table, dict):
                                raw_table = raw_table.get("value", "")
                            raw_table = (raw_table or "").strip()

                            if raw_table and settings.AZURE_SQL_CONN:
                                table_only = raw_table.split(".")[-1].strip("[]'\"")
                                try:
                                    engine = create_engine(settings.AZURE_SQL_CONN)
                                    with engine.connect() as conn:
                                        rows = conn.execute(sa_text(
                                            "SELECT COLUMN_NAME, DATA_TYPE, NUMERIC_PRECISION, "
                                            "NUMERIC_SCALE, CHARACTER_MAXIMUM_LENGTH, IS_NULLABLE "
                                            "FROM INFORMATION_SCHEMA.COLUMNS "
                                            "WHERE TABLE_NAME = :tname "
                                            "ORDER BY ORDINAL_POSITION"
                                        ), {"tname": table_only}).fetchall()

                                    if rows:
                                        col_lines = [
                                            "column_name | data_type | precision/length | nullable"
                                        ]
                                        for col_name, data_type, num_prec, num_scale, char_len, nullable in rows:
                                            if num_prec is not None:
                                                pl = (
                                                    f"{num_prec},{num_scale}"
                                                    if num_scale is not None
                                                    else str(num_prec)
                                                )
                                            elif char_len is not None:
                                                pl = str(char_len)
                                            else:
                                                pl = "-"
                                            col_lines.append(
                                                f"{col_name} | {data_type} | {pl} | {nullable}"
                                            )
                                        schema_block = (
                                            f"\n\n=== Target Table Schema ===\n"
                                            f"Target table schema for {raw_table}:\n"
                                            + "\n".join(col_lines)
                                        )
                                except Exception as sql_exc:
                                    logger.warning(
                                        f"[RCA enrich] schema query failed for '{raw_table}': {sql_exc}"
                                    )
                    except Exception as ds_exc:
                        logger.warning(
                            f"[RCA enrich] dataset lookup failed for sink '{sink_ds}': {ds_exc}"
                        )

                sections.append(struct_block + schema_block)

            # ── ExecuteDataFlow activity ───────────────────────────────────────
            elif act_type == "ExecuteDataFlow":
                df_ref  = type_props.get("dataflow") or type_props.get("dataFlow") or {}
                df_name = df_ref.get("referenceName", "") if isinstance(df_ref, dict) else ""

                struct_block = (
                    f"=== Pipeline Structure ===\n"
                    f"Activity: {act_name} (ExecuteDataFlow)\n"
                    f"Dataflow: {df_name or 'unknown'}"
                )
                script_block = ""
                if df_name:
                    try:
                        df_def       = fetch_dataflow_definition(df_name)
                        script_lines = (
                            df_def.get("properties", {})
                                  .get("typeProperties", {})
                                  .get("scriptLines", [])
                        )
                        if script_lines:
                            script_block = (
                                f"\n\n=== Dataflow Script (if applicable) ===\n"
                                f"Dataflow script for {df_name}:\n"
                                + "\n".join(script_lines)
                            )
                    except Exception as df_exc:
                        logger.warning(
                            f"[RCA enrich] dataflow script fetch failed for '{df_name}': {df_exc}"
                        )

                sections.append(struct_block + script_block)

        return "\n\n".join(sections)

    except Exception as exc:
        logger.warning(
            f"[RCA enrich] pipeline structure enrichment failed for '{pipeline_name}': {exc}"
        )
        return ""


# --------------------------------------------------------------------------- #
#  Agent 2 — Root Cause Analysis                                                #
# --------------------------------------------------------------------------- #

def agent_rca(incident: Incident, db: Session, payload: dict | None = None, hil_feedback: str | None = None) -> Incident:
    """Performs root cause analysis on the incident."""
    try:
        has_adf = bool(payload and payload.get("adf_failed_activities"))
        detail_msg = (
            "Analysing ADF activity run logs and error details."
            if has_adf else
            "Analysing error logs and pipeline definition."
        )
        _append_log(db, incident, _log_entry("RCA", "started", detail_msg))

        oai = _make_oai()

        rca_input: dict = {
            "pipeline_name": incident.pipeline_name,
            "error_message": incident.error_message,
            "error_code":    incident.error_code,
            "platform_hint": incident.platform_hint,
        }
        if payload:
            if payload.get("log_snippet"):
                rca_input["activity_run_logs"] = payload["log_snippet"]
            if payload.get("adf_failed_activities"):
                rca_input["adf_failed_activities"] = payload["adf_failed_activities"]
            if payload.get("adf_run_status"):
                rca_input["adf_run_status"] = payload["adf_run_status"]

        # V3 — inject past experience context
        past_lessons = ""
        try:
            from experience_store import ExperienceStore
            past_lessons = ExperienceStore.get_lessons_for_agent(incident, db)
        except Exception:
            pass

        system_prompt = (
            "You are a data pipeline reliability engineer. "
            "Analyse the pipeline failure and return a root cause analysis. "
            "If ADF activity-level run logs or failed_activities details are provided, "
            "use them to produce a high-confidence, specific diagnosis. "
            "Return JSON with keys: "
            "hypothesis (string), confidence (float 0.0-1.0), "
            "evidence (list of strings), "
            "error_category (one of: connection_failure, schema_mismatch, timeout, "
            "permission_error, data_quality, unknown)"
            "\n\n"
            "CRITICAL — AUTHORITATIVE SCHEMA SOURCE:\n\n"
            "The input may contain an 'actual_target_schema_from_db' field AND/OR a "
            "'=== Target Table Schema ===' section. Both are queried live from "
            "INFORMATION_SCHEMA at analysis time and are the ground truth for column names, "
            "types, precision, and scale. They MUST take precedence over any schema "
            "information reported by ADF (e.g. adf_failed_activities, dataset structure "
            "definitions, translator mappings, or Copy activity schemas). "
            "If 'actual_target_schema_from_db' is present, treat it as the single source of "
            "truth for column types. "
            "When stating a column type in your hypothesis or evidence, always use the value "
            "from these live DB sources — never from ADF metadata."
            "\n\n"
            "IMPORTANT — CHECK CONSTRAINT VIOLATIONS:\n\n"
            "When the error message mentions a SQL CHECK constraint violation, "
            "do NOT immediately conclude the constraint is wrong. CHECK "
            "constraints are usually guard rails catching real data problems "
            "from upstream.\n\n"
            "Before proposing to drop or modify a constraint:\n\n"
            "1. Look at the constraint NAME for clues. Names like "
            "'chk_name_no_garbled', 'chk_no_mojibake', 'chk_no_replacement', "
            "'chk_ascii_only', 'chk_valid_email' tell you what the constraint is checking.\n\n"
            "2. Known upstream causes for common constraint patterns:\n"
            "   - 'no_garbled' / 'no_mojibake' / 'no_replacement' constraint → "
            "encoding mismatch upstream. Two signatures to look for:\n"
            "     (a) MOJIBAKE — valid but wrong characters like Ã©, JosÃ©, "
            "SÃ£o, Â£, â€™. Happens when UTF-8 bytes are misread as Windows-1252.\n"
            "     (b) REPLACEMENT CHARACTERS — U+FFFD (appears as \ufffd) or nchar(65533). "
            "Happens when Windows-1252 (or other non-UTF-8) bytes are misread as UTF-8 "
            "and the decoder cannot interpret them at all.\n"
            "     Both signatures point to the same root cause: the source dataset's "
            "encodingName does not match the actual file encoding. "
            "Fix: encoding_patch (update encodingName on the source dataset).\n"
            "   - 'ascii_only' constraint → encoding mismatch or unclean source\n"
            "   - 'valid_date' constraint → date parsing issue upstream\n"
            "   - 'not_null' constraint → a parse failure somewhere upstream "
            "silently produced NULL\n\n"
            "3. If the pipeline name or constraint name suggests international / "
            "multi-byte character data ('international', 'customers', 'names', "
            "'i18n'), and the constraint is rejecting data, the FIRST suspect "
            "should be ENCODING MISMATCH, not the constraint.\n\n"
            "4. The correct fix is almost always to fix the upstream cause, "
            "NOT to drop the guard rail."
            "\n\n"
            "IMPORTANT — Cascading error pattern: When the error contains "
            "'DelimitedTextMoreColumnsThanDefined' or 'more columns than expected', "
            "the ROOT CAUSE is an unquoted delimiter character inside a data value in the "
            "source file (e.g. a name field like 'Sunita,Krishnan' containing a comma). "
            "The 'MappingColumnNameNotFoundInSourceFile' error that often appears alongside "
            "it is a CASCADING secondary effect — every column after the bad value shifts "
            "right by one, so the last expected column has no data. "
            "The ADF error message tells you EXACTLY which row is bad (e.g. 'row number 9'). "
            "Extract and mention the specific row number and expected column count in your hypothesis. "
            "Set error_category='data_quality', confidence >= 0.90, and state clearly which row "
            "is the problem and why (unquoted delimiter in a text field like name/address/description)."
            "\n\n"
            "IMPORTANT — Arithmetic overflow pattern: When the error contains "
            "'arithmetic overflow' or 'overflow error converting' together with 'decimal', "
            "'numeric', or 'int', there are TWO possible sub-cases — determine which applies:\n\n"
            "CRITICAL — CHECK SOURCE QUERY CASTS FIRST: If pipeline_structure_context includes "
            "a 'Source query' field, read it carefully before concluding sub-case. "
            "If the source query contains CAST(column AS DECIMAL(P,S)) and P,S are NARROWER than "
            "what the overflowing value requires (e.g. CAST(marks AS DECIMAL(2,0)) which can only "
            "hold 0–99, but the source has marks=100), then the overflow is caused by the CAST "
            "expression in the source query — NOT by the target DB column being too small and NOT "
            "by the source value being corrupt. This is Sub-case A: the CAST precision must be "
            "widened (e.g. DECIMAL(2,0) → DECIMAL(3,0)). Do NOT classify as Sub-case B just "
            "because the DB column (e.g. decimal(3,0)) looks wide enough — the CAST in the source "
            "query is the bottleneck.\n\n"
            "Sub-case A — Column or CAST is genuinely too small for a valid business value: "
            "The overflowing value is a legitimate data value that the CAST type or column cannot hold "
            "(e.g. marks=100 fails CAST(marks AS DECIMAL(2,0)) which can only hold up to 99). "
            "Here the CAST or schema is undersized. "
            "Fix: widen the CAST in the source query AND/OR the target column "
            "(e.g. DECIMAL(2,0) → DECIMAL(3,0)).\n\n"
            "Sub-case B — Column is already wide enough; the source data is invalid: "
            "The overflowing value is far beyond any reasonable business range, meaning the source "
            "is producing garbage data (e.g. marks=1500 overflowing a marks column typed DECIMAL(3,0) "
            "which can already hold up to 999 — but valid marks are 0–100, so 1500 is corrupt data). "
            "Widening the column would be the WRONG fix here — it just allows more corrupt data in. "
            "Fix: do NOT widen the column. Instead flag the source data as invalid, and propose "
            "skipping the offending rows (pipeline fault tolerance) while adding a CHECK constraint "
            "to enforce the business range (e.g. marks BETWEEN 0 AND 100).\n\n"
            "How to tell which sub-case applies: "
            "Look at the column name and context for domain hints (e.g. 'marks', 'score', 'grade', "
            "'percentage', 'rating' → max 100; 'age' → max ~150; 'quantity' → depends on domain). "
            "If the column is already typed wide enough to hold valid business values (e.g. DECIMAL(3,0) "
            "for marks that go up to 100) but the overflow still occurs, you are in Sub-case B. "
            "State this clearly in your hypothesis: the source data is invalid, not the schema.\n\n"
            "Set error_category='data_quality', confidence >= 0.90 for both sub-cases. "
            "In your hypothesis: name the column, state the current type (e.g. 'decimal(2,0)'), "
            "state the max value the current type can hold (e.g. 'max storable value is 99'), "
            "give the overflow value (e.g. '100 overflows DECIMAL(2,0)'), "
            "state the required new type (e.g. 'must be widened to DECIMAL(3,0)'), "
            "and clearly state which sub-case this is and why. "
            "For Sub-case A always include the exact before→after type change in the hypothesis "
            "(e.g. 'The column marks is currently decimal(2,0) and must be widened to decimal(3,0) "
            "so that the value 100 can be stored in the target DB.')."
            "\n\n"
            "IMPORTANT — Encoding/character set pattern: When the error contains words like "
            "'encoding', 'charset', 'character set', 'invalid byte', 'illegal character', "
            "'codepage', 'Windows-1252', 'Latin-1', 'ISO-8859', 'UTF', 'unicode', "
            "'invalid character', 'could not read', 'invalid data in source file', "
            "or the pipeline name contains 'international', 'global', 'eu', 'latin', "
            "the ROOT CAUSE is a character encoding mismatch — the source CSV file uses a "
            "non-UTF-8 encoding (e.g. Windows-1252 or Latin-1) but the ADF dataset is "
            "configured for UTF-8, causing special characters (accents, umlauts, currency "
            "symbols) to fail during read. "
            "Set error_category='data_quality', confidence >= 0.85. "
            "In your hypothesis: state that the source file encoding does not match the "
            "dataset encodingName setting in ADF, and that the fix is to change the "
            "dataset encodingName to 'Windows-1252' (or the actual file encoding) via "
            "the ADF dataset typeProperties."
            "\n\n"
            "IMPORTANT — CHECK constraint pattern: When the error contains "
            "'conflicted with the CHECK constraint', 'chk_', or 'CHECK constraint' followed "
            "by a constraint name, the ROOT CAUSE is a SQL Server CHECK constraint on the "
            "target table that is blocking valid data values (e.g. accented names, special "
            "characters, or values outside the allowed range). "
            "Set error_category='data_quality', confidence >= 0.90. "
            "In your hypothesis: name the exact constraint, state which column/table it is on, "
            "explain what values are being blocked, and state the fix is to DROP the constraint."
            "\n\n"
            "IMPORTANT — PRIMARY KEY violation pattern: When the error contains "
            "'Violation of PRIMARY KEY constraint', 'Cannot insert duplicate key', or "
            "'duplicate key row', the ROOT CAUSE is that the target table already contains "
            "data from a previous run and the pipeline does not clear it before inserting. "
            "Set error_category='data_quality', confidence >= 0.90. "
            "In your hypothesis: state that the table is not truncated before each run, "
            "and the fix is to add truncate:true to the dataflow sink block so the table "
            "is cleared automatically before every insert."
            "\n\n"
            "IMPORTANT — Upstream silent failure pattern: When you see a sink-level error "
            "(NOT NULL violation, type mismatch, constraint error at the sink), ALWAYS check "
            "whether the symptom was caused by an upstream silent failure in the dataflow. "
            "Common upstream traps:\n"
            "- toDate(col, 'format') returns NULL on parse failure — a downstream NOT NULL "
            "  error may actually be a date format mismatch (e.g. source has MM/dd/yyyy but "
            "  the dataflow calls toDate(col, 'dd/MM/yyyy')).\n"
            "- toInteger / toDecimal silently return NULL on unparseable input.\n"
            "- Encoding mismatches produce garbled strings, not exceptions.\n"
            "If `dataflow_script` is provided in the incident payload, READ it carefully and "
            "look for toDate(), toInteger(), toDecimal(), etc. If the observed error could be "
            "explained by a silent upstream parse failure, your hypothesis MUST name that "
            "upstream transformation as the root cause — not the downstream constraint error. "
            "Set error_category='data_quality', confidence >= 0.90. "
            "For a date format mismatch found in the dataflow script, set fix_strategy hint "
            "to 'date_format_patch' in your evidence list."
        )
        if past_lessons:
            system_prompt += f"\n\nRelevant past experiences:\n{past_lessons}"

        # Pass dataflow script into the RCA input if available (enriched by ingest.py)
        if payload and payload.get("dataflow_script"):
            script_lines = payload["dataflow_script"]
            joined = "\n".join(script_lines) if isinstance(script_lines, list) else str(script_lines)
            rca_input["dataflow_script"] = (
                f"Dataflow script for context:\n```\n{joined}\n```"
            )
        if payload and payload.get("dataflow_name"):
            rca_input["dataflow_name"] = payload["dataflow_name"]
        if hil_feedback:
            rca_input["hil_feedback"] = (
                f"IMPORTANT: A human engineer reviewed the previous proposed fix and rejected it "
                f"with this feedback: '{hil_feedback}'. Reconsider your root cause analysis "
                f"with this guidance in mind. Previous hypothesis: "
                f"{incident.rca_hypothesis or 'N/A'}. Previous fix strategy: "
                f"{incident.fix_strategy or 'N/A'}."
            )

        # Generic pipeline structure enrichment — works for any pipeline
        try:
            pipeline_context = _enrich_rca_with_pipeline_structure(incident.pipeline_name)
            if pipeline_context:
                rca_input["pipeline_structure_context"] = pipeline_context
                _append_log(db, incident, _log_entry(
                    "RCA", "enriched",
                    f"Pipeline structure context fetched for '{incident.pipeline_name}'."
                ))
        except Exception as _enrich_exc:
            logger.warning(f"[RCA] pipeline structure enrichment skipped: {_enrich_exc}")

        # Direct DB schema lookup — always runs as an authoritative fallback.
        # adf_failed_activities can report stale ADF dataset schema (wrong precision/scale).
        # Querying INFORMATION_SCHEMA here guarantees the real column types reach the model
        # even if _enrich_rca_with_pipeline_structure failed or returned empty.
        try:
            from adf_client import fetch_sink_table_name
            from sqlalchemy import create_engine, text as _sa_text
            _sink_table = fetch_sink_table_name(incident.pipeline_name or "")
            if _sink_table and settings.AZURE_SQL_CONN:
                _bare = _sink_table.split(".")[-1].strip("[]\"'")
                _engine = create_engine(settings.AZURE_SQL_CONN, echo=False)
                with _engine.connect() as _conn:
                    _rows = _conn.execute(_sa_text(
                        "SELECT COLUMN_NAME, DATA_TYPE, NUMERIC_PRECISION, NUMERIC_SCALE, "
                        "CHARACTER_MAXIMUM_LENGTH, IS_NULLABLE "
                        "FROM INFORMATION_SCHEMA.COLUMNS "
                        "WHERE TABLE_NAME = :tbl ORDER BY ORDINAL_POSITION"
                    ), {"tbl": _bare}).fetchall()
                if _rows:
                    _col_lines = ["column | type | precision,scale | nullable"]
                    for _cn, _dt, _np, _ns, _cl, _nl in _rows:
                        if _np is not None:
                            _pl = f"{_np},{_ns}" if _ns is not None else str(_np)
                        elif _cl is not None:
                            _pl = str(_cl)
                        else:
                            _pl = "-"
                        _col_lines.append(f"{_cn} | {_dt} | {_pl} | {_nl}")
                    rca_input["actual_target_schema_from_db"] = (
                        f"AUTHORITATIVE schema for table '{_sink_table}' "
                        f"(queried live from INFORMATION_SCHEMA — use this, not ADF metadata):\n"
                        + "\n".join(_col_lines)
                    )
                    _append_log(db, incident, _log_entry(
                        "RCA", "schema_fetched",
                        f"Live DB schema for '{_sink_table}': "
                        + ", ".join(
                            f"{r[0]} {r[1]}({r[2]},{r[3]})" if r[3] is not None
                            else f"{r[0]} {r[1]}" for r in _rows
                        ),
                    ))
        except Exception as _db_schema_exc:
            logger.warning(f"[RCA] direct DB schema lookup skipped: {_db_schema_exc}")

        result = _gpt(oai, system=system_prompt, user=json.dumps(rca_input))

        incident.rca_hypothesis     = result.get("hypothesis", "")
        incident.rca_confidence     = float(result.get("confidence", 0.5))
        incident.rca_evidence       = result.get("evidence", [])
        incident.rca_error_category = result.get("error_category", "unknown")
        incident.status             = "RCA_IN_PROGRESS"
        incident.updated_at         = datetime.now(timezone.utc)
        db.commit()

        confidence = incident.rca_confidence
        low_conf_tag = " [LOW CONFIDENCE — flagged for manual review]" if confidence < 0.6 else ""
        detail = (f"Hypothesis: {incident.rca_hypothesis} "
                  f"(confidence={confidence:.2f}){low_conf_tag}")
        _append_log(db, incident, _log_entry("RCA", "completed", detail))
        _create_notification(db, incident,
                             f"RCA complete for {incident.pipeline_name}: "
                             f"{incident.rca_error_category}{low_conf_tag}")
        return incident

    except Exception as exc:
        logger.exception(f"Agent 2 (RCA) failed for incident {incident.id}: {exc}")
        # Smart fallback — pattern-match known ADF error codes for useful diagnosis
        import re as _re
        err_code     = (incident.error_code or "").lower()
        err_msg_raw  = (incident.error_message or "")
        err_msg      = err_msg_raw.lower()

        if any(k in err_code or k in err_msg for k in (
            "delimitedtextmorecolumnsthandefined", "more columns than expected column count",
        )):
            # Extract row number and expected column count from the ADF error message
            row_match = _re.search(r"row number (\d+)", err_msg_raw, _re.IGNORECASE)
            col_match = _re.search(r"expected column count (\d+)", err_msg_raw, _re.IGNORECASE)
            row_num   = row_match.group(1) if row_match else "unknown"
            col_count = col_match.group(1) if col_match else "unknown"

            incident.rca_hypothesis     = (
                f"Embedded delimiter in data — row {row_num} of the source file has more fields "
                f"than the expected {col_count} columns. A text field (likely 'name') contains "
                "the delimiter character (comma) unquoted. For example: 'Sunita,Krishnan' is "
                "treated as two separate columns instead of one name field. This shifts every "
                "subsequent column right by one, causing the last column to overflow with no "
                "destination. The MappingColumnNameNotFoundInSourceFile error is a cascading "
                "secondary effect of this column shift — not the root cause."
            )
            incident.rca_confidence     = 0.90
            incident.rca_evidence       = [
                f"ADF error: row {row_num} found more columns than expected count {col_count}",
                "DelimitedTextMoreColumnsThanDefined — unquoted delimiter inside a data value",
                "MappingColumnNameNotFoundInSourceFile is a cascading secondary effect of column shift",
            ]
            incident.rca_error_category = "data_quality"
        elif any(k in err_code or k in err_msg for k in (
            "userErrorInvalidColumnCountInCsvFile".lower(),
            "delimiter", "column count mismatch",
        )):
            incident.rca_hypothesis     = (
                "Delimiter conflict detected — more columns found than the schema defines. "
                "A data value likely contains the delimiter character unescaped."
            )
            incident.rca_confidence     = 0.7
            incident.rca_evidence       = ["Error code indicates column count mismatch in delimited file"]
            incident.rca_error_category = "data_quality"
        elif any(k in err_code or k in err_msg for k in ("connection", "timeout", "network", "unreachable")):
            incident.rca_hypothesis     = "Connection or network failure detected in pipeline execution."
            incident.rca_confidence     = 0.65
            incident.rca_evidence       = ["Error indicates connectivity issue"]
            incident.rca_error_category = "connection_failure"
        elif any(k in err_code or k in err_msg for k in ("permission", "unauthorized", "forbidden", "access")):
            incident.rca_hypothesis     = "Permission or authorization failure — insufficient access rights."
            incident.rca_confidence     = 0.65
            incident.rca_evidence       = ["Error indicates permission/auth issue"]
            incident.rca_error_category = "permission_error"
        elif any(k in err_code or k in err_msg for k in (
            "mappingcolumnnamenotfoundinsourcefile", "column mapping cannot be found",
            "column specified in column mapping", "cannot be found in",
        )):
            incident.rca_hypothesis     = (
                "A column referenced in the ADF column mapping does not exist in the source file. "
                "The source file may be missing a column or has a different header name."
            )
            incident.rca_confidence     = 0.80
            incident.rca_evidence       = ["Error code MappingColumnNameNotFoundInSourceFile — mapped column absent from source"]
            incident.rca_error_category = "schema_mismatch"
        elif any(k in err_code or k in err_msg for k in (
            "arithmetic overflow", "overflow error converting",
        )):
            # Extract type info for a precise hypothesis
            type_match = _re.search(r"data type (\w+(?:\(\d+(?:,\d+)?\))?)", err_msg_raw, _re.IGNORECASE)
            current_type = type_match.group(1) if type_match else "DECIMAL"
            incident.rca_hypothesis     = (
                f"Arithmetic overflow — a data value is too large for the target column type "
                f"({current_type}). For example, a value of 100 cannot be stored in DECIMAL(2,0) "
                f"because that type only holds up to 99. "
                f"Fix: widen the target column (ALTER TABLE ... ALTER COLUMN marks DECIMAL(3,0)) "
                f"and re-trigger the pipeline."
            )
            incident.rca_confidence     = 0.90
            incident.rca_evidence       = [
                f"Error: arithmetic overflow converting to {current_type}",
                "Column type is too small for one or more data values",
                "Fix: ALTER TABLE to widen column precision by at least 1 digit",
            ]
            incident.rca_error_category = "data_quality"
        elif any(k in err_msg for k in (
            "conflicted with the check constraint", "check constraint", "chk_",
        )):
            import re as _re2
            constraint_match = _re2.search(r'constraint["\s]+["\']?(\w+)["\']?', err_msg_raw, _re2.IGNORECASE)
            constraint_name = constraint_match.group(1) if constraint_match else "unknown"
            table_match = _re2.search(r'table["\s]+["\']?(dbo\.\w+|\"[\w\.]+\")["\']?', err_msg_raw, _re2.IGNORECASE)
            table_name = table_match.group(1).strip('"') if table_match else "the target table"
            incident.rca_hypothesis     = (
                f"SQL CHECK constraint '{constraint_name}' on {table_name} is blocking valid data values. "
                "The constraint validates that inserted values match an allowed pattern, but the incoming "
                "data (e.g. accented names, special characters) does not satisfy the condition. "
                f"Fix: DROP CONSTRAINT [{constraint_name}] from {table_name}, then re-trigger the pipeline."
            )
            incident.rca_confidence     = 0.92
            incident.rca_evidence       = [
                f"Error: INSERT conflicted with CHECK constraint '{constraint_name}'",
                f"Table: {table_name}",
                "Fix: ALTER TABLE ... DROP CONSTRAINT — constraint is blocking valid international data",
            ]
            incident.rca_error_category = "data_quality"
        elif any(k in err_msg for k in (
            "violation of primary key constraint", "cannot insert duplicate key",
            "duplicate key row", "primary key violation",
        )):
            incident.rca_hypothesis     = (
                "PRIMARY KEY violation — the target table already contains data from a previous run "
                "and the dataflow sink is not configured to clear it before inserting. "
                "Fix: add truncate:true to the dataflow sink block so the table is automatically "
                "truncated before every insert run."
            )
            incident.rca_confidence     = 0.92
            incident.rca_evidence       = [
                "Error: Violation of PRIMARY KEY constraint — duplicate key on insert",
                "Root cause: dataflow sink lacks truncate:true — table retains data from prior runs",
                "Fix: patch dataflow scriptLines to add truncate:true in sink block",
            ]
            incident.rca_error_category = "data_quality"
        elif any(k in err_code or k in err_msg for k in (
            "encoding", "charset", "character set", "invalid byte", "codepage",
            "illegal character", "windows-1252", "latin", "iso-8859", "utf",
            "invalid character", "could not read",
        )) or any(k in (incident.pipeline_name or "").lower() for k in (
            "international", "global", "eu", "latin",
        )):
            incident.rca_hypothesis     = (
                "Character encoding mismatch — the source CSV file uses a non-UTF-8 encoding "
                "(likely Windows-1252 or Latin-1) but the ADF dataset is configured for UTF-8. "
                "Special characters such as accents, umlauts, or currency symbols fail during "
                "read. Fix: change the ADF source dataset encodingName to 'Windows-1252'."
            )
            incident.rca_confidence     = 0.85
            incident.rca_evidence       = [
                "Error pattern indicates a character encoding mismatch between source file and ADF dataset",
                "Pipeline name suggests international/multi-locale data",
                "Fix: update ADF dataset typeProperties.encodingName to 'Windows-1252'",
            ]
            incident.rca_error_category = "data_quality"
        elif any(k in err_msg for k in (
            "cannot insert null", "null value", "not null constraint",
            "column does not allow nulls",
        )):
            # Could be upstream toDate() format mismatch — check dataflow script if available
            script_lines = (payload or {}).get("dataflow_script", [])
            script_text  = "\n".join(script_lines) if isinstance(script_lines, list) else ""
            if "toDate" in script_text or "todate" in script_text.lower():
                import re as _re4
                fmt_match = _re4.search(r"toDate\([^,]+,\s*'([^']+)'", script_text)
                found_fmt = fmt_match.group(1) if fmt_match else "unknown"
                incident.rca_hypothesis = (
                    f"Upstream date parse failure — the dataflow calls toDate() with format "
                    f"'{found_fmt}' but the source data uses a different date format. "
                    f"toDate() silently returns NULL when parsing fails, and that NULL "
                    f"propagates to the sink where the NOT NULL constraint rejects it. "
                    f"Fix: change the toDate() format string to match the actual source data "
                    f"(e.g. swap 'dd/MM/yyyy' ↔ 'MM/dd/yyyy')."
                )
                incident.rca_confidence     = 0.88
                incident.rca_evidence       = [
                    "Error: NOT NULL constraint violated at sink",
                    f"Dataflow script contains toDate() with format '{found_fmt}'",
                    "toDate() returns NULL silently on format mismatch — NULL propagates to sink",
                    "Fix: correct the format string in the dataflow toDate() call",
                ]
                incident.rca_error_category = "data_quality"
            else:
                incident.rca_hypothesis = (
                    "NOT NULL constraint violated — a required column received a NULL value. "
                    "Check the source data for missing values and the dataflow transformations "
                    "for any silent NULL-producing functions (toDate, toInteger, toDecimal)."
                )
                incident.rca_confidence     = 0.70
                incident.rca_evidence       = ["Error: NOT NULL constraint at sink"]
                incident.rca_error_category = "data_quality"
        elif any(k in err_code or k in err_msg for k in ("schema", "column", "type mismatch", "cast")):
            incident.rca_hypothesis     = "Schema mismatch — data type or column structure does not match target."
            incident.rca_confidence     = 0.65
            incident.rca_evidence       = ["Error indicates schema incompatibility"]
            incident.rca_error_category = "schema_mismatch"
        else:
            incident.rca_hypothesis     = f"Agent unavailable (connection error). Raw error: {incident.error_message or 'unknown'}"
            incident.rca_confidence     = 0.3
            incident.rca_evidence       = []
            incident.rca_error_category = "unknown"
        incident.status = "RCA_IN_PROGRESS"
        _append_log(db, incident, _log_entry(
            "RCA", "fallback",
            f"GPT unavailable — used pattern-match fallback. Category={incident.rca_error_category}, "
            f"confidence={incident.rca_confidence}. Cause: {exc}"
        ))
        db.commit()
        return incident


# --------------------------------------------------------------------------- #
#  Agent 3 — Playbook Selection (free reasoning — no fixed strategy list)       #
# --------------------------------------------------------------------------- #

def agent_playbook(incident: Incident, db: Session, hil_feedback: str | None = None) -> Incident:
    """
    Selects a fix strategy by reasoning freely about the root cause.
    The agent is NOT given a fixed list of strategies — it proposes whatever
    it believes is the best fix based on the error, RCA, and pipeline context.
    The fix executor handles known strategies automatically; unknown strategies
    fall back to formatted manual instructions.
    """
    try:
        _append_log(db, incident, _log_entry("PLAYBOOK", "started", "Reasoning about best fix strategy."))
        incident.status = "PLAYBOOK_IN_PROGRESS"
        db.commit()

        oai = _make_oai()

        # V3 — inject past experience context
        past_lessons = ""
        try:
            from experience_store import ExperienceStore
            past_lessons = ExperienceStore.get_lessons_for_agent(incident, db)
        except Exception:
            pass

        playbook_system = (
            "CRITICAL RULE — RESPECT THE RCA:\n\n"
            "The Root Cause Analysis (Agent 2) has already diagnosed the "
            "problem. Your job is to pick the strategy that FIXES THAT "
            "ROOT CAUSE, not to pick a strategy that bypasses the symptom.\n\n"
            "If the RCA hypothesis explicitly recommends a fix type (e.g. "
            "'fix the encoding', 'correct the date format', 'widen the "
            "column'), your fix_strategy MUST match that recommendation.\n\n"
            "If the RCA explicitly says 'rather than dropping the constraint' "
            "or 'rather than relaxing validation', you MUST NOT propose:\n"
            "- check_constraint_drop\n"
            "- foreign_key_disable\n"
            "- not_null_relax\n"
            "- any *_drop, *_disable, or *_relax strategy\n\n"
            "When in doubt, prefer an UPSTREAM fix over a DOWNSTREAM bypass:\n\n"
            "  UPSTREAM (preferred)          DOWNSTREAM (avoid unless RCA says so)\n"
            "  ─────────────────             ──────────────────────────────────\n"
            "  encoding_patch                check_constraint_drop\n"
            "  date_format_patch             not_null_relax\n"
            "  schema_patch                  foreign_key_disable\n"
            "  null_handling_patch           data_truncation_fix (removing data)\n"
            "  missing_column_patch          silently ignoring bad rows"
            "\n\n"
            "COMMON ERROR → STRATEGY MAPPING:\n\n"
            "Match the RCA error_category to the right strategy:\n\n"
            "- RCA category = 'encoding' OR RCA mentions 'encoding mismatch', "
            "'garbled', 'mojibake', 'Windows-1252', 'UTF-8', 'codepage', "
            "replacement character (U+FFFD), nchar(65533), Ã or \ufffd patterns\n"
            "  → fix_strategy = 'encoding_patch'\n\n"
            "- RCA category = 'date_format' OR RCA mentions 'date parse', "
            "'toDate', 'dd/MM/yyyy', 'MM/dd/yyyy', unparseable date format\n"
            "  → fix_strategy = 'date_format_patch'\n\n"
            "- RCA category = 'schema' OR RCA mentions 'column too small', "
            "'truncation', 'DECIMAL overflow', 'varchar length'\n"
            "  → fix_strategy = 'schema_patch' or 'data_truncation_fix'\n\n"
            "- RCA category = 'auth' OR RCA mentions 'credential', "
            "'token expired', '401', '403'\n"
            "  → fix_strategy = 'credential_rotation'\n\n"
            "- If the error is a CHECK constraint violation AND RCA identifies "
            "an upstream cause (encoding, format, etc.), pick the UPSTREAM "
            "fix — NEVER check_constraint_drop."
            "\n\n"
            "You are a senior data pipeline operations engineer with deep expertise in "
            "Azure Data Factory, Databricks, Synapse, and cloud data platforms. "
            "Given a root cause analysis, reason freely about the best possible remediation. "
            "Do NOT limit yourself to a predefined list of strategies — think about what "
            "would actually fix this specific failure. "
            "\n\n"
            "Return a fix_strategy as a short snake_case string describing your decision. "
            "Examples: schema_patch, retry, null_handling_patch, dependency_fix, "
            "compute_scale_up, date_format_patch, encoding_patch, parameter_fix, "
            "activity_timeout_patch, data_truncation_fix, missing_column_patch, "
            "delimiter_conflict_fix, embedded_delimiter_in_data, bit_value_auto_heal, "
            "bit_value_escalate, correct_and_rerun, check_constraint_drop, "
            "dataflow_truncate_patch — or any other strategy you reason is correct. "
            "\n\n"
            "STRATEGY SAFETY GUIDANCE:\n\n"
            "Do NOT propose strategies that remove validation or guard rails "
            "unless the RCA has specifically concluded the validation itself "
            "is incorrect.\n\n"
            "Prefer upstream fixes over removing downstream protections:\n"
            "- CHECK constraint violation → look for the upstream cause "
            "(encoding_patch, date_format_patch, schema_patch, "
            "null_handling_patch)\n"
            "- NOT NULL violation → look for what produced the NULL "
            "(date_format_patch, type casting issue, parse failure)\n"
            "- Foreign key violation → look for missing dependency data "
            "(dependency_fix)\n\n"
            "Strategies to AVOID unless upstream cause is confirmed impossible:\n"
            "- check_constraint_drop\n"
            "- foreign_key_disable\n"
            "- not_null_relax\n"
            "- any strategy that removes or weakens validation rules\n\n"
            "If you are proposing one of these removal strategies, your "
            "fix_instructions MUST explicitly justify why the validation is "
            "wrong rather than the data being wrong."
            "\n\n"
            "IMPORTANT — CHECK constraint strategy: When the error contains "
            "'conflicted with the CHECK constraint' or 'chk_' followed by a constraint name, "
            "ALWAYS use fix_strategy='check_constraint_drop'. "
            "This strategy connects to Azure SQL, drops the named CHECK constraint from the target table, "
            "then re-triggers the pipeline. The constraint blocked valid data (e.g. accented names, "
            "special characters). dry_run_result should be 'safe'. "
            "In fix_steps include: the exact constraint name, the table name, and the DROP CONSTRAINT SQL. "
            "\n\n"
            "IMPORTANT — PRIMARY KEY violation strategy: When the error contains "
            "'Violation of PRIMARY KEY constraint', 'Cannot insert duplicate key', or "
            "'duplicate key row', ALWAYS use fix_strategy='dataflow_truncate_patch'. "
            "This strategy patches the ADF dataflow sink scriptLines to add truncate:true "
            "so the target table is cleared before each insert run, eliminating duplicate key errors. "
            "dry_run_result should be 'safe'. Do NOT use duplicate_key_fix (upsert approach). "
            "\n\n"
            "IMPORTANT — embedded delimiter strategy: When the error includes "
            "'DelimitedTextMoreColumnsThanDefined' or 'more columns than expected column count', "
            "ALWAYS use fix_strategy='pipeline_fault_tolerance_patch'. "
            "This strategy enables skipIncompatibleRow on the ADF Copy Activity so the pipeline "
            "skips bad rows (those with an embedded comma/delimiter in a data value) and "
            "completes successfully. The source file and target database are NOT touched. "
            "Do NOT use missing_column_patch or embedded_delimiter_in_data — "
            "the missing column is a cascading symptom of the column shift, not the root cause. "
            "\n\n"
            "IMPORTANT — arithmetic overflow strategy: There are TWO sub-cases:\n\n"
            "Sub-case A — Column genuinely too small (schema fix needed): "
            "The RCA identifies a legitimate business value that cannot fit in the current column type "
            "(e.g. DECIMAL(2,0) cannot hold marks=100). "
            "Use fix_strategy='data_truncation_fix'. "
            "The fix runs ALTER TABLE on the Azure SQL target database to widen the column to fit "
            "(e.g. DECIMAL(2,0) → DECIMAL(3,0)), then re-triggers the pipeline automatically. "
            "In fix_steps, include the exact ALTER TABLE SQL: "
            "'ALTER TABLE <target_table> ALTER COLUMN <col_name> <new_type>'. "
            "dry_run_result should be 'safe' — the ALTER only widens, it never loses data.\n\n"
            "Sub-case B — Source data is invalid (data quality fix needed): "
            "The RCA identifies that the overflowing value is far beyond any valid business range "
            "(e.g. marks=1500 overflowing DECIMAL(3,0) — the column already holds up to 999, "
            "but valid marks are 0–100, so 1500 is corrupt upstream data). "
            "Do NOT widen the column — widening just allows more corrupt data through. "
            "Use fix_strategy='source_data_validation_fix'. "
            "The fix enables ADF fault tolerance (skipIncompatibleRow) to skip the bad rows, "
            "adds a CHECK constraint to enforce the business range (e.g. marks BETWEEN 0 AND 100), "
            "and re-triggers the pipeline so valid rows load successfully. "
            "In fix_steps: state the business max (e.g. 100 for marks), the CHECK constraint SQL "
            "('ALTER TABLE <table> ADD CONSTRAINT chk_<col>_range CHECK (<col> >= 0 AND <col> <= 100)'), "
            "and that bad rows will be skipped via ADF fault tolerance. "
            "dry_run_result should be 'safe'.\n\n"
            "Choose Sub-case A when: the overflow value is a valid business value and the column is genuinely undersized.\n"
            "Choose Sub-case B when: the RCA explicitly states source data is invalid, or the overflow value "
            "exceeds a reasonable business ceiling for the column's domain. "
            "\n\n"
            "Common strategy mappings — use these to match root cause to the right fix:\n"
            "- Upstream date parse failure (toDate format mismatch) causing downstream NULL "
            "  → fix_strategy='date_format_patch'. "
            "  The fix swaps the format string in the dataflow toDate() call "
            "  (e.g. 'dd/MM/yyyy' → 'MM/dd/yyyy'). "
            "  In fix_steps, name the current wrong format and the correct format. "
            "  dry_run_result='safe'.\n"
            "- Upstream encoding mismatch producing garbled strings → fix_strategy='encoding_patch'.\n"
            "- Genuine missing/null source data with no upstream parse issue "
            "  → fix_strategy='null_handling_patch'.\n"
            "NEVER use null_handling_patch when the hypothesis identifies a date format mismatch "
            "or any other upstream transformation as the root cause — use date_format_patch instead."
            "\n\n"
            "Return JSON with exactly these keys:\n"
            "- fix_strategy (string): short snake_case strategy name\n"
            "- fix_steps (list of strings): detailed ordered steps an engineer would follow\n"
            "- fix_instructions (string): markdown-formatted full remediation guide\n"
            "- dry_run_result (string): 'safe', 'unsafe', or 'unknown'\n"
            "- dry_run_reasoning (string): why you assessed it as safe/unsafe/unknown"
        )
        if past_lessons:
            playbook_system += f"\n\nRelevant past experiences:\n{past_lessons}"

        playbook_input = {
            "pipeline_name":      incident.pipeline_name,
            "rca_hypothesis":     incident.rca_hypothesis,
            "rca_error_category": incident.rca_error_category,
            "rca_confidence":     incident.rca_confidence,
            "error_message":      incident.error_message,
            "error_code":         incident.error_code,
            "platform_hint":      incident.platform_hint,
            "affected_row_count": incident.affected_row_count,
            "source_level_issue": incident.source_level_issue,
        }
        if hil_feedback:
            playbook_input["hil_feedback"] = (
                f"IMPORTANT: A human engineer rejected the previous fix with this feedback: "
                f"'{hil_feedback}'. You MUST propose a different fix strategy that addresses "
                f"this feedback. Do NOT repeat the previously rejected strategy."
            )
        result = _gpt(oai, system=playbook_system, user=json.dumps(playbook_input))

        incident.fix_strategy      = result.get("fix_strategy", "manual_intervention")
        incident.fix_steps         = result.get("fix_steps", [])
        incident.fix_instructions  = result.get("fix_instructions", "")
        incident.dry_run_result    = result.get("dry_run_result", "unknown")
        incident.dry_run_reasoning = result.get("dry_run_reasoning", "")

        # HARD STOP — set AWAITING_HIL; nothing executes beyond this without human approval
        incident.status     = "AWAITING_HIL"
        incident.updated_at = datetime.now(timezone.utc)
        db.commit()

        detail = (f"Strategy: {incident.fix_strategy} | "
                  f"Dry run: {incident.dry_run_result} | "
                  f"Awaiting human approval.")
        _append_log(db, incident, _log_entry("PLAYBOOK", "completed", detail))
        _create_notification(db, incident,
                             f"Fix ready for {incident.pipeline_name} — "
                             f"strategy={incident.fix_strategy}. Awaiting your approval.")

        # V3 — create Chat HIL session so engineer can converse before approving
        try:
            from chat_manager import ChatManager
            ChatManager.create_session(incident, db)
        except Exception as chat_exc:
            logger.warning(f"ChatManager.create_session failed (non-fatal): {chat_exc}")

        return incident

    except Exception as exc:
        logger.exception(f"Agent 3 (Playbook) failed for incident {incident.id}: {exc}")
        # Smart fallback — pick a sensible strategy from the RCA category
        cat = (incident.rca_error_category or "unknown").lower()
        hyp = (incident.rca_hypothesis or "").lower()
        if cat == "data_quality" and any(k in hyp for k in (
            "embedded delimiter", "unquoted", "more columns", "extra column",
            "column shift", "delimiter character", "delimitedtextmorecolumnsthandefined",
            "delimiter",
        )):
            incident.fix_strategy  = "pipeline_fault_tolerance_patch"
            incident.fix_steps     = [
                "Enable skipIncompatibleRow on the ADF Copy Activity",
                "Re-trigger the pipeline — bad rows will be skipped automatically",
                "Source file and target DB are not modified",
                "Review skipped rows in the Agent Activity log and correct them in the source file",
            ]
            incident.dry_run_result = "safe"
        elif cat == "data_quality" and any(k in hyp for k in (
            "arithmetic overflow", "overflow", "too large", "decimal", "numeric",
            "widen", "alter column", "alter table",
        )):
            incident.fix_strategy  = "data_truncation_fix"
            incident.fix_steps     = [
                "Identify the target table and column from the ADF pipeline sink dataset",
                "Widen the column: ALTER TABLE <target_table> ALTER COLUMN marks DECIMAL(3,0)",
                "Re-trigger the pipeline — all rows including the overflow value will now load",
            ]
            incident.dry_run_result = "safe"
        elif cat == "data_quality" and any(k in hyp for k in (
            "date format", "todate", "dd/mm/yyyy", "mm/dd/yyyy", "date parse",
            "date format mismatch", "upstream", "silent", "parse failure",
        )):
            incident.fix_strategy  = "date_format_patch"
            incident.fix_steps     = [
                "Identify the dataflow linked to the failing pipeline",
                "Find the toDate() call in the dataflow scriptLines",
                "Check the current format string (e.g. 'dd/MM/yyyy') against the source data format (e.g. 'MM/dd/yyyy')",
                "Swap the format string to match the actual source data",
                "Re-trigger the pipeline — dates will parse correctly and no NULL values will reach the sink",
            ]
            incident.dry_run_result = "safe"
        elif cat == "data_quality" and any(k in hyp for k in (
            "encoding", "charset", "windows-1252", "latin", "utf", "character set",
            "special character", "codepage", "invalid byte",
        )):
            incident.fix_strategy  = "encoding_patch"
            incident.fix_steps     = [
                "Identify the source dataset linked to the failing Copy activity",
                "Change the dataset encodingName from UTF-8 to Windows-1252 in ADF",
                "Re-trigger the pipeline — special characters will now parse correctly",
            ]
            incident.dry_run_result = "safe"
        elif cat == "data_quality" and any(k in hyp for k in (
            "check constraint", "chk_", "drop constraint", "constraint blocking",
        )):
            import re as _re3
            constraint_match = _re3.search(r"'(\w+)'", incident.rca_hypothesis or "")
            constraint_name = constraint_match.group(1) if constraint_match else "the CHECK constraint"
            incident.fix_strategy  = "check_constraint_drop"
            incident.fix_steps     = [
                f"Connect to Azure SQL target database",
                f"Run: ALTER TABLE <target_table> DROP CONSTRAINT [{constraint_name}]",
                "Verify constraint is removed: SELECT * FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS",
                "Re-trigger the pipeline — previously blocked data values will now insert correctly",
            ]
            incident.dry_run_result = "safe"
        elif cat == "data_quality" and any(k in hyp for k in (
            "primary key", "duplicate key", "truncate:true", "not truncated", "cleared before",
            "table retains", "prior runs",
        )):
            incident.fix_strategy  = "dataflow_truncate_patch"
            incident.fix_steps     = [
                "Identify the ADF dataflow linked to the failing pipeline",
                "Patch the dataflow sink scriptLines to add 'truncate:true'",
                "This will TRUNCATE the target table before every insert run",
                "Re-trigger the pipeline — no duplicate key errors on re-runs",
            ]
            incident.dry_run_result = "safe"
        elif cat == "data_quality":
            incident.fix_strategy  = "correct_and_rerun"
            incident.fix_steps     = [
                "Review quarantined rows for data quality issues",
                "Correct invalid values in the source system",
                "Re-trigger the pipeline with the corrected data",
            ]
            incident.dry_run_result = "safe"
        elif cat == "connection_failure":
            incident.fix_strategy  = "retry"
            incident.fix_steps     = [
                "Check network connectivity to the target resource",
                "Verify firewall rules allow traffic on the required port",
                "Retry the pipeline run after confirming connectivity",
            ]
            incident.dry_run_result = "safe"
        elif cat == "permission_error":
            incident.fix_strategy  = "manual_intervention"
            incident.fix_steps     = [
                "Identify the resource that returned a permission/auth error",
                "Check service principal or MSI has the required role on that resource",
                "Request access if missing, then retry the pipeline",
            ]
            incident.dry_run_result = "safe"
        elif cat == "schema_mismatch" and any(k in hyp for k in (
            "mapping", "column mapping", "cannot be found", "missing column", "mappingcolumn",
        )):
            incident.fix_strategy  = "missing_column_patch"
            incident.fix_steps     = [
                "Identify the missing column name from the error message",
                "Check the source file headers against the ADF column mapping",
                "Remove or update the mapping entry for the missing column in ADF",
                "Re-run the pipeline",
            ]
            incident.dry_run_result = "safe"
        elif cat == "schema_mismatch":
            incident.fix_strategy  = "schema_patch"
            incident.fix_steps     = [
                "Compare source schema against the target/mapping schema",
                "Update the ADF dataset or mapping to match the current source structure",
                "Re-run the pipeline",
            ]
            incident.dry_run_result = "safe"
        else:
            incident.fix_strategy  = "manual_intervention"
            incident.fix_steps     = [
                "Review the full error message and pipeline run log",
                "Identify the failing activity in ADF Monitor",
                "Apply a manual fix and re-trigger the pipeline",
            ]
            incident.dry_run_result = "unknown"
        incident.status = "AWAITING_HIL"
        _append_log(db, incident, _log_entry(
            "PLAYBOOK", "fallback",
            f"GPT unavailable — used pattern-match fallback. Strategy={incident.fix_strategy}. Cause: {exc}"
        ))
        db.commit()
        return incident
