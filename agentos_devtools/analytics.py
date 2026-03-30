from __future__ import annotations

from collections import defaultdict
from statistics import mean
from typing import Any


def context_timeline(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    points: list[dict[str, Any]] = []
    for index, event in enumerate(events):
        if event["type"] != "llm_call":
            continue
        snap = event.get("token_snapshot", {})
        total = snap.get("total", 0)
        limit = max(snap.get("limit", 1), 1)
        growth = snap.get("growth_rate", 0)
        low_value = snap.get("low_value_ratio", 0)
        pressure_score = int(min(100, (total / limit) * 70 + growth * 15 + low_value * 15))
        points.append(
            {
                "step": index,
                "event_id": event["id"],
                "timestamp": event["timestamp"],
                "breakdown": {
                    "system": snap.get("system", 0),
                    "history": snap.get("history", 0),
                    "tools": snap.get("tools", 0),
                    "rag": snap.get("rag", 0),
                    "memory": snap.get("memory", 0),
                },
                "total": total,
                "limit": limit,
                "pressure_score": pressure_score,
                "culprit": _culprit(snap),
                "messages_preview": event["payload"].get("messages_preview", []),
            }
        )
    return points


def _culprit(snapshot: dict[str, Any]) -> str:
    candidates = {
        "tool_results": snapshot.get("tools", 0),
        "turn_history": snapshot.get("history", 0),
        "system_prompt": snapshot.get("system", 0),
        "rag": snapshot.get("rag", 0),
    }
    return max(candidates, key=candidates.get) if candidates else "unknown"


def trace_tree(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    llm_nodes: list[dict[str, Any]] = []
    for event in events:
        if event["type"] != "llm_call":
            continue
        payload = event["payload"]
        llm_nodes.append(
            {
                "id": event["id"],
                "parent_id": event.get("parent_id"),
                "agent_id": event["agent_id"],
                "timestamp": event["timestamp"],
                "model": payload.get("model", "unknown"),
                "latency_ms": payload.get("latency_ms", 0),
                "input_tokens": event.get("token_snapshot", {}).get("total", 0),
                "output_tokens": payload.get("output_tokens", 0),
                "cost_usd": payload.get("cost_usd", 0.0),
                "completion_reason": payload.get("completion_reason", "stop"),
                "prompt": payload.get("prompt", ""),
                "completion": payload.get("completion", ""),
                "diff": payload.get("diff", []),
            }
        )
    return llm_nodes


def topology(events: list[dict[str, Any]]) -> dict[str, Any]:
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[tuple[str, str, str], dict[str, Any]] = {}

    for event in events:
        agent = event["agent_id"]
        nodes.setdefault(agent, {"id": agent, "type": "agent", "state": "idle", "cost": 0.0, "calls": 0})

        if event["type"] == "llm_call":
            cost = float(event["payload"].get("cost_usd", 0.0))
            nodes[agent]["cost"] += cost
            nodes[agent]["calls"] += 1
            nodes[agent]["state"] = "running"

        if event["type"] == "completion":
            nodes[agent]["state"] = "completed"

        if event["type"] == "error":
            nodes[agent]["state"] = "failed"

        if event["type"] in {"tool_call", "handoff"}:
            target = event["payload"].get("tool") or event["payload"].get("to_agent") or "unknown"
            target_type = "tool" if event["type"] == "tool_call" else "agent"
            nodes.setdefault(target, {"id": target, "type": target_type, "state": "idle", "cost": 0.0, "calls": 0})
            key = (agent, target, event["type"])
            record = edges.setdefault(
                key,
                {
                    "source": agent,
                    "target": target,
                    "kind": event["type"],
                    "count": 0,
                    "bytes": 0,
                },
            )
            record["count"] += 1
            record["bytes"] += int(event["payload"].get("bytes", 0))

    total_cost = sum(node["cost"] for node in nodes.values())
    return {
        "nodes": list(nodes.values()),
        "edges": list(edges.values()),
        "total_cost": round(total_cost, 5),
    }


def loop_hotspots(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    hits = defaultdict(int)
    result: list[dict[str, Any]] = []
    for event in events:
        if event["type"] != "loop_detected":
            continue
        key = f"{event['agent_id']}::{event['payload'].get('context_hash', 'unknown')}"
        hits[key] += 1
        result.append(
            {
                "agent": event["agent_id"],
                "context_hash": event["payload"].get("context_hash", "unknown"),
                "count": hits[key],
                "timestamp": event["timestamp"],
            }
        )
    return result


def prompt_matrix(eval_rows: list[dict[str, Any]]) -> dict[str, Any]:
    versions: set[str] = set()
    tests: set[str] = set()
    matrix: dict[str, dict[str, str]] = defaultdict(dict)

    for row in eval_rows:
        versions.add(row["version"])
        tests.add(row["test_case"])
        if row["passed"]:
            state = "pass"
        elif row["score"] >= 0.55:
            state = "degraded"
        else:
            state = "fail"
        matrix[row["test_case"]][row["version"]] = state

    sorted_versions = sorted(versions)
    sorted_tests = sorted(tests)
    summary = {
        version: {
            "pass_rate": round(
                mean(
                    1.0 if matrix[test].get(version) == "pass" else 0.0
                    for test in sorted_tests
                    if version in matrix[test]
                )
                if sorted_tests
                else 0.0,
                3,
            )
        }
        for version in sorted_versions
    }

    return {
        "versions": sorted_versions,
        "tests": sorted_tests,
        "matrix": matrix,
        "summary": summary,
    }


def run_storyline(events: list[dict[str, Any]]) -> dict[str, Any]:
    pressure = context_timeline(events)
    turning_points: list[dict[str, Any]] = []
    beats: list[str] = []

    for point in pressure:
        if point["pressure_score"] >= 80:
            turning_points.append(
                {
                    "event_id": point["event_id"],
                    "type": "pressure_spike",
                    "severity": "high",
                    "note": f"Context pressure hit {point['pressure_score']} led by {point['culprit']}",
                }
            )

    for event in events:
        if event["type"] == "error":
            turning_points.append(
                {
                    "event_id": event["id"],
                    "type": "failure",
                    "severity": "high",
                    "note": f"Error in {event['agent_id']}: {event['payload'].get('message', 'unknown')}",
                }
            )
        if event["type"] == "loop_detected":
            turning_points.append(
                {
                    "event_id": event["id"],
                    "type": "loop",
                    "severity": "high",
                    "note": f"Loop detected for context hash {event['payload'].get('context_hash', 'unknown')}",
                }
            )
        if event["type"] == "autofix_applied":
            beats.append(
                f"AutoFix applied {event['payload'].get('fix_type', 'unknown')} at {event['timestamp']}"
            )

    beats.insert(0, f"Run began with {len(events)} total events across {len({e['agent_id'] for e in events})} agents/tools.")
    if turning_points:
        beats.append(f"{len(turning_points)} major turning points were detected.")
    else:
        beats.append("Run remained stable with no major failure signatures.")

    return {
        "title": "Narrative Debug Story",
        "beats": beats,
        "turning_points": turning_points,
    }


def causal_shockwave(events: list[dict[str, Any]], event_id: str) -> dict[str, Any]:
    by_id = {event["id"]: event for event in events}
    children: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        parent = event.get("parent_id")
        if parent:
            children[parent].append(event)

    if event_id not in by_id:
        return {"source": None, "impacts": [], "total_impacted": 0}

    impacted: list[dict[str, Any]] = []
    stack = [(event_id, 0)]
    visited = set()
    while stack:
        current, depth = stack.pop()
        if current in visited:
            continue
        visited.add(current)
        for child in children.get(current, []):
            risk = min(1.0, 0.25 + depth * 0.15 + (0.25 if child["type"] in {"error", "loop_detected"} else 0.0))
            impacted.append(
                {
                    "event_id": child["id"],
                    "type": child["type"],
                    "agent_id": child["agent_id"],
                    "depth": depth + 1,
                    "propagated_risk": round(risk, 3),
                }
            )
            stack.append((child["id"], depth + 1))

    source = by_id[event_id]
    return {
        "source": {"event_id": source["id"], "type": source["type"], "agent_id": source["agent_id"]},
        "impacts": impacted,
        "total_impacted": len(impacted),
    }


def counterfactual_projection(
    events: list[dict[str, Any]],
    summarize_before_step: int | None,
    trim_tool_tokens_percent: int,
    preserve_last_tool_results: int,
) -> dict[str, Any]:
    timeline = context_timeline(events)
    if not timeline:
        return {
            "baseline": {},
            "counterfactual": {},
            "savings": {},
            "assumptions": [],
        }

    baseline_peak = max(point["total"] for point in timeline)
    baseline_pressure = max(point["pressure_score"] for point in timeline)
    baseline_tools = sum(point["breakdown"]["tools"] for point in timeline)

    effective_trim = max(0, min(90, trim_tool_tokens_percent)) / 100
    trim_multiplier = 1.0 - effective_trim

    projected_tool_total = int(baseline_tools * trim_multiplier)
    projected_peak = baseline_peak
    if summarize_before_step is not None and summarize_before_step < len(timeline):
        projected_peak = int(projected_peak * 0.78)
    projected_peak = int(projected_peak - (baseline_tools - projected_tool_total) * 0.25)
    projected_peak = max(256, projected_peak)

    projected_pressure = max(0, min(100, int(baseline_pressure - effective_trim * 22 - (6 if summarize_before_step is not None else 0))))
    expected_fail_risk = round(max(0.05, min(0.95, projected_pressure / 120)), 3)

    return {
        "baseline": {
            "peak_tokens": baseline_peak,
            "peak_pressure": baseline_pressure,
            "tool_tokens_total": baseline_tools,
        },
        "counterfactual": {
            "peak_tokens": projected_peak,
            "peak_pressure": projected_pressure,
            "tool_tokens_total": projected_tool_total,
            "expected_failure_risk": expected_fail_risk,
        },
        "savings": {
            "token_reduction": baseline_peak - projected_peak,
            "tool_token_reduction": baseline_tools - projected_tool_total,
            "pressure_reduction": baseline_pressure - projected_pressure,
        },
        "assumptions": [
            f"Tool outputs trimmed by {int(effective_trim * 100)}% while preserving last {preserve_last_tool_results} results.",
            "Compression assumes semantic summarization keeps decisions and constraints.",
        ],
    }
