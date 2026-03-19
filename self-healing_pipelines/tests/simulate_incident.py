"""
End-to-end simulation / integration test for the self-healing pipeline.

Scenario:
    8 synthetic alerts mimicking a null spike caused by an upstream schema
    change — field renamed "user_id" → "userId" in the bronze Delta table.

Usage:
    python -m tests.simulate_incident
    python -m tests.simulate_incident --model gpt-4o-mini   # cheaper

Flags:
    --bypass-hil   Auto-approve all HIL gates (default: True for testing)
    --model        OpenAI model override (default: gpt-4o-mini)
    --incident-id  Provide a specific incident UUID (default: auto-generated)

Exit code:
    0 if final stage == RESOLVED
    1 otherwise
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from datetime import datetime, timedelta

# Ensure project root is on the path when run directly
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config
from core.servicebus_client import ServiceBusClientWrapper
from core.state import Alert, Incident, IncidentStage
from agents.manager import ManagerAgent


# ---------------------------------------------------------------------------
# Alert generation
# ---------------------------------------------------------------------------

def generate_alerts(pipeline_id: str, table_name: str) -> list[Alert]:
    """
    Generate 8 synthetic alerts modelling a user_id → userId rename incident.

    Alert breakdown:
        - 4x null_spike  (gold table: user_id column suddenly 97% null)
        - 2x schema_change (bronze table: column rename detected)
        - 2x row_count_drop (silver table: row count dropped 40%)

    Args:
        pipeline_id: Target Databricks pipeline ID.
        table_name:  Primary affected table.

    Returns:
        List of 8 Alert objects.
    """
    now = datetime.utcnow()
    alerts: list[Alert] = []

    bronze_table = "main.bronze.raw_events"

    # 4 null spikes on the gold table (user_id column)
    for i in range(4):
        alerts.append(Alert(
            alert_id=f"null_spike_{i:04d}",
            pipeline_id=pipeline_id,
            table_name=table_name,
            alert_type="null_spike",
            severity="P1",
            timestamp=now - timedelta(minutes=i * 3),
            raw_value=0.97 + i * 0.005,
            threshold_value=0.05,
            metadata={
                "affected_column": "user_id",
                "sample_count": 50_000,
                "null_count": 48_500 + i * 100,
            },
        ))

    # 2 schema_change alerts on the bronze table (the root cause)
    for i in range(2):
        alerts.append(Alert(
            alert_id=f"schema_change_{i:04d}",
            pipeline_id=pipeline_id,
            table_name=bronze_table,
            alert_type="schema_change",
            severity="P1",
            timestamp=now - timedelta(hours=4, minutes=i * 10),
            raw_value=1.0,
            threshold_value=0.0,
            metadata={
                "changed_column": "user_id",
                "old_name": "user_id",
                "new_name": "userId",
                "delta_version": 142,
                "changed_by": "pipeline_svc_account",
            },
        ))

    # 2 row_count_drop alerts on the silver table
    silver_table = "main.silver.user_events"
    for i in range(2):
        alerts.append(Alert(
            alert_id=f"row_drop_{i:04d}",
            pipeline_id=pipeline_id,
            table_name=silver_table,
            alert_type="row_count_drop",
            severity="P2",
            timestamp=now - timedelta(minutes=20 + i * 5),
            raw_value=870_000.0,
            threshold_value=1_400_000.0,
            metadata={
                "expected_rows": 1_450_000,
                "actual_rows": 870_000 - i * 5_000,
                "drop_pct": 40.0,
            },
        ))

    return alerts


# ---------------------------------------------------------------------------
# Service Bus push (optional — tests can bypass)
# ---------------------------------------------------------------------------

async def push_to_service_bus(
    incident_id: str,
    alerts: list[Alert],
) -> None:
    """Push the incident payload to the Service Bus queue."""
    sb = ServiceBusClientWrapper()
    payload = {
        "incident_id": incident_id,
        "alerts": [a.model_dump(mode="json") for a in alerts],
        "queued_at": datetime.utcnow().isoformat(),
    }
    await sb.send_json(config.SB_QUEUE_INCIDENT_CREATED, payload)
    await sb.close()
    print(f"[sim] Pushed {len(alerts)} alerts to Service Bus queue '{config.SB_QUEUE_INCIDENT_CREATED}'")


# ---------------------------------------------------------------------------
# Main simulation runner
# ---------------------------------------------------------------------------

async def simulate(
    model: str = "gpt-4o-mini",
    bypass_hil: bool = True,
    incident_id: str | None = None,
    push_sb: bool = False,
) -> Incident:
    """
    Run the full end-to-end simulation.

    Args:
        model:       OpenAI model to use (gpt-4o-mini for cost-efficient testing).
        bypass_hil:  Auto-approve all HIL gates.
        incident_id: Override the auto-generated UUID.
        push_sb:     Also push to Service Bus (requires live SB connection).

    Returns:
        Final Incident state.
    """
    incident_id = incident_id or str(uuid.uuid4())
    pipeline_id = "pipeline_abc123"
    table_name = "main.gold.customer_orders"

    print("\n" + "=" * 60)
    print("SELF-HEALING PIPELINE — END-TO-END SIMULATION")
    print("=" * 60)
    print(f"Incident ID  : {incident_id}")
    print(f"Model        : {model}")
    print(f"Bypass HIL   : {bypass_hil}")
    print(f"Pipeline     : {pipeline_id}")
    print(f"Primary table: {table_name}")
    print("=" * 60 + "\n")

    # Generate synthetic alerts
    alerts = generate_alerts(pipeline_id, table_name)
    print(f"[sim] Generated {len(alerts)} synthetic alerts:")
    for a in alerts:
        ts = a.timestamp.strftime("%H:%M:%S")
        print(f"  [{ts}] {a.severity} {a.alert_type:20s} → {a.table_name}")

    print()

    # Optionally push to Service Bus
    if push_sb:
        try:
            await push_to_service_bus(incident_id, alerts)
        except Exception as exc:
            print(f"[sim] Service Bus push skipped (not required for test): {exc}")

    # Run the full manager loop
    print("[sim] Starting ManagerAgent...\n")
    manager = ManagerAgent(bypass_hil=bypass_hil, model=model)

    start_time = datetime.utcnow()
    try:
        final_incident = await manager.run(incident_id=incident_id, alerts=alerts)
    finally:
        await manager.close()

    elapsed = (datetime.utcnow() - start_time).total_seconds()

    # Print final report
    print("\n" + "=" * 60)
    print("SIMULATION RESULTS")
    print("=" * 60)
    print(f"Duration     : {elapsed:.1f}s")
    print(f"Final stage  : {final_incident.stage}")
    print(f"Alerts fused : {len(final_incident.alerts)}")
    print(f"Pipelines    : {final_incident.affected_pipelines}")
    print(f"Tables       : {final_incident.affected_tables}")

    if final_incident.rca:
        print(f"\nRCA:")
        print(f"  Hypothesis : {final_incident.rca.hypothesis}")
        print(f"  Root cause : {final_incident.rca.root_cause_table}")
        print(f"  Confidence : {final_incident.rca.confidence:.2f}")

    if final_incident.playbook_run:
        print(f"\nPlaybook:")
        print(f"  ID         : {final_incident.playbook_run.playbook_id}")
        print(f"  Status     : {final_incident.playbook_run.status}")

    # Document paths
    doc_base = f"adls://{config.AZURE_ADLS_ACCOUNT_NAME}.dfs.core.windows.net/{config.AZURE_ADLS_FILESYSTEM}/{config.ADLS_INCIDENT_DOCS_PREFIX}/{incident_id}"
    print(f"\nGenerated documents:")
    for doc in [
        "alerts_catalog.csv",
        "triage_trace.md",
        "rca_summary.md",
        "playbook_runs.csv",
        "policies_config.yaml",
    ]:
        print(f"  {doc_base}/{doc}")

    print("=" * 60 + "\n")

    return final_incident


# ---------------------------------------------------------------------------
# Assertion helper
# ---------------------------------------------------------------------------

def assert_resolved(incident: Incident) -> None:
    """Assert that the incident reached RESOLVED stage."""
    if incident.stage != IncidentStage.RESOLVED:
        print(f"ASSERTION FAILED: expected RESOLVED, got {incident.stage}", file=sys.stderr)
        sys.exit(1)
    print(f"✓ Assertion passed: final stage == RESOLVED")


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Self-healing pipeline simulation")
    parser.add_argument(
        "--model",
        default="gpt-4o-mini",
        help="OpenAI model to use (default: gpt-4o-mini)",
    )
    parser.add_argument(
        "--bypass-hil",
        action="store_true",
        default=True,
        help="Auto-approve HIL gates (default: True)",
    )
    parser.add_argument(
        "--no-bypass-hil",
        dest="bypass_hil",
        action="store_false",
        help="Disable HIL bypass — requires live Teams webhook",
    )
    parser.add_argument(
        "--incident-id",
        default=None,
        help="Specify incident UUID (default: auto-generated)",
    )
    parser.add_argument(
        "--push-sb",
        action="store_true",
        default=False,
        help="Also push to Service Bus queue (requires live connection)",
    )
    args = parser.parse_args()

    incident = asyncio.run(
        simulate(
            model=args.model,
            bypass_hil=args.bypass_hil,
            incident_id=args.incident_id,
            push_sb=args.push_sb,
        )
    )

    assert_resolved(incident)
    sys.exit(0)


if __name__ == "__main__":
    main()
