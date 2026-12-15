from pathlib import Path


# Always use the workspace belonging to this Lita project.
# This prevents problems if the project is moved to another drive.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = PROJECT_ROOT / "workspace"


def initialize_workspace():
    """Create Lita's workspace if it does not exist."""
    WORKSPACE.mkdir(parents=True, exist_ok=True)


def safe_path(relative_path: str) -> Path:
    """
    Convert a workspace-relative path into a safe absolute path.

    Lita is never allowed to access anything outside:
        <project_root>/workspace
    """

    requested = (WORKSPACE / relative_path).resolve()
    workspace_root = WORKSPACE.resolve()

    try:
        requested.relative_to(workspace_root)
    except ValueError:
        raise PermissionError(
            "Access denied: path is outside Lita's workspace."
        )

    return requested