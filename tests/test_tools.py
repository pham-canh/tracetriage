from __future__ import annotations

import pytest

from tracetriage.data import incident_by_id, load_incidents
from tracetriage.tools import ToolError, query_metric, search_logs


@pytest.fixture(scope="module")
def incidents():
    return load_incidents()


def test_buggy_search_hides_backend_timeout(incidents):
    incident = incident_by_id(incidents, "INC-1042")
    outcome = search_logs(
        incident,
        {
            "service": "checkout-api",
            "query": "connection",
            "start": incident["window"]["start"],
            "end": incident["window"]["end"],
        },
        mode="buggy",
    )
    assert outcome.ok
    assert outcome.silent_failure
    assert outcome.result_count == 0
    assert outcome.data["matches"] == []


def test_fixed_search_rejects_wide_window(incidents):
    incident = incident_by_id(incidents, "INC-1042")
    with pytest.raises(ToolError) as exc:
        search_logs(
            incident,
            {
                "service": "checkout-api",
                "query": "connection",
                "start": incident["window"]["start"],
                "end": incident["window"]["end"],
            },
            mode="fixed",
        )
    assert exc.value.code == "window_too_wide"


def test_fixed_search_returns_grounded_evidence(incidents):
    incident = incident_by_id(incidents, "INC-1042")
    outcome = search_logs(
        incident,
        {
            "service": "checkout-api",
            "query": "connection",
            "start": "2026-12-08T20:20:00Z",
            "end": "2026-12-08T20:35:00Z",
        },
        mode="fixed",
    )
    assert outcome.ok
    messages = [match["message"] for match in outcome.data["matches"]]
    assert any("connection pool exhausted" in message for message in messages)
    assert not outcome.silent_failure


def test_metric_unknown_metric_is_visible(incidents):
    incident = incident_by_id(incidents, "INC-2087")
    with pytest.raises(ToolError) as exc:
        query_metric(incident, {"metric": "does_not_exist"})
    assert exc.value.code == "unknown_metric"


def test_search_matches_log_level(incidents):
    incident = incident_by_id(incidents, "INC-1042")
    outcome = search_logs(
        incident,
        {
            "service": "checkout-api",
            "query": "error",
            "start": "2026-12-08T20:15:00Z",
            "end": "2026-12-08T20:45:00Z",
        },
        mode="fixed",
    )
    messages = [match["message"] for match in outcome.data["matches"]]
    assert any("connection pool exhausted" in message for message in messages)
