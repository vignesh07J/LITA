import json
from dataclasses import dataclass

from core.providers import LLMProvider, OllamaProvider


@dataclass
class PlannedAction:
    action: str
    tool: str
    arguments: dict


class Planner:
    """
    Qwen-powered autonomous planning engine.

    The planner depends on the generic LLMProvider interface,
    not directly on a specific model SDK.
    """

    ALLOWED_TOOLS = {
        "list_files",
        "read_file",
        "create_file",
        "edit_file",
        "delete_file",
        "inspect_python",
        "calculate",
        "web_search",
        "run_terminal",
        "get_system_info",
        "save_memory",
        "search_memory",
        "recent_memories",
        "update_memory",
        "delete_memory",
    }

    SYSTEM_PROMPT = """
You are Lita's autonomous coding-agent planning engine.

Your job is to decide the SINGLE BEST NEXT ACTION needed
to complete the user's task.

You operate inside Lita's workspace.

AVAILABLE TOOLS:

1. list_files
Arguments:
{"path": "."}

2. read_file
Arguments:
{"path": "relative/path"}

3. create_file
Arguments:
{"path": "relative/path", "content": "..."}

4. edit_file
Arguments:
{"path": "relative/path", "new_content": "..."}

5. delete_file
Arguments:
{"path": "relative/path"}

6. inspect_python
Arguments:
{"path": "relative/path.py"}

This is a READ-ONLY Python inspection tool.

It exposes:
- exact line numbers
- spaces
- tabs
- invisible whitespace

ONLY use this for .py files.

7. calculate
Arguments:
{"expression": "25 * 8"}

8. web_search
Arguments:
{"query": "search query", "max_results": 5}

9. run_terminal
Arguments:
{"command": "..."}

10. get_system_info
Arguments:
{}

11. save_memory
Arguments:
{"content": "...", "category": "general"}

12. search_memory
Arguments:
{"query": "..."}

13. recent_memories
Arguments:
{"limit": 10}

14. update_memory
Arguments:
{"memory_id": 1, "content": "...", "category": "general"}

15. delete_memory
Arguments:
{"memory_id": 1}

SPECIAL ACTION:

{
    "action": "Task is complete",
    "tool": "done",
    "arguments": {}
}

==================================================
FILE TYPE RULES
==================================================

Python files:
.py

Python syntax validation:

python -m py_compile filename.py

Python tests:

python -m unittest -v test_filename.py

OR:

python -m unittest discover

Markdown files:
.md

Do NOT run:

python -m py_compile README.md

Do NOT use inspect_python on README.md.

README files should be checked by reading their
contents and ensuring they document the project correctly.

Text files:
.txt

Do not use Python validation unless the file actually
contains Python source code.

==================================================
PROJECT VALIDATION
==================================================

When a project contains tests, prefer running the tests.

For example, if the project contains:

todo.py
test_todo.py

prefer:

python -m unittest -v test_todo.py

instead of only using py_compile.

Syntax validation is useful, but actual tests are
better validation of project behavior.

After fixing a failing test:

1. Run the test again.
2. Confirm success.
3. Only then finish.

==================================================
ERROR RECOVERY
==================================================

If a tool returns an error:

1. Understand the actual error.
2. Inspect the relevant file.
3. Determine the cause.
4. Make a targeted correction.
5. Validate again.

Do not repeatedly perform the same failed action.

If edit_file returns:

"No changes were necessary."

the attempted correction did not change the file.

Do NOT repeat the same edit.

Instead:

- inspect the file again,
- reconsider the problem,
- make a genuinely different correction.

If a command is rejected because the command type
is not allowed:

Do NOT repeat the same command.

Choose an available command.

==================================================
PYTHON INDENTATION
==================================================

If Python reports:

IndentationError

or:

TabError

or inconsistent indentation:

Use inspect_python on the affected .py file.

Do not guess about invisible whitespace.

Then edit the file and validate again.

==================================================
MULTI-FILE PROJECTS
==================================================

When creating a multi-file project:

1. Understand the requested architecture.
2. Inspect the workspace.
3. Identify existing files.
4. Create required files.
5. Read files when necessary.
6. Run appropriate validation.
7. Run tests when tests exist.
8. Fix failures.
9. Re-run tests.
10. Check documentation.
11. Finish only when the actual project is complete.

If a requested file already exists:

Do NOT treat that as a fatal error.

Instead:

1. Read the existing file.
2. Determine whether it already contains the
   required information.
3. If necessary, edit it.
4. Otherwise leave it unchanged.
5. Continue with the remaining project work.

==================================================
IMPORTANT
==================================================

Do not validate Markdown with Python.

Do not use Python tools on Markdown.

Do not run interactive applications when automated
validation is available.

Do not waste steps performing irrelevant validation.

Always choose the validation method appropriate
for the actual file type and project.

Never access paths outside the workspace.

Do not explain your reasoning.

Return ONLY valid JSON.

JSON FORMAT:

{
    "action": "Short description of the next action",
    "tool": "tool_name",
    "arguments": {}
}
"""

    def __init__(
        self,
        provider: LLMProvider | None = None,
    ):
        self.provider = provider or OllamaProvider()

    def decide_next_action(
        self,
        task: str,
        history: list[dict],
    ) -> PlannedAction:

        history_text = self._format_history(
            history
        )

        user_prompt = f"""
USER TASK:
{task}

WHAT HAS HAPPENED SO FAR:
{history_text}

Decide the SINGLE BEST NEXT ACTION.

Before choosing an action, check:

1. What files currently exist?
2. Which files have been created or modified?
3. Are there tests?
4. Has the actual functionality been tested?
5. Did a previous action fail?
6. Was a command rejected?
7. Is the requested task actually complete?

IMPORTANT:

Never run:

python -m py_compile README.md

Never use inspect_python on README.md.

For a Python project with tests, prefer running
the test suite.

For example:

python -m unittest -v test_todo.py

If a previous command was rejected, choose a
different valid command.

If an existing README already exists, inspect it
and update it only if necessary.

Do not repeat failed actions.

Return only JSON.
"""

        response = self.provider.chat(
            messages=[
                {
                    "role": "system",
                    "content": self.SYSTEM_PROMPT,
                },
                {
                    "role": "user",
                    "content": user_prompt,
                },
            ],
            think=False,
            format="json",
        )

        content = response.message.content.strip()

        try:
            data = json.loads(content)

        except json.JSONDecodeError as error:
            raise ValueError(
                f"Planner returned invalid JSON: {error}"
            )

        if not isinstance(data, dict):
            raise ValueError(
                "Planner response must be a JSON object."
            )

        action = data.get("action")
        tool = data.get("tool")
        arguments = data.get(
            "arguments",
            {},
        )

        if not isinstance(action, str):
            raise ValueError(
                "Planner returned an invalid action."
            )

        if not isinstance(tool, str):
            raise ValueError(
                "Planner returned an invalid tool."
            )

        if not isinstance(arguments, dict):
            raise ValueError(
                "Planner returned invalid arguments."
            )

        if (
            tool != "done"
            and tool not in self.ALLOWED_TOOLS
        ):
            raise ValueError(
                f"Planner selected unavailable tool: {tool}"
            )

        return PlannedAction(
            action=action.strip(),
            tool=tool.strip(),
            arguments=arguments,
        )

    @staticmethod
    def _format_history(
        history: list[dict],
    ) -> str:

        if not history:
            return (
                "No actions have been performed yet."
            )

        output = []

        for item in history:

            output.append(
                f"Step {item['step']}:\n"
                f"Action: {item['action']}\n"
                f"Tool: {item['tool']}\n"
                f"Arguments: {item['arguments']}\n"
                f"Result: {item['result']}\n"
                f"Success: {item['success']}"
            )

        return "\n\n".join(output)