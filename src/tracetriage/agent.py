from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

import sentry_sdk
import sentry_sdk.ai as sentry_ai

from .llm import GeminiModel
from .scoring import validate_final
from .tools import TOOL_NAMES, ToolError, ToolOutcome, run_tool

AGENT_NAME = "TraceTriage"
MAX_STEPS = 9
TOOL_DEFINITIONS = [
    {
        "name": "search_logs",
        "description": "Search service logs. Windows longer than 30 minutes are rejected in fixed mode.",
        "args": ["service", "query", "start", "end", "limit"],
    },
    {
        "name": "query_metric",
        "description": "Read a metric series for a service and time window.",
        "args": ["service", "metric", "start", "end"],
    },
    {
        "name": "recent_deploys",
        "description": "List deployments since an ISO-8601 timestamp.",
        "args": ["service", "since"],
    },
    {
        "name": "get_runbook",
        "description": "List the known root-cause ids for this service.",
        "args": ["service"],
    },
]

SYSTEM_PROMPT = f"""You are {AGENT_NAME}, an on-call incident root-cause agent.

At every turn return exactly one JSON object and nothing else.
Use a tool:
{{"tool": "search_logs", "args": {{"service": "...", "query": "...", "start": "ISO-8601", "end": "ISO-8601", "limit": 50}}}}
{{"tool": "query_metric", "args": {{"service": "...", "metric": "...", "start": "ISO-8601", "end": "ISO-8601"}}}}
{{"tool": "recent_deploys", "args": {{"service": "...", "since": "ISO-8601"}}}}
{{"tool": "get_runbook", "args": {{"service": "..."}}}}

Or submit your final answer:
{{"final": {{"root_cause": "...", "evidence": ["exact log line", "..."], "confidence": 0.0}}}}

Rules:
- Start by reading the runbook and searching logs for the incident window.
- If a tool returns an error, adapt the arguments and retry. A window_too_wide error means narrow the search to 30 minutes or less around the symptom peak.
- Search both symptom terms (timeout, 5xx) and concrete failure terms (connection, pool, TLS, certificate, idempotency, duplicate).
- A downstream timeout can be a symptom. Before blaming a dependency, check for a direct resource-saturation or exception log line.
- Quote exact log lines in evidence; never invent a line.
- root_cause must be one of the ids returned by get_runbook.
- Do not finalize until you have log evidence, or you have exhausted useful tool calls.
- Allowed tools: {", ".join(TOOL_NAMES)}.
"""


