from __future__ import annotations

from typing import Any


def _norm(value: str) -> str:
    return " ".join(value.split()).casefold()


def _is_grounded(line: str, retrieved_messages: set[str]) -> bool:
    candidate = _norm(line)
    if len(candidate) < 8:
        return False
    for message in retrieved_messages:
        normalized = _norm(message)
        if candidate in normalized or normalized in candidate:
            return True
    return False


def validate_final(
    final: dict[str, Any],
    incident: dict[str, Any],
    retrieved_messages: set[str],
) -> dict[str, Any]:
    expected = incident["expected"]["root_cause"]
    root_cause = str(final.get("root_cause", "")).strip()
    evidence = final.get("evidence", [])
    if not isinstance(evidence, list):
        evidence = []
    evidence = [str(item).strip() for item in evidence if str(item).strip()]

    grounded_evidence = [line for line in evidence if _is_grounded(line, retrieved_messages)]
    return {
        "root_cause": root_cause,
        "expected": expected,
        "correct": root_cause == expected,
        "evidence": evidence,
        "grounded_evidence": grounded_evidence,
        "grounded": root_cause == expected and len(grounded_evidence) > 0,
        "confidence": final.get("confidence"),
    }
