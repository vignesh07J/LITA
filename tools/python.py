from pathlib import Path

from security.permissions import safe_path


def inspect_python(path: str) -> str:
    """
    Inspect a Python file while exposing invisible whitespace.

    This is read-only. It does not modify the file.
    """

    file_path = safe_path(path)

    if not file_path.exists():
        return f"File does not exist: {path}"

    if not file_path.is_file():
        return f"Not a file: {path}"

    if file_path.suffix.lower() != ".py":
        return "inspect_python only supports Python files."

    try:
        content = file_path.read_text(
            encoding="utf-8"
        )

    except UnicodeDecodeError:
        return "This file is not a UTF-8 Python file."

    except PermissionError:
        return "Windows denied access to this file."

    lines = content.splitlines()

    if not lines:
        return "The Python file is empty."

    output = []

    for number, line in enumerate(lines, start=1):

        visible = (
            line
            .replace("\t", "\\t")
            .replace(" ", "·")
        )

        leading_spaces = len(line) - len(
            line.lstrip(" ")
        )

        leading_tabs = len(line) - len(
            line.lstrip("\t")
        )

        output.append(
            f"{number:04d} | "
            f"spaces={leading_spaces} "
            f"tabs={leading_tabs} | "
            f"{visible}"
        )

    return "\n".join(output)