@dataclass
class RunResult:
    incident_id: str
    mode: str
    model: str
    run_id: str
    trace_id: str
    final: dict[str, Any]
    scoring: dict[str, Any]
    steps: int
    model_calls: int
    tool_calls: int
    tool_errors: int
    silent_failures: int
    empty_results: int
    input_tokens: int
    output_tokens: int
    total_tokens: int
    duration_ms: int
    events: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _parse_action(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.startswith("json"):
            cleaned = cleaned[4:]
    value = json.loads(cleaned)
    if not isinstance(value, dict):
        raise ValueError("response must be a JSON object")
    return value


def _tool_span_attributes(
    incident: dict[str, Any], name: str, args: dict[str, Any]
) -> dict[str, Any]:
    attributes: dict[str, Any] = {
        "sentry.op": "gen_ai.execute_tool",
        "gen_ai.operation.name": "execute_tool",
        "gen_ai.agent.name": AGENT_NAME,
        "gen_ai.tool.name": name,
        "gen_ai.tool.call.arguments": _json(args),
    }
    if "start" in args and "end" in args:
        try:
            from .data import parse_ts

            minutes = (
                parse_ts(str(args["end"])) - parse_ts(str(args["start"]))
            ).total_seconds() / 60
            attributes["app.tool.window_minutes"] = round(minutes, 1)
        except Exception:
            pass
    return attributes


def run_incident(
    incident: dict[str, Any],
    mode: str,
    model_name: str,
    model: GeminiModel | None = None,
) -> RunResult:
    if mode not in {"buggy", "fixed"}:
        raise ValueError("mode must be buggy or fixed")
    run_id = uuid.uuid4().hex[:10]
    conversation_id = f"tracetriage-{mode}-{incident['id']}-{run_id}"
    try:
        sentry_sdk.new_trace()
    except Exception:
        pass
    model = model or GeminiModel(model_name)
    started = time.perf_counter()

    history: list[dict[str, str]] = [
        {
            "role": "user",
            "content": (
                f"Incident {incident['id']} on {incident['service']}\n"
                f"Window: {incident['window']['start']} to {incident['window']['end']}\n"
                f"Symptom: {incident['symptom']}\n"
                "Investigate and return the root cause with exact log evidence."
            ),
        }
    ]
    retrieved_messages: set[str] = set()
    events: list[dict[str, Any]] = []
    final: dict[str, Any] = {
        "root_cause": "",
        "evidence": [],
        "confidence": 0.0,
    }
    model_calls = 0
    tool_calls = 0
    tool_errors = 0
    silent_failures = 0
    empty_results = 0
    input_tokens = 0
    output_tokens = 0
    total_tokens = 0
    error: str | None = None
    trace_id = ""
    steps = 0

    agent_attributes = {
        "sentry.op": "gen_ai.invoke_agent",
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.agent.name": AGENT_NAME,
        "gen_ai.pipeline.name": "incident-root-cause",
        "app.incident.id": incident["id"],
        "app.agent.mode": mode,
        "app.run.id": run_id,
        "gen_ai.system_instructions": SYSTEM_PROMPT,
        "gen_ai.tool.definitions": _json(TOOL_DEFINITIONS),
        "gen_ai.input.messages": _json(
            [
                {
                    "role": "user",
                    "parts": [{"type": "text", "content": history[0]["content"]}],
                }
            ]
        ),
    }

    with sentry_sdk.start_span(
        name=f"invoke_agent {AGENT_NAME}", attributes=agent_attributes
    ) as agent_span:
        try:
            trace_id = str(agent_span.trace_id)
            sentry_sdk.set_tag("agent.mode", mode)
            sentry_sdk.set_tag("incident.id", incident["id"])
            try:
                sentry_ai.set_conversation_id(conversation_id)
            except Exception:
                pass

            for step in range(1, MAX_STEPS + 1):
                steps = step
                turn = model.generate(history, SYSTEM_PROMPT, AGENT_NAME)
                model_calls += 1
                input_tokens += turn.input_tokens
                output_tokens += turn.output_tokens
                total_tokens += turn.total_tokens
                history.append({"role": "model", "content": turn.text})

                try:
                    action = _parse_action(turn.text)
                except Exception as exc:
                    events.append(
                        {
                            "step": step,
                            "type": "invalid_response",
                            "error": str(exc),
                            "text": turn.text[:500],
                        }
                    )
                    history.append(
                        {
                            "role": "user",
                            "content": (
                                "Your response was not a valid JSON action. "
                                "Return one tool call or one final object."
                            ),
                        }
                    )
                    continue

                if "final" in action:
                    candidate = action["final"]
                    if isinstance(candidate, dict):
                        final = candidate
                    break
                if "root_cause" in action:
                    final = action
                    break
                if str(action.get("tool", "")).lower() == "final":
                    candidate = action.get("args", {})
                    if isinstance(candidate, dict):
                        final = candidate
                    break

                name = str(action.get("tool", ""))
                args = action.get("args", {})
                if not isinstance(args, dict):
                    args = {}
                tool_calls += 1
                tool_started = time.perf_counter()
                attributes = _tool_span_attributes(incident, name, args)
                with sentry_sdk.start_span(
                    name=f"execute_tool {name}", attributes=attributes
                ) as span:
                    try:
                        outcome = run_tool(incident, name, args, mode)
                    except ToolError as exc:
                        outcome = ToolOutcome(
                            data={"error": {"type": exc.code, "message": exc.message}},
                            ok=False,
                            error_type=exc.code,
                            error_message=exc.message,
                        )
                    except Exception as exc:
                        outcome = ToolOutcome(
                            data={
                                "error": {
                                    "type": type(exc).__name__,
                                    "message": str(exc),
                                }
                            },
                            ok=False,
                            error_type=type(exc).__name__,
                            error_message=str(exc),
                        )

                    duration_ms = int((time.perf_counter() - tool_started) * 1000)
                    if outcome.ok and outcome.silent_failure:
                        silent_failures += 1
                    if outcome.ok and (outcome.result_count or 0) == 0:
                        empty_results += 1
                    if not outcome.ok:
                        tool_errors += 1
                        span.status = "error"
                        span.set_attribute("error.type", outcome.error_type or "ToolError")
                        span.set_attribute("sentry.status.message", outcome.error_message or "")
                    span.set_attribute("gen_ai.tool.call.result", _json(outcome.data))
                    span.set_attribute("app.tool.result_count", int(outcome.result_count or 0))
                    span.set_attribute("app.tool.silent_failure", bool(outcome.silent_failure))
                    span.set_attribute("app.tool.duration_ms", duration_ms)

                if outcome.ok and isinstance(outcome.data, dict):
                    for match in outcome.data.get("matches", []):
                        if isinstance(match, dict) and match.get("message"):
                            retrieved_messages.add(str(match["message"]))

                event = {
                    "step": step,
                    "type": "tool",
                    "tool": name,
                    "args": args,
                    "ok": outcome.ok,
                    "error_type": outcome.error_type,
                    "result_count": outcome.result_count,
                    "silent_failure": outcome.silent_failure,
                    "duration_ms": duration_ms,
                }
                events.append(event)
                history.append(
                    {
                        "role": "tool",
                        "content": (
                            f"TOOL {name} {'OK' if outcome.ok else 'ERROR'}\n" + _json(outcome.data)
                        ),
                    }
                )

            if not final.get("root_cause") and error is None:
                history.append(
                    {
                        "role": "user",
                        "content": (
                            "Tool budget exhausted. Return the final JSON object now, "
                            "using only evidence you have actually seen. Do not call a tool."
                        ),
                    }
                )
                turn = model.generate(history, SYSTEM_PROMPT, AGENT_NAME)
                model_calls += 1
                input_tokens += turn.input_tokens
                output_tokens += turn.output_tokens
                total_tokens += turn.total_tokens
                events.append({"step": step + 1, "type": "finalize"})
                try:
                    action = _parse_action(turn.text)
                    candidate = action.get("final", action.get("args", action))
                    if isinstance(candidate, dict) and candidate.get("root_cause"):
                        final = candidate
                except Exception as exc:
                    events.append(
                        {
                            "step": step + 1,
                            "type": "invalid_final",
                            "error": str(exc),
                        }
                    )

            scoring = validate_final(final, incident, retrieved_messages)
            agent_span.set_attribute(
                "gen_ai.output.messages",
                _json(
                    [
                        {
                            "role": "assistant",
                            "parts": [{"type": "text", "content": _json(final)}],
                        }
                    ]
                ),
            )
            agent_span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
            agent_span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
            agent_span.set_attribute("gen_ai.usage.total_tokens", total_tokens)
            agent_span.set_attribute("app.result.grounded", bool(scoring["grounded"]))
            agent_span.set_attribute("app.result.root_cause", scoring["root_cause"] or "unknown")
            agent_span.set_attribute("app.model.calls", model_calls)
            agent_span.set_attribute("app.tool.calls", tool_calls)
            agent_span.set_attribute("app.tool.errors", tool_errors)
            agent_span.set_attribute("app.tool.silent_failures", silent_failures)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            agent_span.status = "error"
            agent_span.set_attribute("error.type", type(exc).__name__)
            agent_span.set_attribute("sentry.status.message", error)
            scoring = {
                "root_cause": str(final.get("root_cause", "")),
                "expected": incident["expected"]["root_cause"],
                "correct": False,
                "evidence": final.get("evidence", []),
                "grounded_evidence": [],
                "grounded": False,
                "confidence": final.get("confidence"),
            }

    return RunResult(
        incident_id=incident["id"],
        mode=mode,
        model=model_name,
        run_id=run_id,
        trace_id=trace_id,
        final=final,
        scoring=scoring,
        steps=steps,
        model_calls=model_calls,
        tool_calls=tool_calls,
        tool_errors=tool_errors,
        silent_failures=silent_failures,
        empty_results=empty_results,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        duration_ms=int((time.perf_counter() - started) * 1000),
        events=events,
        error=error,
    )
