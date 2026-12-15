from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class ReqKind(str, Enum):
    MUST_CHANGE = "must_change"
    OUTCOME_HOLDS = "outcome_holds"
    TESTS_PASS = "tests_pass"
    INSPECT_FILE = "inspect_file"
    INSPECT_DISCOVERY = "inspect_discovery"
    INSPECTION_REPORT = "inspection_report"


@dataclass
class TaskRequirement:
    description: str
    satisfied: bool = False
    kind: ReqKind | None = None
    target: str | None = None
    expected_symbol: str | None = None
    expected_expression: str | None = None
    expected_test: bool = False


@dataclass
class RequirementSet:
    requirements: list[TaskRequirement] = field(
        default_factory=list
    )

    def add(
        self,
        description: str,
        kind: ReqKind | None = None,
        target: str | None = None,
        expected_symbol: str | None = None,
        expected_expression: str | None = None,
        expected_test: bool = False,
    ) -> None:
        self.requirements.append(
            TaskRequirement(
                description=description,
                kind=kind,
                target=target,
                expected_symbol=expected_symbol,
                expected_expression=expected_expression,
                expected_test=expected_test,
            )
        )

    def satisfy(self, description: str) -> None:
        for requirement in self.requirements:
            if requirement.description == description:
                requirement.satisfied = True

    def all_satisfied(self) -> bool:
        return bool(self.requirements) and all(
            requirement.satisfied
            for requirement in self.requirements
        )

    def pending(self) -> list[str]:
        return [
            requirement.description
            for requirement in self.requirements
            if not requirement.satisfied
        ]