from __future__ import annotations

import json

from tracetriage.agent import run_incident
from tracetriage.data import incident_by_id, load_incidents
from tracetriage.llm import ModelTurn


class FakeModel:
    def __init__(self, actions):
        self.actions = list(actions)
        self.calls = 0

    def generate(self, history, system_instruction, agent_name):
        self.calls += 1
        text = json.dumps(self.actions.pop(0))
        return ModelTurn(
            text=text,
            input_tokens=10,
            output_tokens=5,
            total_tokens=15,
            model="fake",
            finish_reason="STOP",
        )


def test_fixed_agent_grounds_evidence():
    incident = incident_by_id(load_incidents(), "INC-1042")
    model = FakeModel(
        [
            {"tool": "get_runbook", "args": {"service": "checkout-api"}},
            {
                "tool": "search_logs",
                "args": {
                    "service": "checkout-api",
                    "query": "pool",
                    "start": "2026-12-08T20:20:00Z",
                    "end": "2026-12-08T20:35:00Z",
                },
            },
            {
                "final": {
                    "root_cause": "db_connection_pool_exhaustion",
                    "evidence": ["connection pool exhausted: active=50 idle=0 waiting=37"],
                    "confidence": 0.9,
                }
            },
        ]
    )
    result = run_incident(incident, "fixed", "fake", model=model)
    assert result.scoring["correct"]
    assert result.scoring["grounded"]
    assert result.tool_calls == 2
    assert result.tool_errors == 0
    assert result.model_calls == 3
