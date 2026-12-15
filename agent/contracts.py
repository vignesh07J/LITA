"""Typed contracts shared by Lita's deterministic agent runtime."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class RiskLevel(str, Enum):
    READ_ONLY = "read_only"
    WRITE = "write"
    EXECUTE = "execute"
    DESTRUCTIVE = "destructive"
    EXTERNAL = "external"


class ApprovalScope(str, Enum):
    NONE = "none"
    CHANGE = "change"
    COMMAND = "command"
    EXTERNAL = "external"


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    risk: RiskLevel
    approval: ApprovalScope
    mutates_workspace: bool = False
    argument_names: tuple[str, ...] = ()


@dataclass
class ToolResult:
    success: bool
    summary: str
    data: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    changed_paths: list[str] = field(default_factory=list)
    validation_performed: bool = False

    def to_history(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "summary": self.summary,
            "error_code": self.error_code,
            "changed_paths": self.changed_paths,
            "validation_performed": self.validation_performed,
        }
