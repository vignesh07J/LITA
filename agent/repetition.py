"""Action fingerprinting and bounded repeat detection."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from typing import Any

from agent.actions import AgentAction, ActionKind


@dataclass(frozen=True)
class RepetitionDecision:
    fingerprint: str
    count: int
    blocked: bool


class RepetitionGuard:
    def __init__(self, maximum_identical_actions: int = 2) -> None:
        if maximum_identical_actions < 1:
            raise ValueError("maximum_identical_actions must be at least one.")
        self.maximum_identical_actions = maximum_identical_actions
        self._counts: Counter[str] = Counter()

    def check(self, action: AgentAction) -> RepetitionDecision:
        if action.kind is not ActionKind.TOOL:
            return RepetitionDecision("final-action", 1, False)
        fingerprint = json.dumps({"tool": action.tool, "arguments": action.arguments}, sort_keys=True, default=str)
        self._counts[fingerprint] += 1
        count = self._counts[fingerprint]
        return RepetitionDecision(fingerprint, count, count > self.maximum_identical_actions)
