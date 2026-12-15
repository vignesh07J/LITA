"""Bounded relevant-code retrieval backed by Lita's local CodeIndex."""
from __future__ import annotations
import json
from project.code_index import CodeIndex

MAX_OUTPUT_CHARS = 16_000

def retrieve_relevant_code(query: str, max_files: int = 5, max_snippets: int = 3) -> str:
    if not isinstance(query, str) or not query.strip():
        return "Code retrieval error: query cannot be empty."
    results = CodeIndex().retrieve(query, max_files=max_files, max_snippets=max_snippets)
    if not results:
        return (
            "No relevant indexed code found. "
            "Fallback: use 'list_files' to inspect workspace directory contents "
            "or 'read_file' to examine specific files directly."
        )
    output = json.dumps({"query": query.strip(), "results": results}, ensure_ascii=False, indent=2)
    return output[:MAX_OUTPUT_CHARS] + ("\n[Output truncated]" if len(output) > MAX_OUTPUT_CHARS else "")
