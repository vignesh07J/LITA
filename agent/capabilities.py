"""Deterministic capability categories and safe transition rules."""
from __future__ import annotations

from enum import Enum


class Capability(str, Enum):
    ANSWER = "answer"
    INSPECT = "inspect"
    SOLVE = "solve"
    EXECUTE = "execute"
    MODIFY = "modify"
    RESEARCH = "research"
    MEMORY = "memory"
    COMMUNICATE = "communicate"
    INTEGRATE = "integrate"


INSPECT_TOOLS = frozenset(
    {
        "list_files",
        "read_file",
        "inspect_python",
        "get_system_info",
        "git_status",
        "git_diff",
        "git_log",
        "git_branch",
        "retrieve_relevant_code",
    }
)

MODIFY_TOOLS = frozenset(
    {
        "create_file",
        "edit_file",
        "delete_file",
    }
)

EXECUTE_TOOLS = frozenset(
    {
        "run_terminal",
    }
)

# These tools report repository state, but cannot actually validate
# whether the implementation works.
STATUS_TOOLS = frozenset(
    {
        "git_status",
        "git_diff",
        "git_log",
        "git_branch",
    }
)

# Tools that can help diagnose a failed validation without being
# repository-status noise.
VALIDATION_INSPECT_TOOLS = INSPECT_TOOLS - STATUS_TOOLS

TOOL_CAPABILITIES = {
    **{
        tool: frozenset(
            {
                Capability.INSPECT,
                Capability.SOLVE,
                Capability.MODIFY,
                Capability.EXECUTE,
            }
        )
        for tool in INSPECT_TOOLS
    },
    **{
        tool: frozenset({Capability.MODIFY})
        for tool in MODIFY_TOOLS
    },
    "run_terminal": frozenset({Capability.EXECUTE}),
    "calculate": frozenset({Capability.SOLVE}),
    "web_search": frozenset({Capability.RESEARCH}),
    "save_memory": frozenset({Capability.MEMORY}),
    "search_memory": frozenset({Capability.MEMORY}),
}