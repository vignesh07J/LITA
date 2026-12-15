"""Capability routing: deterministic scope before planning and execution."""
from __future__ import annotations

from dataclasses import dataclass
import re

from agent.capabilities import (
    Capability,
    EXECUTE_TOOLS,
    MODIFY_TOOLS,
    TOOL_CAPABILITIES,
    VALIDATION_INSPECT_TOOLS,
)


@dataclass(frozen=True)
class CapabilityDecision:
    capability: Capability
    reason: str


_VALIDATION_GATED_CAPABILITIES = frozenset(
    {
        Capability.SOLVE,
        Capability.MODIFY,
        Capability.EXECUTE,
    }
)


class CapabilityRouter:
    _MUTATION_WORDS = (
        "create",
        "change",
        "modify",
        "edit",
        "fix",
        "refactor",
        "add",
        "implement",
        "build",
        "repair",
        "update",
        "rewrite",
        "replace",
        "improve",
        "remove",
        "delete",
        "adjust",
        "tweak",
        "patch",
    )
    _MUTATION_PATTERN = "|".join(re.escape(word) for word in _MUTATION_WORDS)
    _MUTATION_PHRASES = tuple(f"{word} " for word in _MUTATION_WORDS)
    _NON_ACTION_MUTATION_CONTEXT = re.compile(
        r"\b(?:propose|proposed|recommend|recommended|suggest|suggested|explain|explained|describe|described|report|reported|identify|identified)\b",
        re.IGNORECASE,
    )

    _NEGATED_MUTATION = re.compile(
        r"\b(?:do\s+not|don't|dont|without|never)\s+"
        r"(?:"
        + "|".join(re.escape(word) for word in _MUTATION_WORDS)
        + r")\b"
        r"(?:\s*(?:,|\s+(?:and|or|nor)\s+)\s*"
        r"(?:"
        + "|".join(re.escape(word) for word in _MUTATION_WORDS)
        + r")\b)*",
        re.IGNORECASE,
    )

    _APPROVAL_GATING = re.compile(
        r"\b(?:after|once|when|before|until|unless)\s+"
        r"(?:(?:i|you|we|the\s+user)\s+(?:have\s+)?approv\w*|"
        r"(?:my|your|user)\s+approval|(?:my|your|user)\s+permission|"
        r"(?:i|you|we|the\s+user)\s+approve)\b"
        r"|\b(?:ask(?:\s+for)?|request)\s+(?:my|your|user)?\s*(?:approval|permission)\b",
        re.IGNORECASE,
    )

    _FUTURE_APPROVAL_ACTION = re.compile(
        rf"\b(?:{_MUTATION_PATTERN})\b"
        r"[^.!?;\n]*?\b(?:after|once|when|before|until|unless)\s+"
        r"(?:(?:i|you|we|the\s+user)\s+(?:have\s+)?approv\w*|"
        r"(?:my|your|user)\s+approval|(?:my|your|user)\s+permission|"
        r"(?:i|you|we|the\s+user)\s+approve)\b[^.!?;\n]*"
        r"|\b(?:after|once|when|before|until|unless)\s+"
        r"(?:(?:i|you|we|the\s+user)\s+(?:have\s+)?approv\w*|"
        r"(?:my|your|user)\s+approval|(?:my|your|user)\s+permission|"
        r"(?:i|you|we|the\s+user)\s+approve)\b[^.!?;\n]*",
        re.IGNORECASE,
    )

    _EXECUTION_REQUEST = re.compile(
        r"\b(?:run\s+(?:only\s+)?"
        r"(?:(?:the|its|this|that|these|those)\s+|(?:that|this|its)\s+file(?:'s)?\s+)?"
        r"(?:(?:existing|relevant)\s+)?unit\s+tests?|"
        r"(?:re)?run\s+(?:the\s+)?(?:project\s+)?tests?|"
        r"run\s+(?:python(?:\.exe)?|py(?:\.exe)?)\s+-m\s+unittest\b|"
        r"execute\s+(?:the\s+)?(?:project\s+)?(?:tests?|test\s+suite)|"
        r"run\s+(?:the\s+)?(?:project|program)|"
        r"execute\s+(?:the\s+)?command|"
        r"run\s+this\s+command)\b"
    )

    _CORRECTION_REQUEST = re.compile(
        r"\bcorrect\s+(?:it|the\s+(?:implementation|code|function|file|bug))\b"
    )

    _NON_ACTION_QUESTION = re.compile(
        r"^\s*(?:what|why|how|which|when|should\s+i|can\s+i|could\s+i|do\s+i\s+need\s+to)\b"
    )

    _MEMORY_REQUEST = re.compile(
        r"^\s*(?:(?:please|can\s+you|could\s+you|would\s+you)\s+)?"
        r"(?:remember\b|save\b.*\bto\s+memory\b|"
        r"store\b.*\bto\s+memory\b|search\s+(?:my\s+)?memory\b|"
        r"(?:what|show)\b.*\bmemori(?:e|y)s?\b|"
        r"(?:what|show)\s+(?:do\s+)?you\s+remember\b)",
        re.IGNORECASE | re.DOTALL,
    )

    _RESEARCH_REQUEST = re.compile(
        r"^\s*(?:(?:please|can\s+you|could\s+you)\s+)?research\b|"
        r"\b(?:search\s+(?:the\s+)?web|web\s+search|search\s+online|"
        r"look\s+up\s+online|from\s+the\s+web|on\s+the\s+internet)\b",
        re.IGNORECASE,
    )

    def _has_affirmative_mutation_request(self, text: str) -> bool:
        clauses = re.split(r"[.!?;\n]+", text)
        for clause in clauses:
            stripped = clause.strip()
            if not stripped:
                continue
            proposal_match = re.search(
                r"\b(?:propose|recommend|suggest|describe|report|identify)\b",
                stripped,
                re.IGNORECASE,
            )
            if proposal_match and re.search(
                rf"\b(?:{self._MUTATION_PATTERN})\b",
                stripped[proposal_match.end():],
                re.IGNORECASE,
            ):
                continue
            if re.search(rf"\b(?:{self._MUTATION_PATTERN})\b", stripped, re.IGNORECASE):
                return True
        return False

    def classify(self, task: str) -> CapabilityDecision:
        text = task.casefold()

        if any(
            word in text
            for word in ("send email", "send this email")
        ):
            return CapabilityDecision(
                Capability.COMMUNICATE,
                "Communication request.",
            )

        if any(
            word in text
            for word in (
                "calendar event",
                "schedule meeting",
                "create event",
            )
        ):
            return CapabilityDecision(
                Capability.INTEGRATE,
                "Integration request.",
            )

        if self._MEMORY_REQUEST.search(text):
            return CapabilityDecision(
                Capability.MEMORY,
                "Explicit long-term memory request.",
            )

        actionable_text = self._FUTURE_APPROVAL_ACTION.sub(
            "",
            self._NEGATED_MUTATION.sub("", text),
        )
        has_mutation_request = self._has_affirmative_mutation_request(actionable_text) or self._CORRECTION_REQUEST.search(actionable_text)
        if has_mutation_request:
            return CapabilityDecision(
                Capability.MODIFY,
                "Task explicitly requests workspace modification.",
            )

        if self._APPROVAL_GATING.search(text) and not self._is_execution_request(text):
            return CapabilityDecision(
                Capability.INSPECT,
                "Modification is deferred until approval or explicit permission.",
            )

        if self._is_execution_request(text):
            return CapabilityDecision(
                Capability.EXECUTE,
                "Task explicitly requests controlled command execution.",
            )

        if self._RESEARCH_REQUEST.search(text):
            return CapabilityDecision(
                Capability.RESEARCH,
                "Explicit web research request.",
            )

        if any(
            word in text
            for word in (
                "find ",
                "where ",
                "inspect ",
                "list ",
                "show ",
                "read ",
                "search code",
                "project structure",
            )
        ):
            return CapabilityDecision(
                Capability.INSPECT,
                "Workspace inspection request.",
            )

        if any(
            word in text
            for word in (
                "solve ",
                "algorithm",
                "debug",
                "diagnose",
                "investigate",
            )
        ):
            return CapabilityDecision(
                Capability.SOLVE,
                "Problem-solving request.",
            )

        if any(
            word in text
            for word in (
                "latest",
                "current",
                "today",
                "now",
                "price",
                "news",
            )
        ):
            return CapabilityDecision(
                Capability.RESEARCH,
                "Time-sensitive request.",
            )

        return CapabilityDecision(
            Capability.ANSWER,
            "Informational request.",
        )

    def _is_execution_request(self, text: str) -> bool:
        return not self._NON_ACTION_QUESTION.search(text) and bool(
            self._EXECUTION_REQUEST.search(text)
        )

    def allowed_tools(
        self,
        capability: Capability,
        validation_required: bool = False,
    ) -> set[str]:
        """Return the planner-visible tools for the current capability.

        During a validation-required phase, repository-status tools are
        removed because they cannot satisfy validation.  Controlled
        execution is added only for capabilities that are permitted to
        transition into the validation phase.

        Normal capability scoping remains unchanged when validation is
        not required.
        """
        allowed = {
            tool
            for tool, capabilities in TOOL_CAPABILITIES.items()
            if capability in capabilities
        }

        if (
            validation_required
            and capability in _VALIDATION_GATED_CAPABILITIES
        ):
            allowed.difference_update(
                {
                    tool
                    for tool in allowed
                    if tool not in VALIDATION_INSPECT_TOOLS
                    and tool not in MODIFY_TOOLS
                    and tool not in EXECUTE_TOOLS
                }
            )

            allowed.update(VALIDATION_INSPECT_TOOLS)

            if capability is Capability.MODIFY:
                allowed.update(MODIFY_TOOLS)

            allowed.update(EXECUTE_TOOLS)

        return allowed

    def authorize(
        self,
        capability: Capability,
        tool: str,
        validation_required: bool = False,
    ) -> tuple[bool, Capability, str]:
        """Authorize a proposed tool and perform safe capability transition.

        The planner catalog and runtime authorization deliberately use the
        same allowed_tools() calculation so they cannot silently diverge.
        """
        allowed = self.allowed_tools(
            capability,
            validation_required,
        )

        if tool not in allowed:
            phase = (
                " during the validation-required phase"
                if validation_required
                else ""
            )
            return (
                False,
                capability,
                f"Tool '{tool}' is not allowed for capability "
                f"'{capability.value}'{phase}.",
            )

        if (
            validation_required
            and tool in EXECUTE_TOOLS
            and capability in _VALIDATION_GATED_CAPABILITIES
            and capability is not Capability.EXECUTE
        ):
            return (
                True,
                Capability.EXECUTE,
                "Validation phase: transitioning to EXECUTE "
                "to run the required command.",
            )

        return (
            True,
            capability,
            "Tool allowed by current capability.",
        )
