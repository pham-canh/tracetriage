from __future__ import annotations

from tracetriage.agent import _parse_action
from tracetriage.data import incident_by_id, load_incidents
from tracetriage.scoring import validate_final


def test_scoring_requires_exact_grounded_line():
    incident = incident_by_id(load_incidents(), "INC-1042")
    retrieved = {"connection pool exhausted: active=50 idle=0 waiting=37"}
    good = validate_final(
        {
            "root_cause": "db_connection_pool_exhaustion",
            "evidence": ["connection pool exhausted: active=50 idle=0 waiting=37"],
            "confidence": 0.9,
        },
        incident,
        retrieved,
    )
    assert good["correct"]
    assert good["grounded"]

    prefixed = validate_final(
        {
            "root_cause": "db_connection_pool_exhaustion",
            "evidence": [
                "2026-12-08T20:26:27Z ERROR connection pool exhausted: active=50 idle=0 waiting=37"
            ],
            "confidence": 0.9,
        },
        incident,
        retrieved,
    )
    assert prefixed["grounded"]

    fabricated = validate_final(
        {
            "root_cause": "db_connection_pool_exhaustion",
            "evidence": ["pool exhausted at 20:26"],
            "confidence": 0.9,
        },
        incident,
        retrieved,
    )
    assert fabricated["correct"]
    assert not fabricated["grounded"]


def test_parse_action_accepts_tool_and_final():
    assert _parse_action('{"tool":"get_runbook","args":{}}')["tool"] == "get_runbook"
    assert _parse_action('{"final":{"root_cause":"x"}}')["final"]["root_cause"] == "x"
