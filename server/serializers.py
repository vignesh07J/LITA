"""Convert backend dataclasses into JSON-serializable API dictionaries."""

from __future__ import annotations

from typing import Any

from agent.requirements import RequirementSet
from agent.task_state_v3 import TaskState, TaskStep


def serialize_step(step: TaskStep, index: int) -> dict[str, Any]:
    action = step.action
    result = step.result

    return {
        "id": step.id,
        "index": index,
        "action": {
            "kind": (
                action.kind.value
                if getattr(action, "kind", None) is not None
                else "tool"
            ),
            "tool": getattr(action, "tool", None),
            "reason": getattr(action, "reason", None),
            "answer": getattr(action, "answer", None),
            "arguments": getattr(action, "arguments", {}) or {},
        },
        "tool": getattr(action, "tool", None),
        "kind": (
            action.kind.value
            if getattr(action, "kind", None) is not None
            else "tool"
        ),
        "reason": getattr(action, "reason", None),
        "status": step.status.value,
        "success": result.success,
        "result": {
            "success": result.success,
            "summary": result.summary,
            "error_code": getattr(result, "error_code", None),
            "data": getattr(result, "data", {}) or {},
            "changed_paths": list(
                getattr(result, "changed_paths", None) or []
            ),
        },
        "summary": result.summary,
        "error_code": getattr(result, "error_code", None),
        "duration_ms": step.duration_ms,
        "synthetic": step.synthetic,
    }


def serialize_requirements(
    requirements: RequirementSet,
) -> list[dict[str, Any]]:
    return [
        {
            "description": item.description,
            "satisfied": item.satisfied,
        }
        for item in requirements.requirements
    ]


def serialize_state(state: TaskState) -> dict[str, Any]:
    return {
        "task": state.task,
        "status": state.status.value,
        "steps": [
            serialize_step(step, i)
            for i, step in enumerate(state.steps)
        ],
        "requirements": serialize_requirements(state.requirements),
        "changed_paths": sorted(state.changed_paths),
        "validation_required": state.validation_required,
        "validated": state.validated,
        "final_answer": state.final_answer,
        "failure_reason": state.failure_reason,
    }
