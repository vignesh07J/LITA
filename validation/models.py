"""Typed validation planning and result contracts for Runtime V3."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from agent.contracts import ToolResult


class ValidationKind(str, Enum):
    PYTHON_COMPILE = "python_compile"
    JSON_PARSE = "json_parse"
    TEXT_UTF8 = "text_utf8"
    MARKDOWN = "markdown"
    PROJECT_TEST = "project_test"
    PROJECT_BUILD = "project_build"


@dataclass(frozen=True)
class ValidationCheck:
    kind: ValidationKind
    label: str
    path: str | None = None
    command: tuple[str, ...] | None = None
    required: bool = True
    target: str | None = None


@dataclass(frozen=True)
class ValidationPlan:
    checks: tuple[ValidationCheck, ...] = ()


@dataclass
class ValidationResult:
    check: ValidationCheck
    result: ToolResult


@dataclass
class ValidationReport:
    results: list[ValidationResult] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(
            item.result.success
            for item in self.results
            if item.check.required
        )