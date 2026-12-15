"""Bounded recovery decisions for failures, no-ops, and repeated actions."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class RecoveryStrategy(str, Enum):
    """Concrete strategies the runtime can use after a failed action."""

    RETRY_DIFFERENT_ACTION = "retry_different_action"
    INSPECT_TARGET = "inspect_target"
    EDIT_TARGET = "edit_target"
    VALIDATE = "validate"
    STOP = "stop"


@dataclass(frozen=True)
class RecoveryDecision:
    attempts_used: int
    exhausted: bool
    reason: str
    strategy: RecoveryStrategy


class RecoveryManager:
    """Keeps recovery bounded and converts failure reasons into strategies."""

    def __init__(self, maximum_attempts: int = 6) -> None:
        if maximum_attempts < 1:
            raise ValueError("maximum_attempts must be at least one.")

        self.maximum_attempts = maximum_attempts
        self.attempts_used = 0

    def register(self, reason: str) -> RecoveryDecision:
        """Register a recovery event and choose a bounded strategy."""

        self.attempts_used += 1
        exhausted = self.attempts_used >= self.maximum_attempts

        if exhausted:
            strategy = RecoveryStrategy.STOP
        else:
            strategy = self._choose_strategy(reason)

        return RecoveryDecision(
            attempts_used=self.attempts_used,
            exhausted=exhausted,
            reason=reason,
            strategy=strategy,
        )

    @staticmethod
    def _choose_strategy(reason: str) -> RecoveryStrategy:
        """Map common runtime failures to the next useful strategy."""

        normalized = reason.lower()

        if "repeated action" in normalized:
            return RecoveryStrategy.RETRY_DIFFERENT_ACTION

        if "already exists" in normalized:
            return RecoveryStrategy.EDIT_TARGET

        if "validation" in normalized:
            return RecoveryStrategy.VALIDATE

        if "failed" in normalized or "error" in normalized:
            return RecoveryStrategy.RETRY_DIFFERENT_ACTION

        return RecoveryStrategy.INSPECT_TARGET

    def reset(self) -> None:
        """Reset the recovery budget for a new task."""

        self.attempts_used = 0