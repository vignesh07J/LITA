"""Deterministic progress classification, independent of LLM claims."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from agent.contracts import ToolResult


class ProgressKind(str, Enum):
    PROGRESS = "progress"
    NO_PROGRESS = "no_progress"
    BLOCKED = "blocked"
    FAILED = "failed"


@dataclass(frozen=True)
class ProgressAssessment:
    kind: ProgressKind
    reason: str


class ProgressTracker:
    def assess(self, result: ToolResult) -> ProgressAssessment:
        if not result.success:
            if result.error_code in {"user_rejected", "policy_denied", "approval_required"}:
                return ProgressAssessment(ProgressKind.BLOCKED, result.summary)
            return ProgressAssessment(ProgressKind.FAILED, result.summary)
        if result.data.get("no_op"):
            return ProgressAssessment(ProgressKind.NO_PROGRESS, "The operation succeeded but made no change.")
        return ProgressAssessment(ProgressKind.PROGRESS, result.summary)
