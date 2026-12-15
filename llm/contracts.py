"""Provider contract. Runtime code must depend on this, never on Ollama."""

from __future__ import annotations

from typing import Any, Protocol

from agent.actions import AgentAction
from agent.context import PlannerContext


class LLMProvider(Protocol):
    def decide_next_action(self, context: PlannerContext) -> AgentAction:
        """Return one validated action proposal for the supplied bounded context."""
        ...

    def generate_conversation(
        self,
        task: str,
        conversation_history: list[dict[str, Any]] | None = None,
    ) -> str:
        """Return a direct conversational response for an informational request."""
        ...

