# TraceTriage

A small incident root-cause agent used to demonstrate a real debugging loop with
Sentry Agent Tracing. It runs three synthetic on-call incidents against two
versions of the same log-search tool:

- `buggy`: ignores the caller's time window, always queries the full 60-minute
  incident, catches the backend timeout, and returns an empty result with a
  successful status.
- `fixed`: rejects windows longer than 30 minutes with a visible tool error and
  propagates backend failures. The agent can then narrow the search and quote
  the exact log line that explains the incident.

The point is not the synthetic incidents. The point is that the traces make the
difference legible: wasted tool calls, empty results, hidden failures, token
usage, and whether the final answer is grounded in retrieved evidence.

## Results

Single run per case with `gemini-3.5-flash-lite`:

| incident | mode | correct label | grounded answer | tool calls | silent failures | empty results | tokens |
|---|---|---:|---:|---:|---:|---:|---:|
| INC-1042 | buggy | no | no | 9 | 5 | 5 | 11,163 |
| INC-1042 | fixed | yes | yes | 2 | 0 | 0 | 2,452 |
| INC-2087 | buggy | yes | no | 9 | 4 | 4 | 11,252 |
| INC-2087 | fixed | yes | yes | 4 | 0 | 0 | 4,209 |
| INC-3110 | buggy | yes | no | 9 | 7 | 7 | 10,775 |
| INC-3110 | fixed | yes | yes | 2 | 0 | 0 | 2,228 |

Aggregate:

- buggy: grounded `0/3`, correct label `2/3`, 27 tool calls, 16 hidden
  failures, 16 empty results, 33,190 tokens
- fixed: grounded `3/3`, correct label `3/3`, 8 tool calls, 0 hidden
  failures, 0 empty results, 8,889 tokens

`grounded` means the root cause matches the expected cause **and** at least one
evidence item matches a log line actually returned by `search_logs`. A guessed
label does not count. These are three hand-written cases, not a statistically
meaningful benchmark; model outputs can vary between runs.

## How the bug works

The incident window is 60 minutes. The toy log backend can only answer windows
up to 45 minutes; longer windows raise `BackendTimeout` after a short delay.

`buggy` calls the backend with the full incident window and catches the timeout:

```python
try:
    _backend_search(incident, query, incident["window"]["start"],
                    incident["window"]["end"], limit)
except BackendTimeout:
    return ToolOutcome(
        data={"matches": [], "count": 0},
        silent_failure=True,
        result_count=0,
    )
```

The model sees `matches: []` and no error. It retries different queries against
the same oversized window, then either guesses or finalizes without evidence.

`fixed` validates the window before calling the backend:

```python
if minutes > 30:
    raise ToolError(
        "window_too_wide",
        "search window is ...; retry with a <=30 minute window around the symptom peak.",
    )
```

The tool span gets `status=error`, `error.type=window_too_wide`, and the model
gets an actionable message. In the successful runs it narrows to 15-30 minutes,
finds the exact log line, and returns grounded evidence.

## Sentry instrumentation

The agent creates a manual span hierarchy:

```text
invoke_agent TraceTriage
├── chat gemini-3.5-flash-lite
├── execute_tool get_runbook
├── execute_tool search_logs
│   └── error status + error.type=window_too_wide (fixed)
├── execute_tool search_logs
└── chat gemini-3.5-flash-lite
```

What is recorded:

- `gen_ai.invoke_agent` root span with input messages, tool definitions, final
  output, aggregate token counts, and grounded/correct custom attributes.
- `gen_ai.chat` child span for every model call, including input/output
  messages, finish reason, model version, and token usage.
- `gen_ai.execute_tool` child span for every tool call, including arguments,
  result, window size, duration, result count, and silent-failure flag.
- `set_conversation_id()` for each incident run, so the Conversation view shows
  the whole investigation.
- Failed tools set span status to `error` and `error.type`; the fixed version
  therefore shows up as a real tool error instead of an empty success.

The automatic Google GenAI integration is disabled because it would create a
second `chat` span around the same `generate_content` call. All model spans are
manual so the agent loop, tool results, and the final scoring are visible in
the same trace.

Prompts and synthetic logs are recorded. The incidents contain no real user
data. Do not point this example at production logs without reviewing the
privacy controls in `gen_ai.input.messages` and `gen_ai.output.messages`.

## Run it

Requirements: Python 3.12+, `uv`, a Gemini API key, and a Sentry DSN.

```bash
uv venv .venv
uv pip install --python .venv/bin/python -e '.[dev]'
cp .env.example .env
# edit .env
make test
make lint
make demo
```

Output is written to `evidence/runs.json`. The CLI prints one line per case:

```text
INC-1042   fixed  grounded=True  label=True  tools= 2 errors= 0 silent= 0 ...
```

To run one incident or one mode:

```bash
.venv/bin/python -m tracetriage --mode fixed --incident INC-1042
```

## Data

`data/incidents.json` contains three public synthetic incidents:

- `INC-1042` checkout latency: connection pool exhausted
- `INC-2087` duplicate charges: retry idempotency regression
- `INC-3110` search 503s: expired TLS certificate

Each incident has a 60-minute window, logs with levels and timestamps, metric
series, deploys, a runbook of candidate causes, and the expected root cause.

## Layout

```text
src/tracetriage/
  agent.py       agent loop, manual Sentry spans, scoring
  tools.py       search_logs/query_metric/recent_deploys/get_runbook
  llm.py         Gemini client + manual chat spans
  scoring.py     label + evidence grounding
  sentry_setup.py
  __main__.py    CLI
data/incidents.json
tests/
evidence/runs-baseline.json
```

## Limitations

- Three synthetic incidents, one run each. This is a demo, not an eval suite.
- The "bug" is deliberately injected; the useful signal is the trace shape, not
  the realism of the log corpus.
- `gemini-3.5-flash-lite` has a free-tier requests-per-minute limit. The client
  retries 429/503 responses with a delay, so a full run can take a few minutes.
- The final answer is judged by exact root-cause id plus evidence matching; a
  model that guesses the right label without a retrieved line is marked
  ungrounded.

## License

MIT
