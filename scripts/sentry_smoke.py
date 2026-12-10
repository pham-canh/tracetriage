from __future__ import annotations

import json

import sentry_sdk

from tracetriage.config import load_env
from tracetriage.sentry_setup import init_sentry


def main() -> None:
    load_env()
    enabled = init_sentry()
    print(f"Sentry enabled: {enabled}")
    with sentry_sdk.start_span(
        name="invoke_agent TraceTriage smoke",
        attributes={
            "sentry.op": "gen_ai.invoke_agent",
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": "TraceTriage",
            "gen_ai.input.messages": json.dumps(
                [
                    {
                        "role": "user",
                        "parts": [{"type": "text", "content": "Sentry smoke test"}],
                    }
                ]
            ),
        },
    ) as span:
        with sentry_sdk.start_span(
            name="chat gemini-3.5-flash-lite",
            attributes={
                "sentry.op": "gen_ai.chat",
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": "gcp.gemini",
                "gen_ai.request.model": "gemini-3.5-flash-lite",
                "gen_ai.agent.name": "TraceTriage",
            },
        ) as chat:
            chat.set_attribute("gen_ai.usage.input_tokens", 5)
            chat.set_attribute("gen_ai.usage.output_tokens", 2)
            chat.set_attribute("gen_ai.usage.total_tokens", 7)
        span.set_attribute(
            "gen_ai.output.messages",
            json.dumps(
                [
                    {
                        "role": "assistant",
                        "parts": [{"type": "text", "content": "ok"}],
                    }
                ]
            ),
        )
    sentry_sdk.flush(timeout=10)
    print("Sent smoke trace; check Sentry Traces/AI Agents.")


if __name__ == "__main__":
    main()
