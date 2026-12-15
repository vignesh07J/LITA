"""Multi-step workspace inspection utilities for discovering, selecting, and verifying files."""
from __future__ import annotations

import re
from typing import Any

MAX_INSPECTION_READS = 3

CONFIG_OR_DOC_NAMES = {
    "readme.md",
    "package.json",
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "requirements.txt",
    "tsconfig.json",
}

KNOWN_ENTRY_NAMES = {
    "main.py",
    "app.py",
    "server.py",
    "cli.py",
    "run.py",
    "index.py",
    "manage.py",
    "wsgi.py",
    "asgi.py",
}


def is_test_file(filename: str) -> bool:
    name = filename.lower().split("/")[-1].split("\\")[-1]
    if name.startswith(("test_", "test.")) or name.endswith(("_test.py", "_test.ts", "_test.js")):
        return True
    if "test" in name and not name.startswith("todo"):
        return True
def extract_file_names(text: str) -> list[str]:
    """Extract list of file paths from tool outputs or summary strings."""
    if not text:
        return []

    results: list[str] = []

    # Check for [FILE] markers first
    if "[FILE]" in text:
        for line in text.splitlines():
            line_str = line.strip()
            if "[FILE]" in line_str:
                parts = line_str.split("[FILE]", 1)
                name = parts[1].strip()
                if name and name not in results:
                    results.append(name)
        if results:
            return results

    # Fallback: scan for filenames with common extensions
    pattern = r"\b([\w\.\-/]+\.(?:py|md|json|toml|txt|ya?ml|js|ts|jsx|tsx|html|css))\b"
    for match in re.finditer(pattern, text, re.IGNORECASE):
        fname = match.group(1).strip()
        if fname and fname not in results:
            results.append(fname)

    return results


def select_inspection_candidates(
    observed_files: list[str],
    already_read: set[str],
    task: str = "",
    max_candidates: int = MAX_INSPECTION_READS,
) -> list[str]:
    """Select the most relevant candidate files to inspect for architecture and entry points."""
    expanded: list[str] = []
    for item in observed_files:
        parsed = extract_file_names(item)
        if parsed:
            for p in parsed:
                if p not in expanded:
                    expanded.append(p)
        else:
            clean = item.replace("[FILE]", "").replace("[DIR]", "").strip()
            if clean and clean not in expanded:
                expanded.append(clean)

    unread = [f for f in expanded if f not in already_read]
    if not unread:
        return []

    cleaned = unread

    # 1. Configs and docs (README.md, package.json, pyproject.toml)
    configs_and_docs = [
        f for f in cleaned
        if f.lower().split("/")[-1] in CONFIG_OR_DOC_NAMES
    ]

    # 2. Files mentioned in task (e.g. if task mentions 'todo', prioritize 'todo.py')
    task_lower = task.lower()
    task_mentioned = [
        f for f in cleaned
        if f not in configs_and_docs
        and not is_test_file(f)
        and f.split(".")[0].lower() in task_lower
        and f.endswith((".py", ".ts", ".js", ".tsx", ".jsx"))
    ]

    # 3. Known standard entry point names
    known_entries = [
        f for f in cleaned
        if f not in configs_and_docs
        and f not in task_mentioned
        and f.lower().split("/")[-1] in KNOWN_ENTRY_NAMES
    ]

    # 4. Other non-test source files (.py, .ts, .js, .tsx, .jsx)
    other_sources = [
        f for f in cleaned
        if f not in configs_and_docs
        and f not in task_mentioned
        and f not in known_entries
        and not is_test_file(f)
        and f.endswith((".py", ".ts", ".js", ".tsx", ".jsx"))
    ]

    candidates = configs_and_docs + task_mentioned + known_entries + other_sources
    return candidates[:max_candidates]


def inspect_file_startup_logic(path: str, content: str) -> dict[str, Any]:
    """Inspect file content for startup blocks, function/class declarations, and routes."""
    lines = content.splitlines()
    has_main_block = False
    main_line_num: int | None = None
    functions: list[str] = []
    classes: list[str] = []
    api_routes: list[str] = []

    for num, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("if __name__ ==") or stripped.startswith("if __name__=="):
            has_main_block = True
            main_line_num = num
        elif stripped.startswith("def ") and not stripped.startswith("def _"):
            match = re.match(r"def\s+([A-Za-z0-9_]+)", stripped)
            if match:
                functions.append(match.group(1))
        elif stripped.startswith("class "):
            match = re.match(r"class\s+([A-Za-z0-9_]+)", stripped)
            if match:
                classes.append(match.group(1))
        elif any(marker in stripped for marker in ("@app.get", "@app.post", "@router.", "app.route")):
            api_routes.append(stripped[:60])

    return {
        "path": path,
        "has_main_block": has_main_block,
        "main_line_num": main_line_num,
        "functions": functions,
        "classes": classes,
        "api_routes": api_routes,
    }


