---
title: "The Trace Showed a Silent Timeout: Debugging TraceTriage with Sentry Agent Tracing"
published: true
tags: devchallenge, sentrychallenge, ai, observability
cover_image: https://raw.githubusercontent.com/pham-canh/tracetriage/main/assets/cover.png
---

*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*

## What I Built

TraceTriage is a small on-call root-cause agent. It receives a synthetic incident,
investigates it with four tools, and returns a root cause plus exact log evidence:

- `search_logs`
- `query_metric`
- `recent_deploys`
- `get_runbook`

It runs on `gemini-3.5-flash-lite` through the Google GenAI Python SDK, with manual
Sentry instrumentation. The demo has three public incidents and two versions of the
same tool wrapper:

- `buggy`: a log-search wrapper that hides a backend timeout.
- `fixed`: the same wrapper with visible errors and window validation.

The useful part is not that the agent can solve three toy incidents. It is that the
trace makes a silent failure visible, and then shows the exact behavior change after
the fix.

## Demo

- Code and reproduction steps: [pham-canh/tracetriage](https://github.com/pham-canh/tracetriage)
- Run locally: `make demo` (requires a Gemini API key and a Sentry DSN)

![TraceTriage terminal demo](https://raw.githubusercontent.com/pham-canh/tracetriage/main/assets/demo.gif)

The CLI prints one line per incident and writes the full run evidence to
`evidence/runs.json`.

## Code

[pham-canh/tracetriage](https://github.com/pham-canh/tracetriage)

The project is deliberately small:

```text
src/tracetriage/
  agent.py       agent loop, manual Sentry spans, scoring
  tools.py       search_logs/query_metric/recent_deploys/get_runbook
  llm.py         Gemini client + manual chat spans
  scoring.py     root-cause and evidence grounding
  sentry_setup.py
data/incidents.json
```

## How I Traced My Agent with Sentry

I used `sentry-sdk==3.0.2` and manual instrumentation. Disabling the automatic
Google GenAI integration was intentional: it would wrap `generate_content` and create
a second chat span around the same request. I wanted one trace containing the agent
loop, the tool results, the final answer, and the scoring attributes.

Each run creates this hierarchy:

```text
invoke_agent TraceTriage
├── chat gemini-3.5-flash-lite
├── execute_tool get_runbook
├── execute_tool search_logs
│   └── error status + error.type=window_too_wide (fixed)
├── execute_tool search_logs
└── chat gemini-3.5-flash-lite
```

The important attributes:

- Agent span: input messages, tool definitions, final output, total tokens, and
  `app.result.grounded` / `app.result.root_cause`.
- Chat span: input/output messages, response model, finish reason, and token usage.
- Tool span: arguments, result, result count, window size, duration, and
  `app.tool.silent_failure`.
- `set_conversation_id()` per incident run, so the whole investigation appears in
  Conversations.
- Failed tools set `status=error`, `error.type`, and a readable
  `sentry.status.message`.

The traces are the source of the numbers below, not a separate benchmark script.

![TraceTriage agent activity](https://raw.githubusercontent.com/pham-canh/tracetriage/main/assets/sentry-agent-activity.png)

### Setting up the spans

The agent root span:

```python
with sentry_sdk.start_span(
    name="invoke_agent TraceTriage",
    attributes={
        "sentry.op": "gen_ai.invoke_agent",
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.agent.name": "TraceTriage",
        "gen_ai.input.messages": json.dumps(input_messages),
        "gen_ai.tool.definitions": json.dumps(tool_definitions),
    },
) as span:
    ...
```

Every model call gets a child span:

```python
with sentry_sdk.start_span(
    name=f"chat {model_name}",
    attributes={
        "sentry.op": "gen_ai.chat",
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "gcp.gemini",
        "gen_ai.request.model": model_name,
        "gen_ai.agent.name": "TraceTriage",
        "gen_ai.input.messages": json.dumps(messages),
    },
) as span:
    response = client.models.generate_content(...)
    span.set_attribute("gen_ai.usage.input_tokens", input_tokens)
    span.set_attribute("gen_ai.usage.output_tokens", output_tokens)
    span.set_attribute("gen_ai.output.messages", json.dumps(output_messages))
```

And every tool execution gets its own child span. The failure path is the one that
matters here:

```python
with sentry_sdk.start_span(
    name=f"execute_tool {name}",
    attributes={"sentry.op": "gen_ai.execute_tool", ...},
) as span:
    try:
        outcome = run_tool(...)
    except ToolError as exc:
        span.status = "error"
        span.set_attribute("error.type", exc.code)
        span.set_attribute("sentry.status.message", exc.message)
```

## What the Traces Showed

### 1. The agent was not "bad at reasoning." It was blind.

The incident window is 60 minutes. The synthetic log backend only supports windows
up to 45 minutes. In `buggy` mode, `search_logs` ignored the caller's requested
window, queried the full 60 minutes, caught the backend timeout, and returned:

```json
{"matches": [], "count": 0}
```

with a successful tool status. The trace showed the pattern immediately:

- `search_logs` spans with `result_count=0`
- no `error` status
- the agent retrying different queries against the same oversized window
- a growing token count with no new evidence

Across the three buggy runs: **16 silent failures**, **16 empty results**, and
**27 tool calls**. The agent looked "confused" in the output, but the trace showed a
hidden integration failure. Two runs guessed the right label from the runbook but
still had no log evidence; another blamed an upstream timeout from a metric value
without a log line.

![Buggy trace with empty tool results](https://raw.githubusercontent.com/pham-canh/tracetriage/main/assets/sentry-buggy-trace.png)

### 2. The fix made the failure visible.

In `fixed` mode, `search_logs` validates the window before calling the backend:

```python
if minutes > 30:
    raise ToolError(
        "window_too_wide",
        "search window is ...; retry with a <=30 minute window around the symptom peak.",
    )
```

Now the trace has a tool span with:

- `status=error`
- `error.type=window_too_wide`
- a readable error message
- no silent empty success

The model receives the error, narrows the window, and gets real log lines. The final
answer includes evidence that can be matched back to the retrieved logs.

![Fixed tool error and recovery](https://raw.githubusercontent.com/pham-canh/tracetriage/main/assets/sentry-tool-error.png)

### 3. Grounded answers, not lucky labels.

I scored an answer as grounded only when both conditions held:

1. The root-cause id matched the expected id.
2. At least one evidence item matched a log line actually returned by
   `search_logs`.

This matters because the buggy agent sometimes guessed the right cause from the
runbook while having no log evidence. That is not a win.

| incident | buggy grounded | fixed grounded | buggy label | fixed label |
|---|---:|---:|---:|---:|
| INC-1042 checkout latency | no | yes | no | yes |
| INC-2087 duplicate charges | no | yes | yes | yes |
| INC-3110 search 503s | no | yes | yes | yes |

Aggregate for this run:

| metric | buggy | fixed |
|---|---:|---:|
| grounded answers | 0/3 | 3/3 |
| correct labels | 2/3 | 3/3 |
| tool calls | 27 | 8 |
| silent failures | 16 | 0 |
| empty results | 16 | 0 |
| tokens | 33,190 | 8,889 |

The fixed version used **70% fewer tool calls** and **73% fewer tokens** in this
sample. I am not claiming a general benchmark from three hand-written incidents;
the point is the direction and the mechanism shown by the traces.

Latency also dropped in this sample: the fixed runs finished in 2.69s, 5.81s, and
2.44s, compared with 9.99s, 97.26s, and 52.87s for the buggy runs. Part of the
buggy time is retries after empty searches, so treat that as directional. Sentry's
AI Agents dashboard estimated **$0.025** for the eight agent runs it had at capture
time; the fixed runs used about a quarter of the buggy tokens.

## Traces and Screenshots

These Sentry views back up the numbers and behavior above:

![Sentry AI Agents overview](https://raw.githubusercontent.com/pham-canh/tracetriage/main/assets/sentry-ai-agents.png)

![Sentry Conversations view](https://raw.githubusercontent.com/pham-canh/tracetriage/main/assets/sentry-conversation.png)

![Grounded fixed trace](https://raw.githubusercontent.com/pham-canh/tracetriage/main/assets/sentry-fixed-trace.png)

## Bonus: Conversations, Broken Tool Calls, and Wasted Tokens

### Conversations

Each incident run gets a conversation id such as
`tracetriage-fixed-INC-2087-<run-id>`. In Sentry Conversations, the failed
`window_too_wide` attempt and the successful narrow search appear in the same
session. That is exactly the debugging context I want when an agent retries.

### Broken tool calls

In the fixed `INC-2087` run, the first search still uses the full 60-minute window.
The wrapper now rejects it with `window_too_wide`, and the Tools view shows a real
error instead of an empty result. The buggy runs had a few ordinary tool errors but
16 silent failures, which is the more dangerous failure mode.

### Wasted tokens

The buggy trace shows tokens growing while result counts stay at zero. The fixed
trace shows a visible error and then a small number of useful searches. This is the
kind of thing that is hard to see from final answers alone.

## Reproduce It

```bash
git clone https://github.com/pham-canh/tracetriage.git
cd tracetriage
uv venv .venv
uv pip install --python .venv/bin/python -e '.[dev]'
cp .env.example .env
# add GEMINI_API_KEY and SENTRY_DSN
make test
make demo
```

The CLI runs all three incidents in both modes and writes
`evidence/runs.json`. Each run sends one agent trace to Sentry with model calls,
tool calls, token usage, and the final grounded/correct attributes.

## Limitations

- Three synthetic incidents, one run each. This is a debugging demo, not an eval
  suite.
- The bug is deliberately injected. The realistic part is the failure shape:
  a library catches a timeout and turns it into an empty success.
- `gemini-3.5-flash-lite` has a free-tier rate limit. The client retries 429/503
  responses, so a full run can take a few minutes.
- Prompts and synthetic logs are recorded in Sentry. Do not reuse this setup on
  production data without reviewing privacy controls.

## What I Learned

The most useful trace attribute was not a latency number. It was the combination of
`result_count` and `status` on the tool span. A tool that returns zero results with
a successful status is not necessarily harmless; in this case it was the entire
bug. Sentry made that visible, and the fixed trace proved the behavior changed.
