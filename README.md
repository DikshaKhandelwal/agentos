# AgentOS DevTools

AgentOS DevTools is a developer platform for observing, debugging, and controlling long-running AI agent workflows.

It provides one event pipeline and multiple analysis views:

- SDK emits structured events.
- Backend stores and serves events.
- UI renders multiple debug and optimization lenses from the same session.

## What This Project Includes

- `agentos_sdk`: Python decorators for agent and tool instrumentation.
- `agentos_devtools`: FastAPI backend (analytics, fixes, API, websocket, storage).
- `static`: Web UI (Context, Trace, Topology, Prompt Matrix, AutoFix, Wow Lab).
- `demo/demo_agent.py`: Demo generator with live/mock modes, retries, and scenario variation.

## Core Architecture

All features are derived from a single event stream.

Event shape:

```json
{
  "id": "uuid",
  "timestamp": "ISO-8601",
  "session_id": "uuid",
  "agent_id": "researcher",
  "type": "llm_call",
  "payload": {},
  "token_snapshot": {},
  "parent_id": "uuid-or-null"
}
```

Primary event types:

- `llm_call`
- `tool_call`
- `tool_result`
- `handoff`
- `context_mutation`
- `prompt_render`
- `completion`
- `error`
- `loop_detected`
- `autofix_applied`

## Features

### 1. Context Window Budget Manager

- Token lane timeline per `llm_call`.
- Pressure score and culprit detection.
- Click-to-inspect message preview.
- Scenario-specific token lane dominance (history/tools/rag) from demo runs.

### 2. Agent Trace Debugger

- Replay scrubber + play/pause.
- Styled step cards with replay timeline.
- Per-step latency, tokens, cost, completion reason.
- Prompt/completion inspection.

### 3. Prompt Versioning + Regression Matrix

- Prompt version registry and metadata.
- Eval ingestion.
- Pass/degraded/fail matrix by test and version.

### 4. Multi-Agent Topology Visualizer

- Live graph of agents/tools/handoffs.
- Cost attribution by node.
- Loop hotspots.

### 5. AutoFix Ledger

- Records remediation actions with trigger and confidence.
- Supports context- and loop-related remediation tracking.

### 6. Wow Lab (Advanced Demo Layer)

- Narrative Storyline.
- Counterfactual Projection.
- Causal Shockwave Map.
- One-click policy apply.

## Project Structure

```text
agentos/
  agentos_devtools/
    analytics.py
    autofix.py
    models.py
    server.py
    storage.py
  agentos_sdk/
    tracer.py
  demo/
    demo_agent.py
  static/
    index.html
    styles.css
    app.js
  run_devtools.py
  pyproject.toml
```

## Quick Start (Works for Demo)

### Prerequisites

- Python 3.10+
- `pip`

### Install

```bash
pip install -e .
```

### Start backend (Terminal 1)

```bash
uvicorn run_devtools:app --reload
```

Open `http://127.0.0.1:8000`.

### Generate demo data (Terminal 2)

```bash
python demo/demo_agent.py
```

Then click `Refresh` in the UI.

## Important UI Behavior

- `Live` pill turns green when websocket is connected.
- `Refresh` loads data and auto-selects the latest session.
- `Run Demo Trace` button shows run instructions (it does not execute Python in-browser).
- Each demo run creates a new session with randomized scenario profile and token shape.

## Configuration

Use environment variables or a `.env` file.

### Runtime

- `AGENTOS_DEVTOOLS_URL` (default: `http://127.0.0.1:8000`)
- `AGENTOS_TRACE_ENABLED` (`1` or `0`)
- `AGENTOS_MODEL` (default: `gpt-5.3-codex`)

### Demo Mode

- `AGENTOS_MOCK_MODE` (`1` mock, `0` live) - default: `0`
- `AGENTOS_PROVIDER` (`auto`, `openai`, `anthropic`)
- `AGENTOS_OPENAI_MODEL` (default: `gpt-4o-mini`)
- `AGENTOS_ANTHROPIC_MODEL` (default: `claude-3-5-haiku-latest`)

When `AGENTOS_MOCK_MODE=0`:

- `AGENTOS_PROVIDER=openai` requires `OPENAI_API_KEY`
- `AGENTOS_PROVIDER=anthropic` requires `CLAUDE_API_KEY`
- `AGENTOS_PROVIDER=auto` tries OpenAI, then Anthropic, then mock fallback

Use deterministic mock mode:

