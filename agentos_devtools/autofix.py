from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .models import FixLedgerEntry, TraceEvent


@dataclass
class AutoFixDecision:
    apply: bool
    confidence: float
    reversible: bool
    reason: str


class AutoFixEngine:
    def __init__(self) -> None:
        self.stats: dict[str, dict[str, int]] = {}

    def evaluate(self, event: TraceEvent) -> list[FixLedgerEntry]:
        fixes: list[FixLedgerEntry] = []

        if event.type == "llm_call":
            pressure = event.payload.get("pressure_score", 0)
            if pressure >= 80:
                decision = self._decision("context_eviction", confidence=0.93, reversible=True)
                if decision.apply:
                    fixes.append(
                        FixLedgerEntry(
                            session_id=event.session_id,
                            fix_type="context_eviction",
                            trigger=f"pressure_score={pressure}",
                            change_summary={
                                "action": "summarize_old_turns",
                                "preserve": ["last_3_tool_results", "constraints", "decisions"],
                                "source_event_id": event.id,
                            },
                            confidence=decision.confidence,
                            outcome="applied",
                            reversible=decision.reversible,
                        )
                    )

        if event.type == "error":
            err = str(event.payload.get("message", "")).lower()
            if "json" in err or "schema" in err:
                decision = self._decision("tool_retry_patch", confidence=0.89, reversible=True)
                if decision.apply:
                    fixes.append(
                        FixLedgerEntry(
                            session_id=event.session_id,
                            fix_type="tool_retry_patch",
                            trigger="tool_schema_error",
                            change_summary={
                                "action": "retry_with_schema_patch",
                                "source_event_id": event.id,
                                "max_retry": 1,
                            },
                            confidence=decision.confidence,
                            outcome="applied",
                            reversible=decision.reversible,
                        )
                    )

        if event.type == "loop_detected":
            decision = self._decision("loop_break_injection", confidence=0.95, reversible=True)
            if decision.apply:
                fixes.append(
                    FixLedgerEntry(
                        session_id=event.session_id,
                        fix_type="loop_break_injection",
                        trigger="repeated_agent_context_hash",
                        change_summary={
                            "action": "inject_loop_break_notice",
                            "source_event_id": event.id,
                            "directive": "commit_or_escalate",
                        },
                        confidence=decision.confidence,
                        outcome="applied",
                        reversible=decision.reversible,
                    )
                )

        return fixes

    def _decision(self, category: str, confidence: float, reversible: bool) -> AutoFixDecision:
        category_stats = self.stats.setdefault(category, {"ok": 0, "fail": 0})
        historical = category_stats["ok"] + category_stats["fail"]
        if historical >= 10:
            success_rate = category_stats["ok"] / max(historical, 1)
            if success_rate > 0.9:
                confidence = min(0.99, confidence + 0.03)
            elif success_rate < 0.65:
                confidence = max(0.5, confidence - 0.1)
        threshold = 0.8 if reversible else 0.95
        return AutoFixDecision(apply=confidence >= threshold, confidence=confidence, reversible=reversible, reason=category)

    def record_outcome(self, category: str, success: bool) -> None:
        category_stats = self.stats.setdefault(category, {"ok": 0, "fail": 0})
        if success:
            category_stats["ok"] += 1
        else:
            category_stats["fail"] += 1


def emit_fix_event(fix: FixLedgerEntry, agent_id: str = "autofix") -> TraceEvent:
    return TraceEvent(
        session_id=fix.session_id,
        agent_id=agent_id,
        type="autofix_applied",
        payload={
            "fix_type": fix.fix_type,
            "trigger": fix.trigger,
            "confidence": fix.confidence,
            "outcome": fix.outcome,
            "change_summary": fix.change_summary,
            "undo_token": fix.undo_token,
        },
        token_snapshot={},
    )
