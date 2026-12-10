from __future__ import annotations

import json
import sys
from pathlib import Path


def pct(value: float) -> str:
    return f"{value * 100:.0f}%"


def main() -> None:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "evidence/runs-baseline.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    results = data["results"]
    modes = ["buggy", "fixed"]
    print("| incident | mode | label | grounded | tools | silent | empty | tokens |")
    print("|---|---|---:|---:|---:|---:|---:|---:|")
    for result in results:
        scoring = result["scoring"]
        print(
            f"| {result['incident_id']} | {result['mode']} | "
            f"{'yes' if scoring['correct'] else 'no'} | "
            f"{'yes' if scoring['grounded'] else 'no'} | "
            f"{result['tool_calls']} | {result['silent_failures']} | "
            f"{result['empty_results']} | {result['total_tokens']} |"
        )
    print()
    for mode in modes:
        subset = [result for result in results if result["mode"] == mode]
        n = len(subset)
        print(
            f"{mode}: grounded={sum(r['scoring']['grounded'] for r in subset)}/{n} "
            f"({pct(sum(r['scoring']['grounded'] for r in subset) / n)}), "
            f"label={sum(r['scoring']['correct'] for r in subset)}/{n}, "
            f"tools={sum(r['tool_calls'] for r in subset)}, "
            f"silent={sum(r['silent_failures'] for r in subset)}, "
            f"empty={sum(r['empty_results'] for r in subset)}, "
            f"tokens={sum(r['total_tokens'] for r in subset)}"
        )


if __name__ == "__main__":
    main()