```bash
AGENTOS_MOCK_MODE=1 python demo/demo_agent.py
```

### Storage

- `AGENTOS_DATABASE_URL`
  - SQLite default: `agentos_devtools.db`
  - Postgres: `postgresql://user:pass@host:5432/dbname`

### Auth

- `AGENTOS_ADMIN_TOKEN` (optional)
  - If set, required for all `/api/*`
  - Also required for `/ws/events` (header or query token)

## API Reference

### Ingestion

- `POST /api/events`
- `POST /api/prompts`
- `POST /api/prompt-evals`

### Session Views

- `GET /api/sessions`
- `GET /api/sessions/{id}/events`
- `GET /api/sessions/{id}/context`
- `GET /api/sessions/{id}/trace`
- `GET /api/sessions/{id}/topology`
- `GET /api/sessions/{id}/fixes`
- `GET /api/sessions/{id}/storyline`

### Analysis

- `POST /api/sessions/{id}/counterfactual`
- `POST /api/sessions/{id}/causal-shockwave`
- `POST /api/sessions/{id}/apply-policy`
- `POST /api/compare-run`

### Prompt Analytics

- `GET /api/prompts`
- `GET /api/prompt-matrix`

### Streaming

- `WS /ws/events`

## Example Calls

### Compare prompt+model configs

```bash
curl -X POST http://127.0.0.1:8000/api/compare-run \
  -H "Content-Type: application/json" \
  -d '{
    "task_input": "Summarize ACME risk outlook",
    "model_a": "gpt-4o-mini",
    "model_b": "claude-3-5-haiku-latest",
    "prompt_a": "You are concise and tool-first.",
    "prompt_b": "You are cautious and verify assumptions."
  }'
```

### Counterfactual projection

```bash
curl -X POST http://127.0.0.1:8000/api/sessions/<SESSION_ID>/counterfactual \
  -H "Content-Type: application/json" \
  -d '{"summarize_before_step":3,"trim_tool_tokens_percent":40,"preserve_last_tool_results":3}'
```

### Apply policy

```bash
curl -X POST http://127.0.0.1:8000/api/sessions/<SESSION_ID>/apply-policy \
  -H "Content-Type: application/json" \
  -d '{"summarize_before_step":3,"trim_tool_tokens_percent":40,"preserve_last_tool_results":3,"reason":"manual apply"}'
```

If auth is enabled, add:

```bash
-H "x-agentos-token: <TOKEN>"
```

## Demo Script Behavior

`demo/demo_agent.py` now generates varied runs:

- chooses a random scenario (`memory_crunch`, `tool_spam_incident`, `rag_overload`)
- rotates through multiple models
- varies token lane distributions and pressure curves
- ingests prompt versions and eval matrix data
- emits loop and remediation-relevant events
- uses retry logic for more resilient local ingestion

## Troubleshooting

### Dashboard always looks the same

- Run `python demo/demo_agent.py` again.
- Click `Refresh` in the UI.
- Ensure session dropdown changes to newest session.

### Live pill not green

- Check backend is running.
- Verify websocket endpoint `/ws/events` is reachable.
- If auth enabled, pass token in query `?token=<TOKEN>` or header.

### Backend not responding / demo timeout

Check server health:

```bash
curl http://127.0.0.1:8000/api/sessions
```

If no response, restart backend:

```bash
uvicorn run_devtools:app --reload
```

### Port already in use

```bash
uvicorn run_devtools:app --port 8001
```

Then set:

```bash
AGENTOS_DEVTOOLS_URL=http://127.0.0.1:8001
```

PowerShell:

```powershell
$env:AGENTOS_DEVTOOLS_URL = "http://127.0.0.1:8001"
```

Command Prompt:

```cmd
set AGENTOS_DEVTOOLS_URL=http://127.0.0.1:8001
```

### Unauthorized responses

If `AGENTOS_ADMIN_TOKEN` is set, include `x-agentos-token` on API requests and websocket token for UI.

### Postgres selected but missing driver

```bash
pip install -e .
```

## Security Notes

- Never commit `.env` or API keys.
- Rotate keys if exposed.
- Use `AGENTOS_ADMIN_TOKEN` outside local development.
- Restrict CORS before production exposure.

## Roadmap

- Full replay/fork execution engine
- Policy DSL + middleware compiler
- Architecture spec validator
- Canary rollout controller + auto rollback
- Enterprise auth + multi-tenant RBAC
