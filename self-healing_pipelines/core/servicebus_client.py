"""
Azure Service Bus async client.

Agents communicate exclusively through Service Bus queues — they never
call each other directly. This module provides thin send/receive wrappers
used throughout the pipeline.
"""

from __future__ import annotations

import json
import logging
from typing import Any, AsyncGenerator

from azure.servicebus.aio import ServiceBusClient, ServiceBusSender, ServiceBusReceiver
from azure.servicebus import ServiceBusMessage

import config

logger = logging.getLogger(__name__)


class ServiceBusClientWrapper:
    """
    Async wrapper for Azure Service Bus.

    Manages a shared ServiceBusClient and provides simple send/receive
    helpers so individual agents do not need to manage connection lifecycle.
    """

    def __init__(self) -> None:
        self._client = ServiceBusClient.from_connection_string(
            config.AZURE_SERVICEBUS_CONNECTION_STRING
        )

    # ------------------------------------------------------------------
    # Send
    # ------------------------------------------------------------------

    async def send_json(self, queue_name: str, payload: dict[str, Any]) -> None:
        """
        Serialize *payload* as JSON and send to *queue_name*.

        Args:
            queue_name: Target Service Bus queue.
            payload:    Dict to serialize as the message body.
        """
        body = json.dumps(payload, default=str)
        async with self._client.get_queue_sender(queue_name=queue_name) as sender:
            msg = ServiceBusMessage(body)
            await sender.send_messages(msg)
            logger.info("SB send → %s: %d chars", queue_name, len(body))

    # ------------------------------------------------------------------
    # Receive (single message)
    # ------------------------------------------------------------------

    async def receive_one(
        self,
        queue_name: str,
        max_wait_seconds: int = 30,
    ) -> dict[str, Any] | None:
        """
        Receive and complete a single message from *queue_name*.

        Returns:
            Parsed JSON dict, or None if no message arrived within timeout.
        """
        async with self._client.get_queue_receiver(
            queue_name=queue_name,
            max_wait_time=max_wait_seconds,
        ) as receiver:
            messages = await receiver.receive_messages(max_message_count=1, max_wait_time=max_wait_seconds)
            if not messages:
                return None
            msg = messages[0]
            body = json.loads(str(msg))
            await receiver.complete_message(msg)
            logger.info("SB recv ← %s", queue_name)
            return body

    # ------------------------------------------------------------------
    # Receive (streaming generator)
    # ------------------------------------------------------------------

    async def receive_stream(
        self,
        queue_name: str,
        max_wait_seconds: int = 5,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """
        Yield messages from *queue_name* until the queue is empty.

        Each message is automatically completed after yield.

        Args:
            queue_name:        Source queue.
            max_wait_seconds:  How long to wait for each batch.

        Yields:
            Parsed JSON dict for each message.
        """
        async with self._client.get_queue_receiver(
            queue_name=queue_name,
            max_wait_time=max_wait_seconds,
        ) as receiver:
            while True:
                messages = await receiver.receive_messages(
                    max_message_count=10,
                    max_wait_time=max_wait_seconds,
                )
                if not messages:
                    break
                for msg in messages:
                    body = json.loads(str(msg))
                    yield body
                    await receiver.complete_message(msg)

    # ------------------------------------------------------------------
    # Graceful close
    # ------------------------------------------------------------------

    async def close(self) -> None:
        await self._client.close()
