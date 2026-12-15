"""Safe non-shell terminal execution for Lita.

This module is a command-policy boundary, not an OS sandbox.
Run Lita against untrusted repositories only inside Windows Sandbox,
a VM, or equivalent isolation.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from security.approval import request_approval
from security.permissions import WORKSPACE, safe_path


TIMEOUT_SECONDS = 45
MAX_OUTPUT_CHARS = 12_000
MAX_COMMAND_LENGTH = 1_000


# Characters that would turn one command into shell syntax or allow
# interpolation, redirection, or multiple commands.
_SHELL_TOKENS = (
    "&",
    "|",
    ";",
    ">",
    "<",
    "`",
    "$",
    "\n",
    "\r",
)


# Executables that Lita is permitted to invoke.
_ALLOWED_EXECUTABLES = {
    "python",
    "python.exe",
    "py",
    "py.exe",
    "git",
    "git.exe",
    "npm",
    "npm.cmd",
    "pnpm",
    "pnpm.cmd",
    "yarn",
    "yarn.cmd",
    "mvn",
    "mvn.cmd",
    "gradle",
    "gradle.bat",
}


# Package-management commands are intentionally blocked here.
# Dependency changes should use a dedicated explicit workflow later.
_INSTALL_COMMANDS = {
    "install",
    "add",
    "i",
    "ci",
    "upgrade",
    "update",
    "uninstall",
    "remove",
}


# Git commands that can mutate repository state.
_MUTATING_GIT_COMMANDS = {
    "add",
    "commit",
    "push",
    "pull",
    "fetch",
    "merge",
    "rebase",
    "reset",
    "clean",
    "checkout",
    "switch",
    "restore",
    "stash",
}


# Read-only Git commands that Lita may use.
_ALLOWED_GIT_COMMANDS = {
    "status",
    "diff",
    "log",
    "show",
    "branch",
    "rev-parse",
    "ls-files",
    "describe",
    "tag",
    "shortlog",
}


# Safe Python -m modules used for tests, validation, and inspection.
_ALLOWED_PYTHON_MODULES = {
    "unittest",
    "pytest",
    "compileall",
    "json.tool",
}


# npm/pnpm/yarn command families used by normal development workflows.
# `run <script>` is allowed because the user still receives the normal
# terminal approval dialog before execution.
_ALLOWED_NODE_PACKAGE_COMMANDS = {
    "run",
    "test",
    "build",
    "lint",
    "typecheck",
    "check",
}


# Maven goals that are useful for project verification.
_ALLOWED_MAVEN_COMMANDS = {
    "test",
    "verify",
    "compile",
    "package",
}


# Gradle tasks that are useful for project verification.
_ALLOWED_GRADLE_COMMANDS = {
    "test",
    "check",
    "build",
    "compileJava",
    "compileTestJava",
}


def _normalise_word(value: str) -> str:
    return value.strip().casefold()


def _command_words(arguments: list[str]) -> set[str]:
    return {
        _normalise_word(item)
        for item in arguments[1:]
        if item.strip()
    }


def _validate_command_policy(
    executable: str,
    arguments: list[str],
) -> str | None:
    """Apply the command allowlist and safety policy."""

    words = _command_words(arguments)

    # Dependency installation is deliberately separated from the normal
    # terminal workflow.
    if words.intersection(_INSTALL_COMMANDS):
        return (
            "Command rejected: dependency installation requires explicit "
            "approval through a dedicated install workflow."
        )

    # ---------------- Python ----------------

    if executable.startswith(("python", "py")):
        if len(arguments) == 1:
            return (
                "Command rejected: interactive Python shells are not allowed."
            )

        first = _normalise_word(arguments[1])

        # Direct script execution is permitted only for Python files confined to Lita's workspace.
        if first.endswith((".py", ".pyw")):
            try:
                target_file = safe_path(first)
                if not target_file.exists() or not target_file.is_file():
                    return f"Command rejected: target Python script does not exist: {first}"
                return None
            except Exception:
                return (
                    "Command rejected: direct Python script launches outside "
                    "the authorized workspace are not allowed."
                )

        if first == "-c":
            return (
                "Command rejected: Python -c execution is not permitted "
                "by the terminal allowlist."
            )

        if first != "-m":
            return (
                "Command rejected: Python commands must use an approved "
                "module such as unittest, pytest, or compileall."
            )

        if len(arguments) < 3:
            return (
                "Command rejected: Python -m requires an approved module."
            )

        module = _normalise_word(arguments[2])

        if module not in _ALLOWED_PYTHON_MODULES:
            return (
                f"Command rejected: Python module '{module}' is not "
                "allowed by the terminal allowlist."
            )

        return None

    # ---------------- Git ----------------

    if executable.startswith("git"):
        if len(arguments) < 2:
            return (
                "Command rejected: Git requires an approved read-only "
                "subcommand."
            )

        subcommand = _normalise_word(arguments[1])

        if subcommand in _MUTATING_GIT_COMMANDS:
            return (
                "Command rejected: mutating Git commands are not permitted "
                "by the safe runner."
            )

        if subcommand not in _ALLOWED_GIT_COMMANDS:
            return (
                f"Command rejected: Git subcommand '{subcommand}' is not "
                "allowed by the terminal allowlist."
            )

        return None

    # ---------------- npm / pnpm / yarn ----------------

    if executable.startswith(("npm", "pnpm", "yarn")):
        if len(arguments) < 2:
            return (
                "Command rejected: package-manager commands require an "
                "approved command such as test, build, lint, or run."
            )

        subcommand = _normalise_word(arguments[1])

        if subcommand in _INSTALL_COMMANDS:
            return (
                "Command rejected: dependency installation requires explicit "
                "approval through a dedicated install workflow."
            )

        if subcommand not in _ALLOWED_NODE_PACKAGE_COMMANDS:
            return (
                f"Command rejected: package-manager command '{subcommand}' "
                "is not allowed by the terminal allowlist."
            )

        # `npm run` / `pnpm run` / `yarn run` need a script name.
        if subcommand == "run" and len(arguments) < 3:
            return (
                "Command rejected: 'run' requires an explicit script name."
            )

        return None

    # ---------------- Maven ----------------

    if executable.startswith("mvn"):
        if len(arguments) < 2:
            return (
                "Command rejected: Maven requires an approved verification "
                "goal."
            )

        goals = {
            _normalise_word(argument)
            for argument in arguments[1:]
            if not argument.startswith("-")
        }

        if not goals.intersection(_ALLOWED_MAVEN_COMMANDS):
            return (
                "Command rejected: Maven command does not contain an approved "
                "verification goal."
            )

        return None

    # ---------------- Gradle ----------------

    if executable.startswith("gradle"):
        if len(arguments) < 2:
            return (
                "Command rejected: Gradle requires an approved verification "
                "task."
            )

        tasks = {
            _normalise_word(argument)
            for argument in arguments[1:]
            if not argument.startswith("-")
        }

        if not tasks.intersection(
            {
                item.casefold()
                for item in _ALLOWED_GRADLE_COMMANDS
            }
        ):
            return (
                "Command rejected: Gradle command does not contain an "
                "approved verification task."
            )

        return None

    return None


def _unittest_start_directory_error(
    arguments: list[str],
) -> str | None:
    """Validate a unittest discovery start directory before running it.

    The terminal intentionally executes only inside ``WORKSPACE``.  Reporting
    that boundary directly avoids misdiagnosing a project-root ``tests``
    package as missing when it is merely outside the permitted workspace.
    """

    if (
        len(arguments) < 4
        or _normalise_word(arguments[1]) != "-m"
        or _normalise_word(arguments[2]) != "unittest"
        or _normalise_word(arguments[3]) != "discover"
    ):
        return None

    start_directory: str | None = None
    for index, argument in enumerate(arguments[4:], start=4):
        if argument in {"-s", "--start-directory"}:
            if index + 1 < len(arguments):
                start_directory = arguments[index + 1]
            break
        if argument.startswith("--start-directory="):
            start_directory = argument.split("=", 1)[1]
            break

    if not start_directory:
        return None

    candidate = (WORKSPACE / start_directory).resolve()
    workspace_root = WORKSPACE.resolve()
    try:
        candidate.relative_to(workspace_root)
    except ValueError:
        return (
            "Command rejected: unittest start directory is outside "
            f"Lita's workspace ({workspace_root})."
        )

    if not candidate.is_dir():
        return (
            f"Command not run: unittest start directory '{start_directory}' "
            "does not exist inside Lita's workspace "
            f"({workspace_root})."
        )

    return None


def run_safe_terminal(command: str) -> str:
    """Validate, approve, and execute one non-shell command."""

    if not isinstance(command, str) or not command.strip():
        return "Terminal command cannot be empty."

    if len(command) > MAX_COMMAND_LENGTH:
        return (
            "Command rejected: command exceeds the maximum allowed length."
        )

    if any(token in command for token in _SHELL_TOKENS):
        return (
            "Command rejected: shell operators, redirection, variables, "
            "and multi-command input are not allowed."
        )

    try:
        arguments = shlex.split(
            command,
            posix=False,
        )
    except ValueError as error:
        return f"Command rejected: invalid quoting ({error})."

    if not arguments:
        return "Terminal command cannot be empty."

    executable = Path(arguments[0]).name.casefold()

    if executable not in _ALLOWED_EXECUTABLES:
        return (
            f"Command rejected: '{executable}' is not registered "
            "in the terminal allowlist."
        )

    if shutil.which(arguments[0]) is None:
        return f"Command was not found: {arguments[0]}"

    policy_error = _validate_command_policy(
        executable,
        arguments,
    )

    if policy_error:
        return policy_error

    start_directory_error = _unittest_start_directory_error(
        arguments,
    )

    if start_directory_error:
        return start_directory_error

    # The command still requires user approval even after it passes the
    # allowlist. The allowlist is not a replacement for approval.
    if not request_approval(
        "Terminal command",
        "",
        repr(arguments),
    ):
        return (
            "The user rejected the terminal command. "
            "Nothing was executed."
        )

    cmd_args = list(arguments)
    if executable in {"python", "python.exe", "py", "py.exe"}:
        cmd_args[0] = sys.executable

    env = {
        **os.environ,
        "PYTHONUNBUFFERED": "1",
        "PYTHONPATH": str(WORKSPACE),
    }
    venv_bin = str(Path(sys.executable).parent)
    env["PATH"] = venv_bin + os.pathsep + env.get("PATH", "")

    try:
        result = subprocess.run(
            cmd_args,
            cwd=WORKSPACE,
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT_SECONDS,
            env=env,
        )

    except subprocess.TimeoutExpired:
        return (
            f"Command timed out after {TIMEOUT_SECONDS} seconds."
        )

    except OSError as error:
        return f"Terminal execution failed: {error}"

    output_parts = []

    if result.stdout:
        output_parts.append(
            f"STDOUT:\n{result.stdout}"
        )

    if result.stderr:
        output_parts.append(
            f"STDERR:\n{result.stderr}"
        )

    output = "\n\n".join(output_parts) or "(No output)"

    if len(output) > MAX_OUTPUT_CHARS:
        output = (
            output[:MAX_OUTPUT_CHARS]
            + "\n\n[Output truncated]"
        )

    return (
        f"Exit code: {result.returncode}\n\n"
        f"{output}"
    )