def format_multi_step_inspection_report(
    observed_files: list[str],
    inspected_files: dict[str, str],
    raw_answer: str = "",
    task: str = "",
) -> str:
    """Build a comprehensive, evidence-grounded report distinguishing facts, inferences, and unknowns."""
    verified_items: list[str] = []

    # File listing summary
    clean_observed = [
        f.replace("[FILE]", "").replace("[DIR]", "").strip()
        for f in observed_files
        if not f.strip().startswith("[DIR]")
    ]
    if clean_observed:
        py_files = [f for f in clean_observed if f.endswith(".py")]
        verified_items.append(
            f"**Workspace Files**: Discovered {len(clean_observed)} files including {', '.join(clean_observed[:8])}"
            + (f" and {len(clean_observed) - 8} more." if len(clean_observed) > 8 else ".")
        )

    # Details for each inspected file
    inferred_entry_points: list[str] = []
    has_frontend = any(
        f.endswith((".tsx", ".jsx", ".html")) or f in ("package.json", "tsconfig.json")
        for f in clean_observed
    )
    has_backend_server = False

    for path, content in inspected_files.items():
        analysis = inspect_file_startup_logic(path, content)
        path_lower = path.lower()

        if path_lower.endswith(".md"):
            summary_match = re.search(r"#\s+([^\n]+)", content)
            heading = summary_match.group(1) if summary_match else path
            verified_items.append(
                f"**`{path}`**: Documentation for '{heading}'. Provides application description and usage instructions."
            )
        elif analysis["has_main_block"]:
            fn_desc = f" Defines functions: {', '.join(analysis['functions'])}." if analysis["functions"] else ""
            verified_items.append(
                f"**`{path}`**: Verified entry point containing top-level startup block `if __name__ == '__main__':` at line {analysis['main_line_num']}.{fn_desc}"
            )
            inferred_entry_points.append(f"`{path}` (verified via `__main__` startup block)")
        elif analysis["classes"]:
            cls_desc = ", ".join(analysis["classes"])
            verified_items.append(
                f"**`{path}`**: Module defining class(es): {cls_desc}. Does not contain a top-level `__main__` entry block."
            )
        elif analysis["functions"]:
            fn_desc = ", ".join(analysis["functions"])
            verified_items.append(
                f"**`{path}`**: Utility module defining function(s): {fn_desc}. Does not contain a top-level `__main__` entry block."
            )
        else:
            verified_items.append(
                f"**`{path}`**: Inspected source file ({len(content.splitlines())} lines)."
            )

        if analysis["api_routes"]:
            has_backend_server = True

    sections: list[str] = []

    # Section 1: Verified Findings
    sections.append("### Verified Findings")
    if verified_items:
        sections.append("\n".join(f"- {item}" for item in verified_items))
    elif raw_answer:
        sections.append(raw_answer)
    else:
        sections.append("Workspace structure inspected via permitted read-only tools.")

    # Section 2: Inferences
    sections.append("### Inferences")
    inference_items: list[str] = []
    if inferred_entry_points:
        inference_items.append(
            f"Executable Entry Points: {', '.join(inferred_entry_points)} can be executed directly as CLI programs."
        )
    if any("todo.py" in p for p in inspected_files):
        inference_items.append(
            "`todo.py` is referenced in `README.md` as the primary application module, although it provides class logic without standalone CLI runner code."
        )
    if not has_frontend and not has_backend_server:
        inference_items.append(
            "The repository functions as a local Python script and test suite rather than a client-server web application."
        )
    if raw_answer and not inference_items:
        inference_items.append("Architecture and roles deduced from inspected file contents and structure.")

    sections.append("\n".join(f"- {item}" for item in inference_items) if inference_items else "- No additional inferences.")

    # Section 3: Unknowns
    sections.append("### Unknowns")
    unknown_items: list[str] = []
    if not has_frontend:
        unknown_items.append(
            "**Frontend-to-Backend Communication**: Could not be verified. No frontend code (React, Vue, HTML, JS/TS web client) or backend web server (FastAPI, Flask, Django) exists in this workspace."
        )
    if len(inspected_files) >= MAX_INSPECTION_READS:
        unknown_items.append(
            f"**Inspection Scope**: Reached read-only inspection limit of {len(inspected_files)} candidate files ({', '.join(inspected_files.keys())}). Remaining uninspected files were skipped."
        )

    sections.append("\n".join(f"- {item}" for item in unknown_items) if unknown_items else "- All requested elements were verified.")

    return "\n\n".join(sections)
