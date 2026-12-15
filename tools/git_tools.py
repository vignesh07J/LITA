"""Read-only Git integration tools for Lita.

These tools provide safe, approval-free access to Git repository state
within the workspace sandbox. They use hardcoded arguments and never
accept arbitrary Git commands or flags from the model.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from security.permissions import WORKSPACE

TIMEOUT_SECONDS = 10
MAX_OUTPUT_CHARS = 16_000


def _run_git(args: list[str]) -> str:
    """Execute a read-only Git command inside the workspace sandbox.

    Args are hardcoded by each public tool function; this helper never
    accepts user-supplied argument lists directly.
    """
    workspace = Path(WORKSPACE).resolve()

    if not workspace.exists():
        return "Git error: workspace directory does not exist."

    try:
        result = subprocess.run(
            ["git", *args],
            cwd=workspace,
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return f"Git error: command timed out after {TIMEOUT_SECONDS} seconds."
    except OSError as error:
        return f"Git error: {error}"

    output_parts: list[str] = []
    if result.stdout:
        output_parts.append(result.stdout)
    if result.stderr:
        output_parts.append(result.stderr)

    output = "\n".join(output_parts).strip() or "(No output)"

    if len(output) > MAX_OUTPUT_CHARS:
        output = output[:MAX_OUTPUT_CHARS] + "\n\n[Output truncated]"

    return output


def git_status() -> str:
    """Return concise repository status."""
    return _run_git(["status", "--short", "--branch"])


def git_diff() -> str:
    """Return current working-tree diff."""
    return _run_git(["diff"])


def git_log(limit: int = 10) -> str:
    """Return recent commits. Handles empty repositories cleanly."""
    clamped = max(1, min(int(limit), 50))
    output = _run_git(["log", f"-n{clamped}", "--oneline", "--decorate"])

    lowered = output.lower()
    if (
        "does not have any commits yet" in lowered
        or "bad default revision" in lowered
    ):
        return "No commits yet (empty repository)."

    return output


def git_branch() -> str:
    """Return current branch name. Handles unborn/empty repositories cleanly."""
    output = _run_git(["rev-parse", "--abbrev-ref", "HEAD"])

    lowered = output.lower()
    if "ambiguous argument" in lowered or "unknown revision" in lowered:
        return "No branch (unborn HEAD)."

    return output.strip()