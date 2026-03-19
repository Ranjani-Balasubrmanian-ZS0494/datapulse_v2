"""
Core OpenAI async client with full tool-call agentic loop.

This is the central execution engine for every agent in the system.
It handles:
  - Sending messages to Chat Completions API
  - Executing tool_calls via a registry of async callables
  - Appending tool results as role=tool messages
  - Looping until finish_reason == "stop"
  - Writing every call + result to the audit log in ADLS
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Callable, Awaitable

from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessage

import config
from core.state import AgentResult, AuditEntry

logger = logging.getLogger(__name__)

# Lazy import to avoid circular dependency — adls_client imports config
_adls_client = None


def _get_adls() -> Any:
    global _adls_client
    if _adls_client is None:
        from core.adls_client import ADLSClient
        _adls_client = ADLSClient()
    return _adls_client


# Single shared AsyncOpenAI instance
_openai_client: AsyncOpenAI | None = None


def get_openai_client() -> AsyncOpenAI:
    global _openai_client
    if _openai_client is None:
        _openai_client = AsyncOpenAI(api_key=config.OPENAI_API_KEY)
    return _openai_client


async def _append_audit_log(
    incident_id: str,
    agent_name: str,
    fn_name: str,
    fn_args: dict[str, Any],
    result: Any,
    success: bool = True,
    error: str | None = None,
) -> None:
    """Append a single tool-call record to the ADLS audit log (JSONL)."""
    entry = AuditEntry(
        incident_id=incident_id,
        agent_name=agent_name,
        tool_name=fn_name,
        tool_args=fn_args,
        tool_result=result,
        timestamp=datetime.utcnow(),
        success=success,
        error=error,
    )
    log_line = entry.model_dump_json() + "\n"
    adls = _get_adls()
    path = f"{config.ADLS_AUDIT_LOGS_PREFIX}/agent_calls.jsonl"
    try:
        await adls.append_line(path, log_line)
    except Exception as exc:
        # Audit logging must not crash the agent
        logger.warning("Failed to write audit log: %s", exc)


async def run_agent(
    system_prompt: str,
    user_message: str,
    tools: list[dict[str, Any]],
    tool_registry: dict[str, Callable[..., Awaitable[Any]]],
    incident_id: str,
    agent_name: str = "unknown",
    model: str | None = None,
    max_iterations: int = 10,
) -> AgentResult:
    """
    Run an OpenAI GPT-4o agent with full tool-call loop.

    Args:
        system_prompt: Agent persona and instructions.
        user_message:  The specific task input for this invocation.
        tools:         List of OpenAI function-schema dicts (type=function).
        tool_registry: Mapping of function name -> async callable.
        incident_id:   Used to scope audit log entries.
        agent_name:    Label for audit log attribution.
        model:         Override model (defaults to config.OPENAI_MODEL).
        max_iterations: Safety cap on the tool-call loop.

    Returns:
        AgentResult with final text response and list of tool calls made.
    """
    chosen_model = model or config.OPENAI_MODEL
    client = get_openai_client()

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_message},
    ]

    tool_calls_log: list[dict[str, Any]] = []

    for iteration in range(max_iterations):
        logger.debug(
            "[%s] agent loop iteration %d, model=%s", agent_name, iteration, chosen_model
        )

        response = await client.chat.completions.create(
            model=chosen_model,
            messages=messages,
            tools=tools if tools else None,
            tool_choice="auto" if tools else None,
        )

        choice = response.choices[0]
        assistant_message: ChatCompletionMessage = choice.message

        # ── Stop condition ──────────────────────────────────────────────
        if choice.finish_reason == "stop":
            return AgentResult(
                response=assistant_message.content,
                tool_calls_made=tool_calls_log,
            )

        # ── Tool calls ──────────────────────────────────────────────────
        if choice.finish_reason == "tool_calls" and assistant_message.tool_calls:
            # Append the full assistant message (contains tool_calls metadata)
            messages.append(assistant_message)

            for tool_call in assistant_message.tool_calls:
                fn_name = tool_call.function.name
                fn_args_raw = tool_call.function.arguments

                try:
                    fn_args: dict[str, Any] = json.loads(fn_args_raw)
                except json.JSONDecodeError as exc:
                    fn_args = {}
                    logger.error(
                        "[%s] Failed to parse args for %s: %s", agent_name, fn_name, exc
                    )

                # Execute the tool
                result: Any
                success = True
                error_str: str | None = None

                if fn_name not in tool_registry:
                    result = {"error": f"Tool '{fn_name}' not found in registry"}
                    success = False
                    error_str = result["error"]
                else:
                    try:
                        result = await tool_registry[fn_name](**fn_args)
                    except Exception as exc:
                        result = {"error": str(exc)}
                        success = False
                        error_str = str(exc)
                        logger.exception(
                            "[%s] Tool %s raised exception", agent_name, fn_name
                        )

                # Record tool call in the loop log
                tool_calls_log.append(
                    {
                        "tool_call_id": tool_call.id,
                        "function": fn_name,
                        "args": fn_args,
                        "result": result,
                        "success": success,
                    }
                )

                # Append tool result message for next iteration
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": json.dumps(result, default=str),
                    }
                )

                # Audit log (fire-and-forget; errors are swallowed internally)
                await _append_audit_log(
                    incident_id=incident_id,
                    agent_name=agent_name,
                    fn_name=fn_name,
                    fn_args=fn_args,
                    result=result,
                    success=success,
                    error=error_str,
                )

        else:
            # Unexpected finish reason — treat as stop
            logger.warning(
                "[%s] Unexpected finish_reason=%s", agent_name, choice.finish_reason
            )
            return AgentResult(
                response=assistant_message.content,
                tool_calls_made=tool_calls_log,
            )

    # Exhausted max iterations
    logger.error("[%s] Hit max_iterations=%d without stop", agent_name, max_iterations)
    return AgentResult(
        response=None,
        tool_calls_made=tool_calls_log,
        error=f"Exceeded max_iterations ({max_iterations}) without a stop signal",
    )
