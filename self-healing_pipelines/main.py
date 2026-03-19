"""
Self-Healing Pipeline — Main Entry Point

Runs as either:
  1. A long-running Service Bus listener (default)
  2. A one-shot simulation (--simulate flag)

Service Bus listener mode:
    Polls the "incident-created" queue continuously.
    For each message, spins up a ManagerAgent and runs the full
    Fusion → RCA → Playbook → DQ → Comms pipeline.

Usage:
    # Production listener
    python main.py

    # Simulation (no Azure credentials needed for tools)
    python main.py --simulate --model gpt-4o-mini --bypass-hil
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal
import sys
from datetime import datetime

import config
from core.servicebus_client import ServiceBusClientWrapper
from core.state import Alert, Incident
from agents.manager import ManagerAgent

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("main")

# ---------------------------------------------------------------------------
# Service Bus listener
# ---------------------------------------------------------------------------

_shutdown = False


def _handle_shutdown(signum, frame) -> None:
    global _shutdown
    logger.info("Shutdown signal received")
    _shutdown = True


async def process_message(
    payload: dict,
    bypass_hil: bool = False,
    model: str | None = None,
) -> None:
    """
    Process a single incident message from Service Bus.

    Args:
        payload:     Dict with incident_id and alerts list.
        bypass_hil:  Auto-approve HIL gates.
        model:       Override OpenAI model.
    """
    incident_id = payload.get("incident_id")
    raw_alerts = payload.get("alerts", [])

    if not incident_id or not raw_alerts:
        logger.warning("Malformed message — missing incident_id or alerts: %s", payload)
        return

    alerts = [Alert.model_validate(a) for a in raw_alerts]

    logger.info(
        "Processing incident %s with %d alerts", incident_id, len(alerts)
    )

    manager = ManagerAgent(bypass_hil=bypass_hil, model=model)
    try:
        await manager.run(incident_id=incident_id, alerts=alerts)
    except Exception as exc:
        logger.exception("Manager failed for incident %s: %s", incident_id, exc)
    finally:
        await manager.close()


async def listen_service_bus(
    bypass_hil: bool = False,
    model: str | None = None,
    poll_interval: int = 5,
) -> None:
    """
    Poll Service Bus "incident-created" queue indefinitely.

    Args:
        bypass_hil:    Auto-approve HIL gates.
        model:         OpenAI model override.
        poll_interval: Seconds between empty-queue polls.
    """
    signal.signal(signal.SIGINT, _handle_shutdown)
    signal.signal(signal.SIGTERM, _handle_shutdown)

    sb = ServiceBusClientWrapper()
    logger.info(
        "Listening on Service Bus queue: %s", config.SB_QUEUE_INCIDENT_CREATED
    )

    while not _shutdown:
        try:
            payload = await sb.receive_one(
                config.SB_QUEUE_INCIDENT_CREATED,
                max_wait_seconds=poll_interval,
            )
            if payload:
                await process_message(payload, bypass_hil=bypass_hil, model=model)
            else:
                await asyncio.sleep(poll_interval)
        except Exception as exc:
            logger.error("Service Bus listener error: %s", exc)
            await asyncio.sleep(poll_interval)

    await sb.close()
    logger.info("Service Bus listener stopped")


# ---------------------------------------------------------------------------
# Main CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Self-healing Azure data pipeline system"
    )
    parser.add_argument(
        "--simulate",
        action="store_true",
        default=False,
        help="Run end-to-end simulation instead of SB listener",
    )
    parser.add_argument(
        "--bypass-hil",
        action="store_true",
        default=False,
        help="Auto-approve HIL gates (simulation / dev only)",
    )
    parser.add_argument(
        "--model",
        default=None,
        help=f"OpenAI model override (default: {config.OPENAI_MODEL})",
    )
    parser.add_argument(
        "--incident-id",
        default=None,
        help="Incident UUID for simulation mode (default: auto-generated)",
    )
    return parser.parse_args()


async def _main() -> None:
    args = parse_args()

    if args.simulate:
        # Run simulation directly
        from tests.simulate_incident import simulate, assert_resolved
        incident = await simulate(
            model=args.model or config.OPENAI_MODEL_TEST,
            bypass_hil=args.bypass_hil,
            incident_id=args.incident_id,
        )
        assert_resolved(incident)
    else:
        # Production Service Bus listener
        await listen_service_bus(
            bypass_hil=args.bypass_hil,
            model=args.model,
        )


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
