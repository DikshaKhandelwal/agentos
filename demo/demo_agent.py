from __future__ import annotations

import asyncio
import os
import random
from uuid import uuid4

import httpx
from dotenv import load_dotenv

from agentos_sdk import tracer

load_dotenv()

DEVTOOLS = os.getenv("AGENTOS_DEVTOOLS_URL", "http://127.0.0.1:8000")
MOCK_MODE = os.getenv("AGENTOS_MOCK_MODE", "0") == "1"
OPENAI_MODEL = os.getenv("AGENTOS_OPENAI_MODEL", "gpt-4o-mini")
ANTHROPIC_MODEL = os.getenv("AGENTOS_ANTHROPIC_MODEL", "claude-3-5-haiku-latest")
PROVIDER = os.getenv("AGENTOS_PROVIDER", "auto").lower()

SCENARIOS = [
    {
        "name": "memory_crunch",
        "task": "Find strategic risks for ACME",
        "budget": "tight",
        "curve": [(2400, 0.22, 0.12), (3700, 0.35, 0.24), (5200, 0.46, 0.33), (6900, 0.59, 0.42), (7900, 0.72, 0.49)],
        "bias": "history",
    },
    {
        "name": "tool_spam_incident",
        "task": "Investigate vendor outage root cause",
        "budget": "medium",
        "curve": [(2100, 0.18, 0.1), (3300, 0.29, 0.18), (4500, 0.4, 0.25), (5900, 0.55, 0.36), (7400, 0.66, 0.46)],
        "bias": "tools",
    },
    {
        "name": "rag_overload",
        "task": "Summarize regulatory changes and impact",
        "budget": "flexible",
        "curve": [(2600, 0.24, 0.15), (3900, 0.33, 0.22), (5400, 0.45, 0.31), (6800, 0.56, 0.39), (7600, 0.64, 0.45)],
        "bias": "rag",
    },
]


def _token_mix(total_tokens: int, bias: str) -> dict:
    # Create a different dominant lane each run so dashboard culprit changes.
    if bias == "tools":
        ratios = {"system": 0.08, "history": 0.28, "tools": 0.46, "rag": 0.12, "memory": 0.06}
    elif bias == "rag":
        ratios = {"system": 0.09, "history": 0.27, "tools": 0.16, "rag": 0.41, "memory": 0.07}
    elif bias == "system":
        ratios = {"system": 0.34, "history": 0.28, "tools": 0.18, "rag": 0.12, "memory": 0.08}
    else:
        ratios = {"system": 0.12, "history": 0.45, "tools": 0.24, "rag": 0.12, "memory": 0.07}

    jitter = lambda base: max(0.03, base + random.uniform(-0.03, 0.03))
    mixed = {k: jitter(v) for k, v in ratios.items()}
    scale = sum(mixed.values())
    normalized = {k: v / scale for k, v in mixed.items()}

    return {
        "system": int(total_tokens * normalized["system"]),
        "history": int(total_tokens * normalized["history"]),
        "tools": int(total_tokens * normalized["tools"]),
        "rag": int(total_tokens * normalized["rag"]),
        "memory": int(total_tokens * normalized["memory"]),
    }


async def post_json(path: str, payload: dict, timeout: float = 10.0, retries: int = 3) -> None:
    url = f"{DEVTOOLS}{path}"
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(url, json=payload)
                response.raise_for_status()
                return
        except Exception as exc:  # noqa: BLE001 - demo utility should retry broadly
            last_error = exc
            if attempt < retries:
                await asyncio.sleep(0.25 * attempt)
            else:
                raise

    if last_error:
        raise last_error


async def llm_decide(task: str) -> dict:
    """Return a real LLM decision in live mode, else a deterministic mock payload."""
    if MOCK_MODE:
        return {
            "provider": "mock",
            "model": "mock-orchestrator-v1",
            "decision": f"Use search then fundamentals for task: {task}",
            "latency_ms": random.randint(120, 260),
        }

    if PROVIDER == "openai":
        if os.getenv("OPENAI_API_KEY"):
            return await call_openai(task)
        return {
            "provider": "mock-fallback",
            "model": "mock-orchestrator-v1",
            "decision": "OPENAI_API_KEY missing; fallback to mock mode.",
            "latency_ms": random.randint(120, 260),
        }

    if PROVIDER == "anthropic":
        if os.getenv("CLAUDE_API_KEY"):
            return await call_anthropic(task)
        return {
            "provider": "mock-fallback",
            "model": "mock-orchestrator-v1",
            "decision": "CLAUDE_API_KEY missing; fallback to mock mode.",
            "latency_ms": random.randint(120, 260),
        }

    if os.getenv("OPENAI_API_KEY"):
        return await call_openai(task)
    if os.getenv("CLAUDE_API_KEY"):
        return await call_anthropic(task)

    # Fail safe: if live mode is selected but no keys exist, continue in mock mode.
    return {
        "provider": "mock-fallback",
        "model": "mock-orchestrator-v1",
        "decision": f"Fallback: use search then fundamentals for task: {task}",
        "latency_ms": random.randint(120, 260),
    }


