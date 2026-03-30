from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

EventType = Literal[
    "llm_call",
    "tool_call",
    "tool_result",
    "handoff",
    "context_mutation",
    "prompt_render",
    "completion",
    "error",
    "loop_detected",
    "autofix_applied",
]


class TraceEvent(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    session_id: str
    agent_id: str
    type: EventType
    payload: dict[str, Any] = Field(default_factory=dict)
    token_snapshot: dict[str, Any] = Field(default_factory=dict)
    parent_id: str | None = None


class FixLedgerEntry(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    session_id: str
    fix_type: str
    trigger: str
    change_summary: dict[str, Any] = Field(default_factory=dict)
    confidence: float
    outcome: Literal["applied", "queued", "rejected"]
    reversible: bool = True
    undo_token: str = Field(default_factory=lambda: str(uuid4()))


class PromptVersion(BaseModel):
    slug: str
    version: str
    content: str
    author: str = "unknown"
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class PromptEvalResult(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    slug: str
    version: str
    test_case: str
    judge_model: str = "gpt-4o-mini"
    score: float
    passed: bool
    reasoning: str
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class CompareRunRequest(BaseModel):
    task_input: str
    model_a: str
    model_b: str
    prompt_a: str
    prompt_b: str


class CounterfactualRequest(BaseModel):
    summarize_before_step: int | None = None
    trim_tool_tokens_percent: int = 0
    preserve_last_tool_results: int = 3


class CausalShockwaveRequest(BaseModel):
    event_id: str


class PolicyApplyRequest(BaseModel):
    summarize_before_step: int | None = None
    trim_tool_tokens_percent: int = 0
    preserve_last_tool_results: int = 3
    reason: str = "Applied from Wow Lab"
