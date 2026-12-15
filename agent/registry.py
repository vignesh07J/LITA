"""V3 tool registry: the runtime's single source of tool metadata and execution."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

from agent.capabilities import TOOL_CAPABILITIES
from agent.contracts import (
    ApprovalScope,
    RiskLevel,
    ToolDefinition,
    ToolResult,
)

ToolCallable = Callable[..., str]


@dataclass(frozen=True)
class ArgumentSpec:
    name: str
    value_type: type | tuple[type, ...] = str
    required: bool = True
    description: str = ""


@dataclass(frozen=True)
class RegisteredTool:
    definition: ToolDefinition
    handler: ToolCallable
    arguments: tuple[ArgumentSpec, ...] = ()
    supported_file_types: frozenset[str] = frozenset()
    validation_implications: frozenset[str] = frozenset()
    capabilities: frozenset[str] = frozenset()

    @property
    def is_read_only(self) -> bool:
        return not self.definition.mutates_workspace

    @property
    def approval_required(self) -> bool:
        return self.definition.approval is not ApprovalScope.NONE


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}

    def register(
        self,
        definition: ToolDefinition,
        handler: ToolCallable,
        *,
        arguments: tuple[ArgumentSpec, ...] = (),
        supported_file_types: frozenset[str] = frozenset(),
        validation_implications: frozenset[str] = frozenset(),
        capabilities: frozenset[str] | None = None,
    ) -> None:
        if definition.name in self._tools:
            raise ValueError(
                f"Tool already registered: {definition.name}"
            )

        if (
            definition.argument_names
            and tuple(item.name for item in arguments)
            != definition.argument_names
        ):
            raise ValueError(
                f"{definition.name} argument metadata must match "
                "ToolDefinition.argument_names."
            )

        self._tools[definition.name] = RegisteredTool(
            definition,
            handler,
            arguments,
            frozenset(
                item.lower()
                for item in supported_file_types
            ),
            validation_implications,
            frozenset(item.value for item in (capabilities if capabilities is not None else TOOL_CAPABILITIES.get(definition.name, frozenset()))),
        )

    def get(
        self,
        name: str,
    ) -> RegisteredTool | None:
        return self._tools.get(name)

    def definitions(self) -> list[ToolDefinition]:
        return [
            item.definition
            for item in self._tools.values()
        ]

    def planner_catalog(
        self,
        allowed_tools: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        return [
            {
                "name": item.definition.name,
                "description": item.definition.description,
                "arguments": [
                    {
                        "name": arg.name,
                        "type": self._type_name(
                            arg.value_type
                        ),
                        "required": arg.required,
                        "description": arg.description,
                    }
                    for arg in item.arguments
                ],
                "risk_level": item.definition.risk.value,
                "approval_scope": item.definition.approval.value,
                "mutates_workspace": (
                    item.definition.mutates_workspace
                ),
                "supported_file_types": sorted(
                    item.supported_file_types
                ),
                "validation_implications": sorted(
                    item.validation_implications
                ),
                "capabilities": sorted(item.capabilities),
            }
            for item in self._tools.values()
            if allowed_tools is None or item.definition.name in allowed_tools
        ]

    def execute(
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> ToolResult:
        tool = self.get(name)

        if tool is None:
            return ToolResult(
                False,
                f"Unknown registered tool: {name}",
                error_code="unknown_tool",
            )

        error = (
            self._validate_arguments(
                tool,
                arguments,
            )
            or self._validate_file_type(
                tool,
                arguments,
            )
        )

        if error:
            return ToolResult(
                False,
                error,
                error_code="invalid_arguments",
            )

        try:
            text = str(
                tool.handler(
                    **arguments
                )
            )
        except Exception as error:
            return ToolResult(
                False,
                f"Tool raised an exception: {error}",
                error_code="tool_exception",
            )

        return self._normalize(
            tool,
            arguments,
            text,
        )

    @staticmethod
    def _type_name(
        value_type: type | tuple[type, ...],
    ) -> str:
        types = (
            value_type
            if isinstance(value_type, tuple)
            else (value_type,)
        )

        return "|".join(
            item.__name__
            for item in types
        )

    @staticmethod
    def _validate_arguments(
        tool: RegisteredTool,
        arguments: dict[str, Any],
    ) -> str | None:
        if not isinstance(arguments, dict):
            return "Tool arguments must be an object."

        known = {
            item.name
            for item in tool.arguments
        }

        for item in tool.arguments:
            if (
                item.required
                and item.name not in arguments
            ):
                return (
                    f"Missing required argument: "
                    f"{item.name}."
                )

            if (
                item.name in arguments
                and not isinstance(
                    arguments[item.name],
                    item.value_type,
                )
            ):
                return (
                    f"Argument '{item.name}' "
                    "has an invalid type."
                )

        unexpected = set(arguments) - known

        if unexpected:
            return (
                "Unexpected argument(s): "
                + ", ".join(
                    sorted(unexpected)
                )
                + "."
            )

        return None

    @staticmethod
    def _validate_file_type(
        tool: RegisteredTool,
        arguments: dict[str, Any],
    ) -> str | None:
        path = arguments.get("path")

        if (
            not tool.supported_file_types
            or not isinstance(path, str)
        ):
            return None

        suffix = Path(path).suffix.lower()

        if (
            suffix
            and suffix not in tool.supported_file_types
        ):
            return (
                f"{tool.definition.name} does not "
                f"support '{suffix}' files."
            )

        return None

    @staticmethod
    def _normalize(
        tool: RegisteredTool,
        arguments: dict[str, Any],
        text: str,
    ) -> ToolResult:
        lowered = text.lower()

        # NOTE: The "file already exists" create_file no-op normalization was
        # removed. The runtime (runtime_v3.py) performs an upfront file-conflict
        # check before executing create_file, so this branch can never be reached.
        # If it ever were reached, silently converting a conflict into a no-op
        # would be incorrect because the approval gate would have already fired.

        # Terminal policy/security rejections must not
        # enter the normal recovery loop.
        if (
            tool.definition.name == "run_terminal"
            and lowered.startswith("command rejected")
        ):
            return ToolResult(
                False,
                text,
                error_code="policy_denied",
            )

        if "no changes were necessary" in lowered:
            return ToolResult(
                True,
                text,
                data={
                    "no_op": True,
                },
            )

        if "user rejected" in lowered:
            return ToolResult(
                False,
                text,
                error_code="user_rejected",
            )

        if tool.definition.name == "run_terminal":
            exit_code_match = re.search(
                r"^exit code:\s*(-?\d+)",
                text,
                re.IGNORECASE | re.MULTILINE,
            )
            if exit_code_match:
                exit_code = int(exit_code_match.group(1))
                if exit_code != 0:
                    return ToolResult(
                        False,
                        text,
                        error_code=f"exit_code_{exit_code}",
                        data={"exit_code": exit_code},
                    )
                else:
                    return ToolResult(
                        True,
                        text,
                        data={"exit_code": 0},
                    )

        if tool.definition.name == "read_file":
            read_errors = (
                "file does not exist",
                "path does not exist",
                "not a file",
                "not a utf-8 text file",
                "windows denied access",
                "access denied",
                "denied access",
            )
            if any(marker in lowered for marker in read_errors):
                return ToolResult(
                    False,
                    text,
                    error_code="tool_reported_failure",
                )
            return ToolResult(
                True,
                text,
                data={
                    "validation_implications": sorted(
                        tool.validation_implications
                    ),
                },
            )

        if tool.definition.name == "list_files":
            list_errors = (
                "path does not exist",
                "not a directory",
                "windows denied access",
                "access denied",
                "denied access",
            )
            if any(marker in lowered for marker in list_errors):
                return ToolResult(
                    False,
                    text,
                    error_code="tool_reported_failure",
                )
            return ToolResult(
                True,
                text,
                data={
                    "validation_implications": sorted(
                        tool.validation_implications
                    ),
                },
            )

        markers = (
            "error:",
            "access denied",
            "does not exist",
            "not a file",
            "not a directory",
            "failed to",
            "invalid",
            "rejected",
            "timed out",
            "denied permission",
            "command was not found",
            "verification failed",
            "exit code: 1",
            "exit code: 2",
        )

        if any(
            marker in lowered
            for marker in markers
        ):
            return ToolResult(
                False,
                text,
                error_code="tool_reported_failure",
            )

        paths = (
            [arguments["path"]]
            if (
                tool.definition.mutates_workspace
                and "path" in arguments
            )
            else []
        )

        return ToolResult(
            True,
            text,
            data={
                "validation_implications": sorted(
                    tool.validation_implications
                ),
            },
            changed_paths=paths,
        )


def _arg(
    name: str,
    value_type: type | tuple[type, ...] = str,
    required: bool = True,
    description: str = "",
) -> ArgumentSpec:
    return ArgumentSpec(
        name,
        value_type,
        required,
        description,
    )


def build_default_registry() -> ToolRegistry:
    """Register V3 tools once; underlying tools retain workspace and approval policy."""

    from tools.calculator import calculate
    from tools.code_retrieval import retrieve_relevant_code
    from tools.files import (
        create_file,
        delete_file,
        edit_file,
        list_files,
        read_file,
    )
    from tools.git_tools import (
        git_branch,
        git_diff,
        git_log,
        git_status,
    )
    from tools.memory import save_memory, search_memory
    from tools.python import inspect_python
    from tools.safe_terminal import run_safe_terminal
    from tools.system import get_system_info
    from tools.web import web_search

    registry = ToolRegistry()

    read = RiskLevel.READ_ONLY
    none = ApprovalScope.NONE

    registry.register(
        ToolDefinition(
            "list_files",
            "List one workspace directory.",
            read,
            none,
            argument_names=("path",),
        ),
        list_files,
        arguments=(
            _arg(
                "path",
                description="Workspace-relative directory.",
            ),
        ),
    )

    registry.register(
        ToolDefinition(
            "read_file",
            "Read one UTF-8 workspace file.",
            read,
            none,
            argument_names=("path",),
        ),
        read_file,
        arguments=(
            _arg(
                "path",
                description="Workspace-relative file.",
            ),
        ),
    )

    registry.register(
        ToolDefinition(
            "inspect_python",
            "Inspect Python whitespace and line layout.",
            read,
            none,
            argument_names=("path",),
        ),
        inspect_python,
        arguments=(
            _arg("path"),
        ),
        supported_file_types=frozenset(
            {".py"}
        ),
    )

    registry.register(
        ToolDefinition(
            "get_system_info",
            "Read local system capabilities.",
            read,
            none,
        ),
        get_system_info,
    )

    registry.register(
        ToolDefinition(
            "calculate",
            "Evaluate safe arithmetic.",
            read,
            none,
            argument_names=("expression",),
        ),
        calculate,
        arguments=(
            _arg("expression"),
        ),
    )

    registry.register(
        ToolDefinition(
            "retrieve_relevant_code",
            "Retrieve bounded, relevant workspace code using local lexical indexing.",
            read,
            none,
            argument_names=("query", "max_files", "max_snippets"),
        ),
        retrieve_relevant_code,
        arguments=(
            _arg("query", description="Code, symbol, path, or task query."),
            _arg("max_files", int, required=False, description="Maximum matching files, clamped to 1 through 10."),
            _arg("max_snippets", int, required=False, description="Maximum excerpts per file, clamped to 1 through 5."),
        ),
    )

    registry.register(
        ToolDefinition(
            "web_search",
            "Search the web through the approved, SSRF-filtered research gateway.",
            RiskLevel.EXTERNAL,
            ApprovalScope.EXTERNAL,
            argument_names=("query", "max_results"),
        ),
        web_search,
        arguments=(
            _arg("query", description="Focused web search query."),
            _arg(
                "max_results",
                int,
                required=False,
                description="Maximum results, clamped to 1 through 5.",
            ),
        ),
    )

    registry.register(
        ToolDefinition(
            "search_memory",
            "Search explicitly requested long-term memory for relevant context.",
            read,
            none,
            argument_names=("query",),
        ),
        search_memory,
        arguments=(
            _arg("query", description="A focused query for stored memories."),
        ),
    )

    registry.register(
        ToolDefinition(
            "save_memory",
            "Save an explicitly requested memory after user approval.",
            RiskLevel.WRITE,
            ApprovalScope.CHANGE,
            argument_names=("content", "category"),
        ),
        save_memory,
        arguments=(
            _arg("content", description="The information the user explicitly asked to remember."),
            _arg(
                "category",
                required=False,
                description="One of: general, preference, project.",
            ),
        ),
    )

    registry.register(
        ToolDefinition(
            "git_status",
            "Read the workspace Git branch and concise working-tree status.",
            read,
            none,
        ),
        git_status,
    )

    registry.register(
        ToolDefinition(
            "git_diff",
            "Read the unstaged Git diff in the workspace.",
            read,
            none,
        ),
        git_diff,
    )

    registry.register(
        ToolDefinition(
            "git_log",
            "Read recent Git commits in the workspace.",
            read,
            none,
            argument_names=("limit",),
        ),
        git_log,
        arguments=(
            _arg(
                "limit",
                int,
                required=False,
                description="Maximum commit count, clamped to 1 through 50.",
            ),
        ),
    )

    registry.register(
        ToolDefinition(
            "git_branch",
            "Read the current workspace Git branch.",
            read,
            none,
        ),
        git_branch,
    )

    registry.register(
        ToolDefinition(
            "create_file",
            "Create a workspace file after approval.",
            RiskLevel.WRITE,
            ApprovalScope.CHANGE,
            True,
            ("path", "content"),
        ),
        create_file,
        arguments=(
            _arg("path"),
            _arg(
                "content",
                required=False,
            ),
        ),
        validation_implications=frozenset(
            {"changed_file"}
        ),
    )

    registry.register(
        ToolDefinition(
            "edit_file",
            "Replace a workspace file after diff approval.",
            RiskLevel.WRITE,
            ApprovalScope.CHANGE,
            True,
            ("path", "new_content"),
        ),
        edit_file,
        arguments=(
            _arg("path"),
            _arg("new_content"),
        ),
        validation_implications=frozenset(
            {"changed_file"}
        ),
    )

    registry.register(
        ToolDefinition(
            "delete_file",
            "Delete a workspace file after approval.",
            RiskLevel.DESTRUCTIVE,
            ApprovalScope.CHANGE,
            True,
            ("path",),
        ),
        delete_file,
        arguments=(
            _arg("path"),
        ),
        validation_implications=frozenset(
            {"workspace_changed"}
        ),
    )

    registry.register(
        ToolDefinition(
            "run_terminal",
            "Run one approved policy-safe non-shell command.",
            RiskLevel.EXECUTE,
            ApprovalScope.COMMAND,
            argument_names=("command",),
        ),
        run_safe_terminal,
        arguments=(
            _arg("command"),
        ),
    )

    return registry





