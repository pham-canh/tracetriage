from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import ROOT


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def load_incidents(path: Path | None = None) -> list[dict[str, Any]]:
    data_path = path or ROOT / "data" / "incidents.json"
    return json.loads(data_path.read_text(encoding="utf-8"))


def incident_by_id(incidents: list[dict[str, Any]], incident_id: str) -> dict[str, Any]:
    for incident in incidents:
        if incident["id"] == incident_id:
            return incident
    raise KeyError(f"Unknown incident: {incident_id}")