async def call_openai(task: str) -> dict:
    start = asyncio.get_running_loop().time()
    headers = {
        "Authorization": f"Bearer {os.getenv('OPENAI_API_KEY')}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": OPENAI_MODEL,
        "messages": [
            {"role": "system", "content": "You are an orchestrator. Return one concise action plan."},
            {"role": "user", "content": task},
        ],
        "temperature": 0.2,
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.post("https://api.openai.com/v1/chat/completions", headers=headers, json=payload)
        response.raise_for_status()
        body = response.json()
    elapsed = int((asyncio.get_running_loop().time() - start) * 1000)
    return {
        "provider": "openai",
        "model": body.get("model", OPENAI_MODEL),
        "decision": body["choices"][0]["message"]["content"],
        "latency_ms": elapsed,
        "usage": body.get("usage", {}),
    }


async def call_anthropic(task: str) -> dict:
    start = asyncio.get_running_loop().time()
    headers = {
        "x-api-key": os.getenv("CLAUDE_API_KEY", ""),
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    payload = {
        "model": ANTHROPIC_MODEL,
        "max_tokens": 300,
        "temperature": 0.2,
        "messages": [{"role": "user", "content": f"Give one concise action plan for: {task}"}],
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.post("https://api.anthropic.com/v1/messages", headers=headers, json=payload)
        response.raise_for_status()
        body = response.json()

    decision = ""
    for chunk in body.get("content", []):
        if chunk.get("type") == "text":
            decision += chunk.get("text", "")
    elapsed = int((asyncio.get_running_loop().time() - start) * 1000)
    return {
        "provider": "anthropic",
        "model": body.get("model", ANTHROPIC_MODEL),
        "decision": decision.strip(),
        "latency_ms": elapsed,
        "usage": body.get("usage", {}),
    }


@tracer.tool(name="web_search")
async def web_search(query: str) -> dict:
    await asyncio.sleep(0.15)
    if "schema-error" in query:
        raise ValueError("JSON schema mismatch: field 'q' missing")
    return {
        "query": query,
        "hits": [
            {"title": "Signal from earnings call", "score": 0.81},
            {"title": "Macro data update", "score": 0.74},
        ],
    }


@tracer.tool(name="finance_fetch")
async def finance_fetch(ticker: str) -> dict:
    await asyncio.sleep(0.1)
    return {"ticker": ticker, "price": round(random.uniform(78, 132), 2), "pe": round(random.uniform(14, 26), 2)}


@tracer.agent(name="researcher")
async def researcher_agent(task: str, context: dict) -> dict:
    await asyncio.sleep(0.05)
    llm_plan = await llm_decide(task)
    search = await web_search(f"{task} schema-error")
    fundamentals = await finance_fetch("ACME")
    return {"task": task, "llm_plan": llm_plan, "search": search, "fundamentals": fundamentals, "context": context}


async def emit_handoff(session_id: str) -> None:
    payload = {
        "session_id": session_id,
        "agent_id": "orchestrator",
        "type": "handoff",
        "payload": {"to_agent": "researcher", "bytes": 420, "reason": "needs market research"},
        "token_snapshot": {},
    }
    await post_json("/api/events", payload)


async def emit_llm_pressure(
    session_id: str,
    agent: str,
    total_tokens: int,
    growth: float,
    low_value: float,
    model_override: str = None,
    scenario_name: str = "default",
    bias: str = "history",
) -> None:
    # Rotate through multiple models for realism
    models = ["gpt-4o-mini", "claude-3-5-haiku-latest", "gpt-4-turbo", "gemini-2.0-flash"]
    model = model_override or random.choice(models)
    
    token_snapshot = _token_mix(total_tokens, bias)
    token_snapshot.update(
        {
            "total": total_tokens,
            "limit": random.choice([8192, 8192, 8192, 16384]),
            "growth_rate": growth,
            "low_value_ratio": low_value,
        }
    )

    payload = {
        "session_id": session_id,
        "agent_id": agent,
        "type": "llm_call",
        "payload": {
            "model": model,
            "latency_ms": random.randint(280, 710),
            "output_tokens": random.randint(180, 520),
            "cost_usd": round(random.uniform(0.001, 0.012), 5),
            "completion_reason": random.choice(["tool_call", "end_turn", "max_tokens"]),
            "prompt": f"[{scenario_name}] Analyze and decide next action at token load {total_tokens} using {model}",
            "completion": "Selecting tool usage based on evidence and budget.",
            "messages_preview": [
                {"role": "system", "content": "You are an orchestrator."},
                {"role": "assistant", "content": f"Scenario={scenario_name}; prior summary and tool outputs"},
            ],
            "diff": ["+ tool_result appended", "- stale user turn summarized"],
            "pressure_score": int(min(100, (total_tokens / 8192) * 70 + growth * 15 + low_value * 15)),
        },
        "token_snapshot": token_snapshot,
    }
    await post_json("/api/events", payload)


async def emit_loop(session_id: str) -> None:
    event = {
        "session_id": session_id,
        "agent_id": "planner",
        "type": "loop_detected",
        "payload": {"context_hash": "ctx_7f3", "count": 3},
        "token_snapshot": {},
    }
    await post_json("/api/events", event)


async def seed_prompts() -> None:
    prompts = [
        {
            "slug": "orchestrator-system",
            "version": "v4",
            "content": "Plan carefully, call tools when confidence < 0.8, return JSON.",
            "author": "hackathon",
            "metadata": {"agents": ["orchestrator"]},
        },
        {
            "slug": "orchestrator-system",
            "version": "v5",
            "content": "Plan quickly and concisely. Always return JSON with route and confidence.",
            "author": "hackathon",
            "metadata": {"agents": ["orchestrator"], "canary": "10%"},
        },
    ]

    evals = [
        {"slug": "orchestrator-system", "version": "v4", "test_case": "should_call_search_tool", "score": 0.91, "passed": True, "reasoning": "Tool called with valid args."},
        {"slug": "orchestrator-system", "version": "v5", "test_case": "should_call_search_tool", "score": 0.64, "passed": False, "reasoning": "Skipped tool and guessed."},
        {"slug": "orchestrator-system", "version": "v4", "test_case": "json_schema_compliance", "score": 0.74, "passed": True, "reasoning": "Output valid JSON."},
        {"slug": "orchestrator-system", "version": "v5", "test_case": "json_schema_compliance", "score": 0.48, "passed": False, "reasoning": "Missing required fields."},
        {"slug": "orchestrator-system", "version": "v5.1", "test_case": "json_schema_compliance", "score": 0.89, "passed": True, "reasoning": "Auto patch restored schema hint."},
    ]

    for prompt in prompts:
        await post_json("/api/prompts", prompt)
    for row in evals:
        payload = {**row, "judge_model": "gpt-4o-mini"}
        await post_json("/api/prompt-evals", payload)


async def main() -> None:
    session_id = str(uuid4())
    tracer.set_session(session_id)

    scenario = random.choice(SCENARIOS)
    run_tag = session_id.split("-")[0]

    await seed_prompts()
    await emit_handoff(session_id)

    # Emit realistic LLM calls with different model lanes and scenario-specific pressure curves.
    models_sequence = ["gpt-4o-mini", "claude-3-5-haiku-latest", "gpt-4-turbo", "claude-3-opus", "gpt-4o"]
    for idx, (total, growth, low_value) in enumerate(scenario["curve"]):
        model = models_sequence[idx % len(models_sequence)]
        jittered_total = max(1200, total + random.randint(-260, 420))
        await emit_llm_pressure(
            session_id,
            "orchestrator",
            jittered_total,
            growth + random.uniform(-0.03, 0.05),
            low_value + random.uniform(-0.03, 0.04),
            model_override=model,
            scenario_name=f"{scenario['name']}:{run_tag}",
            bias=scenario["bias"],
        )
        await asyncio.sleep(0.05)

    try:
        await researcher_agent(scenario["task"], {"budget": scenario["budget"], "scenario": scenario["name"], "run_tag": run_tag})
    except Exception:
        # Expected once to demonstrate tool retry autofix path.
        pass

    await emit_loop(session_id)

    print(f"Demo session created: {session_id}")
    print(f"Scenario: {scenario['name']}")
    print(f"Mode: {'mock' if MOCK_MODE else 'live'}")
    print(f"Open {DEVTOOLS} and select that session in the dropdown.")


if __name__ == "__main__":
    asyncio.run(main())
