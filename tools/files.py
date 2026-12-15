from datetime import datetime

from security.permissions import safe_path
from security.approval import request_approval
from core.normalizer import normalize_code_newlines


def list_files(path: str = ".") -> str:
    directory = safe_path(path)

    if not directory.exists():
        return f"Path does not exist: {path}"

    if not directory.is_dir():
        return f"Not a directory: {path}"

    entries = sorted(
        directory.iterdir(),
        key=lambda item: (
            not item.is_dir(),
            item.name.lower(),
        ),
    )

    if not entries:
        return "The directory is empty."

    result = []

    for entry in entries:
        if entry.is_dir():
            result.append(
                f"[DIR]  {entry.name}"
            )
        else:
            result.append(
                f"[FILE] {entry.name}"
            )

    return "\n".join(result)


def read_file(path: str) -> str:
    file_path = safe_path(path)

    if not file_path.exists():
        return f"File does not exist: {path}"

    if not file_path.is_file():
        return f"Not a file: {path}"

    try:
        return file_path.read_text(
            encoding="utf-8"
        )

    except UnicodeDecodeError:
        return "This file is not a UTF-8 text file."

    except PermissionError:
        return "Windows denied access to this file."


def create_file(
    path: str,
    content: str = "",
) -> str:
    """
    Create a new file inside Lita's workspace.

    Existing files are never overwritten.
    """

    content = normalize_code_newlines(content, filename=path)
    file_path = safe_path(path)

    if file_path.exists():
        return (
            f"File already exists: {path}. "
            "To prevent accidental overwrites, the existing file was not modified. "
            "Would you like to inspect the existing file or propose a separate new filename?"
        )

    approved = request_approval(
        path,
        "",
        content,
    )

    if not approved:
        return (
            "The user rejected the file creation. "
            "The file was not created."
        )

    # Re-check file state after approval and immediately before writing
    if file_path.exists():
        return (
            f"File conflict detected: {path} was created while approval was pending. "
            "Aborting to avoid overwriting."
        )

    parent_directory = file_path.parent

    try:
        parent_directory.mkdir(
            parents=True,
            exist_ok=True,
        )

    except PermissionError:
        return (
            "Windows denied permission to create "
            "the required directory."
        )

    try:
        file_path.write_text(
            content,
            encoding="utf-8",
        )

    except PermissionError:
        return (
            "Windows denied permission to create "
            "this file."
        )

    except Exception as error:
        return (
            f"Failed to create the file: {error}"
        )

    try:
        verified_content = file_path.read_text(
            encoding="utf-8"
        )

    except Exception as error:
        return (
            "File was created, but verification "
            f"failed: {error}"
        )

    if verified_content != content:
        return (
            "Verification failed. The created file "
            "does not match the requested content."
        )

    return (
        f"File created successfully: {path}"
    )


def edit_file(
    path: str,
    new_content: str,
) -> str:
    new_content = normalize_code_newlines(new_content, filename=path)
    file_path = safe_path(path)

    if not file_path.exists():
        return f"File does not exist: {path}"

    if not file_path.is_file():
        return f"Not a file: {path}"

    try:
        old_content = file_path.read_text(
            encoding="utf-8"
        )

    except UnicodeDecodeError:
        return "This file is not a UTF-8 text file."

    except PermissionError:
        return "Windows denied access to this file."

    if old_content == new_content:
        return "No changes were necessary."

    approved = request_approval(
        path,
        old_content,
        new_content,
    )

    if not approved:
        return (
            "The user rejected the proposed change. "
            "The file was not modified."
        )

    # Re-check file state after approval and immediately before writing
    if not file_path.exists():
        return (
            f"File conflict detected: {path} was removed while approval was pending. "
            "Aborting modification."
        )

    try:
        current_content = file_path.read_text(encoding="utf-8")
    except Exception as error:
        return (
            f"File conflict detected: failed to read {path} before writing: {error}. "
            "Aborting modification."
        )

    if current_content != old_content:
        return (
            f"File conflict detected: {path} was modified while approval was pending. "
            "Aborting modification to avoid overwriting unreviewed changes."
        )

    backup_dir = (
        file_path.parent / ".lita_backups"
    )

    backup_dir.mkdir(
        exist_ok=True
    )

    timestamp = datetime.now().strftime(
        "%Y%m%d_%H%M%S"
    )

    backup_path = (
        backup_dir
        / f"{file_path.name}.{timestamp}.bak"
    )

    backup_path.write_text(
        old_content,
        encoding="utf-8",
    )

    try:
        file_path.write_text(
            new_content,
            encoding="utf-8",
        )

    except Exception as error:
        return (
            f"Failed to modify the file: {error}"
        )

    try:
        verified_content = file_path.read_text(
            encoding="utf-8"
        )

    except Exception as error:
        return (
            "File was modified, but verification "
            f"failed: {error}"
        )

    if verified_content != new_content:
        return (
            "Verification failed. The written file "
            "does not match the requested content."
        )

    return (
        f"File successfully modified: {path}\n"
        f"Backup created: {backup_path.name}"
    )


def delete_file(path: str) -> str:
    """
    Delete a file inside Lita's workspace.

    Deletion always requires explicit user approval.
    """

    file_path = safe_path(path)

    if not file_path.exists():
        return f"File does not exist: {path}"

    if not file_path.is_file():
        return f"Not a file: {path}"

    try:
        old_content = file_path.read_text(
            encoding="utf-8"
        )

    except UnicodeDecodeError:
        old_content = (
            "[Binary or non-UTF-8 file. "
            "Content cannot be displayed.]"
        )

    except PermissionError:
        return "Windows denied access to this file."

    approved = request_approval(
        path,
        old_content,
        "",
    )

    if not approved:
        return (
            "The user rejected the file deletion. "
            "The file was not deleted."
        )

    # Re-check file state after approval and immediately before unlinking
    if not file_path.exists():
        return f"File does not exist: {path}"

    try:
        current_content = file_path.read_text(encoding="utf-8")
        if current_content != old_content:
            return (
                f"File conflict detected: {path} was modified while approval was pending. "
                "Aborting deletion to avoid deleting unreviewed changes."
            )
    except UnicodeDecodeError:
        pass
    except Exception as error:
        return (
            f"File conflict detected: failed to verify {path} before deletion: {error}. "
            "Aborting deletion."
        )

    try:
        file_path.unlink()

    except PermissionError:
        return "Windows denied permission to delete this file."

    except Exception as error:
        return (
            f"Failed to delete the file: {error}"
        )

    if file_path.exists():
        return (
            "Deletion verification failed. "
            "The file still exists."
        )

    return (
        f"File deleted successfully: {path}"
    )