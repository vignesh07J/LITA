"""Typed planner actions accepted by the V3 runtime."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ActionKind(str, Enum):
    TOOL = "tool"
    RESPOND = "respond"
    COMPLETE = "complete"


@dataclass(frozen=True)
class AgentAction:
    """A validated, model-proposed action; policy is enforced elsewhere."""

    kind: ActionKind
    reason: str = ""
    tool: str | None = None
    arguments: dict[str, Any] = field(default_factory=dict)
    answer: str | None = None
    evidence_step_ids: tuple[int, ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AgentAction":
        if not isinstance(data, dict):
            raise ValueError("Planner action must be a JSON object.")
        try:
            kind = ActionKind(data.get("kind"))
        except ValueError as error:
            raise ValueError("Action kind must be 'tool', 'respond', or 'complete'.") from error
        reason = data.get("reason", "")
        if not isinstance(reason, str):
            raise ValueError("Action reason must be a string.")
        evidence = data.get("evidence_step_ids", [])
        if not isinstance(evidence, list) or not all(isinstance(item, int) and item > 0 for item in evidence):
            raise ValueError("evidence_step_ids must be a list of positive integers.")
        if len(set(evidence)) != len(evidence):
            raise ValueError("evidence_step_ids cannot contain duplicates.")
        if kind is ActionKind.TOOL:
            tool = data.get("tool")
            arguments = data.get("arguments", {})
            if not isinstance(tool, str) or not tool.strip():
                raise ValueError("Tool actions require a non-empty tool name.")
            if not isinstance(arguments, dict):
                raise ValueError("Tool action arguments must be an object.")
            return cls(kind=kind, reason=reason.strip(), tool=tool.strip(), arguments=arguments)
        answer = data.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError(f"{kind.value} actions require a non-empty answer.")
        return cls(kind=kind, reason=reason.strip(), answer=answer.strip(), evidence_step_ids=tuple(evidence))

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"kind": self.kind.value, "reason": self.reason}
        if self.kind is ActionKind.TOOL:
            payload.update({"tool": self.tool, "arguments": self.arguments})
        else:
            payload.update({"answer": self.answer, "evidence_step_ids": list(self.evidence_step_ids)})
        return payload
