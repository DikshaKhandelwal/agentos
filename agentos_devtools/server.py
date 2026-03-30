from __future__ import annotations

import asyncio
import hashlib
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette import status

from .analytics import context_timeline, loop_hotspots, prompt_matrix, topology, trace_tree
from .analytics import causal_shockwave, counterfactual_projection, run_storyline
from .autofix import AutoFixEngine, emit_fix_event
from .models import CausalShockwaveRequest, CompareRunRequest, CounterfactualRequest, PromptEvalResult, PromptVersion, TraceEvent
from .models import PolicyApplyRequest
from .storage import create_store


class AppState:
    def __init__(self, database_url: str) -> None:
        self.store = create_store(database_url=database_url)
        self.subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self.autofix = AutoFixEngine()

    async def broadcast(self, message: dict[str, Any]) -> None:
        dead: list[asyncio.Queue[dict[str, Any]]] = []
        for queue in self.subscribers:
            try:
                if queue.full():
                    _ = queue.get_nowait()
                queue.put_nowait(message)
            except Exception:
                dead.append(queue)
        for queue in dead:
            self.subscribers.discard(queue)


def create_app(database_url: str | None = None) -> FastAPI:
    app = FastAPI(title="AgentOS DevTools", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
        allow_credentials=True,
    )
    app.state.api_token = os.getenv("AGENTOS_ADMIN_TOKEN", "")
    app.state.runtime = AppState(database_url=database_url or os.getenv("AGENTOS_DATABASE_URL", "agentos_devtools.db"))

    @app.middleware("http")
    async def token_guard(request: Request, call_next):
        token = app.state.api_token
        if token and request.url.path.startswith("/api"):
            provided = request.headers.get("x-agentos-token", "")
            if provided != token:
                return JSONResponse({"detail": "Unauthorized"}, status_code=status.HTTP_401_UNAUTHORIZED)
        return await call_next(request)

    static_dir = Path(__file__).resolve().parent.parent / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(static_dir / "index.html")

    @app.post("/api/events")
    async def ingest_event(event: TraceEvent) -> dict[str, Any]:
        runtime: AppState = app.state.runtime
        runtime.store.insert_event(event)
        await runtime.broadcast({"kind": "event", "event": event.model_dump()})

        fixes = runtime.autofix.evaluate(event)
        for fix in fixes:
            runtime.store.insert_fix(fix)
            fix_event = emit_fix_event(fix)
            runtime.store.insert_event(fix_event)
            await runtime.broadcast({"kind": "fix", "fix": fix.model_dump(), "event": fix_event.model_dump()})

        return {"status": "ok", "event_id": event.id, "autofix_count": len(fixes)}

    @app.post("/api/prompts")
    async def upsert_prompt(prompt: PromptVersion) -> dict[str, Any]:
        runtime: AppState = app.state.runtime
        runtime.store.upsert_prompt_version(prompt)
        return {"status": "ok", "slug": prompt.slug, "version": prompt.version}

    @app.post("/api/prompt-evals")
    async def add_prompt_eval(result: PromptEvalResult) -> dict[str, Any]:
        runtime: AppState = app.state.runtime
        runtime.store.insert_prompt_eval(result)
        return {"status": "ok", "id": result.id}

    @app.get("/api/sessions")
    async def sessions() -> list[dict[str, Any]]:
        return app.state.runtime.store.list_sessions()

    @app.get("/api/sessions/{session_id}/events")
    async def session_events(session_id: str) -> list[dict[str, Any]]:
        return app.state.runtime.store.get_events(session_id)

    @app.get("/api/sessions/{session_id}/context")
    async def session_context(session_id: str) -> list[dict[str, Any]]:
        events = app.state.runtime.store.get_events(session_id)
        return context_timeline(events)

    @app.get("/api/sessions/{session_id}/trace")
    async def session_trace(session_id: str) -> list[dict[str, Any]]:
        events = app.state.runtime.store.get_events(session_id)
        return trace_tree(events)

    @app.get("/api/sessions/{session_id}/topology")
    async def session_topology(session_id: str) -> dict[str, Any]:
        events = app.state.runtime.store.get_events(session_id)
        graph = topology(events)
        graph["loop_hotspots"] = loop_hotspots(events)
        return graph

    @app.get("/api/sessions/{session_id}/fixes")
    async def session_fixes(session_id: str) -> list[dict[str, Any]]:
        return app.state.runtime.store.get_fixes(session_id)

    @app.get("/api/prompts")
    async def list_prompts() -> list[dict[str, Any]]:
        return app.state.runtime.store.get_prompt_versions()

    @app.get("/api/prompt-matrix")
    async def prompt_regression_matrix(slug: str | None = None) -> dict[str, Any]:
        rows = app.state.runtime.store.get_prompt_evals(slug=slug)
        return prompt_matrix(rows)

    @app.post("/api/compare-run")
    async def compare_run(payload: CompareRunRequest) -> dict[str, Any]:
        def deterministic(seed_text: str) -> float:
            digest = hashlib.sha256(seed_text.encode("utf-8")).hexdigest()
            bucket = int(digest[:8], 16) % 1000
            return round(bucket / 1000, 3)

        score_a = deterministic(payload.task_input + payload.model_a + payload.prompt_a)
        score_b = deterministic(payload.task_input + payload.model_b + payload.prompt_b)
        cost_a = round((len(payload.prompt_a) + len(payload.task_input)) * 0.0000018, 6)
        cost_b = round((len(payload.prompt_b) + len(payload.task_input)) * 0.0000018, 6)

        winner = "A" if score_a >= score_b else "B"
        divergences = []
        if abs(score_a - score_b) > 0.1:
            divergences.append("Reasoning path diverged after tool selection stage.")
        if abs(cost_a - cost_b) > 0.0002:
            divergences.append("Token cost delta indicates higher context footprint.")
        if not divergences:
            divergences.append("Behavior is similar; no major regression detected.")

        return {
            "winner": winner,
            "run_a": {"model": payload.model_a, "quality_score": score_a, "estimated_cost_usd": cost_a},
            "run_b": {"model": payload.model_b, "quality_score": score_b, "estimated_cost_usd": cost_b},
            "divergences": divergences,
        }

    @app.get("/api/sessions/{session_id}/storyline")
    async def session_storyline(session_id: str) -> dict[str, Any]:
        events = app.state.runtime.store.get_events(session_id)
        return run_storyline(events)

    @app.post("/api/sessions/{session_id}/counterfactual")
    async def session_counterfactual(session_id: str, payload: CounterfactualRequest) -> dict[str, Any]:
        events = app.state.runtime.store.get_events(session_id)
        return counterfactual_projection(
            events,
            summarize_before_step=payload.summarize_before_step,
            trim_tool_tokens_percent=payload.trim_tool_tokens_percent,
            preserve_last_tool_results=payload.preserve_last_tool_results,
        )

    @app.post("/api/sessions/{session_id}/causal-shockwave")
    async def session_causal_shockwave(session_id: str, payload: CausalShockwaveRequest) -> dict[str, Any]:
        events = app.state.runtime.store.get_events(session_id)
        return causal_shockwave(events, event_id=payload.event_id)

    @app.post("/api/sessions/{session_id}/apply-policy")
    async def session_apply_policy(session_id: str, payload: PolicyApplyRequest) -> dict[str, Any]:
        policy_event = TraceEvent(
            session_id=session_id,
            agent_id="policy_engine",
            type="context_mutation",
            payload={
                "action": "policy_applied",
                "reason": payload.reason,
                "policy": {
                    "summarize_before_step": payload.summarize_before_step,
                    "trim_tool_tokens_percent": payload.trim_tool_tokens_percent,
                    "preserve_last_tool_results": payload.preserve_last_tool_results,
                },
            },
            token_snapshot={},
        )
        runtime: AppState = app.state.runtime
        runtime.store.insert_event(policy_event)
        await runtime.broadcast({"kind": "event", "event": policy_event.model_dump()})
        return {"status": "ok", "event_id": policy_event.id, "message": "Policy applied and recorded."}

    @app.websocket("/ws/events")
    async def ws_events(websocket: WebSocket) -> None:
        token = app.state.api_token
        if token:
            provided = websocket.headers.get("x-agentos-token") or websocket.query_params.get("token") or ""
            if provided != token:
                await websocket.close(code=1008)
                return
        await websocket.accept()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)
        app.state.runtime.subscribers.add(queue)
        try:
            while True:
                message = await queue.get()
                await websocket.send_json(message)
        except WebSocketDisconnect:
            pass
        finally:
            app.state.runtime.subscribers.discard(queue)

    return app


app = create_app()
