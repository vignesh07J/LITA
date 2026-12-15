"""Deterministic Runtime V3 task state.

This module intentionally has no model-provider dependency. It stores local
agent execution state, evidence, validation status, and parsed requirements.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from agent.actions import AgentAction
from agent.contracts import ToolResult
from agent.requirements import RequirementSet


class TaskStatus(str, Enum):
    PLANNING = "planning"
    EXECUTING = "executing"
    PROGRESS = "progress"
    NO_PROGRESS = "no_progress"
    REPEATED_ACTION = "repeated_action"
    BLOCKED = "blocked"
    VALIDATING = "validating"
    VALIDATED = "validated"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"


@dataclass
class TaskStep:
    id: int
    action: AgentAction
    result: ToolResult
    status: TaskStatus
    duration_ms: int = 0
    synthetic: bool = False

    @property
    def succeeded(self) -> bool:
        return self.result.success


@dataclass
class TaskState:
    task: str
    status: TaskStatus = TaskStatus.PLANNING
    steps: list[TaskStep] = field(default_factory=list)
    requirements: RequirementSet = field(default_factory=RequirementSet)
    changed_paths: set[str] = field(default_factory=set)
    validation_required: bool = False
    validated: bool = False
    final_answer: str | None = None
    failure_reason: str | None = None

    def add_step(
        self,
        action: AgentAction,
        result: ToolResult,
        status: TaskStatus,
        duration_ms: int = 0,
        synthetic: bool = False,
    ) -> TaskStep:
        step = TaskStep(
            id=len(self.steps) + 1,
            action=action,
            result=result,
            status=status,
            duration_ms=duration_ms,
            synthetic=synthetic,
        )
        self.steps.append(step)
        self.status = status
        return step

    def evidence_exists(self, step_ids: tuple[int, ...]) -> bool:
        by_id = {step.id: step for step in self.steps}
        return bool(step_ids) and all(
            step_id in by_id and by_id[step_id].succeeded
            for step_id in step_ids
        )

    def mark_changed(self, paths: list[str]) -> None:
        self.changed_paths.update(paths)
        if paths:
            self.validation_required = True
            self.validated = False

    def mark_validated(self) -> None:
        self.validated = True
        self.validation_required = False
        self.status = TaskStatus.VALIDATED

    def pending_requirements(self) -> list[str]:
        return self.requirements.pending()

    def complete(self, answer: str) -> None:
        self.final_answer = answer
        self.status = TaskStatus.COMPLETED

    def fail(self, reason: str) -> None:
        self.failure_reason = reason
        self.status = TaskStatus.FAILED

    def cancel(self, reason: str | None = None) -> None:
        self.failure_reason = reason
        self.status = TaskStatus.CANCELLED
