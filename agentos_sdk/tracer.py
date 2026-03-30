from __future__ import annotations

import asyncio
import functools
import inspect
import os
import time
from contextvars import ContextVar
from typing import Any, Awaitable, Callable, TypeVar
from uuid import uuid4

import httpx

from agentos_devtools.models import TraceEvent

F = TypeVar("F", bound=Callable[..., Any])

_current_session: ContextVar[str] = ContextVar("agentos_session", default="")
_current_parent: ContextVar[str | None] = ContextVar("agentos_parent", default=None)


class Tracer:
    def __init__(self) -> None:
        self.server_url = os.getenv("AGENTOS_DEVTOOLS_URL", "http://127.0.0.1:8000")
        self.enabled = os.getenv("AGENTOS_TRACE_ENABLED", "1") != "0"

    def set_session(self, session_id: str) -> None:
        _current_session.set(session_id)

    def new_session(self) -> str:
        session_id = str(uuid4())
        self.set_session(session_id)
        return session_id

    def agent(self, name: str) -> Callable[[F], F]:
        def decorator(func: F) -> F:
            if inspect.iscoroutinefunction(func):
                return self._wrap_async_agent(func, name)  # type: ignore[return-value]
            return self._wrap_sync_agent(func, name)  # type: ignore[return-value]

        return decorator

    def tool(self, name: str) -> Callable[[F], F]:
        def decorator(func: F) -> F:
            if inspect.iscoroutinefunction(func):
                return self._wrap_async_tool(func, name)  # type: ignore[return-value]
            return self._wrap_sync_tool(func, name)  # type: ignore[return-value]

        return decorator

    def _event(self, *, agent_id: str, event_type: str, payload: dict[str, Any], token_snapshot: dict[str, Any], parent_id: str | None = None) -> TraceEvent:
        session_id = _current_session.get() or self.new_session()
        return TraceEvent(
            session_id=session_id,
            agent_id=agent_id,
            type=event_type,  # type: ignore[arg-type]
            payload=payload,
            token_snapshot=token_snapshot,
            parent_id=parent_id or _current_parent.get(),
        )

    def _send_event(self, event: TraceEvent) -> None:
        if not self.enabled:
            return
        try:
            with httpx.Client(timeout=1.0) as client:
                client.post(f"{self.server_url}/api/events", json=event.model_dump())
        except Exception:
            # Keep instrumentation effectively zero-overhead when backend is unavailable.
            return

    async def _send_event_async(self, event: TraceEvent) -> None:
        if not self.enabled:
            return
        try:
            async with httpx.AsyncClient(timeout=1.0) as client:
                await client.post(f"{self.server_url}/api/events", json=event.model_dump())
        except Exception:
            return

    def _default_token_snapshot(self, text: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        approx = max(1, len(text) // 4)
        snapshot = {
            "system": 180,
            "history": int(approx * 0.45),
            "tools": int(approx * 0.25),
            "rag": int(approx * 0.2),
            "memory": int(approx * 0.1),
            "total": 180 + approx,
            "limit": 8192,
            "growth_rate": 0.3,
            "low_value_ratio": 0.2,
        }
        if extra:
            snapshot.update(extra)
        return snapshot

    def _wrap_sync_agent(self, func: F, name: str) -> F:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            start = time.perf_counter()
            parent = _current_parent.get()
            call_id = str(uuid4())
            token = _current_parent.set(call_id)
            prompt = f"{name} called with args={args} kwargs={kwargs}"

            call_event = self._event(
                agent_id=name,
                event_type="llm_call",
                payload={"model": os.getenv("AGENTOS_MODEL", "gpt-5.3-codex"), "prompt": prompt, "messages_preview": [prompt]},
                token_snapshot=self._default_token_snapshot(prompt),
                parent_id=parent,
            )
            self._send_event(call_event)

            try:
                result = func(*args, **kwargs)
                elapsed = int((time.perf_counter() - start) * 1000)
                completion = str(result)[:1200]
                done_event = self._event(
                    agent_id=name,
                    event_type="completion",
                    payload={
                        "latency_ms": elapsed,
                        "output_preview": completion,
                        "cost_usd": round((len(prompt) + len(completion)) * 0.000001, 6),
                    },
                    token_snapshot={},
                    parent_id=call_event.id,
                )
                self._send_event(done_event)
                return result
            except Exception as exc:
                err_event = self._event(
                    agent_id=name,
                    event_type="error",
                    payload={"message": str(exc), "exception_type": exc.__class__.__name__},
                    token_snapshot={},
                    parent_id=call_event.id,
                )
                self._send_event(err_event)
                raise
            finally:
                _current_parent.reset(token)

        return wrapper  # type: ignore[return-value]

    def _wrap_async_agent(self, func: F, name: str) -> F:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            start = time.perf_counter()
            parent = _current_parent.get()
            call_id = str(uuid4())
            token = _current_parent.set(call_id)
            prompt = f"{name} called with args={args} kwargs={kwargs}"

            call_event = self._event(
                agent_id=name,
                event_type="llm_call",
                payload={"model": os.getenv("AGENTOS_MODEL", "gpt-5.3-codex"), "prompt": prompt, "messages_preview": [prompt]},
                token_snapshot=self._default_token_snapshot(prompt),
                parent_id=parent,
            )
            await self._send_event_async(call_event)

            try:
                result = await func(*args, **kwargs)
                elapsed = int((time.perf_counter() - start) * 1000)
                completion = str(result)[:1200]
                done_event = self._event(
                    agent_id=name,
                    event_type="completion",
                    payload={
                        "latency_ms": elapsed,
                        "output_preview": completion,
                        "cost_usd": round((len(prompt) + len(completion)) * 0.000001, 6),
                    },
                    token_snapshot={},
                    parent_id=call_event.id,
                )
                await self._send_event_async(done_event)
                return result
            except Exception as exc:
                err_event = self._event(
                    agent_id=name,
                    event_type="error",
                    payload={"message": str(exc), "exception_type": exc.__class__.__name__},
                    token_snapshot={},
                    parent_id=call_event.id,
                )
                await self._send_event_async(err_event)
                raise
            finally:
                _current_parent.reset(token)

        return wrapper  # type: ignore[return-value]

    def _wrap_sync_tool(self, func: F, name: str) -> F:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            call_event = self._event(
                agent_id="tooling",
                event_type="tool_call",
                payload={"tool": name, "args": str(args), "kwargs": str(kwargs), "bytes": len(str(args)) + len(str(kwargs))},
                token_snapshot={},
            )
            self._send_event(call_event)

            try:
                result = func(*args, **kwargs)
                result_event = self._event(
                    agent_id="tooling",
                    event_type="tool_result",
                    payload={"tool": name, "result_preview": str(result)[:600], "bytes": len(str(result))},
                    token_snapshot={"tools": max(20, len(str(result)) // 4)},
                    parent_id=call_event.id,
                )
                self._send_event(result_event)
                return result
            except Exception as exc:
                err_event = self._event(
                    agent_id="tooling",
                    event_type="error",
                    payload={"message": str(exc), "tool": name},
                    token_snapshot={},
                    parent_id=call_event.id,
                )
                self._send_event(err_event)
                raise

        return wrapper  # type: ignore[return-value]

    def _wrap_async_tool(self, func: F, name: str) -> F:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            call_event = self._event(
                agent_id="tooling",
                event_type="tool_call",
                payload={"tool": name, "args": str(args), "kwargs": str(kwargs), "bytes": len(str(args)) + len(str(kwargs))},
                token_snapshot={},
            )
            await self._send_event_async(call_event)

            try:
                result = await func(*args, **kwargs)
                result_event = self._event(
                    agent_id="tooling",
                    event_type="tool_result",
                    payload={"tool": name, "result_preview": str(result)[:600], "bytes": len(str(result))},
                    token_snapshot={"tools": max(20, len(str(result)) // 4)},
                    parent_id=call_event.id,
                )
                await self._send_event_async(result_event)
                return result
            except Exception as exc:
                err_event = self._event(
                    agent_id="tooling",
                    event_type="error",
                    payload={"message": str(exc), "tool": name},
                    token_snapshot={},
                    parent_id=call_event.id,
                )
                await self._send_event_async(err_event)
                raise

        return wrapper  # type: ignore[return-value]


tracer = Tracer()
