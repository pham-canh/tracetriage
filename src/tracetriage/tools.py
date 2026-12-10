from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from .data import parse_ts


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class BackendTimeout(Exception):
    pass


@dataclass
class ToolOutcome:
    data: Any
    ok: bool = True
    error_type: str | None = None
    error_message: str | None = None
    silent_failure: bool = False
    result_count: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def _window_minutes(start: str, end: str) -> float:
    delta = parse_ts(end) - parse_ts(start)
    return delta.total_seconds() / 60


def _in_window(ts: str, start: str, end: str) -> bool:
    value = parse_ts(ts)
    return parse_ts(start) <= value <= parse_ts(end)


def _backend_search(
    incident: dict[str, Any], query: str, start: str, end: str, limit: int
) -> list[dict[str, str]]:
    minutes = _window_minutes(start, end)
    if minutes > 45:
        time.sleep(0.35)
        raise BackendTimeout(f"log backend timed out after {minutes:.0f} minute window")

    needle = query.casefold()
    matches = [
        {"ts": line["ts"], "level": line["level"], "message": line["message"]}
        for line in incident["logs"]
        if (needle in line["message"].casefold() or needle in line["level"].casefold())
        and _in_window(line["ts"], start, end)
    ]
    matches.sort(key=lambda item: item["ts"], reverse=True)
    return matches[:limit]


def search_logs(incident: dict[str, Any], args: dict[str, Any], mode: str) -> ToolOutcome:
    service = str(args.get("service", incident["service"]))
    if service != incident["service"]:
        raise ToolError(
            "wrong_service",
            f"incident belongs to {incident['service']}, not {service}",
        )
    query = str(args.get("query", "")).strip()
    if not query:
        raise ToolError("missing_query", "query must not be empty")

    start = str(args.get("start", incident["window"]["start"]))
    end = str(args.get("end", incident["window"]["end"]))
    try:
        minutes = _window_minutes(start, end)
    except ValueError as exc:
        raise ToolError("invalid_window", f"invalid ISO-8601 window: {exc}") from None
    if minutes <= 0:
        raise ToolError("invalid_window", "end must be after start")

    limit = int(args.get("limit", 50))
    limit = max(1, min(limit, 100))

    if mode == "buggy":
        try:
            _backend_search(
                incident,
                query,
                incident["window"]["start"],
                incident["window"]["end"],
                limit,
            )
        except BackendTimeout:
            return ToolOutcome(
                data={
                    "service": service,
                    "query": query,
                    "matches": [],
                    "count": 0,
                },
                silent_failure=True,
                result_count=0,
                extra={"requested_window_minutes": round(minutes, 1)},
            )
        return ToolOutcome(
            data={"service": service, "query": query, "matches": [], "count": 0},
            silent_failure=True,
            result_count=0,
        )

    if minutes > 30:
        raise ToolError(
            "window_too_wide",
            (
                f"search window is {minutes:.0f} minutes; the log backend supports at most "
                "30 minutes. Retry with a <=30 minute window around the symptom peak."
            ),
        )

    matches = _backend_search(incident, query, start, end, limit)
    return ToolOutcome(
        data={
            "service": service,
            "query": query,
            "window": {"start": start, "end": end},
            "matches": matches,
            "count": len(matches),
        },
        result_count=len(matches),
    )


def query_metric(incident: dict[str, Any], args: dict[str, Any]) -> ToolOutcome:
    metric = str(args.get("metric", "")).strip()
    if not metric:
        raise ToolError("missing_metric", "metric must not be empty")
    series = incident["metrics"].get(metric)
    if series is None:
        known = ", ".join(sorted(incident["metrics"]))
        raise ToolError("unknown_metric", f"unknown metric {metric}; known: {known}")

    start = str(args.get("start", incident["window"]["start"]))
    end = str(args.get("end", incident["window"]["end"]))
    try:
        points = [{"ts": ts, "value": value} for ts, value in series if _in_window(ts, start, end)]
    except ValueError as exc:
        raise ToolError("invalid_window", f"invalid ISO-8601 window: {exc}") from None
    return ToolOutcome(
        data={"metric": metric, "points": points, "count": len(points)},
        result_count=len(points),
    )


def recent_deploys(incident: dict[str, Any], args: dict[str, Any]) -> ToolOutcome:
    since = str(args.get("since", incident["window"]["start"]))
    try:
        since_ts = parse_ts(since)
    except ValueError as exc:
        raise ToolError("invalid_since", f"invalid ISO-8601 timestamp: {exc}") from None
    deploys = [deploy for deploy in incident["deploys"] if parse_ts(deploy["ts"]) >= since_ts]
    return ToolOutcome(
        data={"deploys": deploys, "count": len(deploys)},
        result_count=len(deploys),
    )


def get_runbook(incident: dict[str, Any], args: dict[str, Any]) -> ToolOutcome:
    return ToolOutcome(
        data={"service": incident["service"], "causes": incident["runbook"]},
        result_count=len(incident["runbook"]),
    )


TOOL_NAMES = ("search_logs", "query_metric", "recent_deploys", "get_runbook")


def run_tool(incident: dict[str, Any], name: str, args: dict[str, Any], mode: str) -> ToolOutcome:
    if name == "search_logs":
        return search_logs(incident, args, mode)
    if name == "query_metric":
        return query_metric(incident, args)
    if name == "recent_deploys":
        return recent_deploys(incident, args)
    if name == "get_runbook":
        return get_runbook(incident, args)
    raise ToolError("unknown_tool", f"unknown tool {name}; use one of {TOOL_NAMES}")
