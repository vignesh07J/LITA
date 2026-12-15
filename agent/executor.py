from pathlib import Path

from tools.files import (
    list_files,
    read_file,
    create_file,
    edit_file,
    delete_file,
)

from tools.python import inspect_python

from tools.calculator import calculate
from tools.web import web_search
from tools.terminal import run_terminal
from tools.system import get_system_info

from tools.memory import (
    save_memory,
    search_memory,
    recent_memories,
    update_memory,
    delete_memory,
)


class AgentExecutor:
    def __init__(self):
        self.tools = {
            "list_files": list_files,
            "read_file": read_file,
            "create_file": create_file,
            "edit_file": edit_file,
            "delete_file": delete_file,

            "inspect_python": inspect_python,

            "calculate": calculate,
            "web_search": web_search,
            "run_terminal": run_terminal,
            "get_system_info": get_system_info,

            "save_memory": save_memory,
            "search_memory": search_memory,
            "recent_memories": recent_memories,
            "update_memory": update_memory,
            "delete_memory": delete_memory,
        }

    def execute(
        self,
        tool_name: str,
        arguments: dict,
    ) -> str:

        if tool_name == "run_terminal":
            command = arguments.get(
                "command",
                "",
            )

            validation_error = (
                self._validate_terminal_action(
                    command
                )
            )

            if validation_error:
                return validation_error

        if tool_name == "inspect_python":
            path = arguments.get(
                "path",
                "",
            )

            if not str(path).lower().endswith(".py"):
                return (
                    "Agent executor error: "
                    "inspect_python can only inspect "
                    "Python .py files."
                )

        tool = self.tools.get(tool_name)

        if tool is None:
            return (
                f"Agent executor error: "
                f"unknown tool '{tool_name}'."
            )

        try:
            result = tool(**arguments)

            return str(result)

        except Exception as error:
            return (
                f"Agent executor error: "
                f"{error}"
            )

    @staticmethod
    def _validate_terminal_action(
        command: str,
    ) -> str | None:

        command_lower = command.lower().strip()

        if not command_lower:
            return (
                "Agent executor error: "
                "Terminal command cannot be empty."
            )

        # --------------------------------------------------
        # Prevent Python compiler from being used on
        # non-Python files.
        # --------------------------------------------------

        if "py_compile" in command_lower:

            parts = command_lower.split()

            python_files = [
                part
                for part in parts
                if part.endswith(".py")
            ]

            non_python_files = [
                part
                for part in parts
                if Path(part).suffix
                and not part.endswith(".py")
                and not part.startswith("-")
            ]

            if not python_files:

                return (
                    "Agent executor error: "
                    "python -m py_compile requires "
                    "a Python .py file."
                )

            if non_python_files:

                return (
                    "Agent executor error: "
                    "py_compile cannot validate "
                    "non-Python files."
                )

        # --------------------------------------------------
        # Prevent interactive Python programs from being
        # accidentally used as validation.
        # --------------------------------------------------

        interactive_patterns = [
            "python calculator.py",
            "python todo.py",
            "python.exe calculator.py",
            "python.exe todo.py",
            "py calculator.py",
            "py todo.py",
        ]

        for pattern in interactive_patterns:

            if pattern in command_lower:

                return (
                    "Agent executor error: "
                    "This appears to launch an "
                    "interactive application. "
                    "Use a non-interactive test or "
                    "validation command instead."
                )

        return None