from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any

from .models import TraceEvent


class EventBus:
    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)

    def subscribe(self, session_id: str) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)
        self._subscribers[session_id].add(queue)
        self._subscribers["*"] .add(queue)
        return queue

    def unsubscribe(self, session_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers[session_id].discard(queue)
        self._subscribers["*"].discard(queue)

    async def publish(self, event: TraceEvent) -> None:
        event_dict = event.model_dump()
        targets = self._subscribers.get(event.session_id, set()) | self._subscribers.get("*", set())
        for queue in targets:
            if queue.full():
                _ = queue.get_nowait()
            queue.put_nowait(event_dict)
