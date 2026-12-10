from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any

import sentry_sdk
from google import genai
from google.genai import types

from .config import gemini_api_key


@dataclass
class ModelTurn:
    text: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    model: str
    finish_reason: str


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def to_ai_messages(history: list[dict[str, str]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for item in history:
        role = item["role"]
        content = item["content"]
        if role == "model":
            messages.append(
                {
                    "role": "assistant",
                    "parts": [{"type": "text", "content": content}],
                }
            )
        elif role == "tool":
            messages.append(
                {
                    "role": "tool",
                    "parts": [{"type": "text", "content": content}],
                }
            )
        else:
            messages.append(
                {
                    "role": "user",
                    "parts": [{"type": "text", "content": content}],
                }
            )
    return messages


class GeminiModel:
    def __init__(self, model: str):
        self.model = model
        self.client = genai.Client(api_key=gemini_api_key())

    def generate(
        self,
        history: list[dict[str, str]],
        system_instruction: str,
        agent_name: str,
    ) -> ModelTurn:
        messages = to_ai_messages(history)
        attributes = {
            "sentry.op": "gen_ai.chat",
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "gcp.gemini",
            "gen_ai.request.model": self.model,
            "gen_ai.agent.name": agent_name,
            "gen_ai.system_instructions": system_instruction,
            "gen_ai.input.messages": _json(messages),
            "gen_ai.request.temperature": 0.1,
        }
        with sentry_sdk.start_span(name=f"chat {self.model}", attributes=attributes) as span:
            response = None
            for attempt in range(5):
                try:
                    response = self.client.models.generate_content(
                        model=self.model,
                        contents=[
                            types.Content(
                                role="model" if item["role"] == "model" else "user",
                                parts=[types.Part(text=item["content"])],
                            )
                            for item in history
                        ],
                        config=types.GenerateContentConfig(
                            system_instruction=system_instruction,
                            response_mime_type="application/json",
                            temperature=0.1,
                            max_output_tokens=2048,
                        ),
                    )
                    if attempt:
                        span.set_attribute("app.llm.retries", attempt)
                    break
                except Exception as exc:
                    message = str(exc)
                    transient = any(
                        marker in message
                        for marker in (
                            "429",
                            "RESOURCE_EXHAUSTED",
                            "503",
                            "UNAVAILABLE",
                            "high demand",
                        )
                    )
                    if not transient or attempt == 4:
                        span.status = "error"
                        span.set_attribute("error.type", type(exc).__name__)
                        raise
                    match = re.search(r"retry in (\d+(?:\.\d+)?)s", message)
                    wait = float(match.group(1)) + 2 if match else 5.0 * (attempt + 1)
                    time.sleep(min(wait, 75.0))
            if response is None:
                raise RuntimeError("model returned no response")

            text = response.text or ""
            usage = response.usage_metadata
            input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
            output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
            total_tokens = int(getattr(usage, "total_token_count", 0) or 0)
            finish = str(response.candidates[0].finish_reason or "STOP")

            span.set_attribute(
                "gen_ai.response.model",
                str(response.model_version or self.model),
            )
            span.set_attribute(
                "gen_ai.output.messages",
                _json(
                    [
                        {
                            "role": "assistant",
                            "parts": [{"type": "text", "content": text}],
                        }
                    ]
                ),
            )
            span.set_attribute("gen_ai.response.finish_reasons", _json([finish]))
            span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
            span.set_attribute("gen_ai.usage.total_tokens", total_tokens)

        return ModelTurn(
            text=text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            model=str(response.model_version or self.model),
            finish_reason=finish,
        )
