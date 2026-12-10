from __future__ import annotations

import argparse
import json
from pathlib import Path

import sentry_sdk

from .agent import run_incident
from .config import ROOT, load_env
from .data import incident_by_id, load_incidents
from .sentry_setup import init_sentry


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the TraceTriage incidents.")
    parser.add_argument("--mode", choices=["buggy", "fixed", "both"], default="both")
    parser.add_argument("--model", default="gemini-3.5-flash-lite")
    parser.add_argument("--incident", action="append", default=None)
    parser.add_argument("--output", type=Path, default=ROOT / "evidence" / "runs.json")
    args = parser.parse_args()

    load_env()
    sentry_enabled = init_sentry()
    modes = ["buggy", "fixed"] if args.mode == "both" else [args.mode]
    incidents = load_incidents()
    selected = (
        [incident_by_id(incidents, item) for item in args.incident] if args.incident else incidents
    )

    results = []
    for selected_incident in selected:
        for selected_mode in modes:
            result = run_incident(selected_incident, selected_mode, args.model)
            results.append(result.to_dict())
            score = result.scoring
            print(
                f"{result.incident_id:10} {result.mode:6} "
                f"grounded={str(score['grounded']):5} "
                f"label={str(score['correct']):5} "
                f"tools={result.tool_calls:2} errors={result.tool_errors:2} "
                f"silent={result.silent_failures:2} tokens={result.total_tokens:5} "
                f"ms={result.duration_ms:5}"
            )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(
            {
                "sentry_enabled": sentry_enabled,
                "model": args.model,
                "results": results,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    sentry_sdk.flush(timeout=10)
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
