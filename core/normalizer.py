"""Code content serialization and newline normalization.

Distinguishes JSON escape sequences from literal newlines and backslashes
without corrupting Windows paths, regex patterns, or escape sequences.
"""

from __future__ import annotations

import ast


def normalize_code_newlines(code: str, filename: str = "") -> str:
    """Normalize code content to ensure physical newlines on disk.

    Prevents literal '\\n' causing SyntaxError:
    'unexpected character after line continuation character'.

    Preserves legitimate backslashes (Windows paths, regex, escape sequences)
    while restoring proper statement/line breaks emitted by LLMs.
    """
    if not code or not isinstance(code, str):
        return code

    is_python = not filename or filename.endswith(".py")

    # If it is Python and already parses cleanly with AST, no repair is needed
    if is_python:
        try:
            ast.parse(code)
            return code
        except SyntaxError:
            pass

    # If there are no literal '\n' sequences (backslash followed by 'n'), nothing to unescape
    if "\\n" not in code:
        return code

    # Token-level state machine: tracks string literals (single, double, triple, raw) and comments
    result: list[str] = []
    i = 0
    n = len(code)
    in_single_quote = False
    in_double_quote = False
    in_triple_single = False
    in_triple_double = False
    in_comment = False

    while i < n:
        char = code[i]

        # Inside a comment: comments end at physical newline OR unescaped literal \n
        if in_comment:
            if char == "\n":
                in_comment = False
                result.append(char)
                i += 1
                continue
            elif code.startswith("\\n", i):
                in_comment = False
                result.append("\n")
                i += 2
                continue
            else:
                result.append(char)
                i += 1
                continue

        # Outside any string literal
        if not (in_single_quote or in_double_quote or in_triple_single or in_triple_double):
            # Check comment start
            if char == "#":
                in_comment = True
                result.append(char)
                i += 1
                continue

            # Check triple quotes
            if code.startswith('"""', i):
                in_triple_double = True
                result.append('"""')
                i += 3
                continue
            elif code.startswith("'''", i):
                in_triple_single = True
                result.append("'''")
                i += 3
                continue
            elif char == '"':
                in_double_quote = True
                result.append('"')
                i += 1
                continue
            elif char == "'":
                in_single_quote = True
                result.append("'")
                i += 1
                continue

            # Literal \n outside strings & comments -> ALWAYS a statement/line break
            if code.startswith("\\n", i):
                result.append("\n")
                i += 2
                continue

            result.append(char)
            i += 1
            continue

        # Inside triple double quotes
        if in_triple_double:
            if code.startswith('"""', i):
                k = i - 1
                slashes = 0
                while k >= 0 and code[k] == "\\":
                    slashes += 1
                    k -= 1
                if slashes % 2 == 0:
                    in_triple_double = False
                result.append('"""')
                i += 3
                continue
            result.append(char)
            i += 1
            continue

        # Inside triple single quotes
        if in_triple_single:
            if code.startswith("'''", i):
                k = i - 1
                slashes = 0
                while k >= 0 and code[k] == "\\":
                    slashes += 1
                    k -= 1
                if slashes % 2 == 0:
                    in_triple_single = False
                result.append("'''")
                i += 3
                continue
            result.append(char)
            i += 1
            continue

        # Inside single double quote
        if in_double_quote:
            if char == '"':
                k = i - 1
                slashes = 0
                while k >= 0 and code[k] == "\\":
                    slashes += 1
                    k -= 1
                if slashes % 2 == 0:
                    in_double_quote = False
                result.append('"')
                i += 1
                continue
            result.append(char)
            i += 1
            continue

        # Inside single single quote
        if in_single_quote:
            if char == "'":
                k = i - 1
                slashes = 0
                while k >= 0 and code[k] == "\\":
                    slashes += 1
                    k -= 1
                if slashes % 2 == 0:
                    in_single_quote = False
                result.append("'")
                i += 1
                continue
            result.append(char)
            i += 1
            continue

    candidate = "".join(result)
    if is_python:
        try:
            ast.parse(candidate)
            return candidate
        except SyntaxError:
            pass

    # If parsing still fails (e.g. non-python or malformed quotes) but code had no physical newlines at all:
    if "\n" not in code and "\\n" in code:
        # Fallback: if all newlines were collapsed into literal \n, unescape \n safely
        return candidate

    return candidate
