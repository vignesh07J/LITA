import subprocess
from pathlib import Path

from security.permissions import WORKSPACE


# Maximum time a command is allowed to run.
COMMAND_TIMEOUT = 30

# Maximum amount of output returned to Lita.
MAX_OUTPUT = 12000


# Commands that are considered safe enough to run
# without additional restrictions beyond the normal
# user approval mechanism.
ALLOWED_COMMANDS = {
    "python",
    "python.exe",
    "py",
    "py.exe",
    "pip",
    "pip.exe",
    "git",
    "git.exe",
    "echo",
    "where",
    "where.exe",
    "whoami",
}


def _get_command_name(command: str) -> str:
    """
    Extract the first command name.
    """

    parts = command.strip().split()

    if not parts:
        return ""

    command_name = Path(parts[0]).name.lower()

    return command_name


def _requires_approval(command: str) -> bool:
    """
    Terminal commands always require explicit approval.

    This is intentional. Lita must never silently execute
    commands on the user's computer.
    """

    return True


def _show_command(command: str) -> None:
    print()
    print("=" * 70)
    print("LITA WANTS TO RUN A TERMINAL COMMAND")
    print("=" * 70)
    print(f"Working directory: {WORKSPACE}")
    print(f"Command: {command}")
    print("=" * 70)


def _request_approval(command: str) -> bool:
    _show_command(command)

    answer = input(
        "\nRun this command? [y/N]: "
    ).strip().lower()

    return answer in {
        "y",
        "yes",
    }


def run_terminal(
    command: str,
) -> str:
    """
    Run an approved terminal command inside Lita's workspace.

    Every command requires explicit user approval.

    The command runs with the workspace as its
    working directory.
    """

    command = command.strip()

    if not command:
        return "Terminal command cannot be empty."

    if len(command) > 1000:
        return "Terminal command is too long."

    command_name = _get_command_name(command)

    if not command_name:
        return "Could not determine the command."

    if command_name not in ALLOWED_COMMANDS:
        return (
            f"Command '{command_name}' is not currently allowed.\n"
            "This terminal version only allows approved command types."
        )

    if _requires_approval(command):

        approved = _request_approval(command)

        if not approved:
            return (
                "The user rejected the terminal command. "
                "Nothing was executed."
            )

    try:
        process = subprocess.run(
            command,
            cwd=WORKSPACE,
            shell=True,
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT,
        )

    except subprocess.TimeoutExpired:
        return (
            f"Command timed out after "
            f"{COMMAND_TIMEOUT} seconds."
        )

    except FileNotFoundError:
        return "Command was not found."

    except PermissionError:
        return "Windows denied permission to execute this command."

    except Exception as error:
        return f"Terminal error: {error}"

    stdout = process.stdout or ""
    stderr = process.stderr or ""

    output_parts = []

    if stdout:
        output_parts.append(
            "STDOUT:\n" + stdout
        )

    if stderr:
        output_parts.append(
            "STDERR:\n" + stderr
        )

    output = "\n\n".join(output_parts)

    if not output:
        output = "(No output)"

    if len(output) > MAX_OUTPUT:
        output = (
            output[:MAX_OUTPUT]
            + "\n\n[Output truncated]"
        )

    return (
        f"Exit code: {process.returncode}\n\n"
        f"{output}"
    